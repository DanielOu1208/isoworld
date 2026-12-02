"""The frozen sampler, run inside the style pack's Python environment, one step per process.

    _sampler.py sample JOB V2 MODEL MANIFEST SETTINGS_JSON     model load, conditioning, all steps -> JOB/work/latents.pt
    _sampler.py decode JOB V2 MODEL MANIFEST SETTINGS_JSON     VAE only -> JOB/drawn.npy, JOB/out.npy, JOB/record.json

Two processes because the sampler keeps the transformer and text encoder in host RAM after its last step; decoding in
the same process ran a 32 GB machine out of memory (Vancouver run P28). This file adds nothing to the look: every
tensor operation is in vendor/v2, which the style pack pins by hash."""
import hashlib, json, os, platform, sys, time
from pathlib import Path
import numpy as np

mode, job, v2, root, manifest, settings = sys.argv[1], Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), sys.argv[5], json.loads(sys.argv[6])
sys.path.insert(0, v2); os.chdir(v2)
from jobs import verify_model
import qwen_canvas
from masks import Permissions, quilt, validate_sampling, window_starts

model = json.loads(Path(manifest).read_text()); verify_model(root, model)
work = job / 'work'; work.mkdir(exist_ok=True); t0 = time.monotonic()

if mode == 'sample':
    inputs = {name: np.load(job / name, mmap_mode='r') for name in ('render.npy', 'base.npy', 'labels.npy', 'write.npy', 'immutable.npy')}
    validate_sampling(inputs['labels.npy'].shape, settings['stride'], settings['steps'])
    h, w = inputs['labels.npy'].shape
    core = (inputs['labels.npy'] == 2) & ~inputs['write.npy']
    windows = sum(not core[y:y + 1024, x:x + 1024].all() for y in window_starts(h, settings['stride']) for x in window_starts(w, settings['stride']))
    del core
    atomic_write = qwen_canvas.atomic_bytes; target = work / 'latents.pt'

    def finish(path, data):                      # exit right after the final latents are safely on disk
        atomic_write(path, data)
        if path == target:
            rec = dict(windows=windows, total_s=round(time.monotonic() - t0, 2), latents_sha256=hashlib.sha256(data).hexdigest())
            atomic_write(work / 'sample-timing.json', json.dumps(rec).encode()); print(json.dumps(rec), flush=True); raise SystemExit(0)

    qwen_canvas.atomic_bytes = finish
    qwen_canvas.QwenBackend(root, model).sample(inputs, settings, work)
    raise RuntimeError('sampler returned without a final latents checkpoint')

def chip():
    """The processor's name, for the record of a run without an NVIDIA or AMD card."""
    import subprocess
    try: name = subprocess.run(['sysctl', '-n', 'machdep.cpu.brand_string'], capture_output=True, text=True).stdout.strip()
    except OSError: name = ''
    return name or platform.processor() or platform.machine()


if mode == 'decode':
    import torch
    lat = work / 'latents.pt'; assert lat.stat().st_size > 0
    p = Permissions(np.load(job / 'labels.npy'), np.load(job / 'write.npy'), np.load(job / 'immutable.npy'), settings['margin'], settings['context']).validate()
    base = np.load(job / 'base.npy')
    drawn = qwen_canvas.QwenBackend(root, model).decode(lat, work, settings); assert drawn.shape == base.shape, (drawn.shape, base.shape)
    report = {}; out, alpha = quilt(base, drawn, p, report=report, skipped=np.zeros(p.labels.shape, bool))
    np.save(job / 'drawn.npy', drawn); np.save(job / 'out.npy', out); np.save(job / 'alpha.npy', alpha)
    dev = qwen_canvas.pick_device(); cuda = dev.startswith('cuda')
    rec = dict(decode_s=round(time.monotonic() - t0, 1), quilt=report, device=dev, device_name=torch.cuda.get_device_name(0) if cuda else chip(),
               torch=torch.__version__, torch_peak_gib=round(torch.cuda.max_memory_allocated() / 2**30, 2) if cuda else None,
               drawn_sha256=hashlib.sha256(drawn.tobytes()).hexdigest())
    (job / 'record.json').write_text(json.dumps(rec, indent=1)); print(json.dumps(rec)[:800], flush=True)
