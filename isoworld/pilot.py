"""The pilot: capture and draw only the 3 x 3 pilot blocks named in the area file, so the look can be checked
before anyone spends the time to draw the whole area."""
import json, subprocess, time
import numpy as np
from PIL import Image
from . import capture, draw, frame, gates, pack


def canvas_of(block, ring):
    """City-pixel rectangle of a pilot block's canvas: 3 x 3 tiles plus the context ring."""
    n = pack.load()['canvas']['block_tiles']
    x0, y0 = block[0] * frame.TILE, block[1] * frame.TILE
    return [x0 - ring, y0 - ring, x0 + n * frame.TILE + ring, y0 + n * frame.TILE + ring]


def commit():
    p = subprocess.run(['git', '-C', str(pack.REPO), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    d = subprocess.run(['git', '-C', str(pack.REPO), 'status', '--porcelain', '--untracked-files=no'], capture_output=True, text=True)
    return dict(commit=p.stdout.strip() or None, modified=bool(d.stdout.strip()))


def water_fill(area, drawn, render, height, origin):
    """Water is filled by code, never drawn. Returns (final, mask, report)."""
    from . import osm, water
    (x0, y0), (h, w) = origin, drawn.shape[:2]
    bbox = osm.bbox_for_pixels((area.lat, area.lon), x0, y0, x0 + w, y0 + h)
    features = osm.fetch_water(bbox, area.dir / 'osm' / f'{x0}_{y0}.json')
    return water.fill(drawn, render, height, origin, (area.lat, area.lon), features, pack=water.WATER_PACK_V1)


def run(area, say=lambda *a: None):
    p = pack.check_code(); pack.verify_model()
    if not area.pilot: raise capture.CaptureError('the area file has no [pilot] blocks yet: the maintainers add them when they approve the claim')
    ring = p['canvas']['ring_px']; canv = {b: canvas_of(b, ring) for b in area.pilot}
    _, conf = capture.bind(area); sessions = []; t0 = time.monotonic()
    say(f'capturing {len(canv)} blocks')
    s = capture.render(area, capture.shots_for(canv.values(), conf))
    if s: sessions.append(s)
    patches = sorted({q for c in canv.values() for q in capture.patch_shots(area, c, capture.compose(area, c)[2])})
    if patches:
        say(f'second pass over {len(patches)} places with missing geometry')
        s = capture.render(area, patches, 'patch')
        if s: sessions.append(s)
    out = area.dir / 'pilot'; (out / 'private').mkdir(parents=True, exist_ok=True); blocks = {}
    for b, c in canv.items():
        name = f'{b[0]}_{b[1]}'; d = area.block_dir(*b); d.mkdir(parents=True, exist_ok=True)
        rgb, z, hole = capture.compose(area, c); rgb = capture.fill_pinholes(rgb, hole)
        np.save(d / 'render.npy', rgb); np.save(d / 'height.npy', z)
        box = [c[0] + ring, c[1] + ring, c[2] - ring, c[3] - ring]
        (d / 'meta.json').write_text(json.dumps(dict(origin=c[:2], box=box)))
        say(f'drawing block {name}')
        soft = draw.prep_new(d / 'job', rgb, ring); rec = draw.run(d / 'job')
        drawn = np.load(d / 'job' / 'drawn.npy')
        try: final, mask, wrep = water_fill(area, drawn, rgb, z, c[:2])
        except Exception as e: final, mask, wrep = drawn, np.zeros(drawn.shape[:2], bool), dict(skipped=f'the water fill is not finished yet ({type(e).__name__})')   # TEMPORARY until water.py lands
        np.save(d / 'drawn.npy', drawn); np.save(d / 'final.npy', final); np.save(d / 'water.npy', mask)
        inner = np.s_[ring:-ring, ring:-ring]
        g = gates.block(soft[inner], drawn[inner], mask[inner])
        Image.fromarray(final[inner]).save(out / f'{name}.jpg', quality=92)                                           # the drawing: may be shared
        Image.fromarray(np.concatenate([rgb[inner], final[inner]], 1)).save(out / 'private' / f'{name}-compare.jpg', quality=90)   # shows Google's render: stays here
        blocks[name] = dict(tile=list(b), box=box, holes_share=round(float(hole[inner].mean()), 5), passed=g['passed'], failed_tiles=g['failed_tiles'], tiles=g['tiles'],
                            water=wrep, seconds=rec.get('total_s'), windows=rec.get('windows'), drawn_sha256=rec.get('drawn_sha256'), sheet=f'{name}.jpg')
    result = dict(kind='pilot', city=area.city, area=area.area, camera=[area.lat, area.lon], tiles=[area.x0, area.y0, area.x1, area.y1],
                  pack=p['version'], model_manifest_sha256=p['model_manifest_sha256'], code=commit(), google_root_requests=len(sessions), capture=sessions,
                  seconds=round(time.monotonic() - t0), passed=all(b['passed'] for b in blocks.values()), blocks=blocks)
    (out / 'pilot.json').write_text(json.dumps(result, indent=1))
    return result
