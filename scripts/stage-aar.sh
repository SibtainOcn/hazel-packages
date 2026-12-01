#!/bin/bash
# Puts one runtime's CI outputs where its Gradle module packs them into the AAR.
#   scripts/stage-aar.sh <package> <dir with one folder per ABI, each holding jniLibs/, manifest.json, licenses/> [ABIs]
# ABIs defaults to all four; Deno passes its two 64-bit ones.
# Result: <package>/src/main/jniLibs/<abi>/*.so and
#         <package>/src/main/assets/hazel-runtimes/<package>/{<abi>.json, licenses/}
set -euo pipefail
pkg="${1:?package: python | ffmpeg | quickjs}"
from="${2:?artifacts dir}"
abis="${3:-arm64-v8a armeabi-v7a x86 x86_64}"
main="$(dirname "$0")/../$pkg/src/main"
assets="$main/assets/hazel-runtimes/$pkg"

rm -rf "$main/jniLibs" "$main/assets"
mkdir -p "$main/jniLibs" "$assets/licenses"
for abi in $abis; do
  [ -d "$from/$abi/jniLibs" ] || { echo "$pkg: $abi missing in $from" >&2; exit 1; }
  cp -r "$from/$abi/jniLibs" "$main/jniLibs/$abi"
  cp "$from/$abi/manifest.json" "$assets/$abi.json"
  # Licenses are the same across ABIs except for ABI-only components (curl_cffi on arm64): merge them.
  cp -rn "$from/$abi/licenses/." "$assets/licenses/"
done
du -sh "$main/jniLibs"/*
