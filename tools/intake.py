#!/usr/bin/env python3
"""Maintainers: bring an uploaded area from the incoming bucket to this computer, to check it.

    intake.py list                  every area in the bucket, and whether its upload is complete
    intake.py fetch CITY/AREA       download it to work/intake/CITY/AREA/ (files already here are skipped)

Then `isoworld verify work/intake/CITY/AREA` checks it and writes a page to look at it.
Needs ISOWORLD_ADMIN_SECRET in the environment or in work/.env. Standard library only.
"""
import concurrent.futures, hashlib, json, os, re, sys, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from isoworld import pack  # noqa: E402

SERVICE = os.environ.get("ISOWORLD_UPLOAD", "https://upload.isoworld.xyz").rstrip("/")


def secret():
    key = os.environ.get("ISOWORLD_ADMIN_SECRET")
    env = pack.home() / ".env"
    if not key and env.is_file():
        m = re.search(r"^ISOWORLD_ADMIN_SECRET=(\S+)", env.read_text(), re.M)
        key = m and m[1]
    if not key:
        sys.exit("ISOWORLD_ADMIN_SECRET is not set (environment or work/.env)")
    return key


def get(path, raw=False):
    req = urllib.request.Request(SERVICE + path, headers={"Authorization": "Admin " + secret(), "User-Agent": "isoworld-intake"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read() if raw else json.loads(r.read())


def main(argv):
    if len(argv) == 1 and argv[0] == "list":
        areas = {}
        for f in get("/v1/admin/files")["files"]:
            parts = f["path"].split("/")
            a = areas.setdefault("/".join(parts[:2]), dict(tiles=0, bytes=0, complete=False))
            a["bytes"] += f["size"]; a["tiles"] += parts[2] == "tiles"; a["complete"] |= parts[2] == "upload.json"
        for k, a in sorted(areas.items()):
            print(f"{k:40s} {a['tiles']:5d} tiles {a['bytes'] / 1e6:8.1f} MB  {'complete' if a['complete'] else 'not finished'}")
        return 0
    if len(argv) == 2 and argv[0] == "fetch" and re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", argv[1]):
        prefix = argv[1] + "/"; out = pack.home() / "intake" / argv[1]
        files = get("/v1/admin/files?prefix=" + urllib.parse.quote(prefix))["files"]
        if not any(f["path"] == "upload.json" for f in files):
            print("warning: this upload is not finished (no upload.json)", file=sys.stderr)

        def fetch(f):
            dst = out / f["path"]
            if dst.is_file() and f["sha256"] and hashlib.sha256(dst.read_bytes()).hexdigest() == f["sha256"]:
                return 0
            data = get("/v1/admin/file/" + urllib.parse.quote(prefix + f["path"]), raw=True)
            if f["sha256"] and hashlib.sha256(data).hexdigest() != f["sha256"]:
                raise SystemExit(f"{f['path']}: the download does not match its recorded hash")
            dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(data)
            return len(data)

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            got = list(pool.map(fetch, files))
        print(json.dumps(dict(area=argv[1], folder=str(out), files=len(files), downloaded=sum(1 for g in got if g), megabytes=round(sum(got) / 1e6, 1))))
        return 0
    print(__doc__, file=sys.stderr)
    return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
