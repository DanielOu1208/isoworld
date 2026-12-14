#!/usr/bin/env python3
"""The registry of claimed areas: cities/<city>/<area>.toml and the generated cities/index.json.

    registry.py claim --issue-json FILE [--comments-json FILE] [--comment-out FILE]
        Turn an approved claim issue into cities/<city>/<area>.toml and regenerate the index.
        FILE is the issue as the GitHub API returns it; the comments give the maintainers' /pilot line.
    registry.py state --issue N --state pilot-approved|published [--comment-out FILE]
        Move the area claimed in issue N to a later state (the pilot was approved; the area is live).
    registry.py upload-grant --event FILE [--comment-out FILE]
        FILE is a GitHub `issue_comment` event: the claim's contributor wrote `/upload <hash>`. If the pilot is approved,
        write a signed grant that lets that computer upload the area for 72 hours (needs UPLOAD_SECRET in the environment).
    registry.py index       regenerate cities/index.json from the toml files
    registry.py check       validate every toml and check that cities/index.json is up to date

Standard library only. Exit codes as in SPEC.md: 0 ok, 1 refused or invalid, 3 bad usage.
Every issue field is untrusted input: it is parsed and validated here, never passed to a shell.
"""
import argparse
import base64
import hashlib
import hmac
import json
import math
import re
import os
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from isoworld import frame  # noqa: E402

CITIES = ROOT / "cities"
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NUMBER = re.compile(r"^-?\d{1,4}(?:\.\d{1,7})?$")
INTEGER = re.compile(r"^-?\d{1,4}$")
UPLOAD = re.compile(r"^/upload ([0-9a-f]{64})\s*$")
GRANT_HOURS = 72
PILOT = re.compile(r"^/pilot((?:[ \t]+-?\d{1,4},-?\d{1,4})+)[ \t]*$", re.M)
MAINTAINERS = {"OWNER", "MEMBER", "COLLABORATOR"}
STATES = ("claimed", "pilot-approved", "published")
MIN_TILES = 50              # minimum tiles for a new claimed area
MIN_PUBLISH_TILES = 200     # minimum drawn tiles for a city to publish on its own subdomain
MAX_TILES = 2_500           # a hard cap for now (Dec 1, 2026): about 28 hours on an RTX 5070 Ti; the page suggests 200-500
MAX_SIDE = 200              # tiles along one side
MAX_OFFSET = 300            # tiles east or west of the camera target (about 51 km)
MAX_NORTH, MAX_SOUTH = 45, 95   # tiles: the camera's far plane ends 18 km north of the target, and ground 37 km south falls behind it
BLOCK = 3                   # a pilot block is 3 x 3 tiles
MAX_BLOCKS = 6

# Issue form labels (.github/ISSUE_TEMPLATE/claim.yml) -> field ids. tests/test_registry.py keeps them in step.
LABELS = {
    "City slug": "city", "City name": "name", "Area slug": "area",
    "Camera latitude": "lat", "Camera longitude": "lon",
    "First tile column (x0)": "x0", "First tile row (y0)": "y0",
    "End tile column (x1)": "x1", "End tile row (y1)": "y1",
    "GPU": "gpu", "Notes": "notes", "Agreement": "terms",
}
TERMS = 5                   # agreement checkboxes, all required


class Refused(Exception):
    """A claim or a toml file that cannot be accepted; the message is shown to people."""


# ---------------------------------------------------------------- reading and writing toml

