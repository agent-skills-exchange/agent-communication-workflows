"""Synthetic, noninstalled private-profile stand-in for offline source tests only."""
import atexit
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/briar/scripts'
sys.path.insert(0, str(SCRIPTS))
TEMPORARIES = []


def configure(root=None):
    if root is None:
        directory = tempfile.TemporaryDirectory(prefix='briar-offline-lease-')
        TEMPORARIES.append(directory)
        atexit.register(directory.cleanup)
        root = Path(directory.name)
    site = ModuleType('briar_whatsapp_site')
    site.SHARE = Path(root) / 'share'
    site.LEASES = site.SHARE / 'chat-leases.json'
    site.LEGACY_DUTY = site.SHARE / 'duty.json'
    site.ALLOWLIST = Path(root) / 'allow.json'
    site.ALEX_JIDS = {'15550000001', '15550000001@s.whatsapp.net'}
    site.GROUP_POLICY = site.ALLOWLIST
    site.GROUP_POLICY_LOCK = site.ALLOWLIST.with_suffix('.json.group-policy.lock')
    site.LIST_ALLOWLIST = site.ALLOWLIST
    site.LIST_ALLOWLIST_LOCK = site.GROUP_POLICY_LOCK
    site.BAN_ROOT = Path(root) / 'moderation'
    site.STRIKES = site.BAN_ROOT / 'problem-strikes.json'
    site.BANNED = site.BAN_ROOT / 'banned.json'
    site.RATE_STATE = site.SHARE / 'wake-rate-limit.json'
    site.MESSAGE_DB = Path(root) / 'messages.db'
    site.STATUS_TOKEN_FILE = Path(root) / 'bridge-token'
    site.PREFLIGHT_TOKEN_FILE = site.STATUS_TOKEN_FILE
    site.PENDING_STATE = site.SHARE / 'pending-wakes.json'
    site.PENDING_SHARE = site.SHARE
    site.PENDING_ALLOWLIST = site.ALLOWLIST
    site.PENDING_BOT = '15550000005'
    site.PENDING_VOICE_GUIDANCE = ' Synthetic media: separate approval required.'
    site.QR_BRIDGE_DIR = str(Path(root) / 'bridge')
    site.QR_FILE = str(Path(root) / 'qr-test-only.txt')
    site.QR_DEVICE_DB = str(Path(root) / 'device-test-only.db')
    site.QR_BOT_NUMBER = '+1 555 000 0005'
    site.QR_PAUSE_FLAG = str(Path(root) / 'WA-BLOCKED-TEST-ONLY')
    site.QR_INTERPRETERS = ()
    site.READER_ALLOWLIST = site.ALLOWLIST
    site.READER_BOT = '15550000005'
    site.REPLAY_TOKEN_FILE = site.STATUS_TOKEN_FILE
    site.REPLAY_OUTBOX = Path(root) / 'outbox'
    site.REPLAY_STORE = Path(root) / 'media-store'
    site.REPLAY_PRINCIPAL = '15550000001'
    site.STATUS_ALLOWLIST = site.ALLOWLIST
    site.WEBHOOK_STATE = site.SHARE / 'inbox-watch-state.json'
    site.WEBHOOK_RATE_STATE = site.RATE_STATE
    site.WEBHOOK_BACKLOG_STATE = site.SHARE / 'backlog.json'
    site.WEBHOOK_LOG = site.SHARE / 'webhook.log'
    site.WEBHOOK_DEFAULT_ALLOWLIST = site.ALLOWLIST
    site.WEBHOOK_ALLOWLIST_PATH = site.ALLOWLIST
    site.WEBHOOK_BRIDGE_TOKEN_FILE = site.STATUS_TOKEN_FILE
    site.WEBHOOK_BANNED_PATH = site.BANNED
    site.WEBHOOK_BOT_USER = site.PENDING_BOT
    site.WEBHOOK_BOT_LID_DEFAULT = '15550000006'
    site.WEBHOOK_WHATSAPP_STORE_DB = site.MESSAGE_DB
    site.WEBHOOK_ADMIN_JID = '15550000001'
    site.WEBHOOK_PENDING_WAKES_PATH = site.PENDING_STATE
    site.WEBHOOK_WORKING_VOICE_CACHE = Path(root) / 'voice-cache'
    # Synthetic text only. Never import preserved personal instructions in tests.
    site.WEBHOOK_PROMPT_TEXT = {'text_' + str(i): '[synthetic private template]' for i in range(100)}
    sys.modules[site.__name__] = site
    return site


def run_cli(script, root, *args, env=None):
    """Inject only this test profile in an isolated child; no production profile."""
    code = ('import sys,runpy; from pathlib import Path; '
            'sys.path.insert(0,sys.argv[1]); from whatsapp_fixture import configure; '
            'configure(Path(sys.argv[3])); script=sys.argv[2]; '
            'sys.argv=[script]+sys.argv[4:]; runpy.run_path(script,run_name="__main__")')
    return subprocess.run([sys.executable, '-I', '-B', '-c', code,
        str(Path(__file__).parent), str(script), str(root), *args], env=env,
        text=True, capture_output=True, check=False, timeout=10)
