"""Missing private source must stop before loading an authority or transport."""
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).parents[1]/'skills/briar/scripts'


class WindowProfileTests(unittest.TestCase):
    def test_profile_not_bundled_next_to_runtime(self):
        self.assertFalse((SCRIPTS/'briar_telegram_site.py').exists())

    def test_missing_profile_denies_even_with_test_environment(self):
        result = subprocess.run([sys.executable,'-I','-B',str(SCRIPTS/'briar-telegram-window.py'),'--help'],
            env={'PATH':'/usr/bin:/bin','PYTHONPATH':str(Path(__file__).parent/'fixtures'),
                 'CORE':'/untrusted/core.py','BRIAR_TEST_HOST_OPERATIONS':'/untrusted/source'},
            capture_output=True,text=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("No module named 'briar_telegram_site'",result.stderr)


if __name__=='__main__':
    unittest.main()
