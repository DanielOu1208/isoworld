# Isoworld tool: interface spec (v0, Dec 1, 2026)

The one locked pipeline that draws any city in the Vancouver map's style. Contributors run it on their
own machine, Google key and tokens; we vet and host the result. Background and decisions:
`../iso-vancouver/PLAN-open-cities.md`. This file fixes the interfaces so parts can be built in parallel.

## Rules that every part obeys

- **No style settings.** A city or area config holds only facts about the place. Camera pitch 30°,
  heading north, orthographic, 0.16666667 m per pixel, 1024 px tiles, model, sampler settings, caption,
  water colours and gate thresholds are constants of the style pack.
- **Nothing derived from Google's 3D tiles is ever committed, uploaded or published**: renders, height
  images, shots, guides. They live only in the work folder, which is outside git. Only finished
  drawings leave the machine.
- **No absolute paths, no host names, no secrets in the repo.** Everything resolves from the repo root
  and the work folder (`ISOWORLD_HOME`, default `./work`).
- **Pass or fail on its own.** Every command prints one JSON object on stdout with `--json`, and uses
  exit codes: 0 ok, 1 a gate failed (stop and report, never patch), 2 the machine or key is not ready,
  3 bad usage or config. Human-readable progress goes to stderr.
- Python 3.12, numpy, Pillow, scipy only, unless a part states otherwise. No new heavy dependencies.

## Coordinates

One camera per city, fixed by the city's first claim: target `(lat, lon)` on the WGS84 ellipsoid.
With `E, N` the east and north offsets in metres from the target in its local tangent plane, and `z`
the height in metres along the target's vertical (ellipsoidal height at the target; elsewhere the
tangent-plane height, which falls away with Earth's curvature by about `(E² + N²) / (2 · 6371000)`):

    x = E / MPP                                   (east is right)
    y = -(N · sin 30° + z · cos 30°) / MPP        (north is up; height moves a point up the image)

`MPP = 0.16666667`. City pixel `(0, 0)` is the target at `z = 0`. Tile `(tx, ty)` covers pixels
`[tx·1024, (tx+1)·1024) × [ty·1024, (ty+1)·1024)`; indices may be negative. On flat ground one tile is
about 171 m east to west and 341 m north to south. `isoworld/frame.py` is the only implementation of
this in Python (`enu(lat0, lon0, lat, lon)`, `to_px`, `to_ground`); the web page mirrors it in
JavaScript and both are tested against `tests/projection_vectors.json`.

Heights come from the renderer's height image: `z = (R·256 + G) / 65535 · 4096 − 1024` metres, with an
all-zero pixel meaning "no geometry here" (a hole).

## Area config: `cities/<city>/<area>.toml`

    schema = 1
    city = "barcelona"            # slug: lowercase letters, digits, hyphens
    name = "Barcelona"
    area = "port"                 # slug, unique within the city
    contributor = "github-login"
    issue = 12                    # the claim issue

    [camera]                      # identical in every area of a city
    lat = 41.3870
    lon = 2.1700

    [tiles]                       # half-open rectangle of whole tiles in the city's frame
    x0 = 8
    y0 = 1
    x1 = 20
    y1 = 9

    [pilot]                       # written by the maintainers when they approve the claim
    blocks = [[11, 2], [16, 5]]   # top-left tile of each 3 x 3 pilot block, inside [tiles]

