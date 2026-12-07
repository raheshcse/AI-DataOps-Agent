"""Read-only multi-database explorer (``/api/v1/databases``).

Four fixed sources (see ``app.db.explorer.SPECS``). Each response names its own source and is never combined with
another. Nothing here accepts SQL, writes, imports, recovers or touches the governance ledger. Access needs
``database:read``. Errors carry a short reason code, never a driver message, a server detail or a login name.
"""

from __future__ import annotations

from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from app.api.v1.errors import ApiError
from app.api.v1.security import Caller, require
from app.config import get_settings
from app.db.explorer import DEFAULT_PAGE_SIZE, MAX_PAGE, MAX_PAGE_SIZE, DatabaseExplorer, ExplorerError

router = APIRouter(tags=["databases"], prefix="/databases")
_STATUS = {"unknown_database": 404, "table_not_found": 404, "invalid_page": 422, "invalid_name": 422}
_KEY = Annotated[str, Path(pattern=r"^[a-z_]{2,20}$")]
_NAME = Annotated[str, Path(min_length=1, max_length=128)]


def _explorer(request: Request) -> DatabaseExplorer:
    factory: Callable[[], DatabaseExplorer] | None = getattr(request.app.state, "database_explorer_factory", None)
    if factory is not None:
        return factory()
    try:
        return DatabaseExplorer(get_settings())
    except ValidationError as exc:
        raise ApiError(503, "databases_misconfigured", "The database settings are invalid.") from exc


async def _call(fn: Callable[[], Any]) -> Any:
    try:
        return await run_in_threadpool(fn)
    except ExplorerError as exc:
        raise ApiError(_STATUS.get(exc.code, 503), "database_" + exc.code, exc.message) from exc


@router.get("")
async def list_databases(request: Request, response: Response, _: Caller = Depends(require("database:read"))) -> dict[str, Any]:
    """Health of every source, checked independently. One database being down never changes another's entry."""
    response.headers["Cache-Control"] = "no-store"
    explorer = _explorer(request)
    return {"items": await run_in_threadpool(explorer.health_all),
            "note": "Each database is a separate data source. Records are never combined across databases."}


@router.get("/{key}")
async def database_health(key: _KEY, request: Request, response: Response, _: Caller = Depends(require("database:read"))) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    explorer = _explorer(request)
    return await _call(lambda: explorer.health(key))


@router.get("/{key}/tables")
async def database_tables(key: _KEY, request: Request, response: Response, _: Caller = Depends(require("database:read"))) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    explorer = _explorer(request)
    return await _call(lambda: explorer.tables(key))


@router.get("/{key}/tables/{schema}/{table}")
async def database_rows(key: _KEY, schema: _NAME, table: _NAME, request: Request, response: Response,
                        page: int = Query(1, ge=1, le=MAX_PAGE), page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
                        _: Caller = Depends(require("database:read"))) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    explorer = _explorer(request)
    return await _call(lambda: explorer.rows(key, schema, table, page=page, page_size=page_size))
