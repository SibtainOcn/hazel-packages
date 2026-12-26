<p align="center">
  <img src="assets/banner.png" alt="Hazel Packages" width="100%" />
</p>

[![Maven Central: hazel-python](https://img.shields.io/maven-central/v/io.github.sibtainocn/hazel-python?label=hazel-python)](https://central.sonatype.com/artifact/io.github.sibtainocn/hazel-python)
[![Maven Central: hazel-ffmpeg](https://img.shields.io/maven-central/v/io.github.sibtainocn/hazel-ffmpeg?label=hazel-ffmpeg)](https://central.sonatype.com/artifact/io.github.sibtainocn/hazel-ffmpeg)
[![Maven Central: hazel-quickjs](https://img.shields.io/maven-central/v/io.github.sibtainocn/hazel-quickjs?label=hazel-quickjs)](https://central.sonatype.com/artifact/io.github.sibtainocn/hazel-quickjs)
[![Maven Central: hazel-deno](https://img.shields.io/maven-central/v/io.github.sibtainocn/hazel-deno?label=hazel-deno)](https://central.sonatype.com/artifact/io.github.sibtainocn/hazel-deno)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)

Native runtimes for [Hazel](https://github.com/SibtainOcn/Hazel), built for Android and published to Maven Central as AARs.

Everything is built by GitHub Actions from the scripts in this repository, on top of [termux-packages](https://github.com/termux/termux-packages).

- [Using the packages](docs/USAGE.md): Gradle setup, environment, integrity manifests
- [Building and releasing](docs/BUILDING.md): workflows, version scheme, security

## Packages

| Artifact | Version | Contents | ABIs |
|---|---|---|---|
| `io.github.sibtainocn:hazel-python` | 3.14.10-1 | CPython 3.14 with its standard library, OpenSSL, SQLite and the modules yt-dlp uses: brotli, websockets, requests, certifi, mutagen, pycryptodomex, curl_cffi (arm64) | arm64-v8a, armeabi-v7a, x86, x86_64 |
| `io.github.sibtainocn:hazel-ffmpeg` | 9.1-1 | Full `ffmpeg` and `ffprobe` with their libraries | arm64-v8a, armeabi-v7a, x86, x86_64 |
| `io.github.sibtainocn:hazel-quickjs` | 2026.06.04-1 | QuickJS command-line runtime (`qjs`) | arm64-v8a, armeabi-v7a, x86, x86_64 |
| `io.github.sibtainocn:hazel-deno` | 2.9.8-1 | Deno with V8, plus the SQLite and zlib it links | arm64-v8a, x86_64 (Deno has no 32-bit build) |

minSdk 24 for all four. Each AAR has no dependencies of its own.

### Layout inside the AARs

Every file ships as `jni/<abi>/lib*.so`, so Android installs it into the app's `nativeLibraryDir`, where it may be executed (Android 10 and later refuse to execute files an app writes itself). Nothing is unpacked at run time.

| Runtime | Executable | Other files |
|---|---|---|
| Python | `libpython.so` | `libpython3.14.so`, `libpy_<module>.so`, `lib*_python.so` (shared libraries), `libpython_stdlib.so` and `libpython_site.so` (stored zips of compiled modules), `libpython_cacert.so` (CA bundle) |
| ffmpeg | `libffmpeg.so`, `libffprobe.so` | `lib*_ffmpeg.so` |
| QuickJS | `libqjs.so` | none |
| Deno | `libdeno.so` | `libsqlite3_deno.so`, `libz_deno.so` |

Libraries carry a per-runtime suffix (`_python`, `_ffmpeg`, `_deno`) so two runtimes can never shadow each other's copy of a common library. Each binary's `DT_NEEDED` entries point at those names or at Android system libraries only.


## License

The build scripts in this repository are licensed under [GPL-3.0](LICENSE). Each runtime keeps its own license (Python: PSF; ffmpeg: GPL with the GPL components enabled; QuickJS: MIT; Deno: MIT), and every AAR carries the notices for everything it contains.
