#!/bin/bash
# Adjusts termux recipes before a build (runs on the host, outside the container).
#   scripts/prepare-termux.sh <termux-packages dir>
set -euo pipefail
python="${1:?termux-packages dir}/packages/python"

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
