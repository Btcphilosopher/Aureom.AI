# Barclays Nexus — developer commands (local, without Docker). Run `make help`.
.PHONY: help setup migrate bootstrap seed reset api web test test-unit openapi verify-audit

help:             ## List commands
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*##/ —/'

setup:            ## Create the Python venv and install frontend dependencies
	cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
	cd frontend && npm install

migrate:          ## Apply database migrations
	cd backend && .venv/bin/alembic upgrade head

bootstrap:        ## Sync role catalogue, currencies and desks
	cd backend && .venv/bin/python -m nexus.cli bootstrap

seed: migrate     ## Load the synthetic development dataset
	cd backend && .venv/bin/python -m nexus.cli seed

reset:            ## Rebuild the development schema from migrations and reseed
	cd backend && .venv/bin/alembic downgrade base && .venv/bin/alembic upgrade head && .venv/bin/python -m nexus.cli seed

api:              ## Run the API with auto-reload on :8000
	cd backend && .venv/bin/uvicorn nexus.main:app --reload --port 8000

web:              ## Run the web app on :3000
	cd frontend && npm run dev

test:             ## Unit + integration tests (needs PostgreSQL; uses database nexus_test)
	cd backend && .venv/bin/python -m pytest -o addopts="" -q

test-unit:        ## Unit tests only (no database)
	cd backend && .venv/bin/python -m pytest -o addopts="" -q tests/unit

openapi:          ## Regenerate docs/openapi.json
	cd backend && .venv/bin/python -m nexus.cli export-openapi ../docs/openapi.json

verify-audit:     ## Verify the audit hash chain of the development database
	cd backend && .venv/bin/python -m nexus.cli verify-audit
