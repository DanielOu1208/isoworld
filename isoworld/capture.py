"""Capture: Google Photorealistic 3D Tiles rendered from the one camera, colour and height.

Everything written here is derived from Google's tiles: it stays in the work folder and is never uploaded.
One renderer session costs one Google root request; the ledger keeps a contributor inside the free allowance."""
import fcntl, hashlib, json, os, re, subprocess, time
from pathlib import Path
import numpy as np
from PIL import Image
from . import frame, host, pack

SW, SH = 2048, 1536
MARGIN_TILES = 1                      # frame margin around the area: room for the context ring and shot alignment
PATCH_MIN_PX = 256                    # hole pixels in a half-shot cell before it earns a second look
ROOT_CAP_MONTH = int(os.environ.get('ISOWORLD_ROOT_CAP', 100))   # of Google's 1,000 free root requests a month


class CaptureError(Exception):
    """Exit code 2."""


def google_key():
    key = os.environ.get('GOOGLE_MAPS_API_KEY')
    for env in (pack.home() / '.env', pack.REPO / '.env'):
        if not key and env.is_file():
            m = re.search(r'^GOOGLE_MAPS_API_KEY=(\S+)', env.read_text(), re.M); key = m and m[1]
    return key


def capture_dir(area): return area.dir / 'capture'


BLACK_MEAN_MAX = 10.0                 # mean brightness below this = nothing rendered (broken GL / no tiles)


def shot_is_black(png_path):
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png_path).convert("RGB").resize((64, 64))).astype(float)
    return float(a.mean()) < BLACK_MEAN_MAX


def frame_config(area):
    """The area's capture frame: the tile rectangle plus a margin. City pixel = frame pixel - (cx, cy)."""
    c = pack.load()['capture']
    x0, y0 = (area.x0 - MARGIN_TILES) * frame.TILE, (area.y0 - MARGIN_TILES) * frame.TILE
    w, h = (area.x1 - area.x0 + 2 * MARGIN_TILES) * frame.TILE, (area.y1 - area.y0 + 2 * MARGIN_TILES) * frame.TILE
    return dict(lat=area.lat, lon=area.lon, mpp=frame.MPP, tile=frame.TILE, cx=-x0, cy=-y0, size=[w, h],
                back=c['back'], far=c['far'], minframes=c['minframes'], stable=c['stable'],
                height_format=c['height_format'], height_code_bias_m=c['height_code_bias_m'], height_code_span_m=c['height_code_span_m'])


def _sha(b): return hashlib.sha256(b).hexdigest()


def bind(area):
    """Tie the capture folder to this exact frame and renderer. A folder bound to anything else is refused."""
    d = capture_dir(area); d.mkdir(parents=True, exist_ok=True)
    cfg = json.dumps(frame_config(area), indent=1, sort_keys=True).encode()
    p = d / 'config.json'
    if p.exists() and p.read_bytes() != cfg: raise CaptureError(f'{d} was captured for a different frame; the area rectangle or camera changed')
    p.write_bytes(cfg)
    conf = json.loads(cfg); r = pack.REPO / 'renderer'
    want = dict(config_sha256=_sha(cfg), renderer={n: pack.sha(r / n) for n in pack.load()['renderer']},
                encoding={k: conf[k] for k in ('height_format', 'height_code_bias_m', 'height_code_span_m')})
    b = d / 'capture_binding.json'
    if b.exists() and json.loads(b.read_bytes()) != want: raise CaptureError(f'{d} was captured with a different renderer')
    if not b.exists(): b.write_text(json.dumps(want, indent=1, sort_keys=True))
    return _sha(b.read_bytes()), conf


