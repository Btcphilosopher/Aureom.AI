plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.android.library)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.compose)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(projects.core)
            api(libs.compose.foundation)
            implementation(libs.compose.resources)
            implementation(libs.ktor.json)
        }
        androidMain.dependencies { implementation(libs.maplibre) }
    }
}

compose.resources { packageOfResClass = "com.polskitechnologies.freight.maps.resources" }
