"""Synthetic test profile ONLY. Never stage/install beside the actual runtime."""
import hashlib
import os
from pathlib import Path

# Test dependency injection, not a production authority/configuration fallback.
# No default: separately provision the exact declared canonical source package.
package = Path(os.environ['BRIAR_TEST_HOST_OPERATIONS'])
CORE = package/'skills/ops-security/scripts/briar_comms_window.py'
if hashlib.sha256(CORE.read_bytes()).hexdigest() != 'c71186a234c87c40519a61ea2939e52ceffceada07a3db77fa93a47b33c22283':
    raise ValueError('Synthetic test dependency differs from the declared shared contract')
GUI = Path(__file__).with_name('NOT-A-VERIFIER.txt')
TRANSPORT = Path(__file__).resolve().parents[2]/'skills/briar/scripts/briar-telegram.py'
RUNTIME = Path('/synthetic/not-installed/telegram-window.py')
STATE = Path('/synthetic/not-installed/telegram-windows')
