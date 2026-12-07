"""Water fill: water is never drawn by the model. Where OpenStreetMap says there is a water body and
the height image shows a surface at that body's level, the drawing is replaced by one fixed fill.
See SPEC.md, "Water". Deterministic, CPU only; every constant is in WATER_PACK_V1.

How a pixel becomes water:
1. Ground position. A pixel at city (x, y) whose surface has height z (tangent plane, from the height
   image) shows the ground point that would sit at y + z cos30 / MPP if it were at height 0. OSM water
   and structures (piers, breakwaters, groynes) are rasterised once on that ground grid, so each pixel
   is tested at its own height.
2. Bodies and levels. Touching OSM water areas (the sea built from coastlines, rivers, harbour basins,
   lakes) form one body. Its level is measured from the heights inside it, away from its shore: the
   lowest strong peak of the height histogram, so ships, piers and trees over a pond do not lift it.
   Levels are ellipsoidal heights (tangent-plane height plus Earth's curvature drop at that point).
   A body with fewer than `level_min_px` visible samples is not measured and not filled.
3. The rule where OSM and the mesh disagree. The mesh's water is not flat (it undulates by a metre or
   more across a harbour) but it is smooth, while piers, pontoons, quays, boats and bridges stand on a
   step. Inside a body, water spreads from pixels within `seed_m` of the level through neighbours whose
   heights differ by at most `step_m`, never above the level plus `rise_max_m`; the pixels on the
   step itself join when they are no more than `above_level_m` above the water beside them. Everything
   else stays drawn. OSM structures are never water. A flooded region is dropped unless at least
   `blue_share` of it is drawn blue (OSM docks and basins can hold dry boatyards as flat as water).
   Outside OSM water nothing is water, except within `grow_m` of a body: surfaces touching the water,
   no more than `grow_above_m` above the nearest body's level and no redder than blue in the render (OSM
   shorelines are often metres off, and beaches are as flat as the surf, so colour has to decide).
   The level, not the height of the nearest flooded pixel: the flood climbs a smooth shore up to
   `rise_max_m`, and a grey quay beside it must not count as within `grow_above_m` of the water.
4. Clean-up. Water specks under `min_water_px` are dropped. A region enclosed by water joins it when it
   is smaller than `max_gap_px` or no more than `above_level_m` above the water around it (foam and
   wave crests the mesh lifts). Mesh holes are water where their ground, at the nearest water's level,
   is inside OSM water.
Then the fill replaces the drawing inside the mask and fades into it over `fade_px` pixels outside.
"""
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

from . import frame

# Every constant the look and the decision depend on. Colours and ripple pattern are measured from
# Vancouver's published water (Burrard Inlet, the east frame); every city shares them.
WATER_PACK_V1 = {
    "base_rgb": (0, 74, 136),          # navy
    "ripple_rgb": (9, 94, 157),        # the small light ripple marks
    "ripple_step_px": (53, 14),        # a mark every 53 px along a row, rows 14 px apart, odd rows shifted half a step
    "ripple_jitter_px": (10, 2),        # each mark moves up to this far from its lattice point
    "ripple_sigma_px": (4.5, 1.8),     # mark size (Gaussian, x and y)
    "ripple_cut": (0.5, 0.25),         # mark strength above the first: full colour; above the second: half
    "ripple_seed": 1,
    "level_shore_px": 12,              # heights this close to a body's OSM edge do not count towards its level
    "level_min_px": 400,               # visible samples a body needs to be measured
    "level_bin_m": 0.1,
    "level_peak_share": 0.2,           # level = lowest histogram peak at least this share of the highest
    "seed_m": 0.25,
    "step_m": 0.15,
    "rise_max_m": 2.0,
    "above_level_m": 0.5,
    "blue_margin": 40,                 # a flooded region is water only if at least blue_share of it is drawn
    "blue_share": 0.5,                 # with blue above red by blue_margin (the model draws all water navy)
    "structure_width_m": 8.0,          # width of piers, breakwaters and groynes mapped as lines without a width
    "grow_m": 30.0,
    "grow_above_m": 0.2,
    "min_water_px": 64,
    "max_gap_px": 24,
    "fade_px": 2,
}

_HASH_K = (0x9E3779B97F4A7C15, 0xD6E8FEB86659FD93, 0xA5A3564E27F8862F)


