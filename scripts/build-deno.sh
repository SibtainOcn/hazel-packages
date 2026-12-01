#!/bin/bash
# Builds Deno (V8 from source, termux's Android patches) and its dependencies as .debs with the
# termux recipe. Runs inside the termux builder container, from the termux-packages root:
#   ./scripts/run-docker.sh ./build-deno.sh <termux-arch>   (aarch64 | x86_64: Deno has no 32-bit build)
# HAZEL_JOBS caps parallel compile jobs (V8 needs about 1.5 GB per job). Output: output/<arch>/*.deb.
set -euo pipefail

arch="${1:?termux arch: aarch64 | x86_64}"
out="output/$arch"
mkdir -p "$out"
export TERMUX_PKG_MAKE_PROCESSES="${HAZEL_JOBS:-$(nproc)}"
# Deno's release profile keeps an incremental cache that alone can fill a CI disk.
export CARGO_INCREMENTAL=0

./build-package.sh -a "$arch" -o "$out" deno

# Dependencies built on the way land in output/, not in the -o folder: keep this arch's with the rest.
find output -maxdepth 1 -type f \( -name "*_${arch}.deb" -o -name "*_all.deb" \) -exec mv -t "$out/" {} +

ls -l "$out"
