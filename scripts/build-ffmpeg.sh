#!/bin/bash
# Builds the full ffmpeg and its dependencies as .debs with the termux recipes.
# Runs inside the termux builder container, from the termux-packages root:
#   ./scripts/run-docker.sh ./build-ffmpeg.sh <termux-arch>
# Output: output/<termux-arch>/*.deb (packed into the app payload by pack_ffmpeg.py on the host).
set -euo pipefail

arch="${1:?termux arch: aarch64 | arm | i686 | x86_64}"
out="output/$arch"
mkdir -p "$out"

./build-package.sh -a "$arch" -o "$out" ffmpeg

# Dependencies built on the way land in output/, not in the -o folder: keep this arch's with the rest.
find output -maxdepth 1 -type f \( -name "*_${arch}.deb" -o -name "*_all.deb" \) -exec mv -t "$out/" {} +

ls -l "$out"
