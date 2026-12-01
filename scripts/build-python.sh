#!/bin/bash
# Builds Python and its native extension packages as .debs with the termux recipes.
# Runs inside the termux builder container, from the termux-packages root:
#   ./scripts/run-docker.sh ./build-python.sh <termux-arch>
# Output: output/<termux-arch>/*.deb (packed into the app payload by pack_python.py on the host).
set -euo pipefail

arch="${1:?termux arch: aarch64 | arm | i686 | x86_64}"
out="output/$arch"
mkdir -p "$out"

extensions=(python-pycryptodomex python-brotli)
# curl_cffi ships an Android wheel for arm64 only; cffi is its native runtime.
[ "$arch" = aarch64 ] && extensions+=(python-cffi)

./build-package.sh -a "$arch" -o "$out" python
# Forced, so no extension is reused from a build against another Python.
./build-package.sh -f -a "$arch" -o "$out" "${extensions[@]}"

# Dependencies built on the way land in output/, not in the -o folder: keep this arch's with the rest.
find output -maxdepth 1 -type f \( -name "*_${arch}.deb" -o -name "*_all.deb" \) -exec mv -t "$out/" {} +

ls -l "$out"
