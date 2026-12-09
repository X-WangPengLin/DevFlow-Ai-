"""Typed policy for the persisted Agent's read-only operations."""

import errno
import socket
from dataclasses import dataclass
from enum import StrEnum
from urllib.error import HTTPError, URLError

from fastapi import HTTPException
from pydantic import ValidationError
from pypdf.errors import PdfReadError
from sqlalchemy.exc import DBAPIError


class Category(StrEnum):
    TRANSIENT = "TRANSIENT"
    TIMEOUT = "TIMEOUT"
    INVALID_REQUEST = "INVALID_REQUEST"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    INTEGRITY_ERROR = "INTEGRITY_ERROR"
    PERMANENT_FAILURE = "PERMANENT_FAILURE"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    CANCELLED = "CANCELLED"


class ToolFailure(Exception):
    """An error emitted by a trusted adapter using an explicit low-cardinality code."""


@dataclass(frozen=True)
class Failure:
    category: Category
    code: str
    retryable: bool = False


_CODES = {
    "unknown_tool": Category.INVALID_REQUEST,
    "invalid_tool_calls": Category.INVALID_REQUEST,
    "out_of_scope_query": Category.PERMISSION_DENIED,
    "invalid_range": Category.INTEGRITY_ERROR,
    "source_mismatch": Category.INTEGRITY_ERROR,
    "model_token_limit": Category.INTEGRITY_ERROR,
}
_TEMPORARY_ERRNOS = {
    errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED,
    errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EPIPE, errno.EAGAIN,
}


def classify(exc: Exception, tool: str) -> Failure:
    if isinstance(exc, ToolFailure):
        code = str(exc)
        return Failure(_CODES.get(code, Category.PERMANENT_FAILURE), code if code in _CODES else "tool_failure")
    if isinstance(exc, ValidationError):
        return Failure(Category.INVALID_REQUEST, "invalid_schema")
    if isinstance(exc, HTTPError):
        if exc.code == 504:
            return Failure(Category.TIMEOUT, "upstream_http_504")
        if exc.code in {429, 502, 503}:
            return Failure(Category.TRANSIENT, f"upstream_http_{exc.code}", True)
        if exc.code in {401, 403}:
            return Failure(Category.PERMISSION_DENIED, f"upstream_http_{exc.code}")
        return Failure(Category.PERMANENT_FAILURE, f"upstream_http_{exc.code}")
    if isinstance(exc, HTTPException):
        if exc.status_code == 409 or (exc.status_code == 400 and tool == "get_document_evidence"):
            return Failure(Category.INTEGRITY_ERROR, "invalid_source")
        if exc.status_code in {401, 403, 404} and tool == "get_document_evidence":
            return Failure(Category.PERMISSION_DENIED, "source_unavailable_in_scope")
        if exc.status_code in {400, 422}:
            return Failure(Category.INVALID_REQUEST, "invalid_request")
        return Failure(Category.PERMANENT_FAILURE, "tool_http_failure")
    if isinstance(exc, URLError):
        if isinstance(exc.reason, OSError):
            return classify(exc.reason, tool)
        return Failure(Category.PERMANENT_FAILURE, "upstream_endpoint_invalid")
    if isinstance(exc, DBAPIError):
        code = getattr(exc.orig, "sqlstate", None)
        if code == "57014":
            return Failure(Category.TIMEOUT, "sql_statement_cancelled", True)
        if exc.connection_invalidated or (code and (code.startswith("08") or code in {"40001", "57P03"})):
            return Failure(Category.TRANSIENT, "database_connection_or_transaction", True)
        if code and (code.startswith("28") or code == "42501"):
            return Failure(Category.PERMISSION_DENIED, "database_access_denied")
        return Failure(Category.PERMANENT_FAILURE, "database_error")
    if isinstance(exc, TimeoutError):
        return Failure(Category.TIMEOUT, "synchronous_timeout")
    if isinstance(exc, socket.gaierror) and exc.errno == socket.EAI_AGAIN:
        return Failure(Category.TRANSIENT, "temporary_dns", True)
    if isinstance(exc, OSError) and exc.errno in _TEMPORARY_ERRNOS:
        return Failure(Category.TRANSIENT, "temporary_connection", True)
    if isinstance(exc, PermissionError):
        return Failure(Category.PERMISSION_DENIED, "local_access_denied")
    if isinstance(exc, (PdfReadError, UnicodeError)):
        return Failure(Category.INTEGRITY_ERROR, "source_decode_failure")
    return Failure(Category.PERMANENT_FAILURE, "unclassified_failure")


def token_charge(reservation: dict, response: dict | None = None) -> dict:
    """Settle per direction. An absent or invalid count leaves its reservation charged."""
    response = response or {}
    tokens = {}
    for direction, field in (("input", "prompt_eval_count"), ("output", "eval_count")):
        measured = response.get(field)
        measured = measured if type(measured) is int and measured >= 0 else None
        tokens[f"reported_{direction}"] = measured
        tokens[f"charged_{direction}"] = measured if measured is not None else reservation[direction]
        tokens[f"reserved_{direction}"] = reservation[direction]
    return tokens
