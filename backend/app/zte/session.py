"""Per-router single-session asyncio lock, anti-lockout backoff, and idle logout manager."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import TypeVar

from app.errors import ErrorCode, ZteHubError
from app.schemas import SessionState

T = TypeVar("T")


class RouterSessionManager:
    """Serializes all router operations with an asyncio.Lock and prevents ZTE lockout loops."""

    def __init__(
        self,
        router_id: str,
        logout_callback: Callable[[], Awaitable[None]] | None = None,
        idle_timeout_seconds: float = 120.0,
        base_backoff_seconds: int = 30,
        max_backoff_seconds: int = 900,
    ) -> None:
        self.router_id = router_id
        self.lock = asyncio.Lock()
        self._logout_callback = logout_callback
        self.idle_timeout_seconds = idle_timeout_seconds
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds

        self._authenticated = False
        self._last_activity_at: datetime | None = None
        self._state = SessionState(state="idle", paused=False)

    def set_logout_callback(self, callback: Callable[[], Awaitable[None]]) -> None:
        """Attach or update the async logout callback."""
        self._logout_callback = callback

    @property
    def is_authenticated(self) -> bool:
        return self._authenticated

    def get_state(self) -> SessionState:
        """Return a snapshot of the current SessionState."""
        now = datetime.now(timezone.utc)
        if self._state.paused:
            self._state.state = "paused"
        elif self._state.locked_until is not None:
            if now < self._state.locked_until:
                self._state.state = "locked"
            else:
                self._state.locked_until = None
                self._state.state = "active" if self._authenticated else "idle"
        return self._state.model_copy(deep=True)

    async def _do_logout(self) -> None:
        was_auth = self._authenticated
        self._authenticated = False
        self._last_activity_at = None
        if was_auth and self._logout_callback is not None:
            await self._logout_callback()

    def _apply_login_lockout(self, exc: ZteHubError) -> ZteHubError:
        """Halt retries immediately and compute exponential backoff capped at max_backoff_seconds."""
        self._authenticated = False
        self._last_activity_at = None
        failures = self._state.consecutive_failures
        locking_time = exc.retry_after_seconds or 0
        exp_backoff = self.base_backoff_seconds * (2**failures)
        backoff = min(self.max_backoff_seconds, max(locking_time, exp_backoff))

        self._state.consecutive_failures = failures + 1
        self._state.backoff_seconds = backoff
        self._state.locked_until = datetime.now(timezone.utc) + timedelta(seconds=backoff)
        self._state.state = "locked"
        self._state.last_error_code = exc.code.value

        details = dict(exc.details)
        details.setdefault("original_error_code", exc.code.value)
        return ZteHubError(
            code=ErrorCode.AUTH_LOCKED,
            message=exc.message,
            status_code=423,
            router_id=self.router_id,
            retry_after_seconds=backoff,
            details=details,
        )

    async def run_authenticated(
        self,
        login_fn: Callable[[], Awaitable[None]],
        action_fn: Callable[[], Awaitable[T]],
    ) -> T:
        """Run an authenticated router operation under the per-router asyncio.Lock."""
        async with self.lock:
            now = datetime.now(timezone.utc)

            if self._state.paused:
                self._state.state = "paused"
                raise ZteHubError(
                    code=ErrorCode.POLLING_PAUSED,
                    message=f"Polling is paused for router '{self.router_id}'",
                    status_code=409,
                    router_id=self.router_id,
                )

            if self._state.locked_until is not None:
                if now < self._state.locked_until:
                    remaining = max(1, int((self._state.locked_until - now).total_seconds()))
                    self._state.state = "locked"
                    raise ZteHubError(
                        code=ErrorCode.AUTH_LOCKED,
                        message=(
                            f"Authentication backoff active for router '{self.router_id}'; "
                            f"retry after {remaining}s"
                        ),
                        status_code=423,
                        router_id=self.router_id,
                        retry_after_seconds=remaining,
                        details={"locked_until": self._state.locked_until.isoformat()},
                    )
                self._state.locked_until = None

            if (
                self._authenticated
                and self._last_activity_at is not None
                and (now - self._last_activity_at).total_seconds() > self.idle_timeout_seconds
            ):
                await self._do_logout()

            if not self._authenticated:
                try:
                    await login_fn()
                except ZteHubError as exc:
                    if exc.code in (ErrorCode.AUTH_LOCKED, ErrorCode.SESSION_CONFLICT):
                        raise self._apply_login_lockout(exc) from exc
                    self._authenticated = False
                    self._state.state = "error"
                    self._state.last_error_code = exc.code.value
                    raise
                self._authenticated = True
                self._state.consecutive_failures = 0
                self._state.backoff_seconds = 0
                self._state.locked_until = None
                self._state.last_error_code = None

            try:
                result = await action_fn()
            except ZteHubError as exc:
                if exc.code == ErrorCode.SESSION_CONFLICT:
                    raise self._apply_login_lockout(exc) from exc
                if exc.code == ErrorCode.AUTH_LOCKED:
                    raise self._apply_login_lockout(exc) from exc
                if exc.code == ErrorCode.ROUTER_UNREACHABLE:
                    self._authenticated = False
                    self._state.state = "error"
                self._state.last_error_code = exc.code.value
                raise

            completed_at = datetime.now(timezone.utc)
            self._last_activity_at = completed_at
            self._state.last_poll_at = completed_at
            self._state.last_error_code = None
            self._state.state = "active"
            return result

    async def check_idle_expiry(self) -> bool:
        """Log out cleanly if the session has exceeded idle_timeout_seconds."""
        async with self.lock:
            if not self._authenticated or self._last_activity_at is None:
                return False
            elapsed = (datetime.now(timezone.utc) - self._last_activity_at).total_seconds()
            if elapsed > self.idle_timeout_seconds:
                await self._do_logout()
                if not self._state.paused and self._state.locked_until is None:
                    self._state.state = "idle"
                return True
            return False

    async def invalidate_session(self) -> None:
        """Mark the current session unauthenticated without triggering lockout."""
        async with self.lock:
            self._authenticated = False
            self._last_activity_at = None
            if not self._state.paused and self._state.locked_until is None:
                self._state.state = "idle"

    async def pause(self) -> SessionState:
        """Pause polling and immediately perform a clean logout."""
        async with self.lock:
            self._state.paused = True
            await self._do_logout()
            self._state.state = "paused"
            return self.get_state()

    async def resume(self) -> SessionState:
        """Resume polling (respecting any active lockout window)."""
        async with self.lock:
            self._state.paused = False
            now = datetime.now(timezone.utc)
            if self._state.locked_until is not None and now < self._state.locked_until:
                self._state.state = "locked"
            else:
                self._state.locked_until = None
                self._state.state = "active" if self._authenticated else "idle"
            return self.get_state()

    async def logout(self) -> None:
        """Perform a clean logout under lock (used on shutdown or manual logout)."""
        async with self.lock:
            await self._do_logout()
            if not self._state.paused and self._state.locked_until is None:
                self._state.state = "idle"
