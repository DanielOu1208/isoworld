"""Send a pilot to the maintainers: a draft pull request that carries the drawn pilot sheets and their numbers.

The pull request is how the pilot is looked at and discussed; it is closed, not merged, once the maintainers decide.
Only drawings and numbers are sent. Google's renders, heights and the side-by-side sheets stay in the work folder."""
import json, shutil, subprocess
from . import pack


class SubmitError(Exception):
    """Exit code 2."""


def _run(*cmd, cwd=None):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True)
    if p.returncode: raise SubmitError(f'{" ".join(str(c) for c in cmd[:3])} failed: {(p.stderr or p.stdout).strip()[-400:]}')
    return p.stdout.strip()


def body(area, pilot, head_repo, branch):
    raw = f'https://github.com/{head_repo}/blob/{branch}/pilots/{area.city}/{area.area}'
    lines = [f'Pilot for {area.name}, area `{area.area}`' + (f' (claim #{area.issue})' if area.issue else '') + '.', '',
             f'Result: **{"passed" if pilot["passed"] else "FAILED"}** the automatic checks. Style pack v{pilot["pack"]}, code `{(pilot["code"]["commit"] or "?")[:10]}`'
             + (' **with local modifications**' if pilot['code']['modified'] else '') + f', {pilot["google_root_requests"]} Google root requests, {pilot["seconds"]} s.', '',
             '| Block | Check | Structure | Flat fill | Saturation | Water | Seconds |', '|---|---|---|---|---|---|---|']
    med = lambda b, k: sorted(t[k] for t in b['tiles'] if t[k] is not None)[len([t for t in b['tiles'] if t[k] is not None]) // 2] if any(t[k] is not None for t in b['tiles']) else '-'
    for name, b in pilot['blocks'].items():
        water = sum(t['water_share'] for t in b['tiles']) / len(b['tiles'])
        lines.append(f'| {name} | {"pass" if b["passed"] else "FAIL (" + str(b["failed_tiles"]) + " tiles)"} | {med(b, "structure")} | {med(b, "flat")} | {med(b, "saturation_ratio")} | {water:.0%} | {b["seconds"]} |')
    lines += ['', 'Numbers are medians over the block\'s nine tiles; every tile is in `pilot.json`.', '']
    for name, b in pilot['blocks'].items(): lines += [f'**Block {name}**', '', f'![{name}]({raw}/{b["sheet"]}?raw=true)', '']
    return '\n'.join(lines)


def pilot(area):
    src = area.dir / 'pilot'; pj = src / 'pilot.json'
    if not pj.exists(): raise SubmitError('no pilot to submit: run `isoworld pilot` first')
    data = json.loads(pj.read_text()); repo = pack.origin()
    if not repo: raise SubmitError('this checkout has no GitHub origin')
    if not shutil.which('gh') or subprocess.run(['gh', 'auth', 'status'], capture_output=True).returncode: raise SubmitError('GitHub is not logged in: the human runs `gh auth login`')
    login = _run('gh', 'api', 'user', '-q', '.login'); branch = f'pilot/{area.city}-{area.area}'
    can_push = _run('gh', 'api', f'repos/{repo}', '-q', '.permissions.push') == 'true'
    head_repo = repo if can_push else f'{login}/{repo.split("/")[1]}'
    if not can_push: _run('gh', 'repo', 'fork', repo, '--clone=false')
    tree = pack.home() / 'submit' / f'{area.city}-{area.area}'
    _run('git', 'fetch', 'origin', 'main', cwd=pack.REPO)
    if tree.exists(): _run('git', 'worktree', 'remove', '--force', tree, cwd=pack.REPO)
    _run('git', 'worktree', 'add', '-B', branch, tree, 'origin/main', cwd=pack.REPO)
    try:
        dst = tree / 'pilots' / area.city / area.area; dst.mkdir(parents=True, exist_ok=True)
        for f in [pj] + [src / b['sheet'] for b in data['blocks'].values()]: shutil.copyfile(f, dst / f.name)   # drawings and numbers only
        _run('git', 'add', 'pilots', cwd=tree)
        _run('git', '-c', f'user.name={login}', '-c', f'user.email={login}@users.noreply.github.com', 'commit', '-m', f'Pilot: {area.city}/{area.area}', cwd=tree)
        _run('git', 'push', '--force', f'https://github.com/{head_repo}.git', f'{branch}:{branch}', cwd=tree)
    finally: _run('git', 'worktree', 'remove', '--force', tree, cwd=pack.REPO)
    title = f'Pilot: {area.name} / {area.area}'; text = body(area, data, head_repo, branch)
    head = branch if can_push else f'{login}:{branch}'
    existing = _run('gh', 'pr', 'list', '-R', repo, '--head', branch, '--state', 'open', '--json', 'url', '-q', '.[0].url')
    if existing: _run('gh', 'pr', 'edit', existing, '--body', text); url = existing
    else: url = _run('gh', 'pr', 'create', '-R', repo, '--head', head, '--base', 'main', '--draft', '--title', title, '--body', text).splitlines()[-1]
    if area.issue: _run('gh', 'issue', 'comment', str(area.issue), '-R', repo, '--body', f'The pilot is ready to look at: {url}')
    return dict(submitted='pilot', pull_request=url, passed=data['passed'])
