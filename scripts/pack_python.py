#!/usr/bin/env python3
"""Packs the Python .debs of one ABI into Hazel's Python runtime (a flat folder of lib*.so files).

Runs on the CI host with a host Python of the same x.y version, which compiles the bytecode.

Output in --out:
  jniLibs/libpython.so             the interpreter
  jniLibs/libpython3.X.so, lib*_python.so    libraries it loads
  jniLibs/libpython_stdlib.so      standard library (uncompressed zip of .pyc, read by zipimport)
  jniLibs/libpython_site.so        pure-Python packages (same format)
  jniLibs/libpy_<module>.so        native modules ("." in the module name written as "-"), loaded by
                                   the import hook in the stdlib's sitecustomize
  jniLibs/libpython_cacert.so      CA bundle (SSL_CERT_FILE, certifi.where())
  manifest.json, licenses/

Hazel runs libpython.so from the native library folder with PYTHONHOME=<that folder>,
PYTHONPATH=libpython_stdlib.so:libpython_site.so, LD_LIBRARY_PATH=<that folder>.
"""
import argparse
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import packing as pk

TAG = "python"
STDLIB_DROP = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data", "turtle.py", "__phello__",
               "curses", "dbm"}
# Extension modules for a terminal or a GUI, unusable in the app; their libraries go with them.
# _uuid is optional (uuid falls back to pure Python) and needs libuuid, which python does not depend on.
DYNLOAD_DROP = re.compile(r"^(_tkinter|_curses|_curses_panel|readline|_dbm|_gdbm|_uuid|_test\w*|_ctypes_test|_?xx\w*)\.")
SITE_DROP = re.compile(r"^(pip|setuptools|wheel|_distutils_hack)(-.*\.dist-info)?$|^distutils-precedence\.pth$")
# Android wheels per termux arch: (url, sha256). Each needs its native dependency built (see build-python.sh).
NATIVE_WHEELS = {
    "aarch64": [(
        "https://files.pythonhosted.org/packages/ea/ef/40e7c64a01d9928c16f79cf0bf7f1afc9be02f331a8a32e4617b60b815f1/"
        "curl_cffi-0.17.0-cp314-cp314-android_24_arm64_v8a.whl",
        "0d85bec9648bf7c14c3b43056ba82521740f72cd96ed7700a0e1973e7fc93f74",
    )],
}

SITECUSTOMIZE = '''"""Loads Python's native modules from the app's native library folder (libpy_<module>.so)."""
import os
import sys
from importlib.machinery import ExtensionFileLoader
from importlib.util import spec_from_file_location


class _NativeModules:
    folder = os.path.dirname(sys.executable)
    names = frozenset(f[6:-3].replace("-", ".") for f in os.listdir(folder)
                      if f.startswith("libpy_") and f.endswith(".so"))

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name not in cls.names:
            return None
        file = os.path.join(cls.folder, "libpy_" + name.replace(".", "-") + ".so")
        return spec_from_file_location(name, file, loader=ExtensionFileLoader(name, file))


sys.meta_path.append(_NativeModules)
'''

CERTIFI_CORE = '''"""certifi for Hazel: the CA bundle is a file in the app's native library folder."""
import os
import sys

_PATH = os.path.join(os.path.dirname(sys.executable), "libpython_cacert.so")


def where() -> str:
    return _PATH


def contents() -> str:
    with open(_PATH, encoding="ascii") as f:
        return f.read()
'''

CRYPTODOME_PATH = '''

def pycryptodome_filename(dir_comps, filename):
    """Hazel: native parts are libpy_Cryptodome-<dirs>-<name>.so in the app's native library folder."""
    import sys
    if dir_comps[0] != "Cryptodome":
        raise ValueError("Only available for modules under 'Cryptodome'")
    name = "-".join(list(dir_comps) + [filename.split(".")[0]])
    return os.path.join(os.path.dirname(sys.executable), "libpy_" + name + ".so")
'''


