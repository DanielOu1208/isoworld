"""isoworld: one locked pipeline. Exit codes: 0 ok, 1 a gate failed, 2 the machine or key is not ready, 3 bad usage or config."""
import argparse, json, shutil, subprocess, sys
from pathlib import Path
from . import __version__, capture, config, draw, host, pack


def doctor(_):
    """Is this machine ready? Checks only; changes nothing and spends nothing (no Google request is made)."""
    checks = []
    def add(name, ok, detail, fix=None): checks.append(dict(check=name, ok=bool(ok), detail=detail, **({'fix': fix} if fix and not ok else {})))
    g = host.gpu(); kind = g and g['kind']
    if kind == 'apple':                      # one memory pool for the model and everything else
        add('gpu', g['vram_mib'] >= host.MIN_UNIFIED_GIB * 1024, f"{g['name']}, {g['vram_mib'] // 1024} GiB of memory (Apple Silicon: about 10 minutes a tile; close other apps)", 'a Mac needs 24 GB of memory')
    else:
        note = '' if kind == 'nvidia' else ' (AMD: not tested yet)'
        add('gpu', g and g['vram_mib'] >= host.MIN_VRAM_MIB, f"{g['name']}, {g['vram_mib']} MiB{note}" if g else 'no NVIDIA or AMD GPU, and not an Apple Silicon Mac',
            'a GPU with 16 GB of memory is needed; rent one if this machine has none')
        ram = host.ram_gib('MemTotal'); add('ram', ram >= host.MIN_RAM_GIB, f'{ram:.0f} GiB', '16 GB of RAM is needed')
    for tool, why in (('node', 'the renderer'), ('npm', 'the renderer'), ('uv', 'the Python environment'), ('git', 'the receipt'), ('gh', 'posting to the claim issue')):
        add(tool, shutil.which(tool), shutil.which(tool) or 'not installed', f'install {tool}: it is needed for {why}')
    add('google_key', capture.google_key(), 'found' if capture.google_key() else 'missing', 'put GOOGLE_MAPS_API_KEY=... in work/.env (a Map Tiles API key from your own Google Cloud project)')
    try: pack.check_code(); add('pipeline_unmodified', True, f'style pack v{pack.VERSION}')
    except pack.PackError as e: add('pipeline_unmodified', False, str(e), 'restore the files with git; a modified pipeline cannot be listed')
    try: pack.verify_model(); add('style_pack', True, 'installed and verified')
    except pack.PackError as e: add('style_pack', False, str(e), 'run `isoworld setup`')
    need_gb = 25 if checks[-1]['ok'] else 60          # the installed model is 23 GB of the 60
    free = host.free_gib(pack.home()); add('disk', free >= need_gb, f'{free:.0f} GiB free in {pack.home()}', f'at least {need_gb} GB free is needed' + ('' if need_gb < 60 else ' (the model alone is 23 GB)'))
    if not (pack.REPO / 'renderer/node_modules/playwright').exists(): add('browser', False, 'renderer dependencies are not installed', 'run `isoworld setup`')
    else:                                    # start the capture browser once and ask what draws its 3D
        try: gl = json.loads(subprocess.run(['node', 'scripts/gl_check.mjs'], cwd=pack.REPO / 'renderer', capture_output=True, text=True, timeout=120).stdout.strip().splitlines()[-1])
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e: gl = dict(webgl2=False, error=str(e) or type(e).__name__)
        add('browser', gl.get('webgl2'), gl.get('renderer', gl.get('error', 'no WebGL 2')) + (' (software rendering: the capture works but is slow)' if gl.get('software') else ''),
            'the capture browser cannot start or has no WebGL 2. On a fresh Linux machine run `npx playwright install-deps chromium` in renderer/ (needs root), then `isoworld setup`')
    from . import selftest as S
    st = S.last(); add('selftest', st and st['passed'], 'passed' if st and st['passed'] else 'failed' if st else 'not run yet', 'run `isoworld selftest` (4 minutes on an NVIDIA card, 35 on a Mac; no Google request)')
    need = [c for c in checks if not c['ok'] and c['check'] != 'gh']
    return dict(ready=not need, checks=checks), 2 if need else 0


