#!/usr/bin/env bash
# Runs swift build or swift test on the root package. When LOKIKIT_CI_SPM_DIR is
# set (or VERIFY_MODE=ci), isolates SwiftPM caches and scratch artifacts under a
# job-owned directory so persistent self-hosted macOS runners keep disk bounded
# without touching shared caches.
set -euo pipefail

subcommand="${1:?usage: swift_gate.sh <build|test>}"
if [ -n "${LOKIKIT_CI_SPM_DIR:-}" ]; then
    mkdir -p "$LOKIKIT_CI_SPM_DIR/scratch" "$LOKIKIT_CI_SPM_DIR/cache" "$LOKIKIT_CI_SPM_DIR/tmp"
    export TMPDIR="$LOKIKIT_CI_SPM_DIR/tmp"
    exec swift "$subcommand" \
        --scratch-path "$LOKIKIT_CI_SPM_DIR/scratch" \
        --cache-path "$LOKIKIT_CI_SPM_DIR/cache" \
        --disable-dependency-cache
fi
if [ "${VERIFY_MODE:-}" = "ci" ]; then
    work="$(mktemp -d "${RUNNER_TEMP:-/tmp}/lokikit-swift-${subcommand}.XXXXXX")"
    trap 'rm -rf "$work"' EXIT
    mkdir -p "$work/tmp"
    TMPDIR="$work/tmp" swift "$subcommand" \
        --scratch-path "$work/scratch" \
        --cache-path "$work/cache" \
        --disable-dependency-cache
    exit 0
fi
exec swift "$subcommand"
