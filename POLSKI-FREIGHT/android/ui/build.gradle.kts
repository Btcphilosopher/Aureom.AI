plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.android.library)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.compose)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(projects.data)
            api(projects.localisation)
            api(projects.maps)
            api(projects.navigation)
            api(projects.tracking)
            api(libs.compose.foundation)
            api(libs.compose.material3)
            implementation(libs.compose.resources)
        }
        androidMain.dependencies { implementation(libs.activity.compose) }
        getByName("desktopTest").dependencies {
            implementation(compose.desktop.currentOs)
            implementation(libs.compose.ui.test)
        }
    }
}

compose.resources { packageOfResClass = "com.polskitechnologies.freight.ui.resources" }
