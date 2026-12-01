#!/usr/bin/env python3
"""Packs the Python .debs of one ABI into Hazel's runtime payload.

Runs on the CI host (not in the termux container) with a host Python of the same x.y version,
which compiles the bytecode. Needs dpkg-deb, patchelf and the NDK's llvm-strip / llvm-readelf.

Output in --out:
  libpython.so   the interpreter (goes to jniLibs, executed from the native library dir)
  python.zip     payload unpacked by Hazel into packages/python: usr/lib (libraries, stdlib zip,
                 lib-dynload, site-packages) and usr/etc/tls/cert.pem
  manifest.json  versions, sha256 of each file, component list
  licenses/      license files of every bundled component
"""
import argparse
import hashlib
import json
import os
import py_compile
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

TERMUX_ROOT = "data/data/com.termux/files"
TERMUX_PREFIX = "/" + TERMUX_ROOT
PAGE_SIZE = 16384
# Provided by Android itself; never bundled.
SYSTEM_LIBS = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libandroid.so", "libz.so"}
# usr/lib subfolders kept besides the python3.X folder (OpenSSL loads these by path).
KEEP_LIB_DIRS = {"ossl-modules", "engines-3"}
STDLIB_DROP = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data", "turtle.py", "__phello__",
               "curses", "dbm"}
# Extension modules for a terminal or a GUI, unusable in the app; their libraries go with them.
# _uuid is optional (uuid falls back to pure Python) and needs libuuid, which python does not depend on.
DYNLOAD_DROP = re.compile(r"^(_tkinter|_curses|_curses_panel|readline|_dbm|_gdbm|_uuid)\.")
SITE_DROP = re.compile(r"^(pip|setuptools|wheel|_distutils_hack)(-.*\.dist-info)?$|^distutils-precedence\.pth$")
# Android wheels per termux arch: (url, sha256). Each needs a matching native dependency deb.
NATIVE_WHEELS = {
    "aarch64": [(
        "https://files.pythonhosted.org/packages/ea/ef/40e7c64a01d9928c16f79cf0bf7f1afc9be02f331a8a32e4617b60b815f1/"
        "curl_cffi-0.17.0-cp314-cp314-android_24_arm64_v8a.whl",
        "0d85bec9648bf7c14c3b43056ba82521740f72cd96ed7700a0e1973e7fc93f74",
    )],
}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def log(msg):
    print(f"==> {msg}", flush=True)


def die(msg):
    sys.exit(f"ERROR: {msg}")


def run(*cmd, check=True):
    return subprocess.run(cmd, check=check, capture_output=True, text=True).stdout


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def is_elf(path):
    if path.is_symlink() or not path.is_file():
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"\x7fELF"


def needed(path):
    return [n for n in run("patchelf", "--print-needed", str(path), check=False).split() if n]


# ---------------------------------------------------------------- debs

def latest_debs(deb_dir, arch):
    best = {}
    for deb in sorted(deb_dir.glob(f"*_{arch}.deb")) + sorted(deb_dir.glob("*_all.deb")):
        pkg = run("dpkg-deb", "-f", str(deb), "Package").strip()
        ver = run("dpkg-deb", "-f", str(deb), "Version").strip()
        if pkg.endswith("-static"):
            continue
        old = best.get(pkg)
        if old is None or subprocess.run(["dpkg", "--compare-versions", ver, "gt", old[1]]).returncode == 0:
            best[pkg] = (deb, ver)
    return best


def unpack_debs(debs, root):
    for pkg, (deb, ver) in sorted(debs.items()):
        print(f"    unpack {pkg} {ver}")
        subprocess.run(["dpkg-deb", "-x", str(deb), str(root)], check=True)


# ---------------------------------------------------------------- site-packages

def unzip_wheel(wheel, site):
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            # .data/ holds scripts and headers meant for other install folders.
            if name.split("/", 1)[0].endswith(".data"):
                continue
            z.extract(name, site)


def add_wheels(site, arch, wheels_file, work):
    pure = work / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--no-deps", "--only-binary=:all:",
                    "--require-hashes", "-r", str(wheels_file), "-d", str(pure)], check=True)
    versions = {}
    for wheel in sorted(pure.glob("*.whl")):
        unzip_wheel(wheel, site)
        versions[wheel.name.split("-")[0]] = wheel.name.split("-")[1]
    for url, digest in NATIVE_WHEELS.get(arch, []):
        wheel = work / url.rsplit("/", 1)[1]
        urllib.request.urlretrieve(url, wheel)
        if sha256(wheel) != digest:
            die(f"sha256 mismatch for {wheel.name}")
        unzip_wheel(wheel, site)
        versions[wheel.name.split("-")[0]] = wheel.name.split("-")[1]
    return versions


def point_at_libpython(site, pyver):
    """Native wheels link the libpython of the version they were built for; use ours."""
    want = f"libpython{pyver}.so"
    for so in site.rglob("*.so"):
        if not is_elf(so):
            continue
        for n in needed(so):
            if n.startswith("libpython3.") and n != want:
                subprocess.run(["patchelf", "--page-size", str(PAGE_SIZE), "--replace-needed", n, want, str(so)], check=True)


