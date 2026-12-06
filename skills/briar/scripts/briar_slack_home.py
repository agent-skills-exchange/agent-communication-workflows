"""Existing event-bound Home publication; private view/pins are required source."""
from __future__ import annotations

import re
from typing import Any
from briar_slack_site import build_home_view


def publish_home_for_event(
    body: dict[str, Any], identity: Any, client: Any, *, logo_url: str | None = None
) -> dict[str, Any]:
    """Bind publication to an enrolled app's exact Home-open event, never chat text."""
    event = body.get("event")
    if (body.get("type") != "event_callback"
            or body.get("team_id") != identity.team_id
            or body.get("api_app_id") != identity.app_id
            or not isinstance(event, dict)
            or event.get("type") != "app_home_opened"
            or event.get("tab") != "home"
            or event.get("bot_id") is not None
            or event.get("subtype") is not None):
        return {"home": "ignored"}
    user = event.get("user")
    if (not isinstance(user, str) or re.fullmatch(r"[UW][A-Z0-9]+", user) is None
            or user == identity.bot_user_id):
        return {"home": "ignored"}
    # No token, content, user, view ID or API response is included in diagnostics.
    try:
        result = client.views_publish(user_id=user, view=build_home_view(logo_url))
        return {"home": "published" if result.get("ok") is True else "failed"}
    except Exception:
        return {"home": "failed"}

