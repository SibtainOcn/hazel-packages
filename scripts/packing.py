"""Shared steps for packing termux-built .debs into Hazel runtime libraries.

Every file a runtime needs ends up in one flat folder of `lib*.so` files (the AAR's jniLibs). Android
places them in the app's native library folder at install, where Hazel uses them in place: nothing is
unpacked and nothing is stored twice.

Needs dpkg-deb, dpkg, patchelf and the NDK's llvm-strip / llvm-readelf on the host.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

TERMUX_ROOT = "data/data/com.termux/files"
TERMUX_PREFIX = "/" + TERMUX_ROOT
PAGE_SIZE = 16384
# Provided by Android itself; never bundled. Note libz.so.1 is not one of them (Android has libz.so).
SYSTEM_LIBS = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libandroid.so", "libz.so"}
# What Android extracts from an APK's lib/<abi>/ folder into the native library folder.
JNI_NAME = re.compile(r"^lib[A-Za-z0-9_.-]+\.so$")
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
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"\x7fELF"


def needed(path):
    return [n for n in run("patchelf", "--print-needed", str(path), check=False).split() if n]


def patchelf(path, *args):
    subprocess.run(["patchelf", "--page-size", str(PAGE_SIZE), *args, str(path)], check=True)


def elf_files(*dirs):
    for d in dirs:
        d = Path(d)
        if d.is_file():
            if is_elf(d):
                yield d
            continue
        for f in sorted(d.rglob("*")):
            if is_elf(f):
                yield f


# ---------------------------------------------------------------- debs

def latest_debs(deb_dir, arch):
    """One .deb per package, its highest version; -static packages skipped."""
    best = {}
    for deb in sorted(Path(deb_dir).glob(f"*_{arch}.deb")) + sorted(Path(deb_dir).glob("*_all.deb")):
        pkg = run("dpkg-deb", "-f", str(deb), "Package").strip()
        ver = run("dpkg-deb", "-f", str(deb), "Version").strip()
        if pkg.endswith("-static"):
            continue
        old = best.get(pkg)
        if old is None or subprocess.run(["dpkg", "--compare-versions", ver, "gt", old[1]]).returncode == 0:
            best[pkg] = (deb, ver)
    return best


def unpack_debs(debs, root):
    """Unpacks every runtime .deb, so the whole dependency closure is there; returns usr."""
    for pkg, (deb, ver) in sorted(debs.items()):
        print(f"    unpack {pkg} {ver}")
        subprocess.run(["dpkg-deb", "-x", str(deb), str(root)], check=True)
    return Path(root) / TERMUX_ROOT / "usr"


def shipped_debs(debs, usr, ships, used=()):
    """After pruning: {package: version} of the packages that still provide a file that ships
    (`ships(path)`) or one of `used` (files copied out of usr earlier), and the license folder
    names (as collect_licenses names them) that only the other packages provided."""
    root = usr.parents[len(Path(TERMUX_ROOT).parts)]
    used = {Path(f).relative_to(root).as_posix() for f in used}
    kept, kept_names, other_names = {}, set(), set()
    for pkg, (deb, ver) in sorted(debs.items()):
        names, found = set(), False
        with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", str(deb)], stdout=subprocess.PIPE) as p:
            with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
                for m in tar:
                    if m.isdir():
                        continue
                    rel = m.name.removeprefix("./")
                    names |= license_names(rel)
                    f = root / rel
                    found = found or rel in used or (f.is_file() and not f.is_symlink() and ships(f))
            while p.stdout.read(1 << 20):  # tar stops at its end marker; let dpkg-deb finish writing
                pass
        if p.returncode:
            die(f"cannot list {deb.name}")
        if found:
            kept[pkg] = ver
            kept_names |= names
        else:
            other_names |= names
    return kept, other_names - kept_names


def license_names(rel):
    parts = rel.split("/")
    names = {part.split("-")[0] for part in parts if part.endswith(".dist-info")}
    for i in range(len(parts) - 2):
        if parts[i] == "share" and parts[i + 1] == "doc":
            names.add(parts[i + 2])
    return names


def drop_licenses(out, names):
    """Removes license folders of packages that ship nothing."""
    for name in names:
        shutil.rmtree(Path(out) / name, ignore_errors=True)


def collect_licenses(usr, out):
    """Copies the license files of every unpacked package and wheel into out/<component>/."""
    pattern = re.compile(r"(?i)^(copying|copyright|licen[cs]e|notice)")
    sources = []
    doc = usr / "share" / "doc"
    if doc.is_dir():
        sources += [(d.name, d) for d in sorted(doc.iterdir()) if d.is_dir()]
    sources += [(d.name.split("-")[0], d) for d in sorted((usr / "lib").rglob("*.dist-info"))]
    for name, d in sources:
        for f in sorted(d.rglob("*")):
            if f.is_file() and pattern.match(f.name):
                dest = out / name
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dest / f.name)


# ---------------------------------------------------------------- pruning

def drop_dev_files(usr):
    for sub in ("bin", "include", "share", "libexec", "var", "opt", "tmp"):
        shutil.rmtree(usr / sub, ignore_errors=True)
    lib = usr / "lib"
    shutil.rmtree(lib / "pkgconfig", ignore_errors=True)
    shutil.rmtree(lib / "cmake", ignore_errors=True)
    for f in list(usr.rglob("*")):
        if f.is_file() and not f.is_symlink() and f.suffix in (".a", ".la"):
            f.unlink()


def prune_unused_libs(usr, roots, keep_names=(), system_libs=frozenset()):
    """Keeps only usr/lib libraries reachable through DT_NEEDED from roots (plus keep_names patterns).
    Android's own libraries are never bundled, even where termux ships a copy (libandroid-stub's
    libandroid.so, libmediandk.so...): the app must load the phone's real ones."""
    lib = usr / "lib"
    system = SYSTEM_LIBS | set(system_libs)
    queue = list(roots)
    queue += [f for f in lib.iterdir() if any(re.match(p, f.name) for p in keep_names) and is_elf(f)]
    keep, seen = set(), set()
    while queue:
        f = queue.pop()
        if f in seen:
            continue
        seen.add(f)
        keep.add(f.name)
        for n in needed(f):
            target = lib / n
            if n not in system and target.exists():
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


