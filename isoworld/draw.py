"""Draw one canvas with the frozen model. Nothing here chooses anything about the look: the settings, caption,
weights and sampler code all come from the style pack and are checked before every run."""
import json, os, subprocess, sys
from pathlib import Path
import numpy as np
from PIL import Image
from . import frame, host, pack

FREE, NEW, PINNED = 0, 1, 2
# Apple Silicon: keep PyTorch's pool of freed GPU buffers small. Left alone it grew to 19 GB on a 24 GB Mac and the
# whole machine started swapping; with these limits it stayed near 10 GB (M4 Pro, Dec 1, 2026). Memory only: the
# picture is the same.
MPS_POOL = dict(PYTORCH_MPS_HIGH_WATERMARK_RATIO='0.75', PYTORCH_MPS_LOW_WATERMARK_RATIO='0.6')


class DrawError(Exception):
    """Exit code 2."""


def soften(rgb, store_px):
    """Production keeps renders as 768 px tiles and scales them back to 1024 (Lanczos both ways): the model was only
    ever shown that slightly soft render, so every canvas gets the same round trip."""
    out = np.zeros_like(rgb); T = frame.TILE
    for y in range(0, rgb.shape[0], T):
        for x in range(0, rgb.shape[1], T):
            t = Image.fromarray(rgb[y:y + T, x:x + T]).resize((store_px, store_px), Image.Resampling.LANCZOS)
            out[y:y + T, x:x + T] = np.asarray(t.resize((T, T), Image.Resampling.LANCZOS))
    return out


def prep(job, render, labels, drawn=None):
    """Inputs for one canvas. labels says what each pixel is: NEW (to draw), PINNED (already drawn: `drawn` holds it,
    the sampler keeps it and stitches the new drawing to it inside a band along the shared edge) or FREE (sampled as
    context, thrown away). Returns the softened render."""
    p = pack.load(); s = p['settings']; job.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(pack.REPO / 'vendor/v2'))
    from masks import make_permissions
    perm = make_permissions(labels, np.ones(labels.shape, bool), None, s['margin'], s['context'])
    soft = soften(render, p['canvas']['store_px']); base = soft
    if drawn is not None: base = soft.copy(); pinned = labels == PINNED; base[pinned] = drawn[pinned]      # elsewhere the base is only a placeholder
    for name, a in (('labels.npy', perm.labels), ('write.npy', perm.write), ('immutable.npy', perm.immutable), ('render.npy', soft), ('base.npy', base)):
        np.save(job / name, a)
    return soft


def prep_new(job, render, ring):
    """A canvas where nothing is drawn yet: the middle is NEW, the ring is FREE."""
    h, w = render.shape[:2]
    labels = np.full((h, w), FREE, np.uint8); labels[ring:h - ring, ring:w - ring] = NEW
    return prep(job, render, labels)


def _sampler_env():
    # AMD ROCm: PyTorch's expandable_segments can fail HIP memory mapping with OOM during VAE decode on some cards
    # (RX 9070 XT, ROCm 7.2). Leave the HIP allocator at its default on AMD; keep expandable_segments on NVIDIA
    # unless the caller overrides PYTORCH_CUDA_ALLOC_CONF. Memory only: the picture is the same.
    g = host.gpu()
    alloc = {} if (g and g['kind'] == 'amd') else dict(PYTORCH_CUDA_ALLOC_CONF='expandable_segments:True')
    return dict(MPS_POOL, **alloc, **os.environ, PYTHONDONTWRITEBYTECODE='1',
                HF_HOME=str(pack.model_root() / 'hf'), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')


def run(job):
    """Sample, then decode, each in its own process, holding the GPU lock. Resumes after an interrupted decode."""
    p = pack.check_code()                         # the model folder is verified by each sampler process itself
    def record():
        rec = json.loads((job / 'record.json').read_text()); t = job / 'work/sample-timing.json'
        if t.exists(): rec.update(json.loads(t.read_text()))
        return rec
    if (job / 'record.json').exists() and (job / 'drawn.npy').exists(): return record()
    if host.free_gib(job) < 5: raise DrawError('not enough free disk to draw')
    settings = json.dumps(dict(p['settings'], resident=False)); ram, lock = host.draw_turn()
    try:
        steps = ([] if (job / 'work/latents.pt').is_file() else ['sample']) + ['decode']
        for step in steps:
            env = _sampler_env()
            cmd = host.wrap([pack.env_python(), '-B', Path(__file__).with_name('_sampler.py'), step, job, pack.REPO / 'vendor/v2', pack.model_root(), pack.manifest_path(), settings])
            with open(job / 'draw.log', 'a') as log:
                proc = subprocess.Popen(cmd, stdout=log, stderr=log, env=env)
                if host.guard(proc, f'{step} of {job}'): raise DrawError(f'{step} failed; see {job}/draw.log')
    finally:
        lock.close()
        if ram: ram.close()
    return record()
