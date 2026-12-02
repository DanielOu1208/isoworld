"""The whole area, once the pilot is approved.

The area is cut into blocks of up to 3 x 3 tiles and drawn row by row. Every block after the first is drawn next to
finished neighbours: their pixels are pinned, and the sampler stitches the new drawing to them inside a band along
the shared edge, so the area comes out as one picture. Water is filled by code afterwards, the gates judge every
tile, and the finished tiles land in `tiles/final/`.

Everything resumes: shots already on disk are not captured again, drawn blocks are not drawn again."""
import hashlib, json, os, shutil, time
import numpy as np
from PIL import Image
from . import capture, draw, frame, gates, host, pack, pilot, selftest

T = frame.TILE
SESSION_SHOTS = 120                   # shots per renderer session; each session is one Google root request
STOP_AFTER = 3                        # failed blocks, and more than half of the judged ones, before the draw stops


class RunError(Exception):
    """Exit code 2."""


class Tiles:
    """One folder of whole tiles, read and written by canvas."""
    def __init__(self, folder, suffix, **save):
        self.folder, self.suffix, self.save = folder, suffix, save; folder.mkdir(parents=True, exist_ok=True)

    def path(self, tx, ty): return self.folder / f'{tx}_{ty}{self.suffix}'
    def has(self, tx, ty): return self.path(tx, ty).is_file()
    def read(self, tx, ty): return np.asarray(Image.open(self.path(tx, ty)).convert('RGB'))

    def write(self, tx, ty, rgb):
        tmp = self.folder / f'.{tx}_{ty}.partial{self.suffix}'
        Image.fromarray(rgb).save(tmp, **self.save); os.replace(tmp, self.path(tx, ty))

    def cells(self, box):
        """(tx, ty, canvas slice, tile slice) for every tile a canvas [x0, y0, x1, y1] (city pixels) touches."""
        x0, y0, x1, y1 = box
        for ty in range(y0 // T, -(-y1 // T)):
            for tx in range(x0 // T, -(-x1 // T)):
                l, t, r, b = max(tx * T, x0), max(ty * T, y0), min((tx + 1) * T, x1), min((ty + 1) * T, y1)
                yield tx, ty, np.s_[t - y0:b - y0, l - x0:r - x0], np.s_[t - ty * T:b - ty * T, l - tx * T:r - tx * T]

    def paste(self, box, canvas, tiles):
        """Write the canvas's pixels into these tiles. A tile the canvas covers only partly keeps the rest of itself."""
        for tx, ty, src, dst in self.cells(box):
            if (tx, ty) not in tiles: continue
            whole = canvas[src].shape[:2] == (T, T)
            tile = canvas[src] if whole else self.read(tx, ty).copy()
            if not whole: tile[dst] = canvas[src]
            self.write(tx, ty, np.ascontiguousarray(tile))

    def fill(self, box, canvas, tiles):
        """Copy these tiles into the canvas."""
        for tx, ty, src, dst in self.cells(box):
            if (tx, ty) in tiles: canvas[src] = self.read(tx, ty)[dst]


def blocks_of(area):
    """The area's blocks in drawing order, row by row: (x0, y0, x1, y1) in tiles."""
    n = pack.load()['canvas']['block_tiles']
    return [(x, y, min(x + n, area.x1), min(y + n, area.y1)) for y in range(area.y0, area.y1, n) for x in range(area.x0, area.x1, n)]


def canvas_of(b, ring): return [b[0] * T - ring, b[1] * T - ring, b[2] * T + ring, b[3] * T + ring]
def tiles_of(b): return {(x, y) for y in range(b[1], b[3]) for x in range(b[0], b[2])}
def name_of(b): return f'{b[0]}_{b[1]}'


def stores(area):
    d = area.dir / 'tiles'
    return Tiles(d / 'drawn', '.png', compress_level=1), Tiles(d / 'final', '.webp', lossless=True, method=4)


def capture_area(area, blocks, ring, say):
    """Every shot the area needs, then a second look where the first left real holes. Returns the session records."""
    _, conf = capture.bind(area); sessions = []
    def sessions_for(shots, folder, what):
        shots = capture.missing(area, shots, folder)                 # nothing is said or asked of Google for shots already here
        for i in range(0, len(shots), SESSION_SHOTS):
            say(f'{what}: shots {i + 1} to {min(i + SESSION_SHOTS, len(shots))} of {len(shots)}')
            s = capture.render(area, shots[i:i + SESSION_SHOTS], folder)
            if s: sessions.append(s)
    whole = [area.x0 * T - ring, area.y0 * T - ring, area.x1 * T + ring, area.y1 * T + ring]
    sessions_for(capture.shots_for([whole], conf), 'shots', 'capturing')
    plan = capture.capture_dir(area) / 'patch-plan.json'
    if not plan.exists():                                    # which places still have holes: looked at once
        patches = set()
        for n, b in enumerate(blocks):
            if n % 20 == 0: say(f'looking for holes: block {n + 1} of {len(blocks)}')
            c = canvas_of(b, ring); patches |= set(capture.patch_shots(area, c, capture.compose(area, c)[2]))
        plan.write_text(json.dumps(sorted(patches)))
    patches = [tuple(s) for s in json.loads(plan.read_text())]
    if patches: sessions_for(patches, 'patch', 'second pass over holes')
    return sessions


def draw_block(area, b, drawn, ring, say):
    """Draw one block next to whatever is already drawn around it, and write the result into the drawn tiles."""
    d = area.dir / 'run' / name_of(b); done = d / 'block.json'; job = d / 'job'
    if done.exists(): return json.loads(done.read_text())
    box = canvas_of(b, ring); mine = tiles_of(b)
    around = {(tx, ty) for tx, ty, _, _ in drawn.cells(box) if (tx, ty) not in mine and drawn.has(tx, ty)}
    extra = {}
    if not (job / 'out.npy').exists() or not (job / 'record.json').exists():
        if not (job / 'prepared').exists():
            if job.exists(): shutil.rmtree(job)
            rgb, _, hole = capture.compose(area, box); rgb = capture.fill_pinholes(rgb, hole)
            h, w = rgb.shape[:2]; labels = np.full((h, w), draw.FREE, np.uint8); base = np.zeros_like(rgb)
            for tx, ty, src, _ in drawn.cells(box):
                if (tx, ty) in mine: labels[src] = draw.NEW
                elif (tx, ty) in around: labels[src] = draw.PINNED
            drawn.fill(box, base, around)
            draw.prep(job, rgb, labels, base)
            (job / 'prepared').write_text(json.dumps(dict(holes_share=round(float(hole[ring:-ring, ring:-ring].mean()), 5), pinned=sorted(around))))
        say(f'drawing block {name_of(b)} ({len(mine)} tiles, {len(around)} drawn neighbours)')
    extra = json.loads((job / 'prepared').read_text())
    rec = draw.run(job)
    out = np.load(job / 'out.npy')
    drawn.paste(box, out, mine | set(map(tuple, extra['pinned'])))       # the stitching band reaches into the neighbours
    result = dict(block=list(b), box=box, tiles=len(mine), neighbours=len(extra['pinned']), holes_share=extra['holes_share'], seconds=rec.get('total_s'), decode_s=rec.get('decode_s'),
                  windows=rec.get('windows'), unpasted_pixels=rec.get('quilt', {}).get('unpasted_pixels'), device=rec.get('device'), drawn_sha256=rec.get('drawn_sha256'))
    done.write_text(json.dumps(result)); shutil.rmtree(job)
    return result


def finish_block(area, b, drawn, final, ring):
    """Water and gates for a block whose pixels will not change again. Writes its final tiles."""
    d = area.dir / 'run' / name_of(b); done = d / 'final.json'
    if done.exists(): return json.loads(done.read_text())
    box = canvas_of(b, ring); mine = tiles_of(b)
    rgb, z, hole = capture.compose(area, box); rgb = capture.fill_pinholes(rgb, hole)
    soft = draw.soften(rgb, pack.load()['canvas']['store_px'])
    canvas = soft.copy()                                             # outside the drawn tiles the render stands in
    drawn.fill(box, canvas, {(tx, ty) for tx, ty, _, _ in drawn.cells(box) if drawn.has(tx, ty)})
    fin, mask, wrep = pilot.water_fill(area, canvas, rgb, z, box[:2])
    inner = np.s_[ring:-ring, ring:-ring]
    g = gates.block(soft[inner], canvas[inner], mask[inner])
    final.paste(box, fin, mine)
    for t in g['tiles']: t['tile'] = [b[0] + t['tile'][0], b[1] + t['tile'][1]]
    result = dict(block=list(b), passed=g['passed'], failed_tiles=g['failed_tiles'], tiles=g['tiles'], water_share=round(float(mask[inner].mean()), 4), water=wrep.get('rules'))
    done.write_text(json.dumps(result))
    return result


def progress(area):
    """How far the whole-area draw is, from what is on disk."""
    out = area.dir / 'run'; blocks = blocks_of(area)
    if not out.is_dir(): return None
    done = [b for b in blocks if (out / name_of(b) / 'block.json').exists()]
    fin = [json.loads(f.read_text()) for b in blocks if (f := out / name_of(b) / 'final.json').exists()]
    rj = out / 'run.json'; r = json.loads(rj.read_text()) if rj.exists() else None
    return dict(blocks=len(blocks), drawn_blocks=len(done), checked_blocks=len(fin), failed_blocks=[name_of(f['block']) for f in fin if not f['passed']],
                finished=bool(r and len(fin) == len(blocks)), passed=r['passed'] if r and len(fin) == len(blocks) else None, final_tiles=str(area.dir / 'tiles/final'))


def disk_needed_gib(area, shots):
    """Shots (colour and height), drawn and final tiles, one block's working files."""
    return (shots * 12 + area.tiles * 4.5) / 1024 + 3


def run(area, say=lambda *a: None):
    if area.state == 'claimed':
        raise RunError('the pilot for this area is not approved yet. Run `isoworld pilot` and `isoworld submit`; once the maintainers approve it, '
                       'pull the repository (the area file then says state = "pilot-approved") and run this again')
    p = pack.check_code(); machine = selftest.require(); pack.verify_model()
    ring = p['canvas']['ring_px']; blocks = blocks_of(area); t0 = time.monotonic()
    _, conf = capture.bind(area)
    whole = [area.x0 * T - ring, area.y0 * T - ring, area.x1 * T + ring, area.y1 * T + ring]
    drawn, final = stores(area); out = area.dir / 'run'; out.mkdir(parents=True, exist_ok=True)
    todo = [b for b in blocks if not (out / name_of(b) / 'final.json').exists()]
    need = disk_needed_gib(area, len(capture.shots_for([whole], conf))) * len(todo) / len(blocks)
    if host.free_gib(area.dir) < need: raise RunError(f'{host.free_gib(area.dir):.0f} GiB free, about {need:.0f} GiB needed for the rest of this area')
    say(f'{area.tiles} tiles in {len(blocks)} blocks, {len(blocks) - len(todo)} already finished')
    book = out / 'sessions.json'                                     # what earlier starts of this run already spent
    past = json.loads(book.read_text()) if book.exists() else dict(capture=[], seconds=0)
    def note(): book.write_text(json.dumps(dict(capture=past['capture'], seconds=past['seconds'] + round(time.monotonic() - t0))))
    if todo: past['capture'] += capture_area(area, blocks, ring, say); note()

    index = {b[:2]: b for b in blocks}; n = p['canvas']['block_tiles']; results = {}; finished = {}; stopped = None
    def settle():                                                    # blocks whose right and lower neighbours are drawn will not change again
        for b in blocks:
            if name_of(b) in finished or name_of(b) not in results: continue
            later = [index.get((b[0] + n, b[1])), index.get((b[0], b[1] + n))]
            if all(o is None or name_of(o) in results for o in later): finished[name_of(b)] = finish_block(area, b, drawn, final, ring)
    for i, b in enumerate(blocks):
        results[name_of(b)] = draw_block(area, b, drawn, ring, lambda m: say(f'[{i + 1}/{len(blocks)}] {m}'))
        settle(); note()
        bad = sum(not f['passed'] for f in finished.values())
        if bad >= STOP_AFTER and bad * 2 > len(finished):
            stopped = f'{bad} of the first {len(finished)} checked blocks failed the gates'; break

    tiles = {}
    if not stopped:
        for ty in range(area.y0, area.y1):
            for tx in range(area.x0, area.x1): tiles[f'{tx}_{ty}'] = hashlib.sha256(final.path(tx, ty).read_bytes()).hexdigest()
    failed = sorted(k for k, f in finished.items() if not f['passed'])
    result = dict(kind='run', city=area.city, area=area.area, camera=[area.lat, area.lon], tiles=[area.x0, area.y0, area.x1, area.y1], tile_count=area.tiles,
                  pack=p['version'], model_manifest_sha256=p['model_manifest_sha256'], code=pilot.commit(), machine=machine,
                  google_root_requests=capture.roots_used(area), capture=past['capture'], seconds=past['seconds'] + round(time.monotonic() - t0),
                  draw_seconds=round(sum((r.get('seconds') or 0) + (r.get('decode_s') or 0) for r in results.values())),
                  passed=not stopped and not failed, stopped=stopped, failed_blocks=failed,
                  failed_tiles=[t['tile'] + t['failed'] for f in finished.values() for t in f['tiles'] if t['failed']],
                  blocks={k: dict(results[k], passed=finished[k]['passed'], water_share=finished[k]['water_share']) for k in finished if k in results},
                  tile_sha256=tiles)                                    # no paths: this file is uploaded
    (out / 'run.json').write_text(json.dumps(result, indent=1))
    return result
