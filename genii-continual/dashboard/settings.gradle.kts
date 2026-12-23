pluginManagement {
    repositories {
        maven("https://repo1.maven.org/maven2")
        gradlePluginPortal()
        google()
    }
}

dependencyResolutionManagement {
    repositories {
        // repo1 is Maven Central's primary host; mavenCentral() is kept as a fallback
        maven("https://repo1.maven.org/maven2")
        google()
        mavenCentral()
    }
}

rootProject.name = "genii-continual-dashboard"
