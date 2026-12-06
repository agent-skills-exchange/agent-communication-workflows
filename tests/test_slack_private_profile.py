"""A public source checkout has no working root identity or branding fallback."""
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).parents[1] / 'skills/briar/scripts'


class ProfileBoundaryTests(unittest.TestCase):
    def test_profile_is_not_bundled_next_to_runtime(self):
        self.assertFalse((SCRIPTS / 'briar_slack_site.py').exists())

    def test_missing_profile_stops_before_transport(self):
        result = subprocess.run(
            [sys.executable, '-I', '-B', str(SCRIPTS / 'briar-slack.py'), '--help'],
            env={'PATH': '/usr/bin:/bin', 'OWNER_TEAM_ID': 'TUNTRUSTED',
                 'OWNER_USER_ID': 'UUNTRUSTED', 'PYTHONPATH': str(Path(__file__).parent / 'fixtures')},
            capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No module named 'briar_slack_site'", result.stderr)
        self.assertNotIn('TUNTRUSTED', result.stdout)


if __name__ == '__main__':
    unittest.main()
