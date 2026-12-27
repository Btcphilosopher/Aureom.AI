plugins {
    kotlin("jvm") version "2.1.21"
    kotlin("plugin.serialization") version "2.1.21"
    id("org.jetbrains.kotlin.plugin.compose") version "2.1.21"
    id("org.jetbrains.compose") version "1.8.2"
}

version = "0.1.0"

kotlin { jvmToolchain(21) }

dependencies {
    implementation(compose.desktop.currentOs)
    implementation(compose.material3)
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.8.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-swing:1.10.2")
    testImplementation(kotlin("test"))
}

compose.desktop {
    application {
        mainClass = "dashboard.MainKt"
        nativeDistributions { packageName = "electricity-network-frequency-monitor" }
    }
}

tasks.test {
    useJUnitPlatform()
    inputs.dir("../contract") // the contract tests read it, so a change must rerun them
}

tasks.register<JavaExec>("snapshot") {
    description = "Draw every screen from the contract examples into build/snapshots, without a display"
    mainClass = "dashboard.SnapshotKt"
    classpath = sourceSets.main.get().runtimeClasspath
    args("../contract", layout.buildDirectory.dir("snapshots").get().asFile.path)
}

tasks.register("resolveDependencies") {
    description = "Download everything needed to build and test offline"
    val classpaths = configurations.matching { it.isCanBeResolved && it.name.endsWith("Classpath") }
    doLast { classpaths.forEach { it.resolve() } }
}