def setup(_): return dict(setup=pack.setup()), 0


def pilot(args):
    from . import pilot as P
    r = P.run(config.load(args.area), pack.say)
    return r, 0 if r['passed'] else 1


def status(args):
    from . import run as R
    a = config.load(args.area); d = a.dir
    pj = d / 'pilot/pilot.json'; p = json.loads(pj.read_text()) if pj.exists() else None
    return dict(city=a.city, area=a.area, tiles=a.tiles, state=a.state, pilot_blocks=[list(b) for b in a.pilot], work=str(d),
                pilot=None if not p else dict(passed=p['passed'], blocks={k: v['passed'] for k, v in p['blocks'].items()}, sheets=str(d / 'pilot')),
                run=R.progress(a)), 0


def run(args):
    """Draw the whole area. Only after the pilot is approved. Stop it any time; it carries on where it stopped."""
    from . import run as R
    r = R.run(config.load(args.area), pack.say)
    return {k: v for k, v in r.items() if k not in ('tile_sha256', 'blocks')}, 0 if r['passed'] else 1


def submit(args):
    """Send your work to the maintainers: the pilot first; once the whole area is drawn, the area."""
    from . import submit as S
    a = config.load(args.area)
    if a.state != 'claimed' and (a.dir / 'run' / 'run.json').exists(): return S.area(a, pack.say), 0
    return S.pilot(a), 0


def selftest(_):
    """Draw one fixed picture and compare it with the reference: does this machine draw the style?"""
    from . import selftest as S
    r = S.run()
    return r, 0 if r['passed'] else 1


def preview(args):
    """Look at the finished tiles on this computer, before anything is uploaded."""
    from . import preview as P
    folder, n = P.build(config.load(args.area))
    if not args.no_serve: P.serve(folder, args.port)
    return dict(preview=str(folder / 'index.html'), tiles=n), 0


def verify(args):
    """Maintainers: check an uploaded area (a folder with run.json and tiles/) and write a page to look at it."""
    from . import verify as V, preview as P
    r = V.check(args.area)
    run = json.loads((Path(args.area) / 'run.json').read_text()) if (Path(args.area) / 'run.json').exists() else None
    if run and r.get('tiles'):
        folder = P.build_upload(args.area, run['city'], run['area'], run['tiles']); r['preview'] = str(folder / 'index.html')
        if args.serve: P.serve(folder, args.port)
    return r, 0 if r['passed'] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog='isoworld', description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--json', action='store_true', help='print one JSON object on stdout')
    ap.add_argument('--version', action='version', version=__version__)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name, fn, area in (('doctor', doctor, False), ('setup', setup, False), ('pilot', pilot, True), ('status', status, True),
                           ('submit', submit, True), ('selftest', selftest, False), ('preview', preview, True),
                           ('run', run, True), ('verify', verify, True)):
        sp = sub.add_parser(name, parents=[common], help=(fn.__doc__ or '').strip().split('\n')[0]); sp.set_defaults(fn=fn)
        if area: sp.add_argument('area', help='cities/<city>/<area>.toml (for verify: the folder of an uploaded area)')
        if name in ('preview', 'verify'): sp.add_argument('--port', type=int, default=8765)
        if name == 'preview': sp.add_argument('--no-serve', action='store_true', help='only write the page; open its index.html yourself')
        if name == 'verify': sp.add_argument('--serve', action='store_true', help='serve the page on 127.0.0.1 after the check')
    args = ap.parse_args(argv)
    try: out, code = args.fn(args)
    except config.ConfigError as e: out, code = dict(error=str(e)), 3
    except (pack.PackError, capture.CaptureError, draw.DrawError, host.Busy, subprocess.CalledProcessError) as e: out, code = dict(error=str(e)), 2
    except Exception as e:
        if type(e).__name__ not in ('SubmitError', 'PreviewError', 'RunError'): raise
        out, code = dict(error=str(e)), 2
    if args.json: print(json.dumps(out))
    else: print(json.dumps(out, indent=1), file=sys.stderr if code else sys.stdout)
    return code


if __name__ == '__main__':
    sys.exit(main())