# ---------------------------------------------------------------- library names

def tagged(name, tag):
    """libssl.so.3 -> libssl_<tag>.so: unique per bundle and a name Android extracts from an APK."""
    base = re.sub(r"[^A-Za-z0-9_-]", "_", name.partition(".so")[0])
    return f"{base}_{tag}.so"


def isolate_libs(lib, extra_elves, tag, keep=r"^libpython3\.\d+\.so$"):
    """Gives every library in lib a bundle-unique name ending in .so and rewrites DT_NEEDED to match.

    All runtimes share one native library folder, and the linker loads by file name, so without this
    one bundle could load another bundle's (different) copy of libssl, libz, ... Symlinks go: the new
    names are the only names.
    """
    links = {f.name: f.resolve().name for f in lib.iterdir() if f.is_symlink()}
    mapping, renamed = {}, {}
    for f in sorted(lib.iterdir()):
        if not is_elf(f):
            continue
        soname = run("patchelf", "--print-soname", str(f), check=False).strip() or f.name
        if re.match(keep, soname):
            continue
        if soname in mapping:
            die(f"{f.name}: soname {soname} already used by another library")
        new = tagged(soname, tag)
        if new in renamed.values():
            die(f"{f.name}: new name {new} already used by another library")
        patchelf(f, "--set-soname", new)
        f.rename(lib / new)
        mapping[soname] = new
        mapping[f.name] = new
        renamed[f.name] = new
    for name, target in links.items():
        if name not in mapping and target in renamed:
            mapping[name] = renamed[target]
    for f in lib.iterdir():
        if f.is_symlink():
            f.unlink()
    patched = 0
    for f in [*elf_files(lib), *extra_elves]:
        args = []
        for n in needed(f):
            if n in mapping:
                args += ["--replace-needed", n, mapping[n]]
        if args:
            patchelf(f, *args)
            patched += 1
    print(f"    renamed {len(renamed)} libraries to *_{tag}.so, rewrote {patched} files")


# ---------------------------------------------------------------- ELF fixes and checks

def fix_elf(f, strip):
    """Strips symbols and drops rpath entries (the app loads everything from one folder)."""
    subprocess.run([strip, "--strip-unneeded", str(f)], check=True)
    if run("patchelf", "--print-rpath", str(f)).strip():
        patchelf(f, "--remove-rpath")


def check_jni(jni, readelf, system_libs=frozenset()):
    """Fails unless every file has a name Android extracts, every DT_NEEDED is in the folder or is an
    Android library, nothing carries an rpath, and every LOAD segment of a 64-bit ELF is 16 KB
    aligned (16 KB page devices are 64-bit only; 32-bit ones need 4 KB)."""
    names = {f.name for f in jni.iterdir()}
    system = SYSTEM_LIBS | set(system_libs)
    problems = []
    for f in sorted(jni.iterdir()):
        if f.is_symlink() or not f.is_file():
            problems.append(f"{f.name}: not a regular file")
            continue
        if not JNI_NAME.match(f.name):
            problems.append(f"{f.name}: Android does not extract this name")
        if not is_elf(f):
            continue
        for n in needed(f):
            if n not in names and n not in system:
                problems.append(f"{f.name} needs {n}, not in the bundle")
        if run("patchelf", "--print-rpath", str(f)).strip():
            problems.append(f"{f.name} has an rpath")
        with open(f, "rb") as fh:
            align = PAGE_SIZE if fh.read(5)[4] == 2 else 4096  # e_ident[EI_CLASS]: 2 = 64-bit
        for line in run(readelf, "-lW", str(f)).splitlines():
            parts = line.split()
            if parts and parts[0] == "LOAD" and int(parts[-1], 16) < align:
                problems.append(f"{f.name} LOAD alignment {parts[-1]} < {align}")
                break
    if problems:
        die("checks failed:\n  " + "\n  ".join(sorted(set(problems))))


# ---------------------------------------------------------------- output

def write_zip(entries, path):
    """Uncompressed zip with fixed times: read in place by zipimport (no zlib needed to start)."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        for arc, data in sorted(entries):
            info = zipfile.ZipInfo(arc, FIXED_TIME)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(info, data)


def write_manifest(out, jni, package, abi, version, termux_ref, components):
    files = sorted(jni.iterdir())
    manifest = {
        "package": package,
        "abi": abi,
        "version": version,
        "termux_packages_ref": termux_ref,
        "files": {p.name: {"sha256": sha256(p), "size": p.stat().st_size} for p in files},
        "components": components,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"    {len(files)} files, {sum(p.stat().st_size for p in files) / 1e6:.1f} MB")
