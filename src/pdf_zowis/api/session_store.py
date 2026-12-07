"""Ephemeral RAM-only session store with TTL and explicit zero-byte memory wiping (NFR-5.4)."""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field


def _secure_wipe(buf: bytearray | None) -> None:
    if buf is not None:
        buf[:] = b"\x00" * len(buf)
        buf.clear()


@dataclass
class EphemeralSession:
    session_id: str
    document_name: str
    original_pdf: bytearray
    password: str | None = None
    sanitized_pdf: bytearray | None = None
    created_at: float = field(default_factory=time.monotonic)
    last_accessed_at: float = field(default_factory=time.monotonic)

    def wipe(self) -> None:
        _secure_wipe(self.original_pdf)
        _secure_wipe(self.sanitized_pdf)
        self.sanitized_pdf = None
        if self.password:
            self.password = None


class RamSessionStore:
    """Thread-safe RAM-only store for active PDF inspection/sanitization sessions."""

    def __init__(self, ttl_seconds: float = 900.0) -> None:
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._sessions: dict[str, EphemeralSession] = {}

    def _purge_expired_locked(self, now: float) -> None:
        expired_ids = [
            sid
            for sid, sess in self._sessions.items()
            if (now - sess.last_accessed_at) > self._ttl
        ]
        for sid in expired_ids:
            sess = self._sessions.pop(sid)
            sess.wipe()

    def create(
        self, document_name: str, pdf_bytes: bytes, password: str | None = None
    ) -> EphemeralSession:
        now = time.monotonic()
        sid = secrets.token_urlsafe(24)
        session = EphemeralSession(
            session_id=sid,
            document_name=document_name,
            original_pdf=bytearray(pdf_bytes),
            password=password,
            created_at=now,
            last_accessed_at=now,
        )
        with self._lock:
            self._purge_expired_locked(now)
            self._sessions[sid] = session
        return session

    def get(self, session_id: str) -> EphemeralSession | None:
        now = time.monotonic()
        with self._lock:
            self._purge_expired_locked(now)
            sess = self._sessions.get(session_id)
            if sess is not None:
                sess.last_accessed_at = now
            return sess

    def set_sanitized(self, session_id: str, clean_bytes: bytes) -> bool:
        now = time.monotonic()
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                return False
            _secure_wipe(sess.sanitized_pdf)
            sess.sanitized_pdf = bytearray(clean_bytes)
            sess.last_accessed_at = now
            return True

    def delete(self, session_id: str) -> bool:
        with self._lock:
            sess = self._sessions.pop(session_id, None)
            if sess is None:
                return False
            sess.wipe()
            return True

    def clear_all(self) -> int:
        with self._lock:
            count = len(self._sessions)
            for sess in self._sessions.values():
                sess.wipe()
            self._sessions.clear()
            return count

    def active_count(self) -> int:
        now = time.monotonic()
        with self._lock:
            self._purge_expired_locked(now)
            return len(self._sessions)
