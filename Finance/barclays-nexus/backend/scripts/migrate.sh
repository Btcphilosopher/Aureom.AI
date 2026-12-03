#!/bin/sh
# Container entry for the one-shot "migrate" service: schema migrations, reference-data bootstrap and,
# in development only, the synthetic dataset.
set -e
alembic upgrade head
python -m nexus.cli bootstrap
if [ "${NEXUS_ENVIRONMENT}" = "development" ]; then
  python -m nexus.cli seed
fi
