#!/usr/bin/env bash
# What a fresh Ubuntu 22.04 or 24.04 machine with an NVIDIA GPU needs before `isoworld setup`: a rented GPU machine,
# for example (docs/RENTING.md). Run it from the repository folder, as root or as a user with sudo:
#
#     bash tools/bootstrap-ubuntu.sh
#
# It installs git, tmux, Node.js 22, uv, gh, the Vulkan loader and the system libraries of the capture browser, then
# the tool itself. It does not download the model (that is `isoworld setup`) and it asks for no keys.
set -euo pipefail
cd "$(dirname "$0")/.."
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
export DEBIAN_FRONTEND=noninteractive
$SUDO apt-get update -q
$SUDO apt-get install -y -q --no-install-recommends ca-certificates curl git tmux rsync gnupg libvulkan1

if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 20 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | $SUDO -E bash -
  $SUDO apt-get install -y -q nodejs
fi

if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then curl -LsSf https://astral.sh/uv/install.sh | sh; fi
export PATH="$HOME/.local/bin:$PATH"

if ! command -v gh >/dev/null; then
  $SUDO mkdir -p -m 755 /etc/apt/keyrings
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg | $SUDO tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null
  $SUDO chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" | $SUDO tee /etc/apt/sources.list.d/github-cli.list >/dev/null
  $SUDO apt-get update -q && $SUDO apt-get install -y -q gh
fi

uv sync
(cd renderer && npm ci --no-audit --no-fund && $SUDO env "PATH=$PATH" npx playwright install-deps chromium && npx playwright install chromium)

echo
echo "Done. If 'uv' is not found in a new shell, run: export PATH=\"\$HOME/.local/bin:\$PATH\""
echo "Next: put your Google key in work/.env, run 'gh auth login', then 'uv run isoworld doctor'."
