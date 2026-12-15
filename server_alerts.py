"""Decides when admins should be told that a server went down or came back.

Pure logic with no I/O so it is easy to test: the bot probes the servers, feeds the
results to ``ServerAlertTracker.update`` and sends whatever message it returns.
"""
from __future__ import annotations

REMINDER_SECONDS = 6 * 3600


class ServerAlertTracker:
    def __init__(self, reminder_seconds: float = REMINDER_SECONDS):
        self.reminder_seconds = float(reminder_seconds)
        self._down_since: dict[str, float] = {}
        self._last_alert: dict[str, float] = {}

    def is_down(self, name: str) -> bool:
        return name in self._down_since

    def update(self, name: str, ok: bool, now: float) -> tuple[str, float] | None:
        """Returns None, ("down", 0), ("still_down", seconds_down) or ("recovered", seconds_down)."""
        if ok:
            since = self._down_since.pop(name, None)
            self._last_alert.pop(name, None)
            if since is None:
                return None
            return "recovered", max(now - since, 0.0)
        if name not in self._down_since:
            self._down_since[name] = now
            self._last_alert[name] = now
            return "down", 0.0
        if now - self._last_alert.get(name, now) >= self.reminder_seconds:
            self._last_alert[name] = now
            return "still_down", max(now - self._down_since[name], 0.0)
        return None

    def forget(self, name: str) -> None:
        """Stop tracking a service (for example when its sales are switched off)."""
        self._down_since.pop(name, None)
        self._last_alert.pop(name, None)
