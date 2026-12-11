"""Synthetic test profile ONLY. Never stage/install beside the actual runtime."""
import hashlib
import json
import os
from pathlib import Path

# Test dependency injection, not a production authority/configuration fallback.
# No default: separately provision the exact declared canonical source package.
package = Path(os.environ['BRIAR_TEST_HOST_OPERATIONS'])
def verify_host_package(source):
    """Test-only complete package check; never selects production authority."""
    lock_path = Path(__file__).resolve().parents[2]/'skills/briar/host-operations.lock.json'
    lock = json.loads(lock_path.read_bytes())
    for row in lock['files']:
        relative = Path(row['source_path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Unsafe synthetic dependency path')
        path = source/relative
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            raise ValueError('Linked synthetic dependency')
        raw = path.read_bytes()
        if len(raw) != row['size'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('Synthetic test package differs from the declared lock')
    return source/'skills/ops-security/scripts/briar_comms_window.py'


CORE = verify_host_package(package)
GUI = Path(__file__).with_name('NOT-A-VERIFIER.txt')
TRANSPORT = Path(__file__).resolve().parents[2]/'skills/briar/scripts/briar-telegram.py'
RUNTIME = Path('/synthetic/not-installed/telegram-window.py')
STATE = Path('/synthetic/not-installed/telegram-windows')
