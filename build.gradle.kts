import com.android.build.api.dsl.LibraryExtension
import org.gradle.plugins.signing.SigningExtension

plugins {
    alias(libs.plugins.android.library) apply false
}

val allAbis = listOf("arm64-v8a", "armeabi-v7a", "x86", "x86_64")

/** A runtime published as an AAR: its files per ABI in jniLibs, manifests and licenses as assets. */
data class Runtime(
    val artifact: String,
    val version: String,
    val title: String,
    val summary: String,
    val abis: List<String> = allAbis
)

// Version = upstream version, then this repository's build number for it.
val runtimes = mapOf(
    "python" to Runtime(
        "hazel-python", "3.14.10-1", "Hazel Python",
        "Python 3.14 with brotli, websockets, requests, certifi, mutagen, pycryptodomex and curl_cffi (arm64), " +
            "built for Android and used in place from the app's native library folder"
    ),
    "ffmpeg" to Runtime("hazel-ffmpeg", "9.1-1", "Hazel ffmpeg", "Full ffmpeg and ffprobe built for Android"),
    "quickjs" to Runtime(
        "hazel-quickjs", "2026.06.04-1", "Hazel QuickJS", "QuickJS command-line JavaScript runtime built for Android"
    ),
    // Deno and its V8 have no 32-bit build.
    "deno" to Runtime(
        "hazel-deno", "2.9.8-1", "Hazel Deno", "Deno JavaScript runtime built for 64-bit Android",
        listOf("arm64-v8a", "x86_64")
    ),
)
val repository = "https://github.com/SibtainOcn/hazel-packages"

subprojects {
    val runtime = runtimes.getValue(name)
    apply(plugin = "com.android.library")
    apply(plugin = "maven-publish")
    apply(plugin = "signing")
    group = "io.github.sibtainocn"
    version = runtime.version

    extensions.configure<LibraryExtension> {
        namespace = "io.github.sibtainocn.hazel.$name"
        compileSdk = 37
        defaultConfig.minSdk = 24
        // Files are stripped and checked by the packing scripts; some are zips, not ELF files.
        packaging.jniLibs.keepDebugSymbols += "**/*.so"
        publishing.singleVariant("release") { withSourcesJar() }
    }

    // Never publish a runtime with an ABI missing (scripts/stage-aar.sh fills src/main).
    val checkAbis = tasks.register("checkAbis") {
        val jniLibs = layout.projectDirectory.dir("src/main/jniLibs")
        doLast {
            val missing = runtime.abis.filter { jniLibs.dir(it).asFile.listFiles().isNullOrEmpty() }
            check(missing.isEmpty()) { "${runtime.artifact}: no files for $missing" }
        }
    }
    tasks.matching { it.name == "preBuild" }.configureEach { dependsOn(checkAbis) }

    // Maven Central asks for a javadoc jar; there is no code to document.
    val javadocJar = tasks.register<Jar>("javadocJar") { archiveClassifier.set("javadoc") }

    afterEvaluate {
        extensions.configure<PublishingExtension> {
            publications.create<MavenPublication>("release") {
                from(components["release"])
                artifact(javadocJar)
                artifactId = runtime.artifact
                pom {
                    name.set(runtime.title)
                    description.set(runtime.summary)
                    url.set(repository)
                    licenses {
                        license {
                            name.set("GNU General Public License v3.0")
                            url.set("https://www.gnu.org/licenses/gpl-3.0.txt")
                        }
                    }
                    developers {
                        developer {
                            id.set("SibtainOcn")
                            name.set("SibtainOcn")
                            url.set("https://github.com/SibtainOcn")
                        }
                    }
                    scm {
                        url.set(repository)
                        connection.set("scm:git:$repository.git")
                        developerConnection.set("scm:git:$repository.git")
                    }
                }
            }
            // Local folder in Maven layout, zipped by scripts/upload-central.sh for the Central Portal.
            repositories.maven {
                name = "bundle"
                url = uri(rootProject.layout.buildDirectory.dir("bundle"))
            }
        }
        extensions.configure<SigningExtension> {
            val key = providers.environmentVariable("GPG_PRIVATE_KEY").orNull
            val password = providers.environmentVariable("GPG_PASSPHRASE").orNull
            isRequired = true
            if (!key.isNullOrBlank() && !password.isNullOrBlank()) useInMemoryPgpKeys(key, password)
            sign(extensions.getByType<PublishingExtension>().publications)
        }
    }
}
