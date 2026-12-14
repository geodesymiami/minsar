#!/usr/bin/env bash
# Create the raider conda env from tools/RAiDER (cloned by install_sweets_env.bash, see setup/isce3_repos.cfg).
set -eo pipefail

if [[ "$1" == "--help" || "$1" == "-h" ]]; then
    cat <<'EOF'
usage: install_raider_env.bash [-h]

Creates tools/miniforge3/envs/raider from tools/RAiDER/environment.yml and installs RAiDER into it.
An existing raider env is rebuilt.

options:
  -h, --help     show this help

Examples:
  ./setup/install_raider_env.bash
EOF
    exit 0
fi

if [[ $# -gt 0 ]]; then
    echo "Error: Unknown option: $1"
    echo "Use install_raider_env.bash --help for available options"
    exit 1
fi

MINSAR_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RAIDER_DIR="$MINSAR_HOME/tools/RAiDER"
ENV_NAME="raider"
ENV_PREFIX="$MINSAR_HOME/tools/miniforge3/envs/$ENV_NAME"
MAMBA="$MINSAR_HOME/tools/miniforge3/bin/mamba"

[[ -d "$RAIDER_DIR/.git" ]] || { echo "Error: $RAIDER_DIR missing; run ./setup/install_sweets_env.bash" >&2; exit 1; }
[[ -f "$RAIDER_DIR/environment.yml" ]] || { echo "Error: missing $RAIDER_DIR/environment.yml" >&2; exit 1; }

export PATH="$MINSAR_HOME/tools/miniforge3/bin:$PATH"
export MAMBA_ROOT_PREFIX="$MINSAR_HOME/tools/miniforge3"

rm -rf "$ENV_PREFIX"
"$MAMBA" env create -p "$ENV_PREFIX" -f "$RAIDER_DIR/environment.yml" --yes
# RAiDER v0.6.0 fails with pandas 3 ("assignment destination is read-only"); its environment.yml does not pin it.
"$MAMBA" install -p "$ENV_PREFIX" --yes 'pandas<3'

# setuptools_scm needs the tag; --no-deps keeps the conda-solved packages.
"$ENV_PREFIX/bin/python" -m pip install "$RAIDER_DIR" --no-deps
(cd / && "$ENV_PREFIX/bin/python" -c "import RAiDER; print('Verified RAiDER', RAiDER.__version__, 'in raider env')")

echo "Running of install_raider_env.bash DONE"
