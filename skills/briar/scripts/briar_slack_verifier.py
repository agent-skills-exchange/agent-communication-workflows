#!/usr/bin/env python3
"""Bounded client for Briar's independently hosted passkey verifier."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable


class VerifierError(RuntimeError):
    """A fixed, non-secret verifier failure."""


@dataclass(frozen=True)
class VerifierClient:
    base_url: str
    timeout_seconds: int = 8
    opener: Callable[..., Any] = urllib.request.urlopen

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlsplit(self.base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise VerifierError("verifier URL must be an HTTPS origin")
        if not 1 <= self.timeout_seconds <= 15:
            raise VerifierError("verifier timeout is invalid")

    @property
    def origin(self) -> tuple[str, str, int | None]:
        parsed = urllib.parse.urlsplit(self.base_url)
        return parsed.scheme, str(parsed.hostname), parsed.port

    def _request(self, request: urllib.request.Request) -> dict[str, Any]:
        try:
            with self.opener(request, timeout=self.timeout_seconds) as response:
                if getattr(response, "status", 200) != 200:
                    raise VerifierError("passkey verifier returned an error")
                raw = response.read(65_537)
                if len(raw) > 65_536:
                    raise VerifierError("passkey verifier response is too large")
        except VerifierError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise VerifierError("passkey verifier is unavailable") from exc
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise VerifierError("passkey verifier response is malformed") from exc
        if not isinstance(body, dict):
            raise VerifierError("passkey verifier response is malformed")
        return body

    def register(self, challenge: dict[str, Any]) -> str:
        encoded = json.dumps(
            challenge, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        request = urllib.request.Request(
            urllib.parse.urljoin(self.base_url.rstrip("/") + "/", "v1/ceremonies"),
            data=encoded,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        body = self._request(request)
        ceremony_url = body.get("ceremony_url")
        if not isinstance(ceremony_url, str):
            raise VerifierError("passkey verifier omitted the ceremony URL")
        parsed = urllib.parse.urlsplit(ceremony_url)
        if (parsed.scheme, parsed.hostname, parsed.port) != self.origin:
            raise VerifierError("passkey verifier returned the wrong ceremony origin")
        return ceremony_url

    def receipt(self, nonce: str) -> dict[str, Any]:
        if not isinstance(nonce, str) or not nonce or "/" in nonce:
            raise VerifierError("challenge nonce is invalid")
        path = "v1/receipts/" + urllib.parse.quote(nonce, safe="")
        request = urllib.request.Request(
            urllib.parse.urljoin(self.base_url.rstrip("/") + "/", path),
            headers={"Accept": "application/json"},
            method="GET",
        )
        return self._request(request)

