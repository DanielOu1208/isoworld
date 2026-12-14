"""Build city viewers from the shared WebGL renderer and retain classic fallbacks."""
import argparse
import hashlib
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


# Only replace the inspected legacy implementation. New frames and city metadata stay in its prefix.
LEGACY_RENDERER = "a4fc3c373c99657757ad02a3fff501b484cfa26ac49b28879f04bb63e1d2c39b"
VIEWER_START = "// BEGIN shared Isoworld renderer "
VIEWER_END = "// END shared Isoworld renderer\n"


def shared_renderer():
    source = (SHARED / "viewer.js").read_text()
    digest = hashlib.sha256(source.encode()).hexdigest()
    return f"{VIEWER_START}{digest}\n{source}{VIEWER_END}"


def install_renderer(page):
    if VIEWER_START in page:
        before, remainder = page.split(VIEWER_START, 1)
        digest, remainder = remainder.split("\n", 1)
        source, after = remainder.split(VIEWER_END, 1)
        if hashlib.sha256(source.encode()).hexdigest() != digest:
            raise ValueError("Embedded renderer differs from its recorded version")
        return before + shared_renderer() + after
    start = page.index("const AVIF_PROBE =")
    end = page.index("</script>", start)
    if hashlib.sha256(page[start:end].encode()).hexdigest() != LEGACY_RENDERER:
        raise ValueError("Unknown Vancouver renderer. Compare its changes before migrating.")
    # Metro-specific data remains in the deployment, alongside its packed frame definitions.
    pins = re.search(r"^const PINS = .*?;$", page[start:end], re.M).group()
    config = """const cityTiles = null;
const features = {
  traffic: {
    start: async (viewer, item) => {
      const { startTraffic } = await import("./traffic.js?v=85e33c35");
      return startTraffic(viewer, "traffic-v6", item);
    },
    worker: () => new Worker(`traffic-worker.js?wv=17f10efd${location.search ? "&" + location.search.slice(1) : ""}`, {type:"module"}),
    options: { base: TRAFFIC, v: "85e33c35" },
  },
  planes: { load: () => import("./planes-v5/planes.js"), feed: "https://yvr.isoworld.xyz/api/live", occlusion: false, },
  provenance: true,
};
""" + pins + "\n"
    return page[:start] + config + shared_renderer() + page[end:]


def city_meta(city):
    title = "Isometric " + city["name"]
    have0 = city.get("have", [None])[0] if isinstance(city.get("have"), list) and city.get("have") else None
    tiles = len(have0) if isinstance(have0, list) else 0
    scope = f" ({tiles:,} tiles)" if tiles else ""
    desc = f"{city['name']} drawn as one isometric pixel-art map{scope}. Drag to pan, scroll or pinch to zoom."
    esc_title = html.escape(title, quote=True)
    esc_desc = html.escape(desc, quote=True)
    lines = [
        f"<title>{html.escape(title)}</title>",
        f'<meta name="description" content="{esc_desc}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{esc_title}">',
        f'<meta property="og:description" content="{esc_desc}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{esc_title}">',
        f'<meta name="twitter:description" content="{esc_desc}">',
        '<meta name="twitter:creator" content="@imnotchalk">',
    ]
    slug = city.get("city")
    if isinstance(slug, str) and slug:
        base = f"https://{html.escape(slug, quote=True)}.isoworld.xyz/"
        img = base + "preview.jpg"
        lines[2:2] = [f'<link rel="canonical" href="{base}">']
        lines.extend([
            f'<meta property="og:url" content="{base}">',
            f'<meta property="og:image" content="{img}">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            f'<meta name="twitter:image" content="{img}">',
        ])
    return "\n".join(lines)


def city_page(city, *, classic=False):
    filename = "classic.html" if classic else "index.html"
    template = (ROOT / "web/city" / filename).read_text()
    if not classic:
        template = template.replace("<!--VIEWER-->", shared_renderer())
    names = dict.fromkeys(area["contributor"] for area in city["areas"])
    byline = ", ".join(f'<a href="https://github.com/{html.escape(n, quote=True)}">@{html.escape(n)}</a>' for n in names)
    data = json.dumps(city, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return (template.replace("<!--CITY_META-->", city_meta(city))
            .replace("<!--SHARED_STYLE-->", styles())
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


def migrated_pages(source, viewer):
    pages = {}
    if viewer == "vancouver":
        for name in ("index.html", "classic.html"):
            page = vancouver_page((source / name).read_text())
            pages[name] = install_renderer(page) if name == "index.html" else page
    else:
        old = (source / "index.html").read_text()
        data, _ = json.JSONDecoder().raw_decode(old.split("const C = ", 1)[1])
        if viewer != "city" and data["city"] != viewer:
            raise ValueError("The selected base belongs to a different city")
        pages["index.html"] = city_page(data)
        pages["classic.html"] = city_page(data, classic=True)
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Write city viewer HTML into a new overlay directory, reusing the published tiles.")
    parser.add_argument("viewer", choices=["vancouver", "city"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pages = migrated_pages(args.source, args.viewer)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, page in pages.items():
        (args.output / name).write_text(page)
