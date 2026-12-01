#!/bin/bash
# Adjusts termux recipes before a build (runs on the host, outside the container).
#   scripts/prepare-termux.sh <termux-packages dir>
set -euo pipefail
packages="${1:?termux-packages dir}/packages"
python="$packages/python"

# Python without tkinter: the app cannot use it, and its tk dependency pulls in a GUI stack whose
# glib needs a built Python before Python itself is built (python and ffmpeg both reach it).
edit() { # <file> <sed expression> <text that must be present>
	grep -qF -- "$3" "$1" || { echo "termux recipe changed, check: $1 ($3)" >&2; exit 1; }
	sed -i "$2" "$1"
}
edit "$python/build.sh" 's/^TERMUX_PKG_BUILD_DEPENDS="tk"$/TERMUX_PKG_BUILD_DEPENDS=""/' 'TERMUX_PKG_BUILD_DEPENDS="tk"'
edit "$python/build.sh" 's/ _tkinter zlib / zlib /' ' _tkinter zlib '
# The subpackage stays (other recipes depend on its name) but no longer needs tk or the _tkinter module.
edit "$python/python-tkinter.subpackage.sh" 's/^TERMUX_SUBPKG_DEPENDS="tcl, tk"$/TERMUX_SUBPKG_DEPENDS=""/' 'TERMUX_SUBPKG_DEPENDS="tcl, tk"'
edit "$python/python-tkinter.subpackage.sh" '/lib-dynload\/_tkinter/d' 'lib-dynload/_tkinter'

# libsrt (ffmpeg): upstream moved the v1.5.7 tag to its final release commit (899348d, 2026-08-28)
# after termux pinned the earlier archive, so the GitHub tarball no longer matches termux's hash.
edit "$packages/libsrt/build.sh" 	's/^TERMUX_PKG_SHA256=fee6aee6b4933f01ba8b7e18d5d9e4896ad604053fdad2ac55df4a4f1561f30a$/TERMUX_PKG_SHA256=017cd1e437ef2073a4dd10ddf7b55e86bc3d6ebac0393d13bd22f6a57055d32b/' 	'TERMUX_PKG_SHA256=fee6aee6b4933f01ba8b7e18d5d9e4896ad604053fdad2ac55df4a4f1561f30a'
