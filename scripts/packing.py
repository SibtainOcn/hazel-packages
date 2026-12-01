"""Shared steps for packing termux-built .debs into Hazel runtime payloads.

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
import zipfile
from pathlib import Path

TERMUX_ROOT = "data/data/com.termux/files"
TERMUX_PREFIX = "/" + TERMUX_ROOT
PAGE_SIZE = 16384
# Provided by Android itself; never bundled. Note libz.so.1 is not one of them (Android has libz.so).
SYSTEM_LIBS = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libandroid.so", "libz.so"}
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


def prune_unused_libs(usr, roots, keep_names=()):
    """Keeps only usr/lib libraries reachable through DT_NEEDED from roots (plus keep_names patterns)."""
    lib = usr / "lib"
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


# ---------------------------------------------------------------- library names

def tagged(name, tag):
    """libssl.so.3 -> libssl_<tag>.so.3"""
    base, sep, rest = name.partition(".so")
    return f"{base}_{tag}{sep}{rest}"


def isolate_libs(usr, extra_elves, tag, keep=r"^libpython"):
    """Gives every usr/lib library a bundle-unique name and rewrites DT_NEEDED to match.

    Several bundles share one LD_LIBRARY_PATH and the linker loads by file name, so without this one
    bundle could load another bundle's (different) copy of libssl, libz, ... Plain-name symlinks
    are removed too, so nothing here can stand in for another bundle's or Android's own libz.so.
    """
    lib = usr / "lib"
    links = {f.name: f.resolve().name for f in lib.iterdir() if f.is_symlink()}
    mapping, renamed = {}, {}
    for f in sorted(lib.iterdir()):
        if not is_elf(f):
            continue
        soname = run("patchelf", "--print-soname", str(f), check=False).strip() or f.name
        if ".so" not in soname or re.match(keep, soname) or soname in mapping:
            continue
        new = tagged(soname, tag)
        patchelf(f, "--set-soname", new)
        f.rename(lib / new)
        mapping[soname] = new
        renamed[f.name] = new
    for name, target in links.items():
        if name not in mapping and target in renamed:
            mapping[name] = renamed[target]
    for f in lib.iterdir():
        if f.is_symlink() and not re.match(keep, f.resolve().name):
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
    print(f"    renamed {len(renamed)} libraries to *_{tag}.so*, rewrote {patched} files")


# ---------------------------------------------------------------- ELF fixes and checks

def fix_elf(f, strip):
    """Strips symbols and drops rpath entries into the termux prefix (absent in the app)."""
    subprocess.run([strip, "--strip-unneeded", str(f)], check=True)
    rpath = run("patchelf", "--print-rpath", str(f)).strip()
    if rpath:
        kept = [p for p in rpath.split(":") if p and not p.startswith(TERMUX_PREFIX)]
        if kept != rpath.split(":"):
            patchelf(f, *(["--set-rpath", ":".join(kept)] if kept else ["--remove-rpath"]))


def check_bundle(usr, programs, readelf, system_libs=frozenset()):
    """Fails unless every ELF's DT_NEEDED is bundled or an Android lib, no rpath points into the
    termux prefix, every LOAD segment is 16 KB aligned and no symlink is absolute or dangling."""
    lib = usr / "lib"
    system = SYSTEM_LIBS | set(system_libs)
    problems = []
    for f in [*programs, *elf_files(lib)]:
        name = f.name if f in programs else str(f.relative_to(usr))
        for n in needed(f):
            if n in system or (lib / n).exists():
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


# ---------------------------------------------------------------- output

def zip_payload(base, zip_path):
    """Zips base/usr keeping symlinks as Unix entries, with fixed times so builds compare."""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((base / "usr").rglob("*")):
            if f.is_dir() and not f.is_symlink():
                continue
            info = zipfile.ZipInfo(f.relative_to(base).as_posix(), FIXED_TIME)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            if f.is_symlink():
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(info, os.readlink(f))
            else:
                info.external_attr = (stat.S_IFREG | (0o755 if is_elf(f) else 0o644)) << 16
                z.writestr(info, f.read_bytes())


def write_manifest(out, package, abi, version, termux_ref, files, components):
    manifest = {
        "package": package,
        "abi": abi,
        "version": version,
        "termux_packages_ref": termux_ref,
        "files": {p.name: {"sha256": sha256(p), "size": p.stat().st_size} for p in files},
        "components": components,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for p in files:
        print(f"    {p.name}: {p.stat().st_size / 1e6:.1f} MB")
