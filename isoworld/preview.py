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
    if not have: raise PreviewError('nothing is drawn yet: run `isoworld pilot` first')
    data = dict(city=area.city, area=area.area, rect=[area.x0, area.y0, area.x1, area.y1], tile=T, tiles=have)
    page = Path(__file__).with_name('preview.html').read_text().replace('/*DATA*/null', json.dumps(data))
    (out / 'index.html').write_text(page)
    return out, len(have)


def serve(folder, port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    handler.log_message = lambda *a: None
    with http.server.ThreadingHTTPServer(('127.0.0.1', port), handler) as httpd:
        pack.say(f'Preview: http://127.0.0.1:{httpd.server_address[1]}/   (Ctrl+C to stop)')
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
