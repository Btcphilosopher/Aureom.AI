plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.android.library)
}

kotlin {
    sourceSets {
        commonMain.dependencies { api(projects.data) }
        getByName("desktopTest").dependencies { implementation(libs.coroutines.test) }
    }
}
