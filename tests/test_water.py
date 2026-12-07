"""Water fill on synthetic scenes (no Google-derived data)."""
import numpy as np
import pytest
from scipy import ndimage as ndi

from isoworld import frame, osm, water

CAMERA = (41.0, 2.0)
PACK = water.WATER_PACK_V1
LEVEL = 50.0                       # ellipsoidal metres
H, W = 256, 256
WATER_ROWS, WATER_COLS = (100, 200), (20, 236)
PIER = (slice(140, 150), slice(100, 140))


def _ground_corner(origin, x, y):
    """(lon, lat) seen at canvas pixel (x, y) on a surface at the ellipsoidal LEVEL."""
    lat0, lon0 = CAMERA
    cx, cy = origin[0] + x, origin[1] + y
    z = LEVEL
    for _ in range(3):                               # the curvature drop depends on where the point is
        lat, lon = frame.to_ground(lat0, lon0, cx, cy, z)
        z = LEVEL - frame.drop(*frame.enu(lat0, lon0, lat, lon))
    return lon, lat


def scene(origin=(0, 0), noise=0.05, ramp=0.0):
    """A rectangular basin at LEVEL with a pier 1.5 m above it, land 5 m above it all around."""
    lat0, lon0 = CAMERA
    rng = np.random.default_rng(0)
    yy, xx = np.mgrid[0:H, 0:W]
    e = (origin[0] + xx) * frame.MPP
    n_ = -(origin[1] + yy) * frame.MPP / frame.SIN_P     # close enough for the drop, which varies slowly
    drop = frame.drop(e, n_)
    (y0, y1), (x0, x1) = WATER_ROWS, WATER_COLS
    inside = (yy >= y0) & (yy < y1) & (xx >= x0) & (xx < x1)
    h = np.where(inside, LEVEL + rng.normal(0, noise, (H, W)) + ramp * (xx - x0) / (x1 - x0), LEVEL + 5.0)
    h[PIER] = LEVEL + 1.5
    height = (h - drop).astype(np.float32)
    drawn = np.zeros((H, W, 3), np.uint8)
    drawn[...] = (150, 120, 80)
    drawn[inside] = (10, 60, 150)
    drawn[PIER] = (200, 200, 190)
    render = np.full((H, W, 3), 128, np.uint8)
    ring = [_ground_corner(origin, x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"kind": "water", "id": "way/1"},
         "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}]}
    return drawn, render, height, inside, gj


def run(origin=(0, 0), **kw):
    drawn, render, height, inside, gj = scene(origin, **kw)
    final, mask, report = water.fill(drawn, render, height, origin, CAMERA, gj, pack=PACK)
    return drawn, inside, final, mask, report


def test_deterministic():
    drawn, render, height, _, gj = scene()
    a = water.fill(drawn, render, height, (0, 0), CAMERA, gj, pack=PACK)
    b = water.fill(drawn.copy(), render.copy(), height.copy(), (0, 0), CAMERA, gj, pack=PACK)
    assert a[0].tobytes() == b[0].tobytes() and a[1].tobytes() == b[1].tobytes() and a[2] == b[2]


@pytest.mark.parametrize("origin", [(0, 0), (120000, -60000)])   # at the target, and 20 km east, 20 km north
def test_level_measured_from_heights(origin):
    _, inside, _, mask, report = run(origin)
    levels = [b["level_m"] for b in report["bodies"] if b.get("level_m") is not None]
    assert len(levels) == 1 and abs(levels[0] - LEVEL) < 0.1
    water_px = inside.copy()
    water_px[PIER] = False
    assert mask[water_px].mean() > 0.97


def test_smooth_undulation_is_water():
    _, inside, _, mask, _ = run(ramp=1.2)              # the mesh's water rises 1.2 m across the basin
    water_px = inside.copy()
    water_px[PIER] = False
    assert mask[water_px].mean() > 0.97


def test_pier_above_water_stays():
    drawn, _, final, mask, _ = run()
    assert not mask[PIER].any()
    core = np.zeros(mask.shape, bool)
    core[PIER] = True
    core = ndi.binary_erosion(core, iterations=PACK["fade_px"] + 1)
    assert np.array_equal(final[core], drawn[core])


def test_fill_is_fixed_and_land_untouched_outside_fade():
    drawn, _, final, mask, _ = run()
    tex = water.texture(*np.nonzero(mask)[::-1], PACK)
    assert np.array_equal(final[mask], tex)
    far = ndi.distance_transform_edt(~mask) > PACK["fade_px"]
    assert np.array_equal(final[far], drawn[far])


def test_empty_osm_changes_nothing():
    drawn, render, height, _, _ = scene()
    final, mask, report = water.fill(drawn, render, height, (0, 0), CAMERA,
                                     {"type": "FeatureCollection", "features": []}, pack=PACK)
    assert not mask.any() and np.array_equal(final, drawn) and report["filled_share"] == 0


def test_texture_joins_across_blocks():
    xs, ys = np.arange(1000, 1100), np.full(100, 7)
    whole = water.texture(xs, ys, PACK)
    parts = np.concatenate([water.texture(xs[:37], ys[:37], PACK), water.texture(xs[37:], ys[37:], PACK)])
    assert np.array_equal(whole, parts)


# ------------------------------------------------------------------ OSM: sea from coastlines

BOX = (0.0, 0.0, 1.0, 1.0)          # west, south, east, north


def _sea(coast):
    polys, broken = osm.sea_polygons(coast, BOX)
    assert broken == 0
    return lambda pt: any(osm._inside(pt, p[0]) and not any(osm._inside(pt, h) for h in p[1:]) for p in polys)


def test_coastline_sea_on_the_right():
    sea = _sea([[(-0.5, 0.5), (0.3, 0.55), (1.5, 0.5)]])   # heading east: land north, sea south
    assert sea((0.5, 0.2)) and not sea((0.5, 0.8))


def test_coastline_split_into_ways_and_two_crossings():
    coast = [[(1.5, 0.8), (0.5, 0.7)], [(0.5, 0.7), (-0.5, 0.8)],     # heading west: sea north
             [(-0.5, 0.2), (1.5, 0.3)]]                                # heading east: sea south
    sea = _sea(coast)
    assert sea((0.5, 0.9)) and sea((0.5, 0.1)) and not sea((0.5, 0.5))


def test_island_inside_box():
    island = [(0.4, 0.4), (0.6, 0.4), (0.6, 0.6), (0.4, 0.6), (0.4, 0.4)]   # counter-clockwise: land inside
    sea = _sea([island])
    assert sea((0.1, 0.1)) and not sea((0.5, 0.5))


def test_no_coastline_no_sea():
    assert osm.sea_polygons([], BOX) == ([], 0)


def test_quay_beside_a_sloping_shore_stays():
    """The flood climbs a smooth shore to 1.3 m; a grey quay 1.35 m above the level beyond the OSM edge is not water."""
    drawn, render, height, inside, gj = scene(noise=0.02)
    yy, xx = np.mgrid[0:H, 0:W]
    (y0, y1), (x0, x1) = WATER_ROWS, WATER_COLS
    shore = inside & (yy >= y1 - 40)
    height[shore] += (np.minimum(yy[shore] - (y1 - 40), 20) / 20 * 1.3).astype(np.float32)
    quay = (yy >= y1) & (yy < y1 + 30) & (xx >= x0) & (xx < x1)
    height[quay] -= 5.0 - 1.35                          # land is 5 m above the level; the quay 1.35 m
    _, mask, _ = water.fill(drawn, render, height, (0, 0), CAMERA, gj, pack=PACK)
    assert not mask[quay].any()