Unknown keys are an error. One optional top-level key: `state = "pilot-approved"` or `"published"`, set by
the maintainers as the area moves on; without it the area is `claimed`. `tools/registry.py` writes the
file on approval (`claim`), validates every file (`check`, in CI) and regenerates the index (`index`).
Limits: at most 2,500 tiles (a hard cap for now) and 200 tiles a side, within 300 tiles east or west, 45 north and 95 south of the camera target (the camera's depth range); 1 to 6 pilot
blocks that do not overlap. No two areas may cover the same ground, in the same city or across cities.

`cities/index.json` is generated from the toml files (never edited by hand) and is what the contribute
page reads. One line per city and per area:

    {
     "schema": 1,
     "cities": [
      {"city": "barcelona", "name": "Barcelona", "camera": [41.387, 2.17], "areas": [
       {"area": "port", "tiles": [8, 1, 20, 9], "state": "claimed", "issue": 12, "contributor": "github-login"}
      ]}
     ]
    }

A city drawn before this registry (only Vancouver) also has `url` and `drawn`, a list of rectangles taken from
`cities/<city>/drawn.json` (written by `tools/vancouver_drawn.py`). Nothing on that ground can be claimed, in the page
or in `registry.py`; the ground around it can, with the same camera. The Vancouver map's own tile grid is offset by half
a row from this one, so an area claimed beside it does not line up with its tiles and cannot be joined to it yet.

`tiles` is `[x0, y0, x1, y1]`; `state` is `claimed`, `pilot-approved` or `published`. Cities and areas are
sorted by slug.

## Commands

    isoworld doctor                 GPU or Apple Silicon memory, RAM, disk, node, browser, Google key, style pack, self-test
    isoworld setup                  build the Python env, download and verify style pack v1 into the work folder
    isoworld selftest               draw the pack's fixed picture and compare the middle tile with the pack's
                                    reference, inside bounds measured on the reference machine; `pilot` needs a pass
    isoworld preview AREA.toml      cut the finished blocks into tiles and serve a pan-and-zoom page on 127.0.0.1
    isoworld pilot AREA.toml        capture and draw only the pilot blocks, fill water, run the gates,
                                    write contact sheets and pilot.json
    isoworld run AREA.toml          the whole area; refuses until the area file says `state = "pilot-approved"`.
                                    Resumes where it stopped. Exit 1 when a block failed the gates
    isoworld submit AREA.toml       the pilot as a draft pull request; once `run` has finished, the final tiles and
                                    the receipt to the maintainers' upload service
    isoworld verify FOLDER          (maintainers) check an uploaded area, fetched with tools/intake.py: claim, pack,
                                    code commit, self-test, every tile against the receipt; writes check.json and a page
    isoworld status AREA.toml       where the area stands

## Work folder

    work/pack/                         style pack v1: model tree, verified against stylepack/v1.json
    work/<city>/config.json            the city's capture frame (private)
    work/<city>/shots/, patch/         Google renders and heights (private)
    work/<city>/<area>/blocks/<tx>_<ty>/
        render.npy   HxWx3 uint8       Google render of the canvas (private)
        height.npy   HxW  float32      metres, NaN in holes (private)
        drawn.npy    HxWx3 uint8       the model's drawing of the canvas
        final.npy    HxWx3 uint8       drawing after the water fill: what gets published
        water.npy    HxW  bool         the water mask
        meta.json                      {"origin": [px_x, px_y] of the array's top-left pixel in city pixels,
                                        "box": [x0, y0, x1, y1] the part that will be published, in city pixels}
    work/<city>/<area>/pilot/          contact sheets (drawing only) and pilot.json
    work/<city>/<area>/run/<bx>_<by>/  one block of the whole-area draw: block.json (timings), final.json (water, gates)
    work/<city>/<area>/run/run.json    the receipt: pack, code commit, machine and its self-test, gate results,
                                       and the sha256 of every final tile
    work/<city>/<area>/tiles/drawn/    the model's drawing, 1024 px PNG tiles
    work/<city>/<area>/tiles/final/    after the water fill, lossless WebP: what `submit` uploads
    work/<city>/<area>/upload/         the upload grant of this computer and the service's answer

A pilot block is a 4096 px canvas: the 3 x 3 tiles (3072 px) plus a 512 px ring that the sampler needs
as context and that is thrown away.

## Water: `isoworld/water.py` (deterministic, CPU)

    fill(drawn, render, height, origin, camera, osm, *, pack) -> (final, mask, report)

- `drawn`, `render`: HxWx3 uint8. `height`: HxW float32 metres, NaN in holes. `origin`: the array's
  top-left pixel in city pixels. `camera`: `(lat, lon)`. `osm`: water features for the canvas as
  GeoJSON (from `isoworld/osm.py`, which fetches them once per area and caches the answer in the work
  folder; no key needed). `pack`: the water constants (colours, fade widths) from the style pack.
- Water is never drawn by the model. Wherever `mask` is true, `final` is the fixed fill; elsewhere it
  equals `drawn`, except for the fixed shore fade next to the mask.
- No per-city or per-area exception files and no hand-measured levels. The sea and each river or lake
  get their level from the height data itself. Where OSM and the mesh disagree (piers, boats, beaches,
  bridges) one fixed rule decides; what it gets wrong is listed in the docs, not fixed by hand.
- Same inputs give byte-identical outputs. `report` carries the measured level of every water body,
  the share of the canvas filled, and counts for each rule that fired.

## The whole-area draw: `isoworld/run.py`

The area is cut into blocks of up to 3 x 3 tiles on a grid that starts at the area's top-left tile, and drawn row by
row. A block's canvas is the block plus the 512 px ring. Tiles of the area that are already drawn and fall in the ring
are PINNED: the sampler keeps them and may only repaint a 192 px band of them along the edge they share with the new
block, where the new drawing is cut into the old one along the least visible seam (`vendor/v2/masks.py`). Everything
else in the ring is context and is thrown away. So a block is joined to its left and upper neighbours as it is drawn.

A block is finished once its right and lower neighbours are drawn (after that nothing repaints it): its water is
filled, its tiles are judged by the gates and written to `tiles/final/`. A failed block is recorded and the draw goes
on; it stops early only when three or more blocks, and more than half of those checked, have failed. The pilot blocks
are drawn again as part of the area, so that every tile comes from the same plan.

Capture is one shot grid for the whole area, 120 shots a renderer session (one Google root request each), then one
second pass over the places that still have holes. Everything resumes: shots, drawn blocks and finished blocks on disk
are not made again. `run.json` holds no file paths and nothing of Google's.

## Gates: `isoworld/gates.py`

Per tile, from the drawing and the render (definitions as in the Nov 30 test, `score.py`): structure
match, flat-fill share, saturation ratio, near-black share. Thresholds are in the style pack and come
from accepted Vancouver tiles. The pilot's `pilot.json` lists every tile's numbers and a pass or fail.

## Front door (GitHub)

Repository `DanielOu1208/isoworld` (set once in `web/contribute/config.js` and nowhere else).

- `web/contribute/`: a static page. Plain-language steps; a map on which the contributor drags a
  rectangle that snaps to the city's tile grid and shows the tile count with a time and cost estimate;
  existing cities and claimed rectangles from `cities/index.json`; a "Claim this area" button that
  opens the pre-filled issue form; and a block of text to paste into a coding agent. The city search
  matches as you type against `places.json` (GeoNames cities of 50,000 people or more, built by
  `tools/build_places.py`), so no keystroke leaves the browser; Nominatim is asked only when the
  contributor chooses "Search every place". Fonts are served from `fonts/`, not from a font service.
- `.github/ISSUE_TEMPLATE/claim.yml`: issue form. Field ids: `city`, `name`, `area`, `lat`, `lon`,
  `x0`, `y0`, `x1`, `y1`, `gpu`, `notes`, and the agreement checkboxes (`terms`). The page pre-fills
  them through the form's URL query parameters.
- `.github/workflows/claim.yml`: when a maintainer adds the label `approved` to a claim issue (and has
  written the pilot blocks in a comment `/pilot 11,2 16,5`), it validates the fields, writes
  `cities/<city>/<area>.toml`, regenerates `cities/index.json`, commits them and comments on the issue
  with the next step. It refuses a rectangle that overlaps another claim or a camera that differs from
  the city's existing one.
  The issue author is the contributor. Only `/pilot` lines from the repository's owner, members or
  collaborators count; the last one wins. On a refusal it comments why and takes the label off, so a
  maintainer adds it again after the fix. Runs one at a time (`concurrency`).
- The same workflow, label `pilot-approved`: `tools/registry.py state` sets `state = "pilot-approved"` in the area
  file, regenerates the index and tells the contributor to draw the whole area. Only then does `isoworld run` start.
- `.github/workflows/upload.yml` and `upload/` (a Cloudflare Worker at `upload.isoworld.xyz` in front of a private R2
  bucket): how a finished area reaches us. `isoworld submit` makes a random secret and comments `/upload <sha256 of
  it>` on the claim issue. The workflow checks that the comment's author is the claim's contributor and that the
  pilot is approved, and answers with a grant: the area, its rectangle, that hash and an expiry (72 hours), signed
  with a secret that only the workflow and the Worker hold. The Worker accepts a request that carries the grant and
  the secret behind the hash. It stores only `run.json` and `tiles/<x>_<y>.webp` inside the granted rectangle, each
  with its sha256 (R2 refuses bytes that do not match) and at most 8 MB. `finish` checks every tile against
  `run.json`. No GitHub token is ever sent to the Worker, and nothing in the bucket is public.
- `.github/workflows/check.yml`: on every push and pull request, `tools/registry.py check`, pytest and
  `node --test tests/projection.test.mjs`.
- The agent text names the repository, the area file and `AGENTS.md`, and nothing else: the runbook
  lives in the repo, not on the page.
