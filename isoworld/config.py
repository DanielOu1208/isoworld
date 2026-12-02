"""Area config: only facts about the place. See SPEC.md, "Area config". Unknown keys are an error."""
import re, tomllib
from dataclasses import dataclass
from pathlib import Path
from . import pack

SLUG = re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
KEYS = {'': {'schema', 'city', 'name', 'area', 'contributor', 'issue', 'state', 'camera', 'tiles', 'pilot'},
        'camera': {'lat', 'lon'}, 'tiles': {'x0', 'y0', 'x1', 'y1'}, 'pilot': {'blocks'}}
MAX_TILES = 2500


class ConfigError(Exception):
    """Exit code 3."""


@dataclass(frozen=True)
class Area:
    city: str; name: str; area: str; contributor: str; issue: int | None
    lat: float; lon: float
    x0: int; y0: int; x1: int; y1: int
    pilot: tuple
    state: str = 'claimed'

    @property
    def tiles(self): return (self.x1 - self.x0) * (self.y1 - self.y0)
    @property
    def dir(self): return pack.home() / self.city / self.area
    def block_dir(self, tx, ty): return self.dir / 'blocks' / f'{tx}_{ty}'


def load(path):
    try: doc = tomllib.loads(Path(path).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e: raise ConfigError(f'{path}: {e}')
    for table, allowed in KEYS.items():
        got = doc if not table else doc.get(table, {})
        if not isinstance(got, dict) or set(got) - allowed: raise ConfigError(f'{path}: unknown keys {sorted(set(got) - allowed)} in [{table or "top level"}]')
    try:
        if doc['schema'] != 1: raise ConfigError(f'{path}: schema must be 1')
        t, c = doc['tiles'], doc['camera']
        a = Area(doc['city'], doc['name'], doc['area'], doc.get('contributor', ''), doc.get('issue'), float(c['lat']), float(c['lon']),
                 t['x0'], t['y0'], t['x1'], t['y1'], tuple(tuple(b) for b in doc.get('pilot', {}).get('blocks', [])), doc.get('state', 'claimed'))
    except KeyError as e: raise ConfigError(f'{path}: missing {e}')
    if a.state not in ('claimed', 'pilot-approved', 'published'): raise ConfigError(f'{path}: unknown state {a.state!r}')
    if not SLUG.match(a.city) or not SLUG.match(a.area): raise ConfigError(f'{path}: city and area must be lowercase slugs')
    if not all(isinstance(v, int) for v in (a.x0, a.y0, a.x1, a.y1)) or a.x1 <= a.x0 or a.y1 <= a.y0: raise ConfigError(f'{path}: [tiles] must be a whole-tile rectangle with x1 > x0 and y1 > y0')
    if a.tiles > MAX_TILES: raise ConfigError(f'{path}: {a.tiles} tiles is over the limit of {MAX_TILES} for one area')
    if not (-85 <= a.lat <= 85 and -180 <= a.lon <= 180): raise ConfigError(f'{path}: camera is not a place on Earth')
    for b in a.pilot:
        if len(b) != 2 or not (a.x0 <= b[0] and b[0] + 3 <= a.x1 and a.y0 <= b[1] and b[1] + 3 <= a.y1): raise ConfigError(f'{path}: pilot block {list(b)} (3 x 3 tiles) is not inside [tiles]')
    return a
