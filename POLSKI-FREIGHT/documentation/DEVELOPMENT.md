# Development and tests

## Without Docker

Needed: PostgreSQL 16 with PostGIS, Redis, Python 3.12, Rust, JDK 21. The defaults expect a database
`polski_freight` with user and password `polski`.

```bash
pip install -r backend/requirements-dev.txt
```

```bash
(cd services && cargo build --release)
```

```bash
alembic upgrade head && python -m database.seed --demo
```

Then, each in its own terminal:

```bash
PORT=8081 services/target/release/matching_engine
```

```bash
PORT=8082 services/target/release/route_engine
```

```bash
PF_SIMULATE_TELEMATICS=1 uvicorn backend.main:app
```

```bash
python -m services.notification_engine.worker
```

## Tests

```bash
python -m pytest
```

The Python tests use their own database `polski_freight_test`, which they **empty first**, and start
the engines themselves.

```bash
(cd services && cargo test --release)
```

```bash
(cd android && ./gradlew desktopTest)
```

Two more tests drive the complete app against a running server and are skipped without one. They need a
freshly loaded demo market.

```bash
cd android && PF_LIVE_SERVER=http://localhost:8000 ./gradlew :ui:desktopTest --tests '*JourneyTest' --rerun
```

```bash
cd android && PF_LIVE_SERVER=http://localhost:8000 PF_GALLERY=/tmp/gallery PF_SHARPNESS=2 ./gradlew :ui:desktopTest --tests '*GalleryTest' --rerun
```

`JourneyTest` goes from publication to payment as six different people. `GalleryTest` photographs the
screens; `PF_SCENES` limits it to names containing one of the given words.

## Conventions

- Texts are in `android/localisation/src/commonMain/composeResources/values` (Polish) and `values-en`,
  never in code. A test compares both files and the agreed terms.
- `ruff check .` and `ruff format .` for Python, `cargo fmt` for Rust.
- `database/reference/build_network.py` generates the planning network, `build_outlines.py` the
  country outlines.
