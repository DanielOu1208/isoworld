# For the maintainers: from a claim to a live city

Every step that changes what the public sees is done by a person, on purpose. Nothing below publishes by itself.

## 1. A claim arrives (an issue with the label `claim`)

First check that the buildings in the rectangle are in 3D: open `https://earth.google.com/web/search/LAT,LON` for a few
points of it and press "3D". The workflow does not check this, and flat satellite imagery cannot be drawn (the first
claim for Kyiv, #3, had to be turned down for it).

Look at the rectangle on the contribute page (the issue links to it). If it is fine:

1. Comment the pilot blocks: `/pilot 11,2 16,5` (the top-left tile of each 3 x 3 block; 1 to 6 blocks, inside the
   rectangle). Pick blocks that show different things: dense buildings, trees, water or a shore.
2. Add the label `approved`.

The workflow writes `cities/<city>/<area>.toml`, updates `cities/index.json` and tells the contributor what to do.
If it refuses (overlap, wrong camera, too large), it says why on the issue and takes the label off.

## 2. The pilot arrives (a draft pull request titled "Pilot: ...")

The pull request shows each block's drawing and numbers. Compare the drawings with Vancouver tiles of similar
ground. Then, on the claim issue:

- good: add the label `pilot-approved`. The area file gets `state = "pilot-approved"`, and only then does
  `isoworld run` work for the contributor. Close the pull request (it is never merged).
- not good: say why on the issue and close the pull request.

## 3. The area arrives (the contributor's comment "The area is uploaded: ...")

    uv run python tools/intake.py list
    uv run python tools/intake.py fetch <city>/<area>
    uv run isoworld verify work/intake/<city>/<area> --serve

`verify` checks the claim, the style pack, the code commit, the machine's self-test and every tile against the
receipt, and writes `check.json`. Exit 0 means all of that is in order. Then look at the page it serves
(http://127.0.0.1:8765/): the drawing itself is judged by a person. Tiles that failed the contributor's gates are
listed under `warnings`; look at those first.

`tools/intake.py` needs `ISOWORLD_ADMIN_SECRET` in `work/.env` (see `upload/README.md`).

## 4. Publish

    uv run python tools/publish.py build <city>

This builds `work/site/<city>/` (the viewer and the tiles at several sizes) from every area of the city whose check
passed, a published-drawing thumbnail at `directory.webp`, and `work/site/<city>.wrangler.jsonc`.
The shared city header links to the world map and the contribution page.
Try it locally (`python3 -m http.server --directory work/site/<city>`). Publishing a city needs Daniel's approval of
that build; then deploy it as a Worker with static files, which also creates the hostname `<city>.isoworld.xyz`:

    npx -y wrangler@4.151.3 deploy --config work/site/<city>.wrangler.jsonc

To take it offline: `npx -y wrangler@4.151.3 delete --config work/site/<city>.wrangler.jsonc`.

Then mark the area live and push:

    uv run python tools/registry.py state --issue <N> --state published
    git add cities && git commit -m "Published: <city>/<area>" && git push

The world directory reads the same public registry with a three-minute cache. Confirm the viewer and its thumbnail work
before marking an area published. Its pin, map listing and artist credit then appear automatically. An approved pilot
appears under In progress until its city publishes. Vancouver is the legacy entry with a drawn footprint.

Afterwards delete the area's objects from the `isoworld-incoming` bucket.

## Declining or removing an area

Say why on the claim issue and close it. To free the ground for someone else, delete the area's toml file, run
`tools/registry.py index` and push. To take a published area down, rebuild the city without it (move its folder
out of `work/intake/<city>/`) and deploy again.

## When the Vancouver map grows

Its drawn tiles are reserved in `cities/vancouver/drawn.json`. Regenerate it from the tile lists of the live build
(`tools/vancouver_drawn.py`, then `tools/registry.py index`) and push. Until then the new ground looks free.

## The contribute page

`web/contribute/` is live at https://contribute.isoworld.xyz (Worker `isoworld-contribute-site`, static files only; its
wrangler config sits beside the deploy folders). The same files are on the Pages project `isoworld-contribute`, whose
`test` branch is for previews and whose main branch is the older address: deploy a new version to both. The page reads the claims from `cities/index.json`
on the main branch, so a new claim shows up by itself a few minutes after it is approved. Only changes to the page
need a new deploy, and Daniel approves each one. The deploy folder adds a `_headers` file (noindex).

## City interface and world directory

Edit `web/shared/city-header.html` and `web/shared/city.css` for shared controls and navigation. Standard city builds
embed them. For an existing frozen deployment, `python tools/city_shell.py city BASE NEW_OVERLAY` renders its current
published metadata through the latest template. Use `vancouver` for its WebGL and classic viewers. Apply the resulting
HTML to a fresh copy of the production build, replacing files atomically if assets share inodes. Keep Vancouver's
existing release checks. The overlay command expects a pre-directory Vancouver base or one carrying the shared shell.

The homepage Worker is `web/world/worker.mjs`. The directory stays usable as HTML while the optional globe loads.
It uses the latest registry, with a copy packaged at deploy time for outages. City URLs follow the project subdomain
convention. Country names use the contributor gazetteer. The first three thumbnails of published drawings are local to the directory; subsequent cities use the thumbnail that `publish.py` writes beside their viewer.
The globe uses Natural Earth’s public-domain 1:50m land, boundaries and lake polygons. The local d3-geo and TopoJSON bundle clips those shapes at the horizon.

Deploy city shells first, then the directory Worker. Save the existing apex redirect and domain configuration first.
After exact-build approval, bind the Worker to the apex and disable the old catch-all redirect. Verify the bare domain,
an old camera hash, a viewer query and the classic path. To roll back, restore the old apex redirect and the previous
city deployments. Test the production bundle without publishing using `wrangler deploy --dry-run --config web/world/wrangler.jsonc`.
