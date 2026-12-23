#!/usr/bin/env bash
# Toolchain setup for scripts/verify, used by CI before every lane and once per
# local clone. Creates .venv (gitignored) with the Python SDK dev extra and the
# project-analyzer requirements; in GitHub Actions it also puts .venv on PATH,
# avoids pip download cache growth on persistent self-hosted runners, and
# selects the newest installed Xcode on macOS runners via DEVELOPER_DIR without
# requiring sudo.
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
cd "$root"
if [ "$(uname -s)" = "Darwin" ]; then
    # Prepend standard macOS toolchain dirs; in GitHub Actions emit /usr/local/bin
    # before /opt/homebrew/bin so the later GITHUB_PATH entry wins precedence.
    for bin_dir in /usr/local/bin /opt/homebrew/bin; do
        if [ -d "$bin_dir" ]; then
            PATH="$bin_dir:$PATH"
            [ -n "${GITHUB_PATH:-}" ] && echo "$bin_dir" >> "$GITHUB_PATH"
        fi
    done
    export PATH
fi
python="${PYTHON:-}"
if [ -n "$python" ]; then
    command -v "$python" >/dev/null 2>&1 || { echo "[setup] error: PYTHON=$python not found" >&2; exit 1; }
    "$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null \
        || { echo "[setup] error: PYTHON=$python must be Python 3.10+" >&2; exit 1; }
else
    for candidate in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            python="$candidate"
            break
        fi
    done
    [ -n "$python" ] || { echo "[setup] error: Python 3.10+ is required" >&2; exit 1; }
fi

target_exe="$("$python" -c 'import os, sys; print(os.path.realpath(sys.executable))')"
venv_exe="$(.venv/bin/python -c 'import os, sys; print(os.path.realpath(sys.executable))' 2>/dev/null || true)"
if [ ! -x .venv/bin/python ] || [ "$venv_exe" != "$target_exe" ]; then
    rm -rf .venv
    "$python" -m venv .venv
fi
pip_args=(--quiet)
if [ -n "${GITHUB_PATH:-}" ]; then
    pip_args+=(--no-cache-dir)
fi
.venv/bin/python -m pip install "${pip_args[@]}" --upgrade pip
.venv/bin/python -m pip install "${pip_args[@]}" -e 'sdks/python[dev]' -r agents/project-analyzer/requirements.txt

if [ -n "${GITHUB_PATH:-}" ]; then
    echo "$root/.venv/bin" >> "$GITHUB_PATH"
    if [ "$(uname -s)" = "Darwin" ]; then
        rm -rf "$root/.build"
        latest="$(ls -d /Applications/Xcode_*.app 2>/dev/null | sort -V | tail -1 || true)"
        if [ -z "$latest" ] && [ -d /Applications/Xcode.app ]; then
            latest=/Applications/Xcode.app
        fi
        if [ -n "$latest" ] && [ -d "$latest/Contents/Developer" ]; then
            export DEVELOPER_DIR="$latest/Contents/Developer"
            [ -n "${GITHUB_ENV:-}" ] && echo "DEVELOPER_DIR=$DEVELOPER_DIR" >> "$GITHUB_ENV"
        fi
        swift --version
    fi
fi
echo "[setup] ok: $(.venv/bin/python --version)"
