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
   `pilot/pilot.json`, the finished tiles and the receipt is private. Never upload, commit or paste
   anything from `work/**/capture`, `work/**/blocks` or `work/**/private`.
4. **Only the human supplies** the Google Map Tiles API key, the GitHub login, and approval for any
   spending (renting a GPU, for example). Ask for them; never invent or borrow them. Never print the key.
5. Use the commands below and nothing else. Each prints one JSON object with `--json` and exits with
   0 (ok), 1 (a gate failed), 2 (machine or key not ready) or 3 (bad usage or config).

## What the machine needs

A 16 GB NVIDIA GPU, 32 GB of RAM, 60 GB of free disk, Linux, `git`, `node` 20 or newer, `uv`, and `gh`
logged in as the contributor. A rented GPU machine works; agree the cost with the human first. Drawing
takes about 38 seconds a tile on an RTX 5070 Ti (an estimate from the Vancouver runs).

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
       uv run isoworld doctor --json        # must say "ready": true

3. **The area file.** After the maintainers approve the claim, `cities/<city>/<area>.toml` appears in
   the repository with the pilot blocks in it. `git pull` to get it. Do not write or edit it yourself.

4. **Pilot.** Draw only the pilot blocks (about 7 minutes each, 2 Google root requests):

       uv run isoworld pilot cities/<city>/<area>.toml --json

   Exit 0: look at `work/<city>/<area>/pilot/*.jpg` yourself and show them to the human, then submit:

       uv run isoworld submit cities/<city>/<area>.toml --json

   Exit 1: do not retry with changes. Submit anyway so the maintainers see the numbers, and say in the
   claim issue which blocks failed.

5. **Wait for the maintainers.** They compare the pilot with Vancouver tiles and either approve the
   full draw in the claim issue or stop it there. Do not start the full draw before that.

6. **Full draw, receipt, upload.** `isoworld run`, then `isoworld submit` again. (Not built yet in
   this version: stop after the pilot.)

## When something goes wrong

- `doctor` not ready: fix what it lists; nothing else will run until it passes.
- "differs from style pack": a pipeline file changed. Restore it with `git checkout -- <file>`.
- "GPU or RAM stayed busy" or a stop for low memory: close other programs and run the same command
  again; it resumes where it stopped.
- Holes or grey patches in a pilot sheet: Google has no 3D data there. Report it; do not hide it.
- Anything else: copy the JSON output into the claim issue.
