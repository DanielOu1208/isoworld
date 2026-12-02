"""Does this machine draw like the reference machine?

One fixed picture goes through the same path as a real canvas, and the middle tile is compared with the pack's
reference: the average of several runs on the NVIDIA card the Vancouver map was drawn on. The picture is a published
Vancouver drawing, so nothing of Google's is needed. The sampler is not reproducible bit for bit even on one card, so
the comparison has bounds, measured the same way (tools/build_selftest.py)."""
import json, shutil, time
import numpy as np
from PIL import Image
from . import draw, host, pack

DIR = pack.REPO / 'stylepack/selftest'


def draw_once(job):
    """The self-test picture drawn once: (middle tile, sampler record)."""
    ring = pack.load()['canvas']['ring_px']
    if job.exists(): shutil.rmtree(job)
    draw.prep_new(job, np.asarray(Image.open(DIR / 'input.webp').convert('RGB')), ring); rec = draw.run(job)
    return np.load(job / 'drawn.npy')[ring:-ring, ring:-ring], rec


def compare(a, b):
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)); worst = d.max(-1)
    return dict(mean_abs=round(float(d.mean()), 3), share_over_8=round(float((worst > 8).mean()), 4), share_over_32=round(float((worst > 32).mean()), 5))


def _state():
    return dict(pack_sha256=pack.sha(pack.REPO / f'stylepack/v{pack.VERSION}.json'), machine=(host.gpu() or {}).get('name'))


def last():
    """The stored result, if it was made with this pack on this machine."""
    f = pack.home() / 'selftest/result.json'
    r = json.loads(f.read_text()) if f.exists() else None
    return r if r and all(r.get(k) == v for k, v in _state().items()) else None


def require():
    r = last()
    if not r or not r['passed']: raise pack.PackError('run `isoworld selftest` first: it checks that this machine draws the style (4 minutes on an NVIDIA card, 35 on a Mac; no Google request)')
    return {k: r[k] for k in ('stats', 'platform', 'device', 'device_name', 'torch')}


def run():
    p = pack.check_code(); pack.verify_model()
    if not p.get('selftest'): raise pack.PackError('this pack has no self-test reference yet')
    bounds = p['selftest']['bounds']; out = pack.home() / 'selftest'; t0 = time.monotonic()
    drawn, rec = draw_once(out / 'job')
    stats = compare(drawn, np.asarray(Image.open(DIR / 'reference.png').convert('RGB')))
    Image.fromarray(drawn).save(out / 'drawn.png')
    result = dict(kind='selftest', passed=all(stats[k] <= bounds[k] for k in bounds), stats=stats, bounds=bounds, seconds=round(time.monotonic() - t0),
                  platform=pack.platform_key(), device=rec.get('device'), device_name=rec.get('device_name'), torch=rec.get('torch'), drawn=str(out / 'drawn.png'), **_state())
    (out / 'result.json').write_text(json.dumps(result, indent=1))
    return result
