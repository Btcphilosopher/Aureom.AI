pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode = RepositoriesMode.FAIL_ON_PROJECT_REPOS
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "polski-freight"
enableFeaturePreview("TYPESAFE_PROJECT_ACCESSORS")

include(":core", ":domain", ":data", ":localisation", ":maps", ":tracking", ":navigation", ":ui", ":app", ":desktop")
