#!/usr/bin/env python3
"""Packs the deno .debs of one 64-bit ABI into Hazel's Deno runtime (a flat folder of lib*.so files).

Output in --out:
  jniLibs/libdeno.so          the program
  jniLibs/lib*_deno.so        the libraries it loads (sqlite, zlib)
  manifest.json, licenses/
"""
import argparse
import shutil
import tempfile
from pathlib import Path

import packing as pk

TAG = "deno"
PROGRAMS = {"deno": "libdeno.so"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, help="termux arch")
    ap.add_argument("--abi", required=True, help="Android ABI")
    ap.add_argument("--debs", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--strip", required=True)
    ap.add_argument("--readelf", required=True)
    ap.add_argument("--termux-ref", required=True)
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="hazel-deno-"))
    pk.log(f"Unpacking debs for {a.arch}")
    debs = pk.latest_debs(a.debs, a.arch)
    if "deno" not in debs:
        pk.die("deno .deb missing")
    usr = pk.unpack_debs(debs, work / "root")

    shutil.rmtree(a.out, ignore_errors=True)
    jni = a.out / "jniLibs"
    jni.mkdir(parents=True)
    pk.collect_licenses(usr, a.out / "licenses")

    pk.log("Pruning")
    programs = []
    for name, so in PROGRAMS.items():
        if not pk.is_elf(usr / "bin" / name):
            pk.die(f"{name} missing")
        shutil.copyfile(usr / "bin" / name, jni / so)
        programs.append(jni / so)
    pk.drop_dev_files(usr)
    shutil.rmtree(usr / "etc", ignore_errors=True)
    for d in (usr / "lib").iterdir():
        if d.is_dir() and not d.is_symlink():
            shutil.rmtree(d)
    pk.prune_unused_libs(usr, programs)
    shipped, unused = pk.shipped_debs(debs, usr, pk.is_elf, used=[usr / "bin" / name for name in PROGRAMS])
    pk.drop_licenses(a.out / "licenses", unused)

    pk.log("Stripping, renaming and checking libraries")
    for f in [*programs, *pk.elf_files(usr)]:
        pk.fix_elf(f, a.strip)
    pk.isolate_libs(usr / "lib", programs, TAG)
    for f in list((usr / "lib").iterdir()):
        if pk.is_elf(f):
            f.rename(jni / f.name)

    pk.log("Checking")
    pk.check_jni(jni, a.readelf)
    for f in jni.iterdir():
        f.chmod(0o755)
    pk.write_manifest(a.out, jni, "hazel-deno", a.abi, debs["deno"][1].split(":")[-1].split("-")[0], a.termux_ref,
                      shipped)
    shutil.rmtree(work)


if __name__ == "__main__":
    main()
