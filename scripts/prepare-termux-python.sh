#!/bin/bash
# Adjusts the termux python recipe before the build (runs on the host, outside the container).
#   scripts/prepare-termux-python.sh <termux-packages dir>
set -euo pipefail
recipe="${1:?termux-packages dir}/packages/python/build.sh"

# tk is only a build dependency for tkinter, which the app cannot use. It pulls in the X11 stack,
# whose glib needs a target Python before Python itself is built.
grep -q '^TERMUX_PKG_BUILD_DEPENDS="tk"$' "$recipe" || { echo "python recipe changed: check build deps" >&2; exit 1; }
sed -i 's/^TERMUX_PKG_BUILD_DEPENDS="tk"$/TERMUX_PKG_BUILD_DEPENDS=""/' "$recipe"
