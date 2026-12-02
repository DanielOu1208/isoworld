"""Send work to the maintainers. Only drawings and numbers are sent: Google's renders, heights and the side-by-side
sheets stay in the work folder.

A pilot goes as a draft pull request that carries the drawn pilot sheets and their numbers. The pull request is how
the pilot is looked at and discussed; it is closed, not merged, once the maintainers decide.

A finished area goes to the maintainers' upload service: the final tiles and the receipt (run.json). Nothing uploaded
is public until the maintainers have checked it. The right to upload is asked for with a comment on the claim issue,
written by this command through `gh`; no GitHub token is ever sent to the upload service."""
import base64, concurrent.futures, hashlib, json, os, re, secrets, shutil, subprocess, time, urllib.error, urllib.request
from . import pack

UPLOAD = os.environ.get('ISOWORLD_UPLOAD', 'https://upload.isoworld.xyz').rstrip('/')
GRANT = re.compile(r'<!-- isoworld-grant ([0-9a-f]{64}) ([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+) -->')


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


def _gh_ready():
    if not shutil.which('gh') or subprocess.run(['gh', 'auth', 'status'], capture_output=True).returncode: raise SubmitError('GitHub is not logged in: the human runs `gh auth login`')


def _call(method, path, auth, data=None, headers=None):
    req = urllib.request.Request(UPLOAD + path, data=data, method=method, headers={'Authorization': auth, 'User-Agent': 'isoworld', **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=300) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read())
        except ValueError: return e.code, dict(error=f'the upload service answered {e.code}')
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e: return 0, dict(error=f'the upload service could not be reached: {e}')


def _grant(area, repo, say):
    """The Authorization value for this computer and this area. A stored one is used again until it is about to
    expire; a new one is asked for with `/upload <hash>` on the claim issue and answered by the repository's workflow."""
    store = area.dir / 'upload' / 'session.json'; store.parent.mkdir(parents=True, exist_ok=True)
    if store.exists():
        old = json.loads(store.read_text())
        if old['exp'] - time.time() > 3600 and old['service'] == UPLOAD: return old['auth']
    secret = secrets.token_hex(32); h = hashlib.sha256(secret.encode()).hexdigest()
    since = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 30))
    _run('gh', 'issue', 'comment', area.issue, '-R', repo, '--body', f'/upload {h}')
    say(f'asked for the upload on claim #{area.issue}; waiting for the answer (about a minute)')
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        time.sleep(10)
        for c in json.loads(_run('gh', 'api', f'repos/{repo}/issues/{area.issue}/comments?per_page=100&since={since}')):
            if c['user']['login'] != 'github-actions[bot]': continue
            m = GRANT.search(c['body'])
            if m and m[1] == h:
                exp = json.loads(base64.urlsafe_b64decode(m[2] + '=' * (-len(m[2]) % 4)))['exp']
                auth = f'Isoworld {m[2]}.{m[3]}.{secret}'
                store.write_text(json.dumps(dict(auth=auth, exp=exp, service=UPLOAD))); store.chmod(0o600)
                return auth
            if not m and c['body'].startswith('Upload not opened'): raise SubmitError(c['body'].strip())
    raise SubmitError(f'no answer on claim #{area.issue} after 10 minutes; look at the issue, then run this again')


def area(a, say=lambda *x: None):
    """Upload a finished area: every final tile and the receipt. Files already there are skipped, so it can be run again."""
    rj = a.dir / 'run' / 'run.json'
    run = json.loads(rj.read_text()) if rj.exists() else {}
    if not run.get('tile_sha256'): raise SubmitError('the area is not finished: run `isoworld run` first')
    if not a.issue: raise SubmitError('the area file has no claim issue')
    repo = pack.origin()
    if not repo: raise SubmitError('this checkout has no GitHub origin')
    _gh_ready()
    files = [('run.json', rj, None)] + [(f'tiles/{k}.webp', a.dir / 'tiles' / 'final' / f'{k}.webp', sha) for k, sha in sorted(run['tile_sha256'].items())]
    for path, f, sha in files:
        if not f.is_file(): raise SubmitError(f'{f} is missing: run `isoworld run` again')
    auth = _grant(a, repo, say)
    code, there = _call('GET', '/v1/files', auth)
    if code != 200: raise SubmitError(there.get('error', 'the upload service refused'))
    there = {f['path']: f['sha256'] for f in there['files']}

    def send(item):
        path, f, want = item; data = f.read_bytes(); sha = hashlib.sha256(data).hexdigest()
        if want and sha != want: raise SubmitError(f'{f} changed after the draw finished: run `isoworld run` again')
        if there.get(path) == sha: return 0
        for attempt in range(5):
            code, out = _call('PUT', '/v1/files/' + path, auth, data, {'X-Sha256': sha, 'Content-Type': 'application/octet-stream'})
            if code == 200: return len(data)
            if code in (400, 401, 403, 411, 413): break
            time.sleep(3 * 2 ** attempt)
        raise SubmitError(f'{path}: {out.get("error", code)}')

    sent = size = 0; t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for n, got in enumerate(pool.map(send, files), 1):
            sent += bool(got); size += got
            if n % 100 == 0: say(f'uploaded {n} of {len(files)} files')
    code, fin = _call('POST', '/v1/finish', auth, b'')
    if code != 200: raise SubmitError(fin.get('error', 'the upload could not be finished') + (f' ({fin["missing_count"]} tiles)' if 'missing_count' in fin else ''))
    failed = len(run.get('failed_tiles', []))
    note = (f'The area is uploaded: {fin["tiles"]} tiles, drawn with style pack v{run["pack"]}. Receipt `run.json`: `{fin["run_sha256"]}`. '
            + ('The automatic checks passed.' if run.get('passed') else f'The automatic checks failed on {failed} tiles: {", ".join("%d,%d" % tuple(t[:2]) for t in run.get("failed_tiles", [])[:20])}.'))
    _run('gh', 'issue', 'comment', a.issue, '-R', repo, '--body', note)
    (a.dir / 'upload' / 'receipt.json').write_text(json.dumps(fin, indent=1))
    return dict(submitted='area', tiles=fin['tiles'], files_sent=sent, megabytes=round(size / 1e6, 1), seconds=round(time.monotonic() - t0), passed=bool(run.get('passed')), issue=a.issue)
