"""Extracted Slack Home-open recipient check; no brand, client or publication."""
import re


def home_event_target(body, identity):
    """Return only the enrolled app event's human member, otherwise None.

    This preserves the existing event gate, not network authentication. The host
    must authenticate event provenance before calling. It does not grant posting
    rights or trust text, user_id, view or content supplied inside an event.
    """
    event = body.get('event')
    if (body.get('type') != 'event_callback'
            or body.get('team_id') != identity.team_id
            or body.get('api_app_id') != identity.app_id
            or not isinstance(event, dict)
            or event.get('type') != 'app_home_opened'
            or event.get('tab') != 'home'
            or event.get('bot_id') is not None
            or event.get('subtype') is not None):
        return None
    user = event.get('user')
    if (not isinstance(user, str) or re.fullmatch(r'[UW][A-Z0-9]+', user) is None
            or user == identity.bot_user_id):
        return None
    return user
