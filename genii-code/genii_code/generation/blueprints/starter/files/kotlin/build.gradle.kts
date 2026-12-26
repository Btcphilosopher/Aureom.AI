plugins { kotlin("jvm") version "2.1.21" }

version = "0.1.0"

kotlin { jvmToolchain(21) }

dependencies { testImplementation(kotlin("test")) }

tasks.test { useJUnitPlatform() }

tasks.register("resolveDependencies") {
    description = "Download everything needed to build and test offline"
    val classpaths = configurations.matching { it.isCanBeResolved && it.name.endsWith("Classpath") }
    doLast { classpaths.forEach { it.resolve() } }
}
