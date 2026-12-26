"""HTTP API: the same five operations for every table, described at /docs."""

from typing import Annotated, Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response

from @{pkg} import __version__
from @{pkg}.database import Database
from @{pkg}.models import TABLES
from @{pkg}.repository import Conflict, Invalid, NotFound, Repository


def create_app(database: Database) -> FastAPI:
    app = FastAPI(title="@{title}", version=__version__)

    for error, status in ((NotFound, 404), (Conflict, 409), (Invalid, 422)):
        app.add_exception_handler(error, lambda _, exc, status=status: JSONResponse({"detail": str(exc)}, status))

    for table, model in TABLES.items():
        _routes(app, table, model, Repository(database, table))
    return app


def _routes(app: FastAPI, table: str, model: Any, repository: Repository) -> None:
    @app.get(f"/{table}", tags=[table], name=f"list_{table}")
    def list_rows(request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100, offset: Annotated[int, Query(ge=0)] = 0) -> list[dict]:
        """Rows in order of creation. Any column can be used as a filter, for example `?@{example_filter}=1`."""
        filters = {k: v for k, v in request.query_params.items() if k not in ("limit", "offset")}
        return repository.list(filters, limit, offset)

    @app.post(f"/{table}", status_code=201, tags=[table], name=f"create_{table}")
    def create(record: model) -> dict:
        return repository.create(record)

    @app.get(f"/{table}/{{row_id}}", tags=[table], name=f"get_{table}")
    def get(row_id: int) -> dict:
        return repository.get(row_id)

    @app.put(f"/{table}/{{row_id}}", tags=[table], name=f"update_{table}")
    def update(row_id: int, record: model) -> dict:
        return repository.update(row_id, record)

    @app.delete(f"/{table}/{{row_id}}", status_code=204, tags=[table], name=f"delete_{table}")
    def delete(row_id: int) -> Response:
        repository.delete(row_id)
        return Response(status_code=204)
