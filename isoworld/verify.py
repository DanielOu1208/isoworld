"""Maintainers: check an uploaded area before it is published.

The folder holds what `isoworld submit` sent: run.json and tiles/<x>_<y>.webp (tools/intake.py downloads it). The
checks are about where the tiles come from: the claim, the style pack, the code, the machine's self-test, and the
tiles being exactly the ones the receipt lists. Whether the drawing looks right is for a person: the page written
beside the report shows every tile in place."""
import hashlib, json, subprocess
from pathlib import Path
from PIL import Image
from . import config, frame, pack


def _git(*a): return subprocess.run(['git', '-C', str(pack.REPO), *a], capture_output=True, text=True)


def check(folder):
    folder = Path(folder); bad = []; warn = []
    try: run = json.loads((folder / 'run.json').read_text())
    except (OSError, ValueError) as e: return dict(passed=False, problems=[f'run.json cannot be read: {e}'])
    p = pack.load(); name = f"{run.get('city')}/{run.get('area')}"
    try:
        a = config.load(pack.REPO / 'cities' / str(run.get('city')) / f"{run.get('area')}.toml")
        if [a.x0, a.y0, a.x1, a.y1] != run.get('tiles'): bad.append(f'the receipt covers {run.get("tiles")}, the claim {[a.x0, a.y0, a.x1, a.y1]}')
        if [a.lat, a.lon] != run.get('camera'): bad.append('the camera differs from the claim')
        if a.state == 'claimed': bad.append('the pilot of this area is not approved')
    except config.ConfigError as e: a = None; bad.append(f'no claim for {name}: {e}')
    if run.get('pack') != p['version']: bad.append(f'drawn with style pack {run.get("pack")}, the current one is {p["version"]}')
    if run.get('model_manifest_sha256') != p['model_manifest_sha256']: bad.append('the model manifest differs from the style pack')
    code = run.get('code') or {}
    if code.get('modified'): bad.append('the tool had local modifications when the area was drawn')
    if not code.get('commit') or _git('cat-file', '-e', f"{code.get('commit')}^{{commit}}").returncode: bad.append(f'the code commit {code.get("commit")} is not in this repository')
    elif _git('merge-base', '--is-ancestor', code['commit'], 'origin/main').returncode: bad.append(f'the code commit {code["commit"][:10]} is not on main')
    m = run.get('machine') or {}; bounds = (p.get('selftest') or {}).get('bounds', {})
    over = [k for k, v in bounds.items() if (m.get('stats') or {}).get(k) is None or m['stats'][k] > v]
    if over: bad.append(f'the machine\'s self-test is outside the bounds: {over}')
    if run.get('stopped'): bad.append(f'the draw stopped early: {run["stopped"]}')

    want = run.get('tile_sha256') or {}; n = 0
    if a:
        for ty in range(a.y0, a.y1):
            for tx in range(a.x0, a.x1):
                f = folder / 'tiles' / f'{tx}_{ty}.webp'; k = f'{tx}_{ty}'
                if k not in want or not f.is_file(): bad.append(f'tile {k} is missing'); continue
                data = f.read_bytes()
                if hashlib.sha256(data).hexdigest() != want[k]: bad.append(f'tile {k} differs from the receipt'); continue
                with Image.open(f) as im:
                    if im.format != 'WEBP' or im.size != (frame.TILE, frame.TILE): bad.append(f'tile {k} is not a {frame.TILE} px WebP')
                n += 1
        if len(want) != a.tiles: bad.append(f'the receipt lists {len(want)} tiles, the area has {a.tiles}')
    failed = run.get('failed_tiles') or []
    if failed: warn.append(f'{len(failed)} tiles failed the gates on the contributor\'s machine: {["%d,%d: %s" % (t[0], t[1], " ".join(t[2:])) for t in failed[:30]]}')
    report = dict(area=name, passed=not bad, problems=bad[:60], problem_count=len(bad), warnings=warn, tiles=n, contributor=a.contributor if a else None, issue=a.issue if a else None,
                  machine=dict(device=m.get('device_name'), platform=m.get('platform'), selftest=m.get('stats')), code=code.get('commit'),
                  draw_seconds=run.get('draw_seconds'), seconds_per_tile=round(run['draw_seconds'] / n, 1) if n and run.get('draw_seconds') else None,
                  google_root_requests=run.get('google_root_requests'))
    (folder / 'check.json').write_text(json.dumps(report, indent=1))
    return report
