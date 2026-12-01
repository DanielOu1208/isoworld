"""Metric gates on the drawing, per tile. Definitions are the ones the Vancouver map is measured with.
Thresholds live in the style pack. A failed gate means stop and report; it is never something to tune or work around."""
import numpy as np
from . import frame, pack

T = frame.TILE


def _edges(a):
    g = a.astype(np.float32).mean(-1); gy, gx = np.gradient(g); return np.hypot(gx, gy)


def _blur(e, k=5):
    p = np.pad(e, k // 2, mode='edge'); c = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / k / k


def structure(render, drawn, block=128):
    """Median correlation between the render's edges and the drawing's, over 128 px blocks that have edges at all."""
    er, ed = _blur(_edges(render)), _blur(_edges(drawn)); cs = []
    for y in range(0, render.shape[0], block):
        for x in range(0, render.shape[1], block):
            a = er[y:y + block, x:x + block].ravel()
            if a.mean() < 8: continue
            b = ed[y:y + block, x:x + block].ravel(); a = a - a.mean(); b = b - b.mean()
            cs.append(float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum() + 1e-6)))
    return float(np.median(cs)) if cs else None


def flat_share(a):
    """Share of pixels whose 3 x 3 neighbourhood is one flat colour (within 6 levels)."""
    g = a.astype(np.int16); h, w = g.shape[:2]; p = np.pad(g, ((1, 1), (1, 1), (0, 0)), mode='edge')
    win = np.stack([p[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3)])
    return float(((win.max(0) - win.min(0)).max(-1) <= 6).mean())


def _sat(a):
    f = a.astype(np.float32); mx, mn = f.max(-1), f.min(-1); return np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)


def tile_metrics(render, drawn):
    s = structure(render, drawn)
    return dict(structure=None if s is None else round(s, 3), flat=round(flat_share(drawn), 3),
                saturation_ratio=round(float(np.median(_sat(drawn)) / max(float(np.median(_sat(render))), 1e-3)), 2),
                dark=round(float((drawn.max(-1) < 60).mean()), 3))


def judge(m, water_share=0.0):
    """Which thresholds a tile breaks. Tiles that are mostly water are reported but not judged: their fill is code, not a drawing."""
    g = pack.load()['gates']
    if water_share > g['skip_water_share']: return []
    bad = []
    for key, (lo, hi) in g['tile'].items():
        v = m.get(key)
        if v is None: continue
        if (lo is not None and v < lo) or (hi is not None and v > hi): bad.append(key)
    return bad


def block(render, drawn, water=None):
    """Per-tile metrics and verdict for a block whose sides are whole tiles."""
    tiles = []
    for ty in range(render.shape[0] // T):
        for tx in range(render.shape[1] // T):
            s = np.s_[ty * T:(ty + 1) * T, tx * T:(tx + 1) * T]
            ws = float(water[s].mean()) if water is not None else 0.0
            m = tile_metrics(render[s], drawn[s]); m.update(tile=[tx, ty], water_share=round(ws, 3), failed=judge(m, ws)); tiles.append(m)
    failed = sum(bool(t['failed']) for t in tiles)
    return dict(tiles=tiles, failed_tiles=failed, passed=failed <= pack.load()['gates']['max_failed_tiles_per_block'])
