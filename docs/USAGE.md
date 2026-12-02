# Using the packages

## Dependencies

```kotlin
dependencies {
    implementation("io.github.sibtainocn:hazel-python:3.14.10-1")
    implementation("io.github.sibtainocn:hazel-ffmpeg:9.1-1")
    implementation("io.github.sibtainocn:hazel-quickjs:2026.06.04-1")
    implementation("io.github.sibtainocn:hazel-deno:2.9.8-1")
}
```

`hazel-deno` holds arm64-v8a and x86_64 only. A 32-bit APK built with it receives none of its files.

## Packaging

```kotlin
android {
    packaging {
        jniLibs {
            useLegacyPackaging = true
            keepDebugSymbols += listOf(
                "**/libpython*.so", "**/libpy_*.so", "**/lib*_python.so",
                "**/libffmpeg.so", "**/libffprobe.so", "**/lib*_ffmpeg.so",
                "**/libqjs.so", "**/libdeno.so", "**/lib*_deno.so"
            )
        }
    }
}
```

- `useLegacyPackaging`: the executables run from `nativeLibraryDir`, so they must be extracted at install.
- `keepDebugSymbols`: the files are already stripped. Some `lib*.so` files are zip archives that Python reads, and they must stay byte-exact. Skipping the strip step also keeps the APK reproducible across NDK versions.

## Environment

With `N` = `applicationInfo.nativeLibraryDir`:

| Runtime | Run | Environment |
|---|---|---|
| Python | `N/libpython.so` | `LD_LIBRARY_PATH=N`, `PYTHONHOME=N`, `PYTHONPATH=N/libpython_stdlib.so:N/libpython_site.so`, `SSL_CERT_FILE=N/libpython_cacert.so` |
| ffmpeg | `N/libffmpeg.so`, `N/libffprobe.so` | `LD_LIBRARY_PATH=N` |
| QuickJS | `N/libqjs.so` | none |
| Deno | `N/libdeno.so` | `LD_LIBRARY_PATH=N`, `DENO_DIR=<writable cache dir>`, `DENO_NO_UPDATE_CHECK=1` |

Extra Python packages (for example a yt-dlp zip) go at the front of `PYTHONPATH`.

## Integrity manifests

Each AAR includes `assets/hazel-runtimes/<runtime>/<abi>.json`:

- runtime version
- termux-packages commit it was built from
- component versions
- size and sha256 of every shipped file

An app can compare the installed files in `nativeLibraryDir` against it.
