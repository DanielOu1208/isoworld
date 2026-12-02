# Isoworld

Draw your city as an isometric pixel-art map in the style of [isoworld.xyz](https://isoworld.xyz), on
your own machine. This repository is the one pipeline every listed city is drawn with: Google's
Photorealistic 3D Tiles are rendered from a fixed camera, then redrawn tile by tile by a fixed image
model. You bring a GPU, a Google Map Tiles key and your time; we check the result and host it.

The project is free, non-commercial and has no ads. Built with Qwen.

**Status: early.** Claiming, the pilot (a few test blocks), the whole-area draw and the upload work. One
area can have at most 2,500 tiles for now.

## How contributing works

1. **Claim an area** on the contribute page: drag a rectangle over your city. It opens a GitHub issue.
2. **We approve it** and name three or four small pilot blocks inside your area.
3. **Draw the pilot** (about 7 minutes a block) and submit it. Give [AGENTS.md](AGENTS.md) to a coding
   agent, or follow it yourself.
4. **We compare it with Vancouver** and approve the full draw, or stop there.
5. **Draw the whole area** (`isoworld run`; it can be stopped and started again), **look at it** on your own
   computer (`isoworld preview`) and **upload it** (`isoworld submit`). We check it and publish it on the
   city's own subdomain.

## What you need

| | Minimum | Status |
| --- | --- | --- |
| NVIDIA GPU | 16 GB of GPU memory, 16 GB of RAM, Linux | Tested: the Vancouver map was drawn this way, about 50 seconds a tile on an RTX 5070 Ti |
| AMD GPU | 16 GB of GPU memory, 16 GB of RAM, Linux with ROCm 7.2 | Not tested yet |
| Apple Silicon Mac | 24 GB of memory, other apps closed | Tested on an M4 Pro: the same drawing, but about 10 minutes a tile |
| A rented NVIDIA GPU | the same as above | Tested on an RTX 4090: about 40 seconds and one cent a tile. Steps: [docs/RENTING.md](docs/RENTING.md) |

Everyone also needs 60 GB of free disk (the model is 23 GB), `git`, `node` 20 or newer, `uv`, `gh`, a Google Map
Tiles API key (the free allowance covers a whole city) and a GitHub account. Windows may work through WSL 2 with an
NVIDIA card; nobody has tried it.

The weights, the LoRA and every setting are the same on all of them. `isoworld selftest` draws one fixed picture and
tells you whether your machine draws the style (4 minutes on an NVIDIA card, 35 on a Mac); nothing else runs
until it passes.

### How long drawing takes

| Machine | One tile | 100 tiles | 1,000 tiles |
| --- | --- | --- | --- |
| RTX 5070 Ti (16 GB) | about 50 seconds | about 1.5 hours | about 14 hours |
| RTX 4090 (24 GB, rented) | about 40 seconds | about 1 hour | about 11 hours |
| Apple M4 Pro (24 GB) | about 9 minutes | about 15 hours | about 6 days |

A Mac draws exactly the same picture, only slower: about 10 to 14 times slower than the RTX 5070 Ti in our
test. This is the hardware, not the tool. Closing every other app made it 12 % faster, and Apple's own MLX engine
runs this model at the same speed per GPU core, so there is no faster setting to find. A Mac is fine for the test
tiles and for a small area. For a whole city, rent an NVIDIA card (about $0.01 a tile) and run the same commands
there: [docs/RENTING.md](docs/RENTING.md).

## Why you cannot change the look

Every map on isoworld.xyz should look like one map. So the camera, the model, its settings and prompt,
the water and the checks are fixed in a *style pack* ([stylepack/v1.json](stylepack/v1.json)), and
every run verifies its code and model against it. The hardware is yours to choose: the pack fixes what is
drawn, and the self-test proves your machine draws it the same way. An area file holds only facts about the place. You
are free to fork this and draw anything you like with it; it just won't be listed here.

## Commands

    isoworld doctor     is this machine ready?
    isoworld setup      install style pack v1 (about 23 GB)
    isoworld selftest   does this machine draw the style? (4 to 35 minutes, no Google request)
    isoworld pilot      capture and draw the pilot blocks of an area
    isoworld run        draw the whole area, once the pilot is approved
    isoworld preview    look at your finished tiles on your own computer, before anything is uploaded
    isoworld submit     send the pilot, and later the finished area, to the maintainers
    isoworld status     where an area stands

## Licences

- Our code in this repository: MIT ([LICENSE](LICENSE)). The licence covers the code only, not the model, the
  drawings or anything of Google's.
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
- Two areas of one city drawn by different people are not stitched to each other yet: the border between them
  can show.
- The model is loaded again for every block (about a minute each), and the smaller blocks at the right and bottom
  edge of an area cost more per tile than full 3 x 3 blocks.
- The maintainers cannot recompute the gate numbers of an upload, because they need Google's render, which is
  never uploaded. They check where the tiles come from, and a person looks at the drawing.
