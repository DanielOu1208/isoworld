"""Maintainer tool: freeze a style pack from the model folder the Vancouver map was drawn with.

    build_pack.py MODEL_ROOT MODEL_MANIFEST.json SETTINGS.json OUT_DIR
    build_pack.py repin        after a change to the pinned code: write the package lists and the new hashes into v1.json

Writes stylepack/v1.json and stylepack/v1-model-manifest.json into the repo and, into OUT_DIR, the two files we
have to host ourselves: `pack-v1-tree.tar.gz` (toolkit code, model configs and tokenizer: everything in the model
folder except the weights) and the LoRA. The three base weight files are public and are fetched from Hugging Face
at a pinned revision. Nothing here is derived from Google's tiles."""
import gzip, hashlib, io, json, re, shutil, sys, tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMFY = 'https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/aacf31a6d48e707f352ecba714cee0680da3479b/'
WEIGHTS = {  # path in the model folder -> path in the Comfy-Org repository
    'ai-toolkit/models/diffusion_models/qwen_image_2.1_turbo_int8_convrot.safetensors': 'diffusion_models/qwen_image_2.1_turbo_int8_convrot.safetensors',
    'ai-toolkit/models/text_encoders/qwen3vl_8b_int8_convrot.safetensors': 'text_encoders/qwen3vl_8b_int8_convrot.safetensors',
    'ai-toolkit/models/vae/qwen_image_2.1_vae_bf16.safetensors': 'vae/qwen_image_2.1_vae_bf16.safetensors',
}
SKIP_DIRS = {'.git', '__pycache__', 'node_modules'}
PLATFORMS = {  # the same pins on every machine; only the build of PyTorch and the GPU libraries beside it differ
    'linux-cuda': dict(tag='+cu130', extra_index='https://download.pytorch.org/whl/cu130', status='reference: the Vancouver map was drawn on it'),
    'linux-rocm': dict(tag='+rocm7.2', extra_index='https://download.pytorch.org/whl/rocm7.2', status='untested'),
    'macos-arm64': dict(tag='', extra_index=None, status='untested'),
}
NVIDIA_ONLY = re.compile(r'(nvidia-|cuda-|triton==)')


def sha(path, block=1 << 22):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while b := f.read(block): h.update(b)
    return h.hexdigest()


def tree_members(root, lora):
    """Every file and link under the model folder except the weights, in a fixed order."""
    out = []
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root)
        if SKIP_DIRS & set(rel.parts) or str(rel) in WEIGHTS or str(rel) == lora: continue
        if p.is_symlink() or p.is_file(): out.append(rel)
    return out


def code_pins():
    """Everything in the pack that is a hash of a file in this repository."""
    base = REPO / 'stylepack/v1-requirements.txt'; platforms = {}                    # the freeze of the reference machine
    for key, p in PLATFORMS.items():
        name = base.name if key == 'linux-cuda' else f'v1-requirements-{key}.txt'
        if key != 'linux-cuda':
            lines = [l.replace('+cu130', p['tag']) for l in base.read_text().splitlines() if not NVIDIA_ONLY.match(l)]
            (REPO / 'stylepack' / name).write_text('\n'.join(lines) + '\n')
        platforms[key] = dict(requirements=f'stylepack/{name}', sha256=sha(REPO / 'stylepack' / name), extra_index=p['extra_index'], status=p['status'])
    files = lambda folder, names: {n: sha(REPO / folder / n) for n in names}
    return dict(model_manifest_sha256=sha(REPO / 'stylepack/v1-model-manifest.json'),
                renderer=files('renderer', ['scripts/render_area.mjs', 'render/bundle.js', 'render/index.html']),
                sampler=files('vendor/v2', ['common.py', 'jobs.py', 'masks.py', 'processor_check.py', 'qwen_canvas.py']),
                selftest_files=files('stylepack/selftest', [n for n in ('input.webp', 'reference.png') if (REPO / 'stylepack/selftest' / n).exists()]),
                python=dict(version='3.12', platforms=platforms))


def repin():
    path = REPO / 'stylepack/v1.json'; pack = json.loads(path.read_text()); pack.update(code_pins())
    path.write_text(json.dumps(pack, indent=1) + '\n'); print(json.dumps({k: pack[k] for k in ('model_manifest_sha256', 'selftest_files')}))


def main(root, manifest_path, settings_path, out):
    root, out = Path(root).resolve(), Path(out); out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path(manifest_path).read_text()); settings = json.loads(Path(settings_path).read_text())
    lora = manifest['lora']
    for name in list(WEIGHTS) + [lora]:
        assert sha(root / name) == manifest['files'][name], f'{name} differs from the frozen manifest'
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for rel in tree_members(root, lora):
            info = tar.gettarinfo(root / rel, arcname=str(rel))
            info.mtime = 0; info.uid = info.gid = 0; info.uname = info.gname = ''; info.mode = 0o755 if info.mode & 0o100 else 0o644
            if info.issym(): tar.addfile(info)
            else:
                with open(root / rel, 'rb') as f: tar.addfile(info, f)
    tree = out / 'pack-v1-tree.tar.gz'
    with open(tree, 'wb') as f:
        with gzip.GzipFile(fileobj=f, mode='wb', mtime=0, compresslevel=6) as gz: gz.write(raw.getvalue())
    shutil.copyfile(root / lora, out / lora)
    (REPO / 'stylepack/v1-model-manifest.json').write_bytes(Path(manifest_path).read_bytes())
    old = REPO / 'stylepack/v1.json'
    pack = dict(
        version=1,
        note='Style pack v1: everything that decides the look. Changing any value here makes a different pack.',
        settings={k: settings[k] for k in ('context', 'margin', 'seed', 'steps', 'stride')},
        camera=dict(pitch_deg=30, heading_deg=0, mpp=0.16666667, tile=1024, projection='orthographic'),
        capture=dict(back=32000, far=48000, minframes=30, stable=30, shot=[2048, 1536],
                     height_format=2, height_code_bias_m=1024.0, height_code_span_m=4096.0),
        canvas=dict(block_tiles=3, ring_px=512, store_px=768),
        gates=dict(note='Provisional (Dec 1, 2026): wide bounds around accepted Vancouver tiles and the Tokyo and Barcelona test; to be calibrated on Vancouver.',
                   skip_water_share=0.6, max_failed_tiles_per_block=1,
                   tile=dict(structure=[0.4, None], flat=[0.005, 0.6], saturation_ratio=[1.2, 4.5], dark=[None, 0.3])),
        selftest=json.loads(old.read_text()).get('selftest') if old.exists() else None,       # measured by tools/build_selftest.py
        **code_pins(),
        assets=[dict(path=p, sha256=manifest['files'][p], size=(root / p).stat().st_size, url=COMFY + src) for p, src in WEIGHTS.items()]
               + [dict(path=lora, sha256=manifest['files'][lora], size=(root / lora).stat().st_size, hosted=lora),
                  dict(tree=True, sha256=sha(tree), size=tree.stat().st_size, hosted=tree.name)],
    )
    (REPO / 'stylepack/v1.json').write_text(json.dumps(pack, indent=1) + '\n')
    print(json.dumps(dict(tree=str(tree), tree_mb=round(tree.stat().st_size / 2**20, 1), tree_sha256=pack['assets'][-1]['sha256'], lora=str(out / lora))))


if __name__ == '__main__':
    repin() if sys.argv[1:] == ['repin'] else main(*sys.argv[1:])
