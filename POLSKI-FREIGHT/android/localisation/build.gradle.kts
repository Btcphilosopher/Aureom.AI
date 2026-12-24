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
            api(libs.compose.runtime)
            api(libs.compose.resources)
            implementation(libs.compose.foundation)
        }
    }
}

compose.resources {
    publicResClass = true
    packageOfResClass = "com.polskitechnologies.freight.localisation"
}
