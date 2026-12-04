# Runbook for drawing an area (for a coding agent, or a person at a terminal)

You are helping someone draw part of a city for isoworld.xyz with the one locked pipeline in this
repository. They run it on their own machine, with their own Google key, and pay for their own compute.
The maintainers check every submission and host the tiles.

## Rules

1. **Never edit the pipeline to get past a check.** If a command exits with code 1 (a gate failed) or
   refuses to run, stop and report it in the claim issue with the command's JSON output. A modified
   pipeline cannot be listed: every run checks its own code and model against the style pack.
2. **There are no style settings.** Do not look for flags that change the look, the model, the prompt,
   the camera or the colours. There are none, on purpose.
3. **Google's renders never leave the machine.** Everything under `work/` except `pilot/*.jpg`,
   `pilot/pilot.json`, the finished tiles (`tiles/final/`) and the receipt (`run/run.json`) is private. Never upload, commit or paste
   anything from `work/**/capture`, `work/**/blocks` or `work/**/private`.
4. **Only the human supplies** the Google Map Tiles API key, the GitHub login, and approval for any
   spending (renting a GPU, for example). Ask for them; never invent or borrow them. Never print the key.
5. Use the commands below and nothing else. Each prints one JSON object with `--json` and exits with
   0 (ok), 1 (a gate failed), 2 (machine or key not ready) or 3 (bad usage or config).

## What the machine needs

One of: an NVIDIA GPU with 16 GB (tested; Linux)
   On headless NVIDIA boxes, WebGL can render every capture shot black (the page reports success and the tiles load,
   but the pixels come out empty). If your pilot sheets are all black, export
   ISOWORLD_GL_ARGS="--use-angle=swiftshader --enable-unsafe-swiftshader" before the pilot and keep it set for the
   full draw - the capture browser then renders with software GL. Full-content shots come out at about 5 s each., an AMD GPU with 16 GB (Linux with ROCm 7.2; not tested
yet), or an Apple Silicon Mac with 24 GB of memory (tested on an M4 Pro: the same drawing, but about 10
minutes a tile, so only for small areas; close other apps first). With a GPU, 16 GB of RAM as well.
On a Mac, tell the human the drawing time for their area before you start (tiles x 9 minutes) and that this
is a hardware limit: nothing in the tool makes it faster. Above about 100 tiles, suggest a rented NVIDIA card.
Also 60 GB of free disk, `git`, `node` 20 or newer, `uv`, and `gh` logged in as the contributor. A rented
NVIDIA machine works: follow `docs/RENTING.md`, and agree the cost with the human first. Drawing takes about 50 seconds a tile on an
RTX 5070 Ti (measured on a 77-tile area). The tool picks the right packages for the machine;
never install a different PyTorch by hand.

## Steps

1. **Install.**

       git clone https://github.com/DanielOu1208/isoworld && cd isoworld
       uv sync
       uv run isoworld doctor --json

   `doctor` lists what is missing and how to fix each item. For the key: the human creates a Google
   Cloud project, enables the Map Tiles API and makes a key; put it in `work/.env` as
   `GOOGLE_MAPS_API_KEY=...`. Google's free allowance (1,000 root requests a month) covers a whole
   city; the tool counts requests and stops at 100 a month unless told otherwise.

2. **Set up the style pack** (about 23 GB of downloads, once):

       uv run isoworld setup --json
       uv run isoworld selftest --json      # draws one fixed picture; must say "passed": true
       uv run isoworld doctor --json        # must say "ready": true

   If the self-test fails, stop: this machine does not draw the style. Post the JSON in the claim issue
   (on AMD and Apple hardware this is new ground, and the numbers help). Do not change packages or
   settings to make it pass.

3. **The area file.** After the maintainers approve the claim, `cities/<city>/<area>.toml` appears in
   the repository with the pilot blocks in it. `git pull` to get it. Do not write or edit it yourself.

4. **Pilot.** Draw only the pilot blocks (about 7 minutes each, 2 Google root requests):

       uv run isoworld pilot cities/<city>/<area>.toml --json

   Exit 0: look at `work/<city>/<area>/pilot/*.jpg` yourself and show them to the human. To let them pan
   and zoom the tiles in a browser, run `uv run isoworld preview cities/<city>/<area>.toml` (it serves
   only to this computer and uploads nothing; `--no-serve` just writes the page). Then submit:

       uv run isoworld submit cities/<city>/<area>.toml --json

   Exit 1: do not retry with changes. Submit anyway so the maintainers see the numbers, and say in the
   claim issue which blocks failed.

5. **Wait for the maintainers.** They compare the pilot with Vancouver tiles and either approve the
   full draw in the claim issue or stop it there. Do not start the full draw before that: `isoworld run`
   refuses until the area file says `state = "pilot-approved"` (`git pull` after the approval).

6. **Draw the whole area.** Tell the human how long it will take before you start: tiles x 50 seconds on
   an RTX 5070 Ti, tiles x 9 minutes on a Mac. Run it where it survives a closed terminal (`tmux`, for
   example):

       uv run isoworld run cities/<city>/<area>.toml --json

   It captures the area (about 5 seconds a shot), then draws it in blocks of 3 x 3 tiles, each joined to
   the blocks already drawn. It can be stopped at any time; the same command carries on where it stopped
   and repeats nothing. `uv run isoworld status cities/<city>/<area>.toml --json` shows the progress.
   Exit 0: every tile passed. Exit 1: some tiles failed the checks; do not redraw or edit them. Either way
   the tiles are in `work/<city>/<area>/tiles/final/`.

7. **Look, then upload.** `uv run isoworld preview cities/<city>/<area>.toml` shows the whole area on
   this computer. Then:

       uv run isoworld submit cities/<city>/<area>.toml --json

   It comments `/upload ...` on the claim issue as the contributor, waits about a minute for the answer,
   uploads the final tiles and the receipt, and notes the result on the issue. Only the finished tiles
   and `run.json` leave the machine. Running it again sends only what is missing. If the checks failed,
   submit anyway and say so in the issue; the maintainers decide.

8. **Wait again.** The maintainers check the upload and publish the area. Nothing more to do.

## When something goes wrong

- `doctor` not ready: fix what it lists; nothing else will run until it passes.
- An error naming an unsupported operation or data type on AMD or Apple hardware: report it in the claim
  issue with the last lines of `draw.log`. Do not patch the sampler.
- "differs from style pack": a pipeline file changed. Restore it with `git checkout -- <file>`.
- "GPU or RAM stayed busy" or a stop for low memory: close other programs and run the same command
  again; it resumes where it stopped.
- Holes or grey patches in a pilot sheet, or buildings that lie flat on the ground like a satellite photo: Google has
  no 3D buildings there. Stop and report it; do not hide it.
- Anything else: copy the JSON output into the claim issue.
