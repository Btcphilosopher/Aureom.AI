import com.android.build.api.dsl.KotlinMultiplatformAndroidLibraryTarget
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.dsl.KotlinMultiplatformExtension

plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.android.library) apply false
    alias(libs.plugins.kotlin.multiplatform) apply false
    alias(libs.plugins.kotlin.jvm) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.kotlin.compose) apply false
    alias(libs.plugins.compose) apply false
    alias(libs.plugins.ksp) apply false
    alias(libs.plugins.room) apply false
}

// Every shared module builds for Android and for the desktop.
subprojects {
    plugins.withId("org.jetbrains.kotlin.multiplatform") {
        extensions.configure<KotlinMultiplatformExtension> {
            jvmToolchain(21)
            jvm("desktop")
            targets.withType<KotlinMultiplatformAndroidLibraryTarget>().configureEach {
                namespace = "com.polskitechnologies.freight.${project.name}"
                compileSdk { version = release(37) { minorApiLevel = 2 } }
                minSdk { version = release(26) }
                compilerOptions { jvmTarget = JvmTarget.JVM_17 }
                // Off by default; without it texts, fonts and map outlines are missing from the APK.
                androidResources { enable = true }
            }
            sourceSets.commonTest.dependencies { implementation(kotlin("test")) }
        }
    }
}
