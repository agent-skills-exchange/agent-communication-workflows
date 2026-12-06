"""Credential-safe requests to Briar's fixed local bridge listener."""

from __future__ import annotations

import os
import stat
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class BridgeSecurityError(ValueError):
    """A fixed, non-secret bridge-boundary error."""


def read_bridge_token(path: Path) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            details = os.fstat(handle.fileno())
            if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_mode & 0o077:
                raise BridgeSecurityError("bridge token must be an owned, owner-only regular file")
            token = handle.read(4097).strip()
        if not token or len(token) > 4096 or any(ord(character) < 33 or ord(character) > 126 for character in token):
            raise BridgeSecurityError("bridge token format is invalid")
        return token
    except (OSError, UnicodeError) as error:
        raise BridgeSecurityError("private bridge token is unavailable") from error


def validate_bridge_url(url: str) -> None:
    try:
        parsed = urllib.parse.urlsplit(url)
        valid = (
            isinstance(url, str)
            and all(ord(character) >= 33 for character in url)
            and parsed.scheme in {"http", "https"}
            and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            and parsed.port == 18080
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
            and parsed.path.startswith("/api/")
            and ".." not in urllib.parse.unquote(parsed.path).split("/")
        )
    except (ValueError, TypeError) as error:
        raise BridgeSecurityError("bridge URL is invalid") from error
    if not valid:
        raise BridgeSecurityError("authenticated bridge requests require the fixed local port and API path")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request: Any, response: Any, code: int,
                         message: str, headers: Any, new_url: str) -> None:
        raise urllib.error.HTTPError(request.full_url, code, "bridge redirects are denied", headers, None)


def open_bridge(request: urllib.request.Request, *, timeout: int) -> Any:
    validate_bridge_url(request.full_url)
    if not isinstance(timeout, int) or not 0 < timeout <= 120:
        raise BridgeSecurityError("bridge request timeout is invalid")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return opener.open(request, timeout=timeout)
