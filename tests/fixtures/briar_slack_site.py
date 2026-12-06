"""Synthetic test profile only; never install this as a real authority profile."""
from pathlib import Path

OWNER_TEAM_ID = 'TWORKSPACE'
OWNER_USER_ID = 'UOWNER'
POST_SIGNER_ID = 'synthetic@example.invalid'
POST_SIGNER_KEY = Path('/nonexistent/synthetic-post-key.pub')
POST_SIGNER_FINGERPRINT = 'SHA256:synthetic-test-only'
POST_AUTHORITY_REGISTRY = Path('/nonexistent/synthetic-signers')


def build_home_view(logo_url=None):
    return {'type': 'home', 'blocks': [
        {'type': 'section', 'text': {'type': 'plain_text', 'text': 'Synthetic Home'}}]}