def reserve_root(area, shots):
    """Count this session against the monthly cap before it starts."""
    path = pack.home() / 'google_roots.json'
    with open(path.with_suffix('.lock'), 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        book = json.loads(path.read_text()) if path.exists() else {'sessions': []}
        month = time.strftime('%Y-%m')
        used = sum(1 for s in book['sessions'] if s['month'] == month)
        if used >= ROOT_CAP_MONTH: raise CaptureError(f'{used} Google root requests this month: the cap of {ROOT_CAP_MONTH} is reached (ISOWORLD_ROOT_CAP)')
        book['sessions'].append(dict(month=month, time=time.time(), area=f'{area.city}/{area.area}', shots=shots))
        path.write_text(json.dumps(book, indent=1)); return used + 1


def roots_used(area):
    """Google root requests this area has cost so far, over every run."""
    path = pack.home() / 'google_roots.json'
    return sum(s['area'] == f'{area.city}/{area.area}' for s in json.loads(path.read_text())['sessions']) if path.exists() else 0


def shots_for(canvases, conf):
    """Shot positions (frame pixels) that cover each canvas [x0, y0, x1, y1] given in city pixels."""
    out = set()
    for x0, y0, x1, y1 in canvases:
        fx, fy = x0 + conf['cx'], y0 + conf['cy']
        ny = -(-(y1 - y0) // SH); pad = (ny * SH - (y1 - y0)) // 2
        for j in range(ny):
            for i in range(-(-(x1 - x0) // SW)): out.add((fx + i * SW, fy - pad + j * SH))
    return sorted(out)


def _have(folder, x, y, binding):
    r = folder / f'{x}_{y}.pair.json'
    if not r.is_file(): return False
    rec = json.loads(r.read_bytes())
    return rec.get('binding') == binding and all((folder / n).is_file() and pack.sha(folder / n) == h for n, h in rec['files'].items())


def missing(area, shots, folder='shots'):
    """The shots that are not on disk yet."""
    binding, _ = bind(area); sd = capture_dir(area) / folder
    return [s for s in shots if not _have(sd, *s, binding)]


def render(area, shots, folder='shots'):
    """One renderer session for the shots that are not on disk yet. Returns the session record or None."""
    key = google_key()
    if not key: raise CaptureError('GOOGLE_MAPS_API_KEY is not set (environment or work/.env)')
    binding, conf = bind(area); d = capture_dir(area); sd = d / folder; sd.mkdir(exist_ok=True)
    todo = [s for s in shots if not _have(sd, *s, binding)]
    if not todo: return None
    for x, y in todo:                                                     # leftovers of an interrupted shot
        for suf in ('.png', '_height.png', '.pair.json', '.png.partial', '_height.png.partial', '.pair.json.partial'): (sd / f'{x}_{y}{suf}').unlink(missing_ok=True)
    if host.free_gib(d) < 5 + len(todo) * 0.012: raise CaptureError('not enough free disk for the capture')
    lock = host.gpu_lock(need_ram=6)
    try:
        n = reserve_root(area, len(todo))
        env = dict(os.environ, GOOGLE_MAPS_API_KEY=key, CAPTURE_BINDING_SHA256=binding, BACK=str(conf['back']), FAR=str(conf['far']),
                   MINFRAMES=str(conf['minframes']), STABLE=str(conf['stable']), SHOTS=' '.join(f'{x}_{y}' for x, y in todo), SHOTDIR=str(sd))
        cmd = host.wrap(['node', 'scripts/render_area.mjs', d, conf['lat'], conf['lon'], 0, 30, conf['mpp'], *conf['size'], SW, SH, conf['cx'], conf['cy']])
        t0 = time.monotonic()
        child = subprocess.Popen(cmd, cwd=pack.REPO / 'renderer', env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try: out, _ = child.communicate(timeout=60 + 300 * len(todo))
        except subprocess.TimeoutExpired: out = 'timeout'
        finally:
            try: os.killpg(child.pid, 9)                                   # only this session's own browser
            except ProcessLookupError: pass
        (d / f'render-{int(time.time())}.log').write_text(out.replace(key, 'KEY'))
        rec = dict(root_request=n, shots=len(todo), seconds=round(time.monotonic() - t0, 1), exit=child.returncode,
                   http=[json.loads(v) for v in re.findall(r' http (\{[^\n]*\})', out)])
        if child.returncode: raise CaptureError('renderer failed: ' + out.replace(key, 'KEY')[-1500:])
        black = [f.name for f in sd.glob('*.png') if '_height' not in f.name and shot_is_black(f)]
        if black:
            # headless chromium on some NVIDIA+vulkan combos renders black: retry the
            # same shots once with software GL before giving up
            rec['black_shots_first_pass'] = black
            for f in black:
                (sd / f).unlink(missing_ok=True)
                (sd / f.replace('.png', '_height.png')).unlink(missing_ok=True)
                (sd / f.replace('.png', '.pair.json')).unlink(missing_ok=True)
            retry_env = dict(os.environ, ISOWORLD_GL_ARGS='--use-angle=swiftshader --enable-unsafe-swiftshader')
            child = subprocess.Popen(cmd, cwd=pack.REPO / 'renderer', env=retry_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
            try: out2, _ = child.communicate(timeout=60 + 300 * len(todo))
            except subprocess.TimeoutExpired: out2 = 'timeout'
            finally:
                try: os.killpg(child.pid, 9)
                except ProcessLookupError: pass
            still = [f for f in sd.glob('*.png') if '_height' not in f.name and shot_is_black(f)]
            if still:
                rec['black_shots'] = [f.name for f in still]
                raise CaptureError(f'{len(still)} black shots even with software GL (broken GL stack or no 3D content): ' + ', '.join(still[:5]))
        return rec
    finally: lock.close()


def compose(area, canvas):
    """Paste shots (then patches) into one canvas [x0, y0, x1, y1] (city pixels): colour, height in metres (NaN = hole), hole mask."""
    d = capture_dir(area); conf = json.loads((d / 'config.json').read_bytes())
    x0, y0, x1, y1 = [canvas[0] + conf['cx'], canvas[1] + conf['cy'], canvas[2] + conf['cx'], canvas[3] + conf['cy']]
    h, w = y1 - y0, x1 - x0
    rgb = np.zeros((h, w, 3), np.uint8); code = np.zeros((h, w, 3), np.uint8); hole = np.ones((h, w), bool)
    for folder in (d / 'shots', d / 'patch'):
        for f in sorted(folder.glob('*_height.png')) if folder.is_dir() else []:
            sx, sy = map(int, f.name[:-len('_height.png')].split('_'))
            l, t, r, b = max(sx, x0), max(sy, y0), min(sx + SW, x1), min(sy + SH, y1)
            if r <= l or b <= t: continue
            c = np.asarray(Image.open(folder / f'{sx}_{sy}.png').convert('RGB'))[t - sy:b - sy, l - sx:r - sx]
            g = np.asarray(Image.open(f).convert('RGB'))[t - sy:b - sy, l - sx:r - sx]
            dst = np.s_[t - y0:b - y0, l - x0:r - x0]; ok = ~np.all(g == 0, axis=2) & hole[dst]       # first valid pixel wins
            rgb[dst][ok] = c[ok]; code[dst][ok] = g[ok]; hole[dst] &= ~ok
    z = (code[..., 0].astype(np.float32) * 256 + code[..., 1]) / 65535 * conf['height_code_span_m'] - conf['height_code_bias_m']
    z[hole] = np.nan
    return rgb, z, hole


def patch_shots(area, canvas, hole):
    """Offset shots over real holes of one canvas, for a second pass. Scattered pinholes (a few pixels where the mesh has
    a crack) are not worth a Google request: a second pass never closed them (measured on Tokyo and Barcelona)."""
    conf = json.loads((capture_dir(area) / 'config.json').read_bytes()); out = set()
    if not hole.any(): return []
    ys, xs = np.nonzero(hole)
    for cy in range(int(ys.min()), int(ys.max()) + 1, SH // 2):
        for cx in range(int(xs.min()), int(xs.max()) + 1, SW // 2):
            if hole[cy:cy + SH // 2, cx:cx + SW // 2].sum() >= PATCH_MIN_PX:
                out.add((canvas[0] + conf['cx'] + cx - SW // 4 - 256, canvas[1] + conf['cy'] + cy - SH // 4 - 192))
    return sorted(out)


def fill_pinholes(rgb, hole):
    """Leftover pinholes take the nearest valid colour, so the sampler never sees a void."""
    if not hole.any() or hole.all(): return rgb
    from scipy import ndimage as nd
    idx = nd.distance_transform_edt(hole, return_distances=False, return_indices=True)
    return rgb[idx[0], idx[1]]
