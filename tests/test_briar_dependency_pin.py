"""Exact dependency alignment; package metadata grants no authority."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BriarDependencyPin(unittest.TestCase):
    def test_selected_ops_security_pin_preserves_scope_contract(self):
        manifest = json.loads((ROOT / 'skills/briar/dependencies.json').read_bytes())
        self.assertEqual(manifest['skills'], [{
            'id': 'ops-security',
            'source': 'https://github.com/agent-skills-exchange/agent-host-operations',
            'revision': 'e7db7696e62eff7b0de1e1cd095ea6d8cca4babd',
            'path': 'skills/ops-security',
            'package_sha256': 'ae3fe5a92ce7f95a7dde7bb983718d2ccf12ebc5ee87218c8bb1a8a4c0a04985',
            'required': True,
            'applies_to': ['telegram-window-source'],
            'features': ['scope-contract'],
        }])
        workflow = (ROOT / '.github/workflows/validate.yml').read_text()
        self.assertIn('repository: agent-skills-exchange/agent-host-operations\n'
                      '          ref: e7db7696e62eff7b0de1e1cd095ea6d8cca4babd', workflow)


if __name__ == '__main__':
    unittest.main()
