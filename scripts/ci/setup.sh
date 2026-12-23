#!/usr/bin/env bash
# Toolchain setup for scripts/verify, used by CI before every lane and once per
# local clone. Creates .venv (gitignored) with the Python SDK dev extra and the
# project-analyzer requirements; in GitHub Actions it also puts .venv on PATH,
# avoids pip download cache growth on persistent self-hosted runners, and
# selects the newest installed Xcode on hosted macOS runners without failing
# when non-interactive sudo is unavailable.
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
cd "$root"
python="${PYTHON:-python3}"

if [ ! -x .venv/bin/python ]; then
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
        current_dev_dir="$(xcode-select -p 2>/dev/null || true)"
        if [ -n "$latest" ] && [ "$current_dev_dir" != "$latest/Contents/Developer" ] && sudo -n true 2>/dev/null; then
            sudo -n xcode-select -s "$latest"
        fi
        swift --version
    fi
fi
echo "[setup] ok: $(.venv/bin/python --version)"