def read_area(path):
    """Load and validate one area file. Unknown keys are an error."""
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"{rel(path)}: {e}") from None
    where = rel(path)
    _keys(d, {"schema", "city", "name", "area", "contributor", "issue", "camera", "tiles", "pilot"}, {"state"}, where)
    if d["schema"] != 1:
        raise Refused(f"{where}: schema must be 1")
    for k in ("city", "area"):
        if not isinstance(d[k], str) or not SLUG.match(d[k]) or len(d[k]) > 40:
            raise Refused(f"{where}: {k} must be a slug (lowercase letters, digits, hyphens)")
    if path.parent.name != d["city"] or path.stem != d["area"]:
        raise Refused(f"{where}: file must be cities/{d['city']}/{d['area']}.toml")
    check_name(d["name"], where)
    if not isinstance(d["contributor"], str) or not LOGIN.match(d["contributor"]):
        raise Refused(f"{where}: contributor must be a GitHub login")
    if not _int(d["issue"]) or d["issue"] < 1:
        raise Refused(f"{where}: issue must be a positive integer")
    if d.get("state", "claimed") not in STATES:
        raise Refused(f"{where}: state must be one of {', '.join(STATES)}")
    cam, tiles, pilot = d["camera"], d["tiles"], d["pilot"]
    _keys(cam, {"lat", "lon"}, set(), f"{where} [camera]")
    _keys(tiles, {"x0", "y0", "x1", "y1"}, set(), f"{where} [tiles]")
    _keys(pilot, {"blocks"}, set(), f"{where} [pilot]")
    check_camera(cam["lat"], cam["lon"], where)
    rect = tuple(tiles[k] for k in ("x0", "y0", "x1", "y1"))
    check_rect(rect, where)
    blocks = pilot["blocks"]
    if not isinstance(blocks, list) or not all(isinstance(b, list) and len(b) == 2 for b in blocks):
        raise Refused(f"{where}: [pilot] blocks must be a list of [x, y] pairs")
    check_blocks([tuple(b) for b in blocks], rect, where)
    return d


