"""Water features from OpenStreetMap, fetched once per area from the public Overpass API.

`fetch_water(bbox, cache_path)` returns a GeoJSON FeatureCollection in lon/lat with properties
{"kind": "sea" | "water" | "structure", "id": "..."}:

- "water": closed ways and multipolygon relations tagged natural=water, waterway=riverbank|dock,
  landuse=reservoir (lakes, ponds, rivers drawn as areas, harbour basins, canals drawn as areas). MultiPolygons.
- "structure": man_made=pier|breakwater|groyne, as MultiPolygons (areas) or LineStrings (lines, with
  "width_m" when tagged). They stay out of the water even where the mesh shows them at water level.
- "sea": built from natural=coastline ways. OSM coastlines are lines with land on the left and sea
  on the right. They are clipped to the bounding box, and each piece is closed along the box edge,
  walking clockwise, which keeps the sea on the right (the standard method; it needs no download
  beyond the coastline ways themselves). Closed coastline rings inside the box are islands. If the
  box holds islands but no coastline crosses it, the whole box is sea. If no coastline touches the
  box at all, there is no sea: a box entirely out at sea is indistinguishable from one on land.

Rivers mapped only as lines (waterway=river without an area) are not water: their width is unknown.
The raw Overpass answer is cached at `cache_path`; a cached file is always used as is.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import frame

OVERPASS_URLS = ("https://overpass-api.de/api/interpreter",          # main instance, then a public mirror
                 "https://overpass.private.coffee/api/interpreter")
USER_AGENT = "isoworld/0.1"
RETRY_WAIT_S = (10, 30, 90)
WATER_FILTERS = ('["natural"="water"]', '["waterway"~"^(riverbank|dock)$"]', '["landuse"="reservoir"]')
STRUCTURE_FILTER = '["man_made"~"^(pier|breakwater|groyne)$"]'   # kept out of the water even when low


def bbox_for_pixels(camera, x0, y0, x1, y1, z_min=-200.0, z_max=1000.0, margin_m=200.0):
    """(south, west, north, east) covering the ground seen in city pixels [x0, x1) x [y0, y1)
    for any height between z_min and z_max metres, plus a margin."""
    lat0, lon0 = camera
    pts = [frame.to_ground(lat0, lon0, x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z_min, z_max)]
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    dlat = frame.latlon(lat0, lon0, 0.0, margin_m)[0] - lat0
    dlon = frame.latlon(lat0, lon0, margin_m, 0.0)[1] - lon0
    return (round(min(lats) - dlat, 6), round(min(lons) - dlon, 6),
            round(max(lats) + dlat, 6), round(max(lons) + dlon, 6))


def overpass_query(bbox):
    b = "(%s,%s,%s,%s)" % bbox
    parts = ['way["natural"="coastline"]' + b + ";"]
    for f in WATER_FILTERS + (STRUCTURE_FILTER,):
        parts += ["way" + f + b + ";", "relation" + f + b + ";"]
    return "[out:json][timeout:180];(" + "".join(parts) + ");out body geom;"


def fetch_raw(bbox, cache_path):
    """The Overpass answer for bbox, from cache_path if it exists, else one polite request."""
    cache_path = Path(cache_path)
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    data = urllib.parse.urlencode({"data": overpass_query(bbox)}).encode()
    tries = [(url, wait) for wait in (0,) + RETRY_WAIT_S for url in OVERPASS_URLS]
    for n, (url, wait) in enumerate(tries):
        if wait and url == OVERPASS_URLS[0]:
            time.sleep(wait)
        req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                body = r.read()
            raw = json.loads(body)                   # a busy instance answers 200 with an html page: same retry as below
            break
        except json.JSONDecodeError as exc:
            if n == len(tries) - 1:
                raise RuntimeError(f"Overpass failed after {n + 1} tries: {exc}") from exc
        except urllib.error.HTTPError as exc:     # retry only when the server is busy
            if exc.code not in (429, 502, 503, 504) or n == len(tries) - 1:
                raise RuntimeError(f"Overpass failed after {n + 1} tries: {exc}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if n == len(tries) - 1:
                raise RuntimeError(f"Overpass failed after {n + 1} tries: {exc}") from exc

    raw["isoworld_bbox"] = list(bbox)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw))
    tmp.replace(cache_path)
    return raw


def fetch_water(bbox, cache_path):
    return water_geojson(fetch_raw(bbox, cache_path), bbox)


# ---------------------------------------------------------------- geometry (lon, lat) tuples

def _coords(way):
    return [(p["lon"], p["lat"]) for p in way.get("geometry") or [] if p]


def _join(lines):
    """Join polylines that share end points into longer ones. Returns (closed rings, open lines)."""
    lines = [list(l) for l in lines if len(l) >= 2]
    rings, done = [], []
    while lines:
        cur = lines.pop(0)
        grown = True
        while grown and cur[0] != cur[-1]:
            grown = False
            for i, l in enumerate(lines):
                if l[0] == cur[-1]:
                    cur += l[1:]
                elif l[-1] == cur[0]:
                    cur = l[:-1] + cur
                elif l[-1] == cur[-1]:
                    cur += l[::-1][1:]
                elif l[0] == cur[0]:
                    cur = l[::-1][:-1] + cur
                else:
                    continue
                lines.pop(i)
                grown = True
                break
        (rings if cur[0] == cur[-1] and len(cur) >= 4 else done).append(cur)
    return rings, done


def _signed_area(ring):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:])) / 2.0


def _inside(pt, ring):
    x, y = pt
    c = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            c = not c
    return c


def _polygons(outers, inners):
    """Group rings into GeoJSON polygon coordinate lists: each inner joins the first outer holding it."""
    polys = [[o] for o in outers]
    for inner in inners:
        for p in polys:
            if _inside(inner[0], p[0]):
                p.append(inner)
                break
    return polys


def _clip_segment(p, q, box):
    """Liang-Barsky: the part of segment p-q inside box (w, s, e, n), or None."""
    w, s, e, n = box
    (x0, y0), (x1, y1) = p, q
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for pk, qk in ((-dx, x0 - w), (dx, e - x0), (-dy, y0 - s), (dy, n - y0)):
        if pk == 0:
            if qk < 0:
                return None
        else:
            t = qk / pk
            if pk < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
    if t0 > t1:
        return None
    a = p if t0 == 0 else (x0 + t0 * dx, y0 + t0 * dy)
    b = q if t1 == 1 else (x0 + t1 * dx, y0 + t1 * dy)
    return a, b


def _clip_line(line, box):
    """Pieces of a polyline inside the box, in order."""
    pieces, cur = [], None
    for p, q in zip(line, line[1:]):
        seg = _clip_segment(p, q, box)
        if seg is None:
            cur = None
            continue
        a, b = seg
        if cur is None or cur[-1] != a:
            cur = [a]
            pieces.append(cur)
        cur.append(b)
        if b != q:      # left the box
            cur = None
    return [pc for pc in pieces if len(pc) >= 2]


def _perimeter(pt, box):
    """Clockwise position along the box edge, starting at the north-west corner."""
    w, s, e, n = box
    x, y = pt
    W, H = e - w, n - s
    d = {abs(y - n): x - w, abs(x - e): W + (n - y), abs(y - s): W + H + (e - x), abs(x - w): 2 * W + H + (y - s)}
    return d[min(d)] % (2 * W + 2 * H)


def _corners_between(p0, p1, box):
    """Box corners met walking clockwise along the edge from perimeter position p0 to p1."""
    w, s, e, n = box
    W, H = e - w, n - s
    corners = [(W, (e, n)), (W + H, (e, s)), (2 * W + H, (w, s)), (2 * W + 2 * H, (w, n))]
    total = 2 * W + 2 * H
    span = (p1 - p0) % total
    out = []
    for c, xy in corners + [(c + total, xy) for c, xy in corners]:
        if 0 < (c - p0) <= span:
            out.append(xy)
    return out


def sea_polygons(coastlines, box):
    """Sea polygons in box (w, s, e, n) from coastline polylines (land on the left)."""
    rings, lines = _join(coastlines)
    pieces, islands, lakes, broken = [], [], [], 0
    w, s, e, n = box
    in_box = lambda p: w < p[0] < e and s < p[1] < n
    for ring in rings:
        if all(in_box(p) for p in ring):
            (islands if _signed_area(ring) > 0 else lakes).append(ring)
            continue
        k = next(i for i, p in enumerate(ring) if not in_box(p))
        lines.append(ring[k:] + ring[1:k + 1])
    for line in lines:
        for pc in _clip_line(line, box):
            if in_box(pc[0]) or in_box(pc[-1]):
                broken += 1          # an unfinished coastline ends inside the box: skip that piece
            else:
                pieces.append(pc)
    outers = []
    if pieces:
        starts = sorted((_perimeter(pc[0], box), i) for i, pc in enumerate(pieces))
        used = set()
        for first in range(len(pieces)):
            if first in used:
                continue
            ring, i = [], first
            while i not in used:
                used.add(i)
                ring += pieces[i]
                p_end = _perimeter(pieces[i][-1], box)
                total = 2 * (e - w) + 2 * (n - s)
                nxt = min(starts, key=lambda t: ((t[0] - p_end) % total, t[1]))
                ring += _corners_between(p_end, nxt[0], box)
                i = nxt[1]
            ring.append(ring[0])
            outers.append(ring)
    elif islands:
        outers.append([(w, n), (e, n), (e, s), (w, s), (w, n)])
    return _polygons(outers + lakes, islands), broken


def water_geojson(raw, bbox):
    """GeoJSON FeatureCollection (lon/lat) of water areas and the sea inside bbox (s, w, n, e)."""
    s, w, n, e = bbox
    box = (w, s, e, n)
    coast, feats = [], []
    for el in sorted(raw.get("elements", []), key=lambda el: (el["type"], el["id"])):
        tags = el.get("tags", {})
        fid = f'{el["type"]}/{el["id"]}'
        if el["type"] == "way" and tags.get("natural") == "coastline":
            coast.append(_coords(el))
            continue
        if tags.get("man_made") in ("pier", "breakwater", "groyne"):
            props = {"kind": "structure", "id": fid}
            try:
                props["width_m"] = float(tags["width"].split()[0])
            except (KeyError, ValueError, IndexError):
                pass
            lines = [_coords(el)] if el["type"] == "way" else [_coords(m) for m in el.get("members", [])]
            rings, opens = _join(lines)
            if tags.get("area") == "no":
                opens, rings = opens + rings, []
            if rings:
                feats.append({"type": "Feature", "properties": props,
                              "geometry": {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}})
            for k, line in enumerate(opens):
                feats.append({"type": "Feature", "properties": dict(props, id=f"{fid}#{k}"),
                              "geometry": {"type": "LineString", "coordinates": line}})
            continue
        if el["type"] == "way":
            outers, _ = _join([_coords(el)])
            inners = []
        elif el["type"] == "relation" and tags.get("type") in ("multipolygon", None):
            members = [m for m in el.get("members", []) if m.get("type") == "way"]
            outers, _ = _join([_coords(m) for m in members if m.get("role") != "inner"])
            inners, _ = _join([_coords(m) for m in members if m.get("role") == "inner"])
        else:
            continue
        polys = _polygons(outers, inners)
        if polys:
            feats.append({"type": "Feature", "properties": {"kind": "water", "id": fid},
                          "geometry": {"type": "MultiPolygon", "coordinates": polys}})
    sea, broken = sea_polygons(coast, box)
    if sea:
        feats.insert(0, {"type": "Feature", "properties": {"kind": "sea", "id": "coastline",
                                                            "broken_pieces": broken},
                         "geometry": {"type": "MultiPolygon", "coordinates": sea}})
    return {"type": "FeatureCollection", "bbox": [w, s, e, n], "features": feats}