# ---------------------------------------------------------------- pruning

def prune(usr, pydir):
    for sub in ("bin", "include", "share", "libexec", "var", "opt", "tmp"):
        shutil.rmtree(usr / sub, ignore_errors=True)
    lib = usr / "lib"
    for d in lib.iterdir():
        if d.is_dir() and not d.is_symlink() and d != pydir and d.name not in KEEP_LIB_DIRS:
            shutil.rmtree(d)
    for f in list(usr.rglob("*")):
        if f.is_file() and f.suffix in (".a", ".la"):
            f.unlink()
    for name in STDLIB_DROP:
        p = pydir / name
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    for p in pydir.glob("config-3*"):
        shutil.rmtree(p)
    for p in (pydir / "lib-dynload").iterdir():
        if DYNLOAD_DROP.match(p.name):
            p.unlink()
    for p in pydir.rglob("__pycache__"):
        shutil.rmtree(p, ignore_errors=True)
    site = pydir / "site-packages"
    for p in site.iterdir():
        if SITE_DROP.match(p.name):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    # etc: only the CA bundle Hazel points SSL_CERT_FILE at.
    etc = usr / "etc"
    cert = etc / "tls" / "cert.pem"
    cert_data = cert.read_bytes() if cert.is_file() else None
    shutil.rmtree(etc, ignore_errors=True)
    cert.parent.mkdir(parents=True)
    if cert_data is None:
        cert_data = (site / "certifi" / "cacert.pem").read_bytes()
    cert.write_bytes(cert_data)


def prune_unused_libs(usr, roots):
    """Keeps only libraries reachable through DT_NEEDED from the roots (plus libpython)."""
    lib = usr / "lib"
    keep, queue = set(), list(roots)
    queue += [p for p in lib.glob("libpython3*.so*") if is_elf(p)]
    seen = set()
    while queue:
        f = queue.pop()
        if f in seen:
            continue
        seen.add(f)
        keep.add(f.name)
        for n in needed(f):
            target = lib / n
            if target.exists():
                real = target.resolve()
                keep.update({n, real.name})
                queue.append(real)
    removed = 0
    for f in sorted(lib.iterdir()):
        if f.is_dir() and not f.is_symlink():
            continue
        if f.is_symlink():
            real = f.resolve()
            if real.exists() and real.name in keep:
                continue
        elif f.name in keep or not is_elf(f):
            continue
        f.unlink()
        removed += 1
    print(f"    removed {removed} unused libraries")


# ---------------------------------------------------------------- ELF fixes and checks

def elf_files(*dirs):
    for d in dirs:
        for f in sorted(Path(d).rglob("*")):
            if is_elf(f):
                yield f


def fix_elf(f, strip):
    subprocess.run([strip, "--strip-unneeded", str(f)], check=True)
    rpath = run("patchelf", "--print-rpath", str(f)).strip()
    if rpath:
        kept = [p for p in rpath.split(":") if p and not p.startswith(TERMUX_PREFIX)]
        if kept != rpath.split(":"):
            args = ["--set-rpath", ":".join(kept)] if kept else ["--remove-rpath"]
            subprocess.run(["patchelf", "--page-size", str(PAGE_SIZE), *args, str(f)], check=True)


def check_elves(usr, interpreter, readelf):
    lib = usr / "lib"
    problems = []
    for f in [interpreter, *elf_files(lib)]:
        name = f.name if f == interpreter else str(f.relative_to(usr))
        for n in needed(f):
            if n in SYSTEM_LIBS or (lib / n).exists():
                continue
            # Wheels vendor libraries next to the package ($ORIGIN/../<pkg>.libs).
            if any(f.parent.parent.glob(f"*.libs/{n}")):
                continue
            problems.append(f"{name} needs {n}, not in the bundle")
        rpath = run("patchelf", "--print-rpath", str(f)).strip()
        if TERMUX_PREFIX in rpath:
            problems.append(f"{name} has rpath {rpath}")
        for line in run(readelf, "-lW", str(f)).splitlines():
            parts = line.split()
            if parts and parts[0] == "LOAD" and int(parts[-1], 16) < PAGE_SIZE:
                problems.append(f"{name} LOAD alignment {parts[-1]} < {PAGE_SIZE}")
                break
    for f in usr.rglob("*"):
        if f.is_symlink():
            target = os.readlink(f)
            if target.startswith("/") or not f.resolve().exists():
                problems.append(f"{f.relative_to(usr)} -> {target} (absolute or dangling)")
    if problems:
        die("payload checks failed:\n  " + "\n  ".join(sorted(set(problems))))


# ---------------------------------------------------------------- bytecode and zips

def compile_site(site):
    subprocess.run([sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    str(site)], check=True)