def _keys(d, required, optional, where):
    if not isinstance(d, dict):
        raise Refused(f"{where}: expected a table")
    unknown = set(d) - required - optional
    missing = required - set(d)
    if unknown:
        raise Refused(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    if missing:
        raise Refused(f"{where}: missing key(s) {', '.join(sorted(missing))}")


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def fmt_deg(v):
    """Degrees with 4 to 7 decimals, so that 41.387 is written 41.3870 as in SPEC.md."""
    s = f"{v:.7f}".rstrip("0")
    return s + "0" * max(0, 4 - len(s.split(".")[1]))


def toml_str(s):
    out = s.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + "".join(c if ord(c) >= 0x20 and c != "\x7f" else f"\\u{ord(c):04x}" for c in out) + '"'


def write_area(d):
    t = d["tiles"]
    lines = [
        "schema = 1",
        f"city = {toml_str(d['city'])}",
        f"name = {toml_str(d['name'])}",
        f"area = {toml_str(d['area'])}",
        f"contributor = {toml_str(d['contributor'])}",
        f"issue = {d['issue']}",
    ]
    if d.get("state", "claimed") != "claimed":
        lines.append(f"state = {toml_str(d['state'])}")
    lines += [
        "", "[camera]", f"lat = {fmt_deg(d['camera']['lat'])}", f"lon = {fmt_deg(d['camera']['lon'])}",
        "", "[tiles]", f"x0 = {t['x0']}", f"y0 = {t['y0']}", f"x1 = {t['x1']}", f"y1 = {t['y1']}",
        "", "[pilot]", "blocks = [" + ", ".join(f"[{x}, {y}]" for x, y in d["pilot"]["blocks"]) + "]",
    ]
    path = CITIES / d["city"] / f"{d['area']}.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def load_all():
    """Every area file, validated one by one, then checked against each other."""
    areas = [read_area(p) for p in sorted(CITIES.glob("*/*.toml"))]
    check_consistent(areas)
    return areas


# ---------------------------------------------------------------- validation

def check_name(name, where):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or name != name.strip():
        raise Refused(f"{where}: name must be 1 to 60 characters")
    if any(ord(c) < 0x20 or ord(c) == 0x7f or c in "<>\\`" for c in name):
        raise Refused(f"{where}: name has characters that are not allowed")


def check_camera(lat, lon, where):
    for v in (lat, lon):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise Refused(f"{where}: camera lat and lon must be numbers")
    if not (-80 <= lat <= 80 and -180 <= lon <= 180):
        raise Refused(f"{where}: camera must be within latitude -80..80 and longitude -180..180")


def check_rect(rect, where, *, min_tiles=1):
    x0, y0, x1, y1 = rect
    if not all(_int(v) for v in rect):
        raise Refused(f"{where}: x0, y0, x1, y1 must be whole numbers")
    if x1 <= x0 or y1 <= y0:
        raise Refused(f"{where}: the rectangle is empty (x1 must be above x0 and y1 above y0)")
    if max(abs(x0), abs(x1)) > MAX_OFFSET or y0 < -MAX_NORTH or y1 > MAX_SOUTH:
        raise Refused(f"{where}: the rectangle must lie within {MAX_OFFSET} tiles east or west, {MAX_NORTH} north and {MAX_SOUTH} south of the camera target")
    if x1 - x0 > MAX_SIDE or y1 - y0 > MAX_SIDE:
        raise Refused(f"{where}: a side is longer than {MAX_SIDE} tiles")
    n = (x1 - x0) * (y1 - y0)
    if n < min_tiles:
        raise Refused(f"{where}: {n:,} tiles is below the minimum of {min_tiles:,}; claim a larger area")
    if n > MAX_TILES:
        raise Refused(f"{where}: {n:,} tiles is over the limit of {MAX_TILES:,}; claim a smaller area first")


def check_blocks(blocks, rect, where):
    x0, y0, x1, y1 = rect
    if not 1 <= len(blocks) <= MAX_BLOCKS:
        raise Refused(f"{where}: name 1 to {MAX_BLOCKS} pilot blocks")
    for b in blocks:
        if not all(_int(v) for v in b):
            raise Refused(f"{where}: pilot blocks must be whole tile numbers")
        bx, by = b
        if not (x0 <= bx and bx + BLOCK <= x1 and y0 <= by and by + BLOCK <= y1):
            raise Refused(f"{where}: pilot block {bx},{by} (3 x 3 tiles from its top-left tile) is not inside the rectangle")
    for i, a in enumerate(blocks):
        for b in blocks[i + 1:]:
            if abs(a[0] - b[0]) < BLOCK and abs(a[1] - b[1]) < BLOCK:
                raise Refused(f"{where}: pilot blocks {a[0]},{a[1]} and {b[0]},{b[1]} overlap")


def ground_quad(cam, rect):
    """The rectangle's four corners on the ground at height 0, as (lat, lon), for cross-city overlap checks."""
    x0, y0, x1, y1 = frame.tile_rect_px(*rect)
    return [ground(cam, x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def ground(cam, x, y, h=0.0):
    """(lat, lon) seen at city pixel (x, y) on ground at ellipsoidal height h. Iterates frame.to_ground
    because the tangent-plane height depends on where the point is (Earth's curvature)."""
    lat0, lon0 = cam
    z = h
    for _ in range(4):
        lat, lon = frame.to_ground(lat0, lon0, x, y, z)
        z = h - frame.drop(*frame.enu(lat0, lon0, lat, lon))
    return lat, lon


def quads_overlap(a, b):
    """Separating-axis test for two convex quads in (lat, lon * cos lat); touching edges do not overlap."""
    k = math.cos(math.radians((a[0][0] + b[0][0]) / 2))
    a = [(p[0], p[1] * k) for p in a]
    b = [(p[0], p[1] * k) for p in b]
    for poly in (a, b):
        for i in range(len(poly)):
            (px, py), (qx, qy) = poly[i], poly[(i + 1) % len(poly)]
            nx, ny = qy - py, px - qx
            pa = [nx * x + ny * y for x, y in a]
            pb = [nx * x + ny * y for x, y in b]
            eps = 1e-12 * (abs(nx) + abs(ny))
            if max(pa) <= min(pb) + eps or max(pb) <= min(pa) + eps:
                return False
    return True


def rects_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def overlap(d, other):
    """True if two areas cover any of the same ground."""
    ra, rb = rect_of(d), rect_of(other)
    if d["city"] == other["city"]:
        return rects_overlap(ra, rb)
    return quads_overlap(ground_quad(cam_of(d), ra), ground_quad(cam_of(other), rb))


def rect_of(d):
    return tuple(d["tiles"][k] for k in ("x0", "y0", "x1", "y1"))


def cam_of(d):
    return d["camera"]["lat"], d["camera"]["lon"]


def load_drawn():
    """Ground that is already drawn and was never claimed here (the Vancouver map): cities/<city>/drawn.json."""
    out = []
    for path in sorted(CITIES.glob("*/drawn.json")):
        where = rel(path)
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise Refused(f"{where}: {e}") from None
        _keys(d, {"schema", "city", "name", "url", "camera", "tiles", "rects"}, set(), where)
        _keys(d["camera"], {"lat", "lon"}, set(), f"{where} camera")
        check_name(d["name"], where)
        check_camera(d["camera"]["lat"], d["camera"]["lon"], where)
        if d["schema"] != 1 or d["city"] != path.parent.name or not re.fullmatch(r"https://[a-z0-9.-]+", str(d["url"])) or not _int(d["tiles"]):
            raise Refused(f"{where}: schema, city, url or tiles is not valid")
        if not isinstance(d["rects"], list) or not all(
                isinstance(r, list) and len(r) == 4 and all(_int(v) for v in r) and r[0] < r[2] and r[1] < r[3] for r in d["rects"]):
            raise Refused(f"{where}: rects must be a list of [x0, y0, x1, y1]")
        out.append(d)
    return out


def on_drawn(d, drawn):
    """True if the area covers ground of a drawn.json."""
    ra = rect_of(d)
    if d["city"] == drawn["city"]:
        return any(rects_overlap(ra, r) for r in drawn["rects"])
    quad = ground_quad(cam_of(d), ra)
    return any(quads_overlap(quad, ground_quad(cam_of(drawn), r)) for r in drawn["rects"])


def check_drawn(d, drawn):
    """An area may join a drawn city (same camera and name) but not cover what is already drawn."""
    for o in drawn:
        if d["city"] == o["city"]:
            if cam_of(d) != cam_of(o):
                raise Refused(f"{o['city']} already has its camera at {fmt_deg(cam_of(o)[0])}, {fmt_deg(cam_of(o)[1])}; "
                              "every area of a city uses the same camera. Edit the issue's latitude and longitude.")
            if d["name"] != o["name"]:
                raise Refused(f"{o['city']} is already named \"{o['name']}\"; edit the issue's city name")
        if on_drawn(d, o):
            raise Refused(f"the rectangle of {key(d)} covers ground that is already drawn ({o['name']}, {o['url']})")


def check_consistent(areas):
    """Same camera and name in every area of a city, one issue per area, no two areas on the same ground."""
    first, issues = {}, {}
    drawn = load_drawn()
    for d in areas:
        check_drawn(d, drawn)
    for d in areas:
        c = first.setdefault(d["city"], d)
        if cam_of(c) != cam_of(d) or c["name"] != d["name"]:
            raise Refused(f"cities/{d['city']}: {d['area']} and {c['area']} disagree on the camera or the name")
        prev = issues.setdefault(d["issue"], d)
        if prev is not d:
            raise Refused(f"issue #{d['issue']} is used by both {key(prev)} and {key(d)}")
    for i, a in enumerate(areas):
        for b in areas[i + 1:]:
            if overlap(a, b):
                raise Refused(f"{key(a)} and {key(b)} overlap")


def key(d):
    return f"{d['city']}/{d['area']}"


# ---------------------------------------------------------------- claim issues

def parse_form(body):
    """GitHub renders an issue form as '### Label' headings, each followed by its value."""
    fields, label, buf = {}, None, []
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        if line.startswith("### "):
            if label in LABELS:
                fields[LABELS[label]] = "\n".join(buf).strip()
            label, buf = line[4:].strip(), []
        else:
            buf.append(line)
    if label in LABELS:
        fields[LABELS[label]] = "\n".join(buf).strip()
    for k, v in fields.items():
        if v == "_No response_":
            fields[k] = ""
    return fields


def parse_pilot(comments):
    """The last maintainer comment with a line '/pilot 11,2 16,5' gives the pilot blocks."""
    blocks = None
    for c in comments:
        if c.get("author_association") not in MAINTAINERS:
            continue
        found = PILOT.findall(c.get("body") or "")
        if found:
            blocks = [tuple(int(v) for v in pair.split(",")) for pair in found[-1].split()]
    return blocks


def claim(issue, comments):
    """Validate an approved claim issue. Returns the area dict; raises Refused with a reason."""
    f = parse_form(issue.get("body"))
    missing = [k for k in ("city", "name", "area", "lat", "lon", "x0", "y0", "x1", "y1", "gpu", "terms") if not f.get(k)]
    if missing:
        raise Refused(f"the form is missing: {', '.join(missing)}. Was the issue made from the claim form?")
    for k in ("city", "area"):
        if not SLUG.match(f[k]) or len(f[k]) > 40:
            raise Refused(f"`{k}` must be a slug: lowercase letters, digits and single hyphens, at most 40 characters")
    check_name(f["name"], "the city name")
    for k in ("lat", "lon"):
        if not NUMBER.match(f[k]):
            raise Refused(f"`{k}` must be a decimal number with at most 7 decimals")
    for k in ("x0", "y0", "x1", "y1"):
        if not INTEGER.match(f[k]):
            raise Refused(f"`{k}` must be a whole number")
    ticked = re.findall(r"^- \[[xX]\] ", f["terms"], re.M)
    if len(ticked) < TERMS or re.search(r"^- \[ \] ", f["terms"], re.M):
        raise Refused("every agreement box must be ticked")
    login = (issue.get("user") or {}).get("login", "")
    if not LOGIN.match(login):
        raise Refused("the issue author's login is not valid")
    number = issue.get("number")
    if not _int(number) or number < 1:
        raise Refused("the issue has no number")

    lat, lon = float(f["lat"]), float(f["lon"])
    check_camera(lat, lon, "the camera")
    rect = tuple(int(f[k]) for k in ("x0", "y0", "x1", "y1"))
    check_rect(rect, "the rectangle", min_tiles=MIN_TILES)
    blocks = parse_pilot(comments)
    if not blocks:
        raise Refused("no pilot blocks yet: a maintainer comments `/pilot X,Y X,Y ...` (top-left tile of each 3 x 3 block), then adds the label again")
    check_blocks(blocks, rect, "the pilot")

    d = {
        "schema": 1, "city": f["city"], "name": f["name"], "area": f["area"], "contributor": login,
        "issue": number, "camera": {"lat": lat, "lon": lon},
        "tiles": dict(zip(("x0", "y0", "x1", "y1"), rect)), "pilot": {"blocks": [list(b) for b in blocks]},
    }
    others = []
    for o in load_all():
        if o["city"] == d["city"] and o["area"] == d["area"]:
            if o["issue"] != number:
                raise Refused(f"{key(d)} is already claimed in #{o['issue']}; choose another area slug")
            d["state"] = o.get("state", "claimed")      # re-approving the same issue updates its file
            continue
        if o["issue"] == number:
            raise Refused(f"this issue already claimed {key(o)}")
        others.append(o)
    city = next((o for o in others if o["city"] == d["city"]), None)
    if city:
        if cam_of(city) != (lat, lon):
            raise Refused(f"{d['city']} already has its camera at {fmt_deg(cam_of(city)[0])}, {fmt_deg(cam_of(city)[1])}; "
                          "every area of a city uses the same camera. Edit the issue's latitude and longitude.")
        if city["name"] != d["name"]:
            raise Refused(f"{d['city']} is already named \"{city['name']}\"; edit the issue's city name")
    check_drawn(d, load_drawn())
    for o in others:
        if overlap(d, o):
            raise Refused(f"the rectangle overlaps {key(o)} (#{o['issue']}, {o.get('state', 'claimed')})")
    return d


def approved_comment(d):
    blocks = " ".join(f"{x},{y}" for x, y in d["pilot"]["blocks"])
    n = len(d["pilot"]["blocks"])
    return (f"Approved. The area file is `cities/{d['city']}/{d['area']}.toml`.\n\n"
            f"Pilot: {n} blocks of 3 x 3 tiles ({blocks}; top-left tile of each). Draw only these first.\n\n"
            "Next: give your coding agent the text from the contribute page (or read `AGENTS.md` yourself) "
            f"and run the pilot. `isoworld pilot cities/{d['city']}/{d['area']}.toml` posts the tiles and "
            "their scores here. We look at them and approve the full draw, or stop here.\n\n"
            "If any check fails, stop and report it in this issue. Never edit the pipeline to get past a check.")


def set_state(number, state):
    """The area claimed in this issue moves to `state`. States only move forward."""
    d = next((o for o in load_all() if o["issue"] == number), None)
    if not d:
        raise Refused(f"no area is recorded for issue #{number}: approve the claim first")
    now = d.get("state", "claimed")
    if STATES.index(state) < STATES.index(now):
        raise Refused(f"{key(d)} is already {now}")
    d["state"] = state
    return d


def state_comment(d):
    file = f"cities/{d['city']}/{d['area']}.toml"
    n = (d["tiles"]["x1"] - d["tiles"]["x0"]) * (d["tiles"]["y1"] - d["tiles"]["y0"])
    if d["state"] == "published":
        return f"{d['name']} / {d['area']} is live. Thank you."
    return (f"The pilot is approved: you can draw the whole area now ({n:,} tiles).\n\n"
            f"1. `git pull`, so that `{file}` says `state = \"pilot-approved\"`.\n"
            f"2. `isoworld run {file}`. It can be stopped and started again; it carries on where it stopped.\n"
            f"3. `isoworld preview {file}` to look at the result on your own computer.\n"
            f"4. `isoworld submit {file}` uploads the finished tiles to us.\n\n"
            "If a check fails, report it here. Never edit the pipeline to get past a check.")


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def upload_grant(event, secret, now=None):
    """A signed grant for the contributor who commented `/upload <hash>` on their claim. Returns (area, grant, expiry)."""
    comment, issue = event.get("comment") or {}, event.get("issue") or {}
    m = UPLOAD.match(comment.get("body") or "")
    if not m:
        raise Refused("the comment must be `/upload` followed by the 64-character hash that `isoworld submit` writes")
    d = next((o for o in load_all() if o["issue"] == issue.get("number")), None)
    if not d:
        raise Refused("no area is recorded for this issue")
    login = (comment.get("user") or {}).get("login", "")
    if not LOGIN.match(login) or login.lower() != d["contributor"].lower():
        raise Refused(f"only @{d['contributor']}, who claimed {key(d)}, can upload it")
    if d.get("state", "claimed") == "claimed":
        raise Refused(f"the pilot for {key(d)} is not approved yet, so there is nothing to upload")
    if not secret:
        raise Refused("uploads are not set up in this repository (no UPLOAD_SECRET)")
    exp = int(now or time.time()) + GRANT_HOURS * 3600
    payload = b64u(json.dumps({"v": 1, "city": d["city"], "area": d["area"], "issue": d["issue"], "login": d["contributor"],
                               "rect": list(rect_of(d)), "h": m[1], "exp": exp}, separators=(",", ":")).encode())
    return d, payload + "." + b64u(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()), exp


def grant_comment(d, grant, exp, h):
    until = time.strftime("%B %-d, %H:%M UTC", time.gmtime(exp))
    return (f"Upload opened for {key(d)} until {until}. `isoworld submit` picks this up by itself.\n\n"
            f"<!-- isoworld-grant {h} {grant} -->")


def refused_comment(reason):
    return (f"This claim could not be recorded: {reason}\n\n"
            "Edit the issue (or a maintainer fixes the `/pilot` comment), then a maintainer adds the "
            "`approved` label again.")


# ---------------------------------------------------------------- index.json

def build_index(areas):
    """cities/index.json: every city with its camera, every claimed rectangle and what was drawn before. Schema in SPEC.md."""
    cities = {d["city"]: {"city": d["city"], "name": d["name"], "camera": [d["camera"]["lat"], d["camera"]["lon"]],
                          "url": d["url"], "drawn": d["rects"], "areas": []} for d in load_drawn()}
    for d in sorted(areas, key=lambda d: (d["city"], d["area"])):
        c = cities.setdefault(d["city"], {"city": d["city"], "name": d["name"],
                                          "camera": [d["camera"]["lat"], d["camera"]["lon"]], "areas": []})
        c["areas"].append({"area": d["area"], "tiles": list(rect_of(d)), "state": d.get("state", "claimed"),
                           "issue": d["issue"], "contributor": d["contributor"]})
    dump = lambda v: json.dumps(v, ensure_ascii=False)             # noqa: E731
    blocks = []
    for _, c in sorted(cities.items()):                              # one line per city and per area
        head = dump({k: c[k] for k in ("city", "name", "camera", "url", "drawn") if k in c})[:-1]
        blocks.append(f'  {head}, "areas": [' + ("\n" + ",\n".join(f"   {dump(a)}" for a in c["areas"]) + "\n  " if c["areas"] else "") + "]}")
    return '{\n "schema": 1,\n "cities": [' + ("\n" + ",\n".join(blocks) + "\n " if blocks else "") + "]\n}\n"


def write_index(areas):
    CITIES.mkdir(exist_ok=True)
    (CITIES / "index.json").write_text(build_index(areas), encoding="utf-8")


# ---------------------------------------------------------------- command line

def read_json_values(path):
    """A JSON value, or several concatenated (what `gh api --paginate` prints); arrays are flattened."""
    text, dec, i, out = Path(path).read_text(encoding="utf-8"), json.JSONDecoder(), 0, []
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i == len(text):
            return out
        v, i = dec.raw_decode(text, i)
        out.extend(v if isinstance(v, list) else [v])


def rel(p):
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Isoworld area registry")
    ap.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("claim", help="turn an approved claim issue into an area file")
    c.add_argument("--issue-json", required=True)
    c.add_argument("--comments-json")
    c.add_argument("--comment-out", help="write the comment for the issue (markdown) here")
    st = sub.add_parser("state", help="move a claimed area to pilot-approved or published")
    st.add_argument("--issue", type=int, required=True)
    st.add_argument("--state", choices=STATES[1:], required=True)
    st.add_argument("--comment-out", help="write the comment for the issue (markdown) here")
    up = sub.add_parser("upload-grant", help="answer an /upload comment with a signed grant")
    up.add_argument("--event", required=True, help="the issue_comment event (GITHUB_EVENT_PATH)")
    up.add_argument("--comment-out", help="write the comment for the issue (markdown) here")
    sub.add_parser("index", help="regenerate cities/index.json")
    sub.add_parser("check", help="validate every area file and the index")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 3

    result, code = {"ok": True, "command": a.cmd}, 0
    try:
        if a.cmd == "claim":
            try:
                [issue] = read_json_values(a.issue_json)
                comments = read_json_values(a.comments_json) if a.comments_json else []
            except (OSError, ValueError) as e:
                print(f"cannot read the issue or comments: {e}", file=sys.stderr)
                return 3
            d = claim(issue, comments)
            path = write_area(d)
            write_index(load_all())
            message = approved_comment(d)
            result.update(area=key(d), file=rel(path), pilot=d["pilot"]["blocks"])
        elif a.cmd == "state":
            d = set_state(a.issue, a.state)
            path = write_area(d)
            write_index(load_all())
            message = state_comment(d)
            result.update(area=key(d), file=rel(path), state=d["state"])
        elif a.cmd == "upload-grant":
            try:
                [event] = read_json_values(a.event)
            except (OSError, ValueError) as e:
                print(f"cannot read the event: {e}", file=sys.stderr)
                return 3
            d, grant, exp = upload_grant(event, os.environ.get("UPLOAD_SECRET", ""))
            message = grant_comment(d, grant, exp, UPLOAD.match(event["comment"]["body"])[1])
            result.update(area=key(d), expires=exp)
        elif a.cmd == "index":
            areas = load_all()
            write_index(areas)
            result.update(areas=len(areas))
        else:
            areas = load_all()
            index = CITIES / "index.json"
            current = index.read_text(encoding="utf-8") if index.exists() else None
            if current != build_index(areas):
                raise Refused("cities/index.json is out of date: run tools/registry.py index")
            result.update(areas=len(areas))
        print(f"ok: {result}", file=sys.stderr)
    except Refused as e:
        result.update(ok=False, reason=str(e))
        message, code = (refused_comment(e) if a.cmd == "claim" else f"Upload not opened: {e}" if a.cmd == "upload-grant" else f"This could not be recorded: {e}"), 1
        print(f"refused: {e}", file=sys.stderr)
    if a.cmd in ("claim", "state", "upload-grant") and a.comment_out:
        Path(a.comment_out).write_text(message + "\n", encoding="utf-8")
    if a.json:
        print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