def unzip_wheel(wheel, site):
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            # <name>.data/ holds scripts and headers meant for other install folders.
            if not name.split("/", 1)[0].endswith(".data"):
                z.extract(name, site)
    return wheel.name.split("-")[0], wheel.name.split("-")[1]


def add_wheels(site, arch, wheels_file, work):
    pure = work / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--no-deps", "--only-binary=:all:",
                    "--require-hashes", "-r", str(wheels_file), "-d", str(pure)], check=True)
    versions = dict(unzip_wheel(w, site) for w in sorted(pure.glob("*.whl")))
    for url, digest in NATIVE_WHEELS.get(arch, []):
        wheel = work / url.rsplit("/", 1)[1]
        urllib.request.urlretrieve(url, wheel)
        if pk.sha256(wheel) != digest:
            pk.die(f"sha256 mismatch for {wheel.name}")
        name, version = unzip_wheel(wheel, site)
        versions[name] = version
    return versions


def point_at_libpython(site, pyver):
    """Native wheels link the libpython of the version they were built for; use ours."""
    want = f"libpython{pyver}.so"
    for so in pk.elf_files(site):
        for n in pk.needed(so):
            if n.startswith("libpython3.") and n != want:
                pk.patchelf(so, "--replace-needed", n, want)


def patch_text(path, text, append=False):
    if not path.is_file():
        pk.die(f"{path} missing: the package layout changed")
    path.write_text(path.read_text(encoding="utf-8") + text if append else text, encoding="utf-8")


def prune(usr, pydir):
    site = pydir / "site-packages"
    pk.drop_dev_files(usr)
    shutil.rmtree(usr / "etc", ignore_errors=True)
    lib = usr / "lib"
    for d in lib.iterdir():
        if d.is_dir() and not d.is_symlink() and d != pydir:
            shutil.rmtree(d)
    (lib / "libpython3.so").unlink(missing_ok=True)  # stable-ABI shim: nothing bundled links it
    for name in STDLIB_DROP:
        p = pydir / name
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    for p in (pydir / "lib-dynload").iterdir():
        if DYNLOAD_DROP.match(p.name):
            p.unlink()
    for p in list(pydir.rglob("__pycache__")):
        shutil.rmtree(p)
    for p in pydir.glob("config-3*"):
        shutil.rmtree(p)
    for p in site.iterdir():
        if SITE_DROP.match(p.name):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    # Wheels vendor their libraries in <pkg>.libs; they join the bundle's libraries.
    for d in list(site.glob("*.libs")):
        for f in d.iterdir():
            shutil.move(f, lib / f.name)
        d.rmdir()


def module_name(root, f):
    """Cryptodome/Cipher/_raw_aes.abi3.so -> Cryptodome.Cipher._raw_aes"""
    rel = f.relative_to(root)
    return ".".join([*rel.parts[:-1], rel.name.split(".")[0]])


