"""Render the common city panel and preserve each viewer's native drawing engine."""
import argparse
import html
import json
import re
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "web/shared"
CONTRIBUTE = "https://contribute.isoworld.xyz/"


def header(title, byline, contribute=CONTRIBUTE):
    return Template((SHARED / "city-header.html").read_text()).substitute(
        title=html.escape(title), byline=byline, contribute=html.escape(contribute, quote=True)
    ).strip()


def styles():
    return '<style id="isoworld-city-style">\n' + (SHARED / "city.css").read_text() + '</style>'


def city_page(city):
    template = (ROOT / "web/city/index.html").read_text()
    names = dict.fromkeys(area["contributor"] for area in city["areas"])
    byline = ", ".join(f'<a href="https://github.com/{html.escape(n, quote=True)}">@{html.escape(n)}</a>' for n in names)
    data = json.dumps(city, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return (template.replace("<!--SHARED_STYLE-->", styles())
            .replace("<!--CITY_HEADER-->", header("Isometric " + city["name"], "By " + byline, city.get("contribute") or CONTRIBUTE))
            .replace("/*CITY*/null", data))


def vancouver_page(original):
    if 'id="isoworld-city-style"' in original:
        original, style_count = re.subn(r'<style id="isoworld-city-style">.*?</style>\n?', "", original, flags=re.S)
        original, nav_count = re.subn(r'\s*<nav class="city-links" aria-label="Isoworld">.*?</nav>', "", original, flags=re.S)
        if (style_count, nav_count) != (1, 1):
            raise ValueError("unexpected embedded city shell")
    pattern = r'(<div id="info" class="panel">\s*)<h1>Isometric Vancouver</h1>\s*<div class="byline">(.*?)</div>'
    result, count = re.subn(pattern, lambda m: m[1] + header("Isometric Vancouver", m[2]), original, flags=re.S)
    if count != 1 or original.count("</head>") != 1:
        raise ValueError("Vancouver panel changed. Review its markup before applying the shell.")
    return result.replace("</head>", styles() + "\n</head>")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Write city viewer HTML into a new overlay directory, reusing the published tiles.")
    parser.add_argument("viewer", choices=["vancouver", "city"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pages = {}
    if args.viewer == "vancouver":
        for name in ("index.html", "classic.html"):
            pages[name] = vancouver_page((args.source / name).read_text())
    else:
        old = (args.source / "index.html").read_text()
        data, _ = json.JSONDecoder().raw_decode(old.split("const C = ", 1)[1])
        pages["index.html"] = city_page(data)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, page in pages.items():
        (args.output / name).write_text(page)
