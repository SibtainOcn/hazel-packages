pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "hazel-packages"
// -Pruntimes=python,ffmpeg publishes only those (a runtime can ship on its own schedule).
val only = providers.gradleProperty("runtimes").orNull?.split(',')?.map { it.trim() }
listOf("python", "ffmpeg", "quickjs", "deno").filter { only == null || it in only }.forEach { include(":$it") }