def _hash01(i, j, stream, seed):
    """Uniform [0, 1) from integer lattice coordinates (splitmix64); independent of array layout."""
    m = np.uint64(0xFFFFFFFFFFFFFFFF)
    with np.errstate(over="ignore"):
        b = (i.astype(np.int64).astype(np.uint64) * np.uint64(_HASH_K[1])
             ^ j.astype(np.int64).astype(np.uint64) * np.uint64(_HASH_K[2])
             ^ np.uint64((seed * 1000003 + stream) * _HASH_K[0] & int(m)))
        b ^= b >> np.uint64(30)
        b *= np.uint64(0xBF58476D1CE4E5B9)
        b ^= b >> np.uint64(27)
        b *= np.uint64(0x94D049BB133111EB)
        b ^= b >> np.uint64(31)
    return (b >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def texture(xs, ys, pack):
    """Fill colours (N x 3 uint8) at city pixels (xs, ys). Anchored to city pixels, so blocks join."""
    sx, sy = pack["ripple_step_px"]
    jx, jy = pack["ripple_jitter_px"]
    gx, gy = pack["ripple_sigma_px"]
    seed = pack["ripple_seed"]
    xs, ys = np.asarray(xs, np.int64), np.asarray(ys, np.int64)
    strength = np.zeros(xs.shape, np.float64)
    row0 = np.floor_divide(ys, sy)
    for dj in (-1, 0, 1, 2):                           # marks reach at most one row from their own
        j = row0 + dj
        shift = (j % 2) * (sx // 2)
        i = np.floor_divide(xs - shift + sx // 2, sx)
        cx = i * sx + shift + (2 * _hash01(i, j, 0, seed) - 1) * jx
        cy = j * sy + (2 * _hash01(i, j, 1, seed) - 1) * jy
        amp = 0.55 + 0.45 * _hash01(i, j, 2, seed)    # marks vary in strength
        s = amp * np.exp(-0.5 * (((xs - cx) / gx) ** 2 + ((ys - cy) / gy) ** 2))
        np.maximum(strength, s, out=strength)
    hi, lo = pack["ripple_cut"]
    q = np.where(strength > hi, 1.0, np.where(strength > lo, 0.5, 0.0))
    base, rip = np.array(pack["base_rgb"], np.float64), np.array(pack["ripple_rgb"], np.float64)
    return np.round(base + q[:, None] * (rip - base)).astype(np.uint8)



def _ground_rasters(osm, camera, x0, g0, w, h, pack):
    """(water, structures) on the ground grid: columns are city x, rows city y at height 0, from g0.
    A ground row is 2 MPP metres north-south, a column MPP metres east-west."""
    lat0, lon0 = camera
    water, struct = Image.new("1", (w, h), 0), Image.new("1", (w, h), 0)
    dw, ds = ImageDraw.Draw(water), ImageDraw.Draw(struct)

    def metres(coords):
        return [frame.enu(lat0, lon0, lat, lon) for lon, lat in coords]

    def grid(en):
        return [(e / frame.MPP - x0, -n * frame.SIN_P / frame.MPP - g0) for e, n in en]

    for f in sorted(osm.get("features", []), key=lambda f: str(f["properties"].get("id"))):
        kind, geom = f["properties"].get("kind"), f["geometry"]
        if geom["type"] == "LineString":
            if kind != "structure":
                continue
            r = f["properties"].get("width_m", pack["structure_width_m"]) / 2
            en = metres(geom["coordinates"])
            for (e0, n0), (e1, n1) in zip(en, en[1:]):
                d = np.hypot(e1 - e0, n1 - n0) or 1.0
                pe, pn = -(n1 - n0) / d * r, (e1 - e0) / d * r
                ds.polygon(grid([(e0 + pe, n0 + pn), (e1 + pe, n1 + pn), (e1 - pe, n1 - pn), (e0 - pe, n0 - pn)]), fill=1)
            for x, g in grid(en):
                rx, rg = r / frame.MPP, r * frame.SIN_P / frame.MPP
                ds.ellipse((x - rx, g - rg, x + rx, g + rg), fill=1)
            continue
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        target, draw = (struct, ds) if kind == "structure" else (water, dw)
        for poly in polys:
            if len(poly) == 1:
                draw.polygon(grid(metres(poly[0])), fill=1)
                continue
            tmp = Image.new("1", (w, h), 0)
            d = ImageDraw.Draw(tmp)
            d.polygon(grid(metres(poly[0])), fill=1)
            for hole in poly[1:]:
                d.polygon(grid(metres(hole)), fill=0)
            target.paste(1, mask=tmp)
    return np.array(water, dtype=bool), np.array(struct, dtype=bool)


def _drop(x, g):
    """Curvature drop (m) at city x and ground row g."""
    return frame.drop(x * frame.MPP, -g * frame.MPP / frame.SIN_P)


def measure_level(h, pack):
    """A body's level from sample heights: the lowest strong histogram peak, refined by a median."""
    b = pack["level_bin_m"]
    k = np.floor(h / b).astype(np.int64)
    k0 = k.min()
    hist = np.pad(ndi.gaussian_filter1d(np.bincount(k - k0).astype(np.float64), 3.0, mode="constant"), 1)
    c = hist[1:-1]
    peaks = np.nonzero((c >= hist[:-2]) & (c > hist[2:]) & (c >= pack["level_peak_share"] * c.max()))[0]
    peak = (k0 + peaks[0] + 0.5) * b
    near = h[np.abs(h - peak) <= 0.5]
    return float(np.median(near)) if near.size else float(peak)


def _smooth(hgt, step):
    """Pixels whose height differs from every finite 4-neighbour by at most step."""
    worst = np.zeros(hgt.shape)
    for axis in (0, 1):
        d = np.abs(np.diff(hgt, axis=axis))
        d = np.where(np.isfinite(d), d, 0.0)
        lo = [slice(None)] * 2
        hi = [slice(None)] * 2
        lo[axis], hi[axis] = slice(0, -1), slice(1, None)
        np.maximum(worst[tuple(lo)], d, out=worst[tuple(lo)])
        np.maximum(worst[tuple(hi)], d, out=worst[tuple(hi)])
    return np.isfinite(hgt) & (worst <= step)


def _touching(core, extra):
    """Pixels of `extra` connected to `core` (8-neighbours), plus core."""
    lab, n = ndi.label(core | extra, structure=np.ones((3, 3)))
    keep = np.zeros(n + 1, bool)
    keep[np.unique(lab[core])] = True
    keep[0] = False
    return keep[lab]


def _level_gaps(mask, hgt, pack):
    """Regions enclosed by water: smaller than max_gap_px, or no higher than the water around them."""
    lab, n = ndi.label(~mask)
    gaps = np.zeros(n + 1, bool)
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    H, W = mask.shape
    for k, sl in enumerate(ndi.find_objects(lab), start=1):
        if k in edge:
            continue
        ys = slice(max(sl[0].start - 3, 0), min(sl[0].stop + 3, H))
        xs = slice(max(sl[1].start - 3, 0), min(sl[1].stop + 3, W))
        reg = lab[ys, xs] == k
        if reg.sum() < pack["max_gap_px"]:
            gaps[k] = True
            continue
        ring = ndi.binary_dilation(reg, iterations=3) & mask[ys, xs]
        h_in, h_ring = hgt[ys, xs][reg], hgt[ys, xs][ring]
        h_in, h_ring = h_in[np.isfinite(h_in)], h_ring[np.isfinite(h_ring)]
        if not h_in.size or (h_ring.size and np.percentile(h_in, 90) <= np.median(h_ring) + pack["above_level_m"]):
            gaps[k] = True
    return gaps[lab]


def water_mask(height, render, drawn, origin, camera, osm, pack):
    """(mask, per-body report, rule counts)."""
    H, W = height.shape
    ox, oy = origin
    finite = np.isfinite(height)
    yy, xx = np.mgrid[0:H, 0:W]
    lift = frame.COS_P / frame.MPP                     # px up the image per metre of height
    gy = np.round(yy + np.where(finite, height, 0.0) * lift).astype(np.int64)
    g_lo = max(min(int(gy[finite].min()) if finite.any() else 0, -H), -3 * H)
    g_hi = min(max(int(gy[finite].max()) + 1 if finite.any() else H, 2 * H), 4 * H)
    water_g, struct_g = _ground_rasters(osm, camera, ox, oy + g_lo, W, g_hi - g_lo, pack)
    water_g &= ~struct_g
    labels, _ = ndi.label(water_g, structure=np.ones((3, 3)))
    interior = ndi.distance_transform_edt(water_g) > pack["level_shore_px"]
    zone = (ndi.distance_transform_edt(~water_g, sampling=(2, 1)) * frame.MPP <= pack["grow_m"]) & ~struct_g & ~water_g

    gi = gy - g_lo
    ok = finite & (gi >= 0) & (gi < water_g.shape[0])

    def at_ground(a):
        out = np.zeros((H, W), a.dtype)
        out[ok] = a[gi[ok], xx[ok]]
        return out

    body, deep, near_water, on_struct = at_ground(labels), at_ground(interior), at_ground(zone), at_ground(struct_g)
    hgt = np.where(finite, height + _drop(ox + xx, oy + gy), np.nan)   # ellipsoidal height
    del gi, ok, interior, zone

    smooth = _smooth(hgt, pack["step_m"])
    d16 = drawn.astype(np.int16)
    blue = d16[..., 2] - d16[..., 0] >= pack["blue_margin"]
    core = np.zeros((H, W), bool)
    core_level = np.full((H, W), np.nan)               # the level of the body each water pixel belongs to
    bodies = []
    counts = {"flood_px": 0, "step_edge_px": 0, "kept_px": 0, "not_blue_px": 0, "structure_px": int((on_struct & finite).sum())}
    for k in np.unique(body[body > 0]).tolist():
        sel = body == k
        samples = hgt[sel & deep]
        rec = {"body": int(k), "osm_px": int(sel.sum()), "samples": int(samples.size)}
        if samples.size < pack["level_min_px"]:
            rec["level_m"] = None
            bodies.append(rec)
            continue
        level = measure_level(samples, pack)
        cand = sel & smooth & (hgt <= level + pack["rise_max_m"])
        lab, n = ndi.label(cand)
        keep = np.zeros(n + 1, bool)
        keep[np.unique(lab[cand & deep & (np.abs(hgt - level) <= pack["seed_m"])])] = True
        keep[0] = False
        flood = keep[lab]
        lab, n = ndi.label(flood)
        size = np.bincount(lab.ravel(), minlength=n + 1)
        share = np.bincount(lab.ravel(), weights=blue.ravel(), minlength=n + 1) / np.maximum(size, 1)
        dry = (share < pack["blue_share"])[lab] & flood
        flood &= ~dry
        beside = ndi.maximum_filter(np.where(flood, hgt, -np.inf), size=3)
        edge = sel & ~flood & (hgt <= beside + pack["above_level_m"]) & (hgt <= level + pack["rise_max_m"])
        core |= flood | edge
        core_level[flood | edge] = level
        rec.update(level_m=round(level, 2), water_px=int((flood | edge).sum()), not_blue_px=int(dry.sum()),
                   kept_px=int((sel & ~flood & ~edge).sum()))
        counts["flood_px"] += int(flood.sum())
        counts["step_edge_px"] += int(edge.sum())
        counts["kept_px"] += rec["kept_px"]
        counts["not_blue_px"] += rec["not_blue_px"]
        bodies.append(rec)

    mask = core
    if core.any():
        idx = ndi.distance_transform_edt(~core, return_distances=False, return_indices=True)
        ref = hgt[idx[0], idx[1]]                      # height of the nearest flooded water
        rgb = render.astype(np.int16)
        grow = (near_water & (body == 0) & (hgt <= core_level[idx[0], idx[1]] + pack["grow_above_m"])
                & (rgb[..., 2] >= rgb[..., 0]))        # blue at least red: water and foam, not sand or soil
        mask = _touching(core, grow)
        counts["grown_px"] = int((mask & ~core).sum())
        hy, hx = np.nonzero(~finite)                   # holes: test their ground at the nearest water's level
        z = ref[hy, hx] - _drop(ox + hx, oy + hy)
        g = np.round(hy + z * lift).astype(np.int64) - g_lo
        inb = (g >= 0) & (g < water_g.shape[0])
        hit = np.zeros(hy.shape, bool)
        hit[inb] = water_g[g[inb], hx[inb]]
        mask[hy[hit], hx[hit]] = True
        counts["holes_filled_px"] = int(hit.sum())

    lab, n = ndi.label(mask)
    small = np.bincount(lab.ravel(), minlength=n + 1) < pack["min_water_px"]
    small[0] = False
    specks = small[lab]
    mask &= ~specks
    gaps = _level_gaps(mask, hgt, pack) & ~on_struct
    mask |= gaps
    counts.update(specks_removed_px=int(specks.sum()), gaps_filled_px=int(gaps.sum()))
    return mask, bodies, counts


def fill(drawn, render, height, origin, camera, osm, *, pack):
    """Replace the drawing's water with the fixed fill. Returns (final, mask, report)."""
    H, W = height.shape
    if drawn.shape != (H, W, 3) or render.shape != (H, W, 3):
        raise ValueError("drawn, render and height must share H x W")
    mask, bodies, counts = water_mask(height, render, drawn, origin, camera, osm, pack)
    final = drawn.copy()
    fade = pack["fade_px"]
    dist = ndi.distance_transform_edt(~mask) if mask.any() else np.full((H, W), np.inf)
    ys, xs = np.nonzero(dist <= fade)
    tex = texture(xs + origin[0], ys + origin[1], pack).astype(np.float64)
    w = (1.0 - dist[ys, xs] / (fade + 1))[:, None]
    final[ys, xs] = np.round(tex * w + drawn[ys, xs] * (1 - w)).astype(np.uint8)
    report = {"bodies": bodies, "filled_share": round(float(mask.mean()), 5), "rules": counts}
    return final, mask, report
