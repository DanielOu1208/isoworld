"""Look at what you have drawn before anything leaves this computer: one page with every finished tile in place,
to pan and zoom. It is served to this computer only (127.0.0.1)."""
import functools, http.server, json
from pathlib import Path
import numpy as np
from PIL import Image
from . import frame, pack


class PreviewError(Exception):
    """Exit code 2."""


def build(area):
    """Cut the finished blocks into tiles and write the page. Returns (folder, number of tiles)."""
    out = area.dir / 'preview'; tiles = out / 'tiles'; tiles.mkdir(parents=True, exist_ok=True); T = frame.TILE; have = []
    for meta in sorted(area.dir.glob('blocks/*/meta.json')):
        final = meta.parent / 'final.npy'
        if not final.exists(): continue
        m = json.loads(meta.read_text()); (ox, oy), (x0, y0, x1, y1) = m['origin'], m['box']; img = np.load(final, mmap_mode='r')
        for ty in range(y0 // T, y1 // T):
            for tx in range(x0 // T, x1 // T):
                dst = tiles / f'{tx}_{ty}.jpg'
                if not dst.exists() or dst.stat().st_mtime < final.stat().st_mtime:
                    Image.fromarray(np.asarray(img[ty * T - oy:(ty + 1) * T - oy, tx * T - ox:(tx + 1) * T - ox])).save(dst, quality=92)
                have.append([tx, ty])
    have += [xy for xy in _from_tiles(area.dir / 'tiles' / 'final', tiles) if xy not in have]      # the whole-area draw; these replace the pilot's tiles
    if not have: raise PreviewError('nothing is drawn yet: run `isoworld pilot` first')
    return _page(out, area.city, area.area, [area.x0, area.y0, area.x1, area.y1], have), len(have)


def _from_tiles(src_dir, tiles):
    have = []
    for src in sorted(src_dir.glob('*.webp')):
        dst = tiles / f'{src.stem}.jpg'
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime: Image.open(src).convert('RGB').save(dst, quality=92)
        have.append([int(v) for v in src.stem.split('_')])
    return have


def _page(out, city, area, rect, have):
    data = dict(city=city, area=area, rect=rect, tile=frame.TILE, tiles=have)
    (out / 'index.html').write_text(Path(__file__).with_name('preview.html').read_text().replace('/*DATA*/null', json.dumps(data)))
    return out


def build_upload(folder, city, area, rect):
    """The same page for an uploaded area (maintainers): folder holds tiles/<x>_<y>.webp."""
    out = Path(folder) / 'preview'; tiles = out / 'tiles'; tiles.mkdir(parents=True, exist_ok=True)
    return _page(out, city, area, rect, _from_tiles(Path(folder) / 'tiles', tiles))


def serve(folder, port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    handler.log_message = lambda *a: None
    with http.server.ThreadingHTTPServer(('127.0.0.1', port), handler) as httpd:
        pack.say(f'Preview: http://127.0.0.1:{httpd.server_address[1]}/   (Ctrl+C to stop)')
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
