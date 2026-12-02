# Isoworld

Draw your city as an isometric pixel-art map in the style of [isoworld.xyz](https://isoworld.xyz), on
your own machine. This repository is the one pipeline every listed city is drawn with: Google's
Photorealistic 3D Tiles are rendered from a fixed camera, then redrawn tile by tile by a fixed image
model. You bring a GPU, a Google Map Tiles key and your time; we check the result and host it.

The project is free, non-commercial and has no ads. Built with Qwen.

**Status: early.** The claim flow and the pilot (a few test blocks) work. The full draw, the receipt
and the upload are not built yet.

## How contributing works

1. **Claim an area** on the contribute page: drag a rectangle over your city. It opens a GitHub issue.
2. **We approve it** and name three or four small pilot blocks inside your area.
3. **Draw the pilot** (about 7 minutes a block) and submit it. Give [AGENTS.md](AGENTS.md) to a coding
   agent, or follow it yourself.
4. **We compare it with Vancouver** and approve the full draw, or stop there.
5. **Draw the whole area, submit it, and we publish it** on its own subdomain.

## What you need

- A 16 GB NVIDIA GPU (or a rented one), 32 GB of RAM, 60 GB of free disk, Linux.
- Your own Google Map Tiles API key. The free allowance covers a whole city.
- A GitHub account.

## Why you cannot change the look

Every map on isoworld.xyz should look like one map. So the camera, the model, its settings and prompt,
the water and the checks are fixed in a *style pack* ([stylepack/v1.json](stylepack/v1.json)), and
every run verifies its code and model against it. An area file holds only facts about the place. You
are free to fork this and draw anything you like with it; it just won't be listed here.

## Commands

    isoworld doctor     is this machine ready?
    isoworld setup      install style pack v1 (about 23 GB)
    isoworld pilot      capture and draw the pilot blocks of an area
    isoworld status     where an area stands

## Licences

- Drawings: CC BY-NC-SA 4.0.
- The model weights and our LoRA are under the Qwen Research License: non-commercial use only
  ([NOTICE.txt](NOTICE.txt), [the licence](LICENSES/Qwen-Research-License.txt)).
- Source renders come from Google's Photorealistic 3D Tiles under your own key and Google's terms.
  They are never uploaded: only the finished drawings leave your machine.
- Water outlines: © OpenStreetMap contributors (ODbL).
- `vendor/v2` and `renderer/` carry the code the Vancouver map was drawn with; the renderer bundles
  three.js and 3d-tiles-renderer (MIT, Apache-2.0).

## Known flaws (v0)

- Water: floating docks, pontoons and small boats less than about half a metre above the water are
  filled over. Fountains and small ponds are left as drawn. Rivers mapped only as lines are not filled.
- Cars and overhead wires are drawn as the render shows them; they are not cleaned yet.
- The model repaints local colour in the Vancouver palette, and sharpens detail where Google's mesh is soft.
- Two runs of the same tile differ slightly; that is the model, not an error.
