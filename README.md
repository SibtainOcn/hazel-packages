# hazel-packages

Native runtimes for [Hazel](https://github.com/SibtainOcn/Hazel): Python, ffmpeg and QuickJS, plus optional add-ons (Deno), built for Android (arm64-v8a, armeabi-v7a, x86, x86_64).

- Built only by CI from the scripts in this repository.
- Bundled runtimes are published to Maven Central under `io.github.sibtainocn` (`hazel-python`, `hazel-ffmpeg`, `hazel-quickjs`).
- Add-ons are published as signed APKs on this repository's Releases, together with a sha256 manifest. Hazel only accepts add-ons signed with its own key.

## License
GPL-3.0. Each bundled program keeps its own license; see the notices published with each build.