def zip_tree(root, path, skip=()):
    """root as an uncompressed zip of sourceless .pyc (other files as they are)."""
    entries = []
    with tempfile.TemporaryDirectory() as tmp:
        pyc = Path(tmp) / "m.pyc"
        for f in sorted(root.rglob("*")):
            rel = f.relative_to(root)
            if f.is_dir() or rel.parts[0] in skip:
                continue
            if f.suffix == ".py":
                py_compile.compile(str(f), cfile=str(pyc), dfile=rel.as_posix(), doraise=True,
                                   invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                entries.append((rel.with_suffix(".pyc").as_posix(), pyc.read_bytes()))
            else:
                entries.append((rel.as_posix(), f.read_bytes()))
    pk.write_zip(entries, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, help="termux arch")
    ap.add_argument("--abi", required=True, help="Android ABI")
    ap.add_argument("--debs", required=True, type=Path)
    ap.add_argument("--wheels", type=Path, default=Path(__file__).with_name("python-wheels.txt"))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--strip", required=True)
    ap.add_argument("--readelf", required=True)
    ap.add_argument("--termux-ref", required=True)
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="hazel-python-"))
    pk.log(f"Unpacking debs for {a.arch}")
    debs = pk.latest_debs(a.debs, a.arch)
    if "python" not in debs:
        pk.die("python .deb missing")
    usr = pk.unpack_debs(debs, work / "root")
    lib = usr / "lib"

    pydirs = sorted(p for p in lib.glob("python3.*") if p.is_dir())
    if len(pydirs) != 1:
        pk.die(f"expected one lib/python3.X folder, found {[p.name for p in pydirs]}")
    pydir = pydirs[0]
    pyver = pydir.name.removeprefix("python")
    if "%d.%d" % sys.version_info[:2] != pyver:
        pk.die(f"host Python {sys.version_info[0]}.{sys.version_info[1]} cannot compile bytecode for {pyver}")
    if not pk.is_elf(usr / "bin" / f"python{pyver}"):
        pk.die(f"interpreter python{pyver} missing")
    if not list(lib.glob("libexpat.so*")):
        pk.die("libexpat missing: pyexpat (XML) would fail")

    pk.log("Adding wheels")
    site = pydir / "site-packages"
    dynload = pydir / "lib-dynload"
    site.mkdir(exist_ok=True)
    wheel_versions = add_wheels(site, a.arch, a.wheels, work)
    point_at_libpython(site, pyver)

    shutil.rmtree(a.out, ignore_errors=True)
    jni = a.out / "jniLibs"
    jni.mkdir(parents=True)
    pk.collect_licenses(usr, a.out / "licenses")
    cert = usr / "etc" / "tls" / "cert.pem"
    shutil.copyfile(cert if cert.is_file() else site / "certifi" / "cacert.pem", jni / "libpython_cacert.so")

    pk.log("Pruning")
    interpreter = jni / "libpython.so"
    shutil.copyfile(usr / "bin" / f"python{pyver}", interpreter)
    prune(usr, pydir)
    modules = list(pk.elf_files(dynload, site))
    pk.prune_unused_libs(usr, [interpreter, *modules], keep_names=[r"^libpython3\.\d+\.so$"])
    # Shipped: the stdlib + site tree (zipped below) and the libraries (moved to jniLibs).
    shipped, unused = pk.shipped_debs(debs, usr, lambda f: f.is_relative_to(pydir) or pk.is_elf(f),
                                      used=[usr / "bin" / f"python{pyver}", cert])
    pk.drop_licenses(a.out / "licenses", unused)

    pk.log("Stripping and renaming libraries")
    for f in [interpreter, *pk.elf_files(usr)]:
        pk.fix_elf(f, a.strip)
    pk.isolate_libs(lib, [interpreter, *modules], TAG)
    for f in modules:
        root = dynload if f.is_relative_to(dynload) else site
        f.rename(jni / f"libpy_{module_name(root, f).replace('.', '-')}.so")
    for f in list(lib.iterdir()):
        if pk.is_elf(f):
            f.rename(jni / f.name)

    pk.log("Adapting packages to the native library folder")
    patch_text(site / "certifi" / "core.py", CERTIFI_CORE)
    patch_text(site / "Cryptodome" / "Util" / "_file_system.py", CRYPTODOME_PATH, append=True)
    (pydir / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")

    pk.log("Compiling bytecode")
    zip_tree(pydir, jni / "libpython_stdlib.so", skip=("lib-dynload", "site-packages"))
    zip_tree(site, jni / "libpython_site.so")

    pk.log("Checking")
    pk.check_jni(jni, a.readelf)
    for f in jni.iterdir():
        f.chmod(0o755 if pk.is_elf(f) else 0o644)
    components = shipped | wheel_versions
    pk.write_manifest(a.out, jni, "hazel-python", a.abi, debs["python"][1].split("-")[0], a.termux_ref,
                      components)
    shutil.rmtree(work)


if __name__ == "__main__":
    main()
