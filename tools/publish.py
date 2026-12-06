#!/usr/bin/env python3
"""Maintainers: build a city's page from its checked areas.

    publish.py build CITY [--contribute URL]
        work/intake/CITY/<area>/ (every area whose check.json passed) -> work/site/CITY/ and work/site/CITY.wrangler.jsonc

--contribute overrides the standard contribution link. Every city includes navigation to the globe and contribution page.

The page is one folder of static files: the viewer (web/city/), and the tiles as a pyramid, each level half the size of
the one below, so the whole city can be seen at once. Deploying it and marking the areas published are separate,
deliberate steps (docs/MAINTAINING.md). Needs Pillow and numpy (run it with `uv run`).
"""
import hashlib, json, shutil, sys, time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.city_shell import city_page
from isoworld import frame, pack  # noqa: E402

T = frame.TILE
QUALITY = 90


def build(city, viewer_lib, contribute=None):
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
    out = pack.home() / "site" / city; tiles = out / "t" / build_id
    if out.exists(): shutil.rmtree(out)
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
    shutil.copyfile(viewer_lib, out / "openseadragon.min.js")
    (out / "_headers").write_text("/t/*\n  Cache-Control: public, max-age=31536000, immutable\n")
    files = [f for f in out.rglob("*") if f.is_file()]
    config = out.parent / f"{city}.wrangler.jsonc"                       # beside the folder, so that it is not published
    config.write_text(json.dumps({"name": f"isoworld-{city}", "compatibility_date": "2026-11-01", "workers_dev": False, "preview_urls": False,
                                  "assets": {"directory": f"./{city}"}, "routes": [{"pattern": f"{city}.isoworld.xyz", "custom_domain": True}]}, indent=2) + "\n")
    return dict(city=city, site=str(out), deploy_config=str(config), areas=[r["area"] for _, r, _ in areas], tiles=len(have[0]), levels=levels, files=len(files), megabytes=round(sum(f.stat().st_size for f in files) / 1e6, 1), build=build_id)


if __name__ == "__main__":
    lib = ROOT / "web/city/openseadragon.min.js"
    args = sys.argv[1:]; contribute = None
    if "--contribute" in args:
        i = args.index("--contribute")
        if i + 1 >= len(args): sys.exit(__doc__)
        contribute = args[i + 1]; del args[i:i + 2]
    if len(args) != 2 or args[0] != "build": sys.exit(__doc__)
    if not lib.is_file(): sys.exit(f"{lib} is missing")
    print(json.dumps(build(args[1], lib, contribute)))
