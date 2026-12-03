#!/usr/bin/env python3
"""Maintainers: write cities/vancouver/drawn.json from the tile lists of the live Vancouver map.

    vancouver_drawn.py LIST.json:KEY [LIST.json:KEY ...]      each KEY holds [[column, row], ...] in the map's own tiles

The map was drawn before this repository, with the same camera (target 49.286, -123.109) but a tile grid that starts 23
columns west and 9.5 rows north of the target. The half row means that its tiles do not line up with this repository's:
each drawn tile therefore reserves the two rows it touches. Then run `tools/registry.py index`.
"""
import json, sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "cities/vancouver/drawn.json"


def rects(cells):
    """Cells as few non-overlapping rectangles [x0, y0, x1, y1): runs along a row, grown down while the rows below have them."""
    left, out = set(cells), []
    for x, y in sorted(cells, key=lambda c: (c[1], c[0])):
        if (x, y) not in left: continue
        x1 = x
        while (x1, y) in left: x1 += 1
        y1 = y + 1
        while all((i, y1) in left for i in range(x, x1)): y1 += 1
        left -= {(i, j) for i in range(x, x1) for j in range(y, y1)}
        out.append([x, y, x1, y1])
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit(__doc__)
    tiles = set()
    for a in sys.argv[1:]:
        path, key = a.rsplit(":", 1)
        tiles |= {tuple(t) for t in json.loads(Path(path).read_text())[key]}
    cells = {(c - 23, r + d) for c, r in tiles for d in (-10, -9)}
    R = rects(cells)
    assert sum((r[2] - r[0]) * (r[3] - r[1]) for r in R) == len(cells)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    head = dict(schema=1, city="vancouver", name="Vancouver", url="https://vancouver.isoworld.xyz", camera=dict(lat=49.286, lon=-123.109), tiles=len(tiles))
    OUT.write_text(json.dumps(head, indent=1)[:-2] + ',\n "rects": ' + json.dumps(R, separators=(",", ":")) + "\n}\n")
    print(json.dumps(dict(tiles=len(tiles), reserved=len(cells), rects=len(R), bytes=OUT.stat().st_size)))
