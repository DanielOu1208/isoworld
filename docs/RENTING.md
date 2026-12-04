# Drawing on a rented GPU

If your computer has no NVIDIA card with 16 GB of memory, or it is a Mac and your area is larger than about 100
tiles, rent a machine by the hour and run the same commands there. This page is for you or for your coding agent.

We tested this on December 1, 2026 with one RTX 4090 at RunPod (Ubuntu 24.04 image, 90 GB disk, $0.89 an hour).
The whole test (setup, self-test and a 16-tile area) took 31 minutes and cost $0.46. Other providers work the same way as long as you get what the next section lists.
We have not tested them.

## What to rent

| | |
| --- | --- |
| GPU | one NVIDIA card with 16 GB of memory or more
On some headless NVIDIA boxes (seen on an RTX 3090), WebGL renders every capture shot black while the page reports
success - the pixels come out empty. If your pilot sheets are all black, export
ISOWORLD_GL_ARGS="--use-angle=swiftshader --enable-unsafe-swiftshader" before the pilot and keep it set for the
full draw - the capture browser then renders with software GL, about 5 s a shot.. An RTX 4090 (24 GB) is what we tested. |
| RAM | 16 GB or more |
| Disk | 60 GB plus about 5 MB for every tile of your area. 90 GB is enough for 2,500 tiles. |
| System | Ubuntu 22.04 or 24.04 with the NVIDIA driver already working (`nvidia-smi` prints the card). Most "PyTorch" or "CUDA" images are like this. |
| Access | SSH, as root or as a user with `sudo` |
| Billing | on-demand, by the hour. A cheaper "spot" or "interruptible" machine can be taken away at any moment; the draw resumes, but only if the disk survives. |

If the provider lets you set environment variables for the machine, set `NVIDIA_DRIVER_CAPABILITIES=all`. It lets
the capture browser use the card. We set it in our test and did not try without it.

## What it costs

Measured on the RTX 4090: about 40 seconds a tile in full 3 x 3 blocks, so about one cent a tile at $0.89 an hour
(a very small area costs more per tile: our 16-tile test came to 65 seconds a tile). Getting ready (the
steps below up to the self-test) took 7 minutes.

    cost = (tiles x 40 s / 3600 + 0.2 h) x the hourly price

| Area | Time on an RTX 4090 | At $0.89 an hour |
| --- | --- | --- |
| Pilot (3 blocks) | about 30 minutes with setup | about $0.50 |
| 500 tiles | about 6 hours | about $5 |
| 2,500 tiles | about 28 hours | about $25 |

A stopped machine still bills for its disk. Only a terminated (deleted) machine costs nothing.

**For an agent:** tell the human the estimate and agree a spending limit before you rent anything. Only the human
creates the provider account and pays. Tell them when the machine is running and when it is terminated.

## Steps

1. **Rent the machine** with your SSH public key on it, and connect:

       ssh root@<address> -p <port>

2. **Install everything** (30 seconds in our test):

       apt-get update && apt-get install -y git
       git clone https://github.com/DanielOu1208/isoworld && cd isoworld
       bash tools/bootstrap-ubuntu.sh
       export PATH="$HOME/.local/bin:$PATH"

   The script installs Node.js, `uv`, `gh`, `tmux` and the libraries of the capture browser. It asks for nothing.

3. **Log in to GitHub** on the machine. The human does this: the command prints a short code, and they type it at
   https://github.com/login/device on their own computer.

       gh auth login --hostname github.com --git-protocol https --web

4. **Put the Google key on the machine.** The human pastes it; an agent never prints it.

       mkdir -p work && nano work/.env        # one line: GOOGLE_MAPS_API_KEY=...
       chmod 600 work/.env

   The key stays on the rented machine until the machine is terminated. In Google Cloud, restrict the key to the
   Map Tiles API, so that it is useless for anything else.

5. **Work inside `tmux`**, so that the draw keeps running when your connection drops:

       tmux new -s isoworld          # later: tmux attach -t isoworld

6. **Set up and test the machine** (2 minutes of downloads and a 4-minute self-test in our test):

       uv run isoworld doctor --json
       uv run isoworld setup --json
       uv run isoworld selftest --json      # must say "passed": true
       uv run isoworld doctor --json        # must say "ready": true

   In `doctor`, the `browser` line should name your NVIDIA card. If it says "software rendering", the capture still
   works but each shot takes much longer; set `NVIDIA_DRIVER_CAPABILITIES=all` on the machine and start it again.

7. **Draw**, exactly as in [AGENTS.md](../AGENTS.md): the pilot first (`isoworld pilot`, `isoworld submit`), and
   after the maintainers approve it, `git pull`, then the whole area (`isoworld run`, `isoworld submit`).
   If you wait for the pilot approval, terminate the machine and rent a new one later: waiting costs money, and the
   pilot does not need to be on the same machine as the full draw.

8. **Look before you upload** (optional). The preview is served to the rented machine only, so open a tunnel from
   your own computer and visit http://127.0.0.1:8765/ there:

       uv run isoworld preview cities/<city>/<area>.toml          # on the rented machine
       ssh -N -L 8765:127.0.0.1:8765 root@<address> -p <port>     # on your own computer

9. **Terminate the machine** once `isoworld submit` has said the area is uploaded. Terminating deletes the disk,
   the Google key and Google's renders with it. Check the provider's billing page afterwards.

## If something goes wrong

- The machine was taken away or the draw was interrupted: run the same `isoworld run` command again. It carries on
  where it stopped, as long as the `work/` folder is still there.
- The self-test fails: stop and report the JSON in your claim issue. Do not install other packages to make it pass.
- `doctor` says the browser cannot start: run `bash tools/bootstrap-ubuntu.sh` again and read its last lines.
