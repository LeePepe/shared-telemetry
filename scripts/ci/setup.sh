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
    for bin_dir in /opt/homebrew/bin /usr/local/bin; do
        if [ -d "$bin_dir" ]; then
            PATH="$bin_dir:$PATH"
            [ -n "${GITHUB_PATH:-}" ] && echo "$bin_dir" >> "$GITHUB_PATH"
        fi
    done
    export PATH
fi
python="${PYTHON:-}"
if [ -z "$python" ]; then
    for candidate in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            python="$candidate"
            break
        fi
    done
fi
[ -n "$python" ] || { echo "[setup] error: Python 3.10+ is required" >&2; exit 1; }

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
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
