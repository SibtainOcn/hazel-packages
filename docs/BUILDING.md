# Building and releasing

## Build (`.github/workflows/build.yml`)

Manual dispatch with `package`, `abis` and an optional `reuse_run`.

1. **Prepare**: termux-packages at the pinned commit (`TERMUX_PACKAGES_REF`), plus this repository's recipe changes (`scripts/prepare-termux.sh`, `recipes/`).
2. **Build**: each ABI in termux's Docker builder (`scripts/build-<runtime>.sh`). The `.deb` files are kept as the artifact `<runtime>-debs-<abi>`.
3. **Pack**: `scripts/pack_<runtime>.py` does the following, then writes the manifest. Output: artifact `<runtime>-<abi>`.
   - keeps only the shipped files and renames them into the `lib*.so` layout
   - rewrites `DT_NEEDED` and strips the files
   - checks 16 KB ELF alignment on 64-bit ABIs
   - fails on any library it cannot resolve

`reuse_run` repacks the `.deb` files of an earlier run without rebuilding.

The Deno job frees runner disk, adds swap and logs memory and disk use while it builds. It stops early when less than 110 GB is free.

## Publish (`.github/workflows/publish.yml`)

Manual dispatch with the build run ids per runtime and `upload`.

1. Downloads the packed artifacts and stages them into the Gradle modules (`scripts/stage-aar.sh`).
2. Builds one AAR per runtime, with POM, Gradle module metadata, and sources and javadoc jars.
3. Signs everything and keeps the result as the artifact `maven-bundle`.
4. With `upload` on, sends the bundle to the Maven Central Portal as a user-managed deployment (`scripts/upload-central.sh`). Nothing is released until a maintainer presses **Publish** in the portal.

## Releasing a new version

1. Bump the source:
   - termux-packages commit in `build.yml`
   - wheel pins in `scripts/python-wheels.txt`
   - or the QuickJS source in `scripts/build-quickjs.sh`
2. Set the new version in `build.gradle.kts`.
3. Run **Build** for every ABI of that runtime.
4. Test the packed output on a device for each ABI the runtime ships for.
5. Run **Publish** with `upload` off and review `maven-bundle`, then run it again with `upload` on.
6. Review the deployment at [central.sonatype.com](https://central.sonatype.com/publishing/deployments) and  **Publish**.

Versions are `<upstream version>-<packaging revision>`:

- A packaging-only change raises the revision: `9.1-1` → `9.1-2`.
- A new upstream version starts again at 1: `9.1.1-1`.

## Security

- The build workflow has read-only permissions and no secrets.
- Only `publish.yml` sees the signing key and the Central token, and it packs only artifacts the build workflow produced.
- Every shipped file is listed with its sha256 in its AAR's manifest.