def zip_stdlib(pydir, zip_path):
    """Pure stdlib as sourceless .pyc in pythonXY.zip; lib-dynload and site-packages stay files."""
    entries = []
    for f in sorted(pydir.rglob("*")):
        rel = f.relative_to(pydir)
        if rel.parts[0] in ("lib-dynload", "site-packages") or f.is_dir():
            continue
        entries.append((f, rel))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        with tempfile.TemporaryDirectory() as tmp:
            for f, rel in entries:
                if f.suffix == ".py":
                    pyc = Path(tmp) / "m.pyc"
                    py_compile.compile(str(f), cfile=str(pyc), dfile=str(rel), doraise=True,
                                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                    data, arc = pyc.read_bytes(), str(rel.with_suffix(".pyc"))
                else:
                    data, arc = f.read_bytes(), str(rel)
                z.writestr(zipfile.ZipInfo(arc.replace(os.sep, "/"), FIXED_TIME), data)
    for f, _ in entries:
        f.unlink()
    for d in sorted((p for p in pydir.rglob("*") if p.is_dir()), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()


def zip_payload(base, zip_path):
    """Zips usr/ keeping symlinks (Unix entries), with fixed times so builds compare."""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((base / "usr").rglob("*")):
            arc = f.relative_to(base).as_posix()
            if f.is_dir() and not f.is_symlink():
                continue
            info = zipfile.ZipInfo(arc, FIXED_TIME)
            info.create_system = 3
            if f.is_symlink():
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(info, os.readlink(f))
            else:
                mode = 0o755 if is_elf(f) else 0o644
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, f.read_bytes())


def collect_licenses(usr, out):
    doc = usr / "share" / "doc"
    if not doc.is_dir():
        return
    for pkg in sorted(doc.iterdir()):
        for f in pkg.iterdir():
            if f.is_file() and re.match(r"(?i)(copying|copyright|licen[cs]e|notice)", f.name):
                dest = out / pkg.name
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest / f.name)
    for d in (usr / "lib").rglob("*.dist-info"):
        for f in d.rglob("*"):
            if f.is_file() and re.match(r"(?i)(copying|licen[cs]e|notice)", f.name):
                dest = out / d.name.split("-")[0]
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest / f.name)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, help="termux arch")
    ap.add_argument("--abi", required=True, help="Android ABI")
    ap.add_argument("--debs", required=True, type=Path)
    ap.add_argument("--wheels", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--strip", required=True)
    ap.add_argument("--readelf", required=True)
    ap.add_argument("--termux-ref", required=True)
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="hazel-python-"))
    root = work / "root"
    log(f"Unpacking debs for {a.arch}")
    debs = latest_debs(a.debs, a.arch)
    if "python" not in debs:
        die("python .deb missing")
    unpack_debs(debs, root)
    usr = root / TERMUX_ROOT / "usr"

    pydirs = sorted((usr / "lib").glob("python3.*/"))
    if len(pydirs) != 1:
        die(f"expected one lib/python3.X folder, found {[p.name for p in pydirs]}")
    pydir = pydirs[0]
    pyver = pydir.name.removeprefix("python")
    host = "%d.%d" % sys.version_info[:2]
    if host != pyver:
        die(f"host Python {host} cannot compile bytecode for {pyver}")
    interpreter_src = usr / "bin" / f"python{pyver}"
    if not is_elf(interpreter_src):
        die(f"interpreter python{pyver} missing")
    if not list((usr / "lib").glob("libexpat.so*")):
        die("libexpat missing: pyexpat (XML) would fail")

    log("Adding wheels")
    site = pydir / "site-packages"
    site.mkdir(exist_ok=True)
    wheel_versions = add_wheels(site, a.arch, a.wheels, work)
    point_at_libpython(site, pyver)

    licenses = a.out / "licenses"
    shutil.rmtree(a.out, ignore_errors=True)
    a.out.mkdir(parents=True)
    collect_licenses(usr, licenses)

    log("Pruning")
    interpreter = a.out / "libpython.so"
    shutil.copyfile(interpreter_src, interpreter)
    prune(usr, pydir)
    roots = [interpreter, *elf_files(pydir / "lib-dynload", site)]
    roots += [f for d in KEEP_LIB_DIRS for f in elf_files(usr / "lib" / d)]
    prune_unused_libs(usr, roots)

    log("Stripping and checking ELF files")
    for f in [interpreter, *elf_files(usr)]:
        fix_elf(f, a.strip)
    check_elves(usr, interpreter, a.readelf)

    log("Compiling bytecode")
    compile_site(site)
    zip_stdlib(pydir, usr / "lib" / f"python{pyver.replace('.', '')}.zip")

    log("Writing payload")
    payload = a.out / "python.zip"
    zip_payload(root / TERMUX_ROOT, payload)
    os.chmod(interpreter, 0o755)

    python_version = debs["python"][1].split("-")[0]
    manifest = {
        "package": "hazel-python",
        "abi": a.abi,
        "python": python_version,
        "termux_packages_ref": a.termux_ref,
        "files": {p.name: {"sha256": sha256(p), "size": p.stat().st_size} for p in (interpreter, payload)},
        "components": {**{k: v for k, (_, v) in sorted(debs.items())}, **wheel_versions},
    }
    (a.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    shutil.rmtree(work)
    for p in (interpreter, payload):
        print(f"    {p.name}: {p.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
