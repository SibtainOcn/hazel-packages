#!/usr/bin/env python3
"""Packs the ffmpeg .debs of one ABI into Hazel's ffmpeg payload.

Output in --out:
  libffmpeg.so, libffprobe.so  the programs (jniLibs; executed from the app's native library folder)
  ffmpeg.zip     payload Hazel unpacks into packages/ffmpeg: usr/lib (the libraries they load)
  manifest.json  versions, sha256 of each file, bundled components
  licenses/      license files of every bundled component
"""
import argparse
import shutil
import tempfile
from pathlib import Path

import packing as pk

TAG = "ffmpeg"
PROGRAMS = {"ffmpeg": "libffmpeg.so", "ffprobe": "libffprobe.so"}
# Android system libraries ffmpeg may link (hardware decoding, GPU filters).
SYSTEM_LIBS = {"libvulkan.so", "libEGL.so", "libGLESv2.so", "libGLESv3.so", "libmediandk.so", "libOpenSLES.so",
               "libnativewindow.so"}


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

    work = Path(tempfile.mkdtemp(prefix="hazel-ffmpeg-"))
    pk.log(f"Unpacking debs for {a.arch}")
    debs = pk.latest_debs(a.debs, a.arch)
    if "ffmpeg" not in debs:
        pk.die("ffmpeg .deb missing")
    usr = pk.unpack_debs(debs, work / "root")

    shutil.rmtree(a.out, ignore_errors=True)
    a.out.mkdir(parents=True)
    pk.collect_licenses(usr, a.out / "licenses")

    pk.log("Pruning")
    programs = []
    for name, so in PROGRAMS.items():
        if not pk.is_elf(usr / "bin" / name):
            pk.die(f"{name} missing")
        shutil.copyfile(usr / "bin" / name, a.out / so)
        programs.append(a.out / so)
    pk.drop_dev_files(usr)
    shutil.rmtree(usr / "etc", ignore_errors=True)
    for d in (usr / "lib").iterdir():
        if d.is_dir() and not d.is_symlink():
            shutil.rmtree(d)
    pk.prune_unused_libs(usr, programs)

    pk.log("Stripping, renaming and checking libraries")
    for f in [*programs, *pk.elf_files(usr)]:
        pk.fix_elf(f, a.strip)
    pk.isolate_libs(usr, programs, TAG)
    pk.check_bundle(usr, programs, a.readelf, SYSTEM_LIBS)
    for p in programs:
        p.chmod(0o755)

    pk.log("Writing payload")
    payload = a.out / "ffmpeg.zip"
    pk.zip_payload(usr.parent, payload)
    pk.write_manifest(a.out, "hazel-ffmpeg", a.abi, debs["ffmpeg"][1].split("-")[0], a.termux_ref,
                      [*programs, payload], {k: v for k, (_, v) in sorted(debs.items())})
    shutil.rmtree(work)


if __name__ == "__main__":
    main()
