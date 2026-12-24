import org.jetbrains.compose.desktop.application.dsl.TargetFormat

plugins {
    kotlin("jvm") version "2.1.21"
    id("org.jetbrains.kotlin.plugin.compose") version "2.1.21"
    id("org.jetbrains.compose") version "1.8.2"
}

group = "ai.aureom.genii"
version = "0.1.0"

kotlin {
    jvmToolchain(21)
}

dependencies {
    implementation(compose.desktop.currentOs)
    implementation(compose.material3)
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.8.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-swing:1.10.2")
    testImplementation(kotlin("test"))
}

compose.desktop {
    application {
        mainClass = "ai.aureom.genii.dashboard.MainKt"
        nativeDistributions {
            targetFormats(TargetFormat.Deb, TargetFormat.Dmg, TargetFormat.Msi)
            packageName = "genii-continual-dashboard"
            packageVersion = "1.0.0"
        }
    }
}

tasks.test {
    useJUnitPlatform()
}

// Headless check against a running API: renders one section to a PNG from live telemetry.
//   gradle snapshot -Purl=http://127.0.0.1:8470 -Psection=0 -Pout=build/snapshots/engine.png
tasks.register<JavaExec>("snapshot") {
    group = "verification"
    description = "Render a dashboard section from a running GENII-CONTINUAL API to a PNG (headless)"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("ai.aureom.genii.dashboard.MainKt")
    jvmArgs("-Djava.awt.headless=true")
    val url = (project.findProperty("url") as String?) ?: "http://127.0.0.1:8470"
    val section = (project.findProperty("section") as String?) ?: "0"
    val out = (project.findProperty("out") as String?) ?: layout.buildDirectory.file("snapshots/section-$section.png").get().asFile.path
    val size = (project.findProperty("size") as String?) ?: "1600x1000"
    args("--url", url, "--section", section, "--snapshot", out, "--size", size)
    doFirst { file(out).parentFile.mkdirs() }
}
