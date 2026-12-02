"""Maintainer tool: measure the self-test reference on the reference machine (the NVIDIA card the Vancouver map was
drawn on). Run from the repository:  uv run python tools/build_selftest.py [RUNS]

Draws stylepack/selftest/input.webp RUNS times. The reference is the per-pixel average of the runs. The bounds are
how far one run lies from the average of the others, at worst, times MARGIN: the sampler is not reproducible bit for
bit, and a contributor's machine has to land near the same spread. The share of pixels more than 32 levels off is a
few dozen pixels on the reference machine itself, so that bound also has a floor. Measured on other hardware
(Dec 1, 2026): an Apple M4 Pro lands at 0.785 / 0.0075 / 0.00005 against a reference-machine worst of
0.701 / 0.0055 / 0.00003. Then run `tools/build_pack.py repin`."""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from isoworld import pack, selftest

MARGIN = 2.0
FLOOR = dict(share_over_32=0.0002)

def main(runs=5):
    work = pack.home() / 'selftest-build'; work.mkdir(parents=True, exist_ok=True); drawn = []; secs = []
    for i in range(runs):
        f = work / f'run{i}.npy'
        if not f.exists():
            a, rec = selftest.draw_once(work / 'job'); np.save(f, a); (work / f'run{i}.json').write_text(json.dumps(rec))
        drawn.append(np.load(f).astype(np.float32)); secs.append(json.loads((work / f'run{i}.json').read_text()).get('total_s'))
    total = sum(drawn); loo = [selftest.compare(d, np.rint((total - d) / (runs - 1))) for d in drawn]      # each run against the average of the others
    pairs = [selftest.compare(drawn[i], drawn[j]) for i in range(runs) for j in range(i)]
    worst = {k: max(s[k] for s in loo) for k in loo[0]}
    Image.fromarray(np.rint(total / runs).astype(np.uint8)).save(selftest.DIR / 'reference.png', optimize=True)
    path = pack.REPO / 'stylepack/v1.json'; p = json.loads(path.read_text())
    p['selftest'] = dict(note=f'Measured on {runs} runs of the reference machine; bounds are the worst run against the average of the others, times {MARGIN} (share_over_32: at least {FLOOR["share_over_32"]}). An Apple M4 Pro measured 0.785 / 0.0075 / 0.00005.',
                         runs=runs, margin=MARGIN, worst_run=worst, bounds={k: round(max(v * MARGIN, FLOOR.get(k, 0)), 5) for k, v in worst.items()})
    path.write_text(json.dumps(p, indent=1) + '\n')
    print(json.dumps(dict(each_run=loo, pairs_worst={k: max(s[k] for s in pairs) for k in pairs[0]}, bounds=p['selftest']['bounds'], sample_seconds=secs), indent=1))

if __name__ == '__main__': main(*map(int, sys.argv[1:]))
