"""Build web/contribute/places.json, the city list the contribute page searches as you type (so no keystroke leaves
the browser). Source: GeoNames cities15000 and admin1CodesASCII (CC BY 4.0, https://www.geonames.org), places of at
least MIN_POP people, largest first. Run:  python3 tools/build_places.py <cities15000.zip> <admin1CodesASCII.txt>"""
import json, sys, zipfile
from pathlib import Path

MIN_POP = 50_000

def main(cities_zip, admin1_txt):
    admin = dict(l.split('\t')[:2] for l in Path(admin1_txt).read_text(encoding='utf-8').splitlines())
    rows = [l.split('\t') for l in zipfile.ZipFile(cities_zip).read('cities15000.txt').decode().splitlines()]
    rows = sorted((r for r in rows if int(r[14]) >= MIN_POP), key=lambda r: (-int(r[14]), r[1]))
    regions, places = [''], []
    for r in rows:
        name = admin.get(f'{r[8]}.{r[10]}', '')
        if name == r[1]: name = ''                    # "Tokyo, Tokyo" says nothing
        if name not in regions: regions.append(name)
        places.append([r[1], r[8], regions.index(name), round(float(r[4]), 3), round(float(r[5]), 3), int(r[14]) // 1000])
    out = Path(__file__).resolve().parents[1] / 'web/contribute/places.json'
    out.write_text(json.dumps(dict(source='GeoNames, CC BY 4.0', regions=regions, places=places), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'{len(places)} places, {out.stat().st_size} bytes')

if __name__ == '__main__': main(*sys.argv[1:])
