"""Structured error codes and exception classes for ZTE Router Hub."""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Canonical machine-readable error codes mapped to HTTP status codes."""

    AUTH_LOCKED = "AUTH_LOCKED"
    SESSION_CONFLICT = "SESSION_CONFLICT"
    PERMISSION_DENIED_USER_ROLE = "PERMISSION_DENIED_USER_ROLE"
    ROUTER_UNREACHABLE = "ROUTER_UNREACHABLE"
    UNSUPPORTED_TAG = "UNSUPPORTED_TAG"
    DANGER_ZONE_BLOCKED = "DANGER_ZONE_BLOCKED"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    ROUTER_NOT_FOUND = "ROUTER_NOT_FOUND"
    POLLING_PAUSED = "POLLING_PAUSED"
    LOCATION_PERMISSION_REQUIRED = "LOCATION_PERMISSION_REQUIRED"
    WIFI_SCAN_UNAVAILABLE = "WIFI_SCAN_UNAVAILABLE"
    WRITE_NOT_PERSISTED = "WRITE_NOT_PERSISTED"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.AUTH_LOCKED: 423,
    ErrorCode.SESSION_CONFLICT: 409,
    ErrorCode.PERMISSION_DENIED_USER_ROLE: 403,
    ErrorCode.ROUTER_UNREACHABLE: 503,
    ErrorCode.UNSUPPORTED_TAG: 501,
    ErrorCode.DANGER_ZONE_BLOCKED: 403,
    ErrorCode.CONFIRMATION_REQUIRED: 400,
    ErrorCode.ROUTER_NOT_FOUND: 404,
    ErrorCode.POLLING_PAUSED: 409,
    ErrorCode.LOCATION_PERMISSION_REQUIRED: 403,
    ErrorCode.WIFI_SCAN_UNAVAILABLE: 503,
    ErrorCode.WRITE_NOT_PERSISTED: 422,
}


class ZteHubError(Exception):
    """Application domain exception serialized into ErrorResponse."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int | None = None,
        router_id: str | None = None,
        retry_after_seconds: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code if status_code is not None else ERROR_HTTP_STATUS.get(code, 500)
        self.router_id = router_id
        self.retry_after_seconds = retry_after_seconds
        self.details: dict[str, Any] = dict(details) if details is not None else {}

    def to_error_response(self) -> dict[str, Any]:
        """Serialize exception into the canonical JSON error envelope."""
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "router_id": self.router_id,
                "retry_after_seconds": self.retry_after_seconds,
                "details": dict(self.details),
            }
        }
