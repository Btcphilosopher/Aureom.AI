# Building Electricity Network Frequency Monitor

Written by GENII CODE at export from `genii.json`. Run the commands from the project root, components in this order.

## Tools

| Tool | Version used |
|---|---|
| Rscript | Rscript (R) version 4.3.3 (2024-02-29) |
| cargo | cargo 1.100.1 (3acc79c0c 2026-11-05) |
| gradle | Gradle 8.14.9 |
| java | openjdk version "21.0.13.1" 2026-11-17 |
| python3 | Python 3.13.18 |
| rustc | rustc 1.100.1 (20ddd0171 2026-11-25) |

## kernel (Rust)

Resolve:

```bash
cargo fetch --manifest-path rust/Cargo.toml
```

Compile:

```bash
cargo build --release --offline --manifest-path rust/Cargo.toml
```

Test:

```bash
cargo test --offline --manifest-path rust/Cargo.toml
```


## statistics (R)

Test:

```bash
Rscript r/run_tests.R
```

<details><summary>2 packages with exact versions</summary>

- jsonlite==1.8.8
- testthat==3.2.1

</details>

## engine (Python)

Resolve:

```bash
pip install --quiet -e "python[dev]"
```

Compile:

```bash
python -m compileall -q python
```

Generate:

```bash
python -m gridfreq.contract contract
```

Test:

```bash
python -m pytest python -q --junitxml=python/test-results.xml -p no:cacheprovider
```

<details><summary>24 packages with exact versions</summary>

- Pygments==2.21.1
- annotated-doc==0.0.7
- annotated-types==0.8.0
- anyio==4.16.0
- click==8.5.1
- fastapi==0.168.5
- h11==0.16.0
- httpcore2==2.18.2
- httpx2==2.18.2
- idna==3.22
- iniconfig==2.3.1
- numpy==2.5.5
- opentelemetry-api==1.46.2
- packaging==26.4
- pluggy==1.7.0
- pydantic==2.14.4
- pydantic_core==2.50.5
- pytest==9.2.0
- ruff==0.17.8
- starlette==1.11.2
- truststore==0.10.5
- typing-inspection==0.4.5
- typing_extensions==4.16.0
- uvicorn==0.58.0

</details>

## dashboard (Kotlin)

Resolve:

```bash
gradle -p kotlin --console=plain --no-daemon testClasses resolveDependencies
```

Compile:

```bash
gradle -p kotlin --console=plain --no-daemon --offline testClasses
```

Test:

```bash
gradle -p kotlin --console=plain --no-daemon --offline test --rerun
```

<details><summary>6 packages with exact versions</summary>

- jvm==2.1.21
- org.jetbrains.compose==1.8.2
- org.jetbrains.kotlin.plugin.compose==2.1.21
- org.jetbrains.kotlinx:kotlinx-coroutines-swing==1.10.2
- org.jetbrains.kotlinx:kotlinx-serialization-json==1.8.1
- plugin.serialization==2.1.21

</details>

Python commands expect an active virtual environment. `python -m venv .venv && . .venv/bin/activate` creates one.
