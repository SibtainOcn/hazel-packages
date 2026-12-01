#!/usr/bin/env python3
"""Packs the Python .debs of one ABI into Hazel's Python payload.

Runs on the CI host with a host Python of the same x.y version, which compiles the bytecode.

Output in --out:
  libpython.so   the interpreter (jniLibs; executed from the app's native library folder)
  python.zip     payload Hazel unpacks into packages/python: usr/lib (libraries, stdlib zip,
                 lib-dynload, site-packages) and usr/etc/tls/cert.pem
  manifest.json  versions, sha256 of each file, bundled components
  licenses/      license files of every bundled component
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
DYNLOAD_DROP = re.compile(r"^(_tkinter|_curses|_curses_panel|readline|_dbm|_gdbm|_uuid)\.")
SITE_DROP = re.compile(r"^(pip|setuptools|wheel|_distutils_hack)(-.*\.dist-info)?$|^distutils-precedence\.pth$")
# OpenSSL loads these by path.
KEEP_LIB_DIRS = {"ossl-modules", "engines-3"}
# Android wheels per termux arch: (url, sha256). Each needs its native dependency built (see build-python.sh).
NATIVE_WHEELS = {
    "aarch64": [(
        "https://files.pythonhosted.org/packages/ea/ef/40e7c64a01d9928c16f79cf0bf7f1afc9be02f331a8a32e4617b60b815f1/"
        "curl_cffi-0.17.0-cp314-cp314-android_24_arm64_v8a.whl",
        "0d85bec9648bf7c14c3b43056ba82521740f72cd96ed7700a0e1973e7fc93f74",
    )],
}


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


def prune(usr, pydir):
    site = pydir / "site-packages"
    cert = usr / "etc" / "tls" / "cert.pem"
    cert_data = cert.read_bytes() if cert.is_file() else (site / "certifi" / "cacert.pem").read_bytes()
    pk.drop_dev_files(usr)
    for d in (usr / "lib").iterdir():
        if d.is_dir() and not d.is_symlink() and d != pydir and d.name not in KEEP_LIB_DIRS:
            shutil.rmtree(d)
    for name in STDLIB_DROP:
        p = pydir / name
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
    for p in pydir.glob("config-3*"):
        shutil.rmtree(p)
    for p in (pydir / "lib-dynload").iterdir():
        if DYNLOAD_DROP.match(p.name):
            p.unlink()
    for p in list(pydir.rglob("__pycache__")):
        shutil.rmtree(p)
    for p in site.iterdir():
        if SITE_DROP.match(p.name):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    # etc keeps only the CA bundle Hazel points SSL_CERT_FILE at, as a real file.
    shutil.rmtree(usr / "etc", ignore_errors=True)
    cert.parent.mkdir(parents=True)
    cert.write_bytes(cert_data)


def compile_site(site):
    subprocess.run([sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    str(site)], check=True)


def zip_stdlib(pydir, zip_path):
    """Pure stdlib as sourceless .pyc in pythonXY.zip; lib-dynload and site-packages stay files."""
    entries = [(f, f.relative_to(pydir)) for f in sorted(pydir.rglob("*"))
               if not f.is_dir() and f.relative_to(pydir).parts[0] not in ("lib-dynload", "site-packages")]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z, \
            tempfile.TemporaryDirectory() as tmp:
        pyc = Path(tmp) / "m.pyc"
        for f, rel in entries:
            if f.suffix == ".py":
                py_compile.compile(str(f), cfile=str(pyc), dfile=rel.as_posix(), doraise=True,
                                   invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                data, arc = pyc.read_bytes(), rel.with_suffix(".pyc").as_posix()
            else:
                data, arc = f.read_bytes(), rel.as_posix()
            z.writestr(zipfile.ZipInfo(arc, pk.FIXED_TIME), data)
    for f, _ in entries:
        f.unlink()
    for d in sorted((p for p in pydir.rglob("*") if p.is_dir()), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()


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

    pydirs = sorted(p for p in (usr / "lib").glob("python3.*") if p.is_dir())
    if len(pydirs) != 1:
        pk.die(f"expected one lib/python3.X folder, found {[p.name for p in pydirs]}")
    pydir = pydirs[0]
    pyver = pydir.name.removeprefix("python")
    if "%d.%d" % sys.version_info[:2] != pyver:
        pk.die(f"host Python {sys.version_info[0]}.{sys.version_info[1]} cannot compile bytecode for {pyver}")
    if not pk.is_elf(usr / "bin" / f"python{pyver}"):
        pk.die(f"interpreter python{pyver} missing")
    if not list((usr / "lib").glob("libexpat.so*")):
        pk.die("libexpat missing: pyexpat (XML) would fail")

    pk.log("Adding wheels")
    site = pydir / "site-packages"
    site.mkdir(exist_ok=True)
    wheel_versions = add_wheels(site, a.arch, a.wheels, work)
    point_at_libpython(site, pyver)

    shutil.rmtree(a.out, ignore_errors=True)
    a.out.mkdir(parents=True)
    pk.collect_licenses(usr, a.out / "licenses")

    pk.log("Pruning")
    interpreter = a.out / "libpython.so"
    shutil.copyfile(usr / "bin" / f"python{pyver}", interpreter)
    prune(usr, pydir)
    roots = [interpreter, *pk.elf_files(pydir / "lib-dynload", site)]
    roots += [f for d in KEEP_LIB_DIRS for f in pk.elf_files(usr / "lib" / d)]
    pk.prune_unused_libs(usr, roots, keep_names=[r"^libpython3"])

    pk.log("Stripping, renaming and checking libraries")
    for f in [interpreter, *pk.elf_files(usr)]:
        pk.fix_elf(f, a.strip)
    pk.isolate_libs(usr, [interpreter], TAG)
    pk.check_bundle(usr, [interpreter], a.readelf)
    interpreter.chmod(0o755)

    pk.log("Compiling bytecode")
    compile_site(site)
    zip_stdlib(pydir, usr / "lib" / f"python{pyver.replace('.', '')}.zip")

    pk.log("Writing payload")
    payload = a.out / "python.zip"
    pk.zip_payload(usr.parent, payload)
    components = {k: v for k, (_, v) in sorted(debs.items())} | wheel_versions
    pk.write_manifest(a.out, "hazel-python", a.abi, debs["python"][1].split("-")[0], a.termux_ref,
                      [interpreter, payload], components)
    shutil.rmtree(work)


if __name__ == "__main__":
    main()
