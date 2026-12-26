plugins { `java-library` }

version = "0.1.0"

java { toolchain { languageVersion = JavaLanguageVersion.of(21) } }

dependencies {
    testImplementation(platform("org.junit:junit-bom:5.11.4"))
    testImplementation("org.junit.jupiter:junit-jupiter")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

tasks.test { useJUnitPlatform() }

tasks.register("resolveDependencies") {
    description = "Download everything needed to build and test offline"
    val classpaths = configurations.matching { it.isCanBeResolved && it.name.endsWith("Classpath") }
    doLast { classpaths.forEach { it.resolve() } }
}
