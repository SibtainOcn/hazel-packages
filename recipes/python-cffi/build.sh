TERMUX_PKG_HOMEPAGE=https://cffi.readthedocs.io/
TERMUX_PKG_DESCRIPTION="C Foreign Function Interface for Python"
TERMUX_PKG_LICENSE="MIT"
TERMUX_PKG_LICENSE_FILE="LICENSE"
TERMUX_PKG_MAINTAINER="@SibtainOcn"
TERMUX_PKG_VERSION="2.1.1"
TERMUX_PKG_SRCURL=https://files.pythonhosted.org/packages/source/c/cffi/cffi-${TERMUX_PKG_VERSION}.tar.gz
TERMUX_PKG_SHA256=dd31f52ea1086513bb9df30f8fcee9b8918323ae067a3d5b78bc826a000712be
TERMUX_PKG_DEPENDS="libffi, python, python-pip"
TERMUX_PKG_PYTHON_COMMON_BUILD_DEPS="setuptools, wheel, pycparser"
TERMUX_PKG_SETUP_PYTHON=true
TERMUX_PKG_BUILD_IN_SRC=true
TERMUX_PKG_AUTO_UPDATE=false

termux_step_pre_configure() {
	LDFLAGS+=" -Wl,--no-as-needed -lpython${TERMUX_PYTHON_VERSION}"
}

termux_step_make() {
	:
}

termux_step_make_install() {
	pip install . --prefix="$TERMUX_PREFIX" -vv --no-build-isolation --no-deps
}
