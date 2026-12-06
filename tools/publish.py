#!/usr/bin/env python3
"""Maintainers: build a city's page from its checked areas.

    publish.py migrate CITY FROZEN_BASE NEW_BUILD
    publish.py build CITY [--contribute URL]
        work/intake/CITY/<area>/ (every area whose check.json passed) -> work/site/CITY/ and work/site/CITY.wrangler.jsonc

--contribute overrides the standard contribution link. Every city includes navigation to the globe and contribution page.

The page is one folder of static files: the viewer (web/city/), and the tiles as a pyramid, each level half the size of
the one below, so the whole city can be seen at once. Deploying it and marking the areas published are separate,
deliberate steps (docs/MAINTAINING.md). Needs Pillow and numpy (run it with `uv run`).
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, time
import fcntl
from functools import partial
from http.server import ThreadingHTTPServer
from threading import Thread
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.city_shell import city_page, migrated_pages
from tools.serve_packed import RangeHandler
from isoworld import frame, pack  # noqa: E402

T = frame.TILE
QUALITY = 90


def check_viewer(output):
    """A publishable city must start the shared WebGL renderer and its classic fallback."""
    handler = partial(RangeHandler, directory=output)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(["node", str(ROOT / "tools/check_viewer.mjs"),
                            f"http://127.0.0.1:{server.server_port}/"], stdout=sys.stderr, check=True)
        finally:
            server.shutdown()
            thread.join()


def _build(city, out, viewer_lib, contribute):
    src = pack.home() / "intake" / city; areas = []
    for check in sorted(src.glob("*/check.json")):
        c = json.loads(check.read_text()); run = json.loads((check.parent / "run.json").read_text())
        if c.get("passed"): areas.append((check.parent, run, c))
        else: print(f"skipped {check.parent.name}: its check did not pass", file=sys.stderr)
    if not areas: sys.exit(f"no checked area in {src}: run tools/intake.py fetch and `isoworld verify` first")
    x0 = min(r["tiles"][0] for _, r, _ in areas); y0 = min(r["tiles"][1] for _, r, _ in areas)
    x1 = max(r["tiles"][2] for _, r, _ in areas); y1 = max(r["tiles"][3] for _, r, _ in areas)
    W, H = x1 - x0, y1 - y0
    levels = 1
    while max(W, H) > 2 ** (levels - 1): levels += 1                     # the last level holds the whole city in one tile
    build_id = hashlib.sha256("".join(sorted(json.dumps(r["tile_sha256"], sort_keys=True) for _, r, _ in areas)).encode()).hexdigest()[:10]
    tiles = out / "t" / build_id
    have = [set() for _ in range(levels)]
    (tiles / "0").mkdir(parents=True)
    for folder, run, _ in areas:
        ax0, ay0, ax1, ay1 = run["tiles"]
        for ty in range(ay0, ay1):
            for tx in range(ax0, ax1):
                Image.open(folder / "tiles" / f"{tx}_{ty}.webp").convert("RGB").save(tiles / "0" / f"{tx - x0}_{ty - y0}.webp", quality=QUALITY, method=4)
                have[0].add((tx - x0, ty - y0))
    for k in range(1, levels):                                           # each tile: the four below it, at half size
        (tiles / str(k)).mkdir()
        for x, y in sorted({(x // 2, y // 2) for x, y in have[k - 1]}):
            canvas = Image.new("RGBA", (2 * T, 2 * T), (0, 0, 0, 0))
            for dx in (0, 1):
                for dy in (0, 1):
                    if (2 * x + dx, 2 * y + dy) in have[k - 1]:
                        canvas.paste(Image.open(tiles / str(k - 1) / f"{2 * x + dx}_{2 * y + dy}.webp").convert("RGBA"), (dx * T, dy * T))
            small = canvas.resize((T, T), Image.Resampling.LANCZOS)
            if np.asarray(small)[..., 3].min() == 255: small = small.convert("RGB")
            small.save(tiles / str(k) / f"{x}_{y}.webp", quality=QUALITY, method=4)
            have[k].add((x, y))
    name = json.loads((ROOT / "cities" / "index.json").read_text())
    name = next(c["name"] for c in name["cities"] if c["city"] == city)
    data = dict(city=city, name=name, tile=T, origin=[x0, y0], size=[W, H], levels=levels, tiles=f"t/{build_id}",
                have=[sorted(f"{x}_{y}" for x, y in s) for s in have], camera=areas[0][1]["camera"], updated=time.strftime("%Y-%m-%d"),
                contribute=contribute,
                areas=[dict(area=r["area"], rect=r["tiles"], contributor=c["contributor"], issue=c["issue"]) for _, r, c in areas])
    page = city_page(data)
    centre_x, centre_y = (W - 1) / 2, (H - 1) / 2
    middle = min(have[0], key=lambda xy: ((xy[0] - centre_x) ** 2 + (xy[1] - centre_y) ** 2, xy))
    with Image.open(tiles / "0" / f"{middle[0]}_{middle[1]}.webp") as cover:
        cover.resize((320, 320), Image.Resampling.LANCZOS).save(out / "directory.webp", quality=87)
    (out / "index.html").write_text(page)
    (out / "classic.html").write_text(city_page(data, classic=True))
    shutil.copyfile(viewer_lib, out / "openseadragon.min.js")
    (out / "_headers").write_text("/t/*\n  Cache-Control: public, max-age=31536000, immutable\n")
    check_viewer(out)
    files = [f for f in out.rglob("*") if f.is_file()]
    return dict(city=city, areas=[r["area"] for _, r, _ in areas], tiles=len(have[0]), levels=levels, files=len(files), megabytes=round(sum(f.stat().st_size for f in files) / 1e6, 1), build=build_id)


def build(city, viewer_lib, contribute=None):
    site = pack.home() / "site"
    site.mkdir(exist_ok=True)
    final = site / city
    config = site / f"{city}.wrangler.jsonc"
    with tempfile.TemporaryDirectory(dir=site, prefix=f".{city}-") as tmp:
        staged = Path(tmp) / city
        result = _build(city, staged, viewer_lib, contribute)
        staged_config = Path(tmp) / config.name
        staged_config.write_text(json.dumps({"name": f"isoworld-{city}", "compatibility_date": "2026-11-01", "workers_dev": False, "preview_urls": False,
                                      "assets": {"directory": f"./{city}"}, "routes": [{"pattern": f"{city}.isoworld.xyz", "custom_domain": True}]}, indent=2) + "\n")
        # Only switch the deployable folder after the browser gate passes.
        lock = os.open(site, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = Path(tmp) / "previous"
            if final.exists():
                final.rename(previous)
            try:
                staged.rename(final)
                staged_config.replace(config)
            except OSError:
                if final.exists():
                    final.rename(staged)
                if previous.exists():
                    previous.rename(final)
                raise
        finally:
            os.close(lock)
    return dict(result, site=str(final), deploy_config=str(config))


def migrate(city, source, output):
    """Reuse the frozen base's assets. The new build gets fresh HTML inodes."""
    source, output = source.resolve(), output.resolve()
    if output.exists() or source in output.parents:
        raise ValueError("Choose a new output folder outside the source")
    pages = migrated_pages(source, city)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".migrate-") as tmp:
        staged = Path(tmp) / "site"
        # Frozen assets share storage on this filesystem. Never open a linked file for writing.
        def link_or_copy(src, dst):
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
        shutil.copytree(source, staged, copy_function=link_or_copy,
                        ignore=lambda folder, names: pages.keys() if Path(folder) == source else ())
        for name, page in pages.items():
            (staged / name).write_text(page)
        check_viewer(staged)
        staged.rename(output)
    return dict(city=city, site=str(output))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("build", help="Build from verified intake and test both viewers")
    prepare.add_argument("city")
    prepare.add_argument("--contribute")
    migration = commands.add_parser("migrate", help="Build and test new viewers over a frozen city's tiles")
    migration.add_argument("city")
    migration.add_argument("source", type=Path)
    migration.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.command == "migrate":
        result = migrate(args.city, args.source, args.output)
    else:
        result = build(args.city, ROOT / "web/city/openseadragon.min.js", args.contribute)
    print(json.dumps(result))
