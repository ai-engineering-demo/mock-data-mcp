"""FastAPI routes that call data_service (SPEC 3.4 rest.py, assignment section 4)."""

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import data_service, sql_guard

logger = logging.getLogger(__name__)

INTERFACE = "rest"

router = APIRouter()


class QueryRequest(BaseModel):
    sql: str


def _response(result: dict[str, Any], unknown_table_is_404: bool = False) -> JSONResponse:
    """200 for every result, except 404 for an unknown table on schema/sample."""
    status_code = 200
    if (
        unknown_table_is_404
        and not result["ok"]
        and result["error"]["code"] == sql_guard.TABLE_NOT_ALLOWED
    ):
        status_code = 404
    return JSONResponse(result, status_code=status_code)


async def request_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Malformed request (bad JSON body, missing field, wrong query type) -> 400."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    details = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in errors
    )
    logger.info(
        "interface=%s operation=%s %s status=%s",
        INTERFACE,
        request.method,
        request.url.path,
        data_service.INVALID_ARGUMENT,
    )
    body = {
        "ok": False,
        "error": {
            "code": data_service.INVALID_ARGUMENT,
            "message": f"Malformed request: {details}",
        },
    }
    return JSONResponse(body, status_code=400)


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/tables")
def list_tables() -> JSONResponse:
    return _response(data_service.logged_call(INTERFACE, "list_tables", data_service.list_tables))


@router.get("/tables/{table}/schema")
def get_table_schema(table: str) -> JSONResponse:
    result = data_service.logged_call(
        INTERFACE, "get_table_schema", data_service.get_table_schema, table=table
    )
    return _response(result, unknown_table_is_404=True)


@router.get("/tables/{table}/sample")
def get_table_sample(table: str, limit: int = 5) -> JSONResponse:
    result = data_service.logged_call(
        INTERFACE, "get_table_sample", data_service.get_table_sample, table=table, limit=limit
    )
    return _response(result, unknown_table_is_404=True)


@router.post("/query")
def execute_readonly_query(request: QueryRequest) -> JSONResponse:
    result = data_service.logged_call(
        INTERFACE,
        "execute_readonly_query",
        data_service.execute_readonly_query,
        sql=request.sql,
    )
    return _response(result)
