"""Style pack v1: locate it, install it, and refuse to run when anything that decides the look has changed."""
import hashlib, json, os, shutil, subprocess, sys, tarfile, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERSION = 1


def home():
    """The work folder. Everything private (Google renders) and everything large lives here, outside git."""
    p = Path(os.environ.get('ISOWORLD_HOME', REPO / 'work')).resolve(); p.mkdir(parents=True, exist_ok=True); return p


def model_root(): return home() / 'pack' / 'model'
def env_python(): return home() / 'pack' / 'venv' / 'bin' / 'python'
def load(): return json.loads((REPO / f'stylepack/v{VERSION}.json').read_text())
def manifest_path(): return REPO / f'stylepack/v{VERSION}-model-manifest.json'
def say(*a): print(*a, file=sys.stderr, flush=True)


def sha(path, block=1 << 22):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while b := f.read(block): h.update(b)
    return h.hexdigest()


def origin():
    """OWNER/NAME of the GitHub repository this checkout came from, or None."""
    p = subprocess.run(['git', '-C', str(REPO), 'remote', 'get-url', 'origin'], capture_output=True, text=True)
    url = p.stdout.strip().removesuffix('.git')
    return '/'.join(url.replace(':', '/').split('/')[-2:]) if p.returncode == 0 and 'github.com' in url else None


class PackError(Exception):
    """The style pack is missing or differs. Exit code 2: the machine is not ready; never work around it."""


def check_code():
    """The renderer and sampler files in this checkout must be the pack's. An edited copy is a different pipeline."""
    pack = load()
    if sha(manifest_path()) != pack['model_manifest_sha256']: raise PackError('stylepack model manifest differs from the pack')
    if sha(REPO / pack['python']['requirements']) != pack['python']['requirements_sha256']: raise PackError('Python requirements differ from the pack')
    for folder, key in (('renderer', 'renderer'), ('vendor/v2', 'sampler')):
        for name, want in pack[key].items():
            if sha(REPO / folder / name) != want: raise PackError(f'{folder}/{name} differs from style pack v{VERSION}')
    return pack


def _hosted(name):
    """Files we host ourselves (the LoRA and the small tree). ISOWORLD_ASSETS may name a folder or a URL prefix;
    otherwise they come from the repository's release `pack-v1`."""
    src = os.environ.get('ISOWORLD_ASSETS', '')
    return src.rstrip('/') + '/' + name if src else None


def _fetch(asset, dest):
    """Download one pinned file with resume, then check its hash. A local folder source is copied (reflinked where possible)."""
    name = asset.get('hosted') or Path(asset['path']).name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size == asset['size'] and sha(dest) == asset['sha256']: return 'present'
    local = Path(os.environ.get('ISOWORLD_ASSETS', '/nonexistent')) / name
    if local.is_file():
        subprocess.run(['cp', '--reflink=auto', str(local), str(dest)], check=True); how = 'copied'
    else:
        url = asset.get('url') or _hosted(name)
        if url and url.startswith('http'):
            say(f'downloading {name} ({asset["size"] / 2**30:.2f} GiB)')
            if shutil.which('curl'): subprocess.run(['curl', '-L', '--fail', '--retry', '5', '-C', '-', '-o', str(dest), url], check=True)
            else: urllib.request.urlretrieve(url, dest)
            how = 'downloaded'
        else:
            repo = origin()
            if not repo or not shutil.which('gh'): raise PackError(f'no source for {name}: set ISOWORLD_ASSETS or log in with gh')
            subprocess.run(['gh', 'release', 'download', f'pack-v{VERSION}', '-R', repo, '-p', name, '-D', str(dest.parent), '--clobber'], check=True)
            if dest.name != name: (dest.parent / name).rename(dest)
            how = 'downloaded'
    if sha(dest) != asset['sha256']:
        dest.unlink(); raise PackError(f'{name}: hash differs from style pack v{VERSION}; deleted it')
    return how


def setup():
    """Install the pack into the work folder: small tree, weights, LoRA, Python environment, renderer."""
    pack = check_code(); root = model_root(); root.mkdir(parents=True, exist_ok=True); done = {}
    tree = next(a for a in pack['assets'] if a.get('tree'))
    marker = root / '.tree-sha256'
    if not marker.exists() or marker.read_text() != tree['sha256']:
        tgz = home() / 'pack' / tree['hosted']; done['tree'] = _fetch(tree, tgz)
        keep = {a['path'] for a in pack['assets'] if not a.get('tree')}        # keep downloaded weights, replace everything else
        for p in sorted(root.rglob('*'), reverse=True):
            if p.is_symlink() or p.is_file():
                if str(p.relative_to(root)) not in keep: p.unlink()
            elif not any(p.iterdir()): p.rmdir()
        with tarfile.open(tgz) as tar: tar.extractall(root, filter='tar')
        marker.write_text(tree['sha256'])
    else: done['tree'] = 'present'
    for a in pack['assets']:
        if not a.get('tree'): done[Path(a['path']).name] = _fetch(a, root / a['path'])
    py = env_python()
    req = REPO / pack['python']['requirements']; stamp = py.parent.parent / '.requirements-sha256'
    if not py.exists() or not stamp.exists() or stamp.read_text() != pack['python']['requirements_sha256']:
        if not shutil.which('uv'): raise PackError('uv is not installed (https://docs.astral.sh/uv/)')
        subprocess.run(['uv', 'venv', '--python', pack['python']['version'], '--allow-existing', str(py.parent.parent)], check=True)
        subprocess.run(['uv', 'pip', 'install', '--python', str(py), '-r', str(req), '--extra-index-url', pack['python']['extra_index'],
                        '--index-strategy', 'unsafe-best-match', '--no-deps'], check=True)   # the list is a complete freeze
        stamp.write_text(pack['python']['requirements_sha256']); done['python'] = 'installed'
    else: done['python'] = 'present'
    if not (REPO / 'renderer/node_modules/playwright').exists():
        subprocess.run(['npm', 'ci', '--no-audit', '--no-fund'], cwd=REPO / 'renderer', check=True); done['renderer'] = 'installed'
    subprocess.run(['npx', 'playwright', 'install', 'chromium'], cwd=REPO / 'renderer', check=True)
    done['verify'] = verify_model()
    return done


def verify_model():
    """The frozen sampler's own check: every weight, config, tokenizer and toolkit file equals the manifest, and nothing extra is there."""
    py = env_python()
    if not py.exists(): raise PackError('Python environment missing: run `isoworld setup`')
    code = ('import sys, json; sys.path.insert(0, sys.argv[1]); from jobs import verify_model; '
            'verify_model(sys.argv[2], json.load(open(sys.argv[3]))); print("ok")')
    p = subprocess.run([str(py), '-B', '-c', code, str(REPO / 'vendor/v2'), str(model_root()), str(manifest_path())], capture_output=True, text=True)
    if p.returncode: raise PackError('model folder differs from the pack: ' + p.stderr.strip().splitlines()[-1])
    return 'ok'
