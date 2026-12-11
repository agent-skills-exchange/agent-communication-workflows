"""Documentation boundary checks, not proof of runtime enforcement."""
from pathlib import Path
import unittest


SOURCE=Path(__file__).resolve().parents[1]/'skills/briar/SKILL.md'


class ToolScopeTests(unittest.TestCase):
    def test_detected_capabilities_have_explicit_task_scope(self):
        text=SOURCE.read_text()
        scope=text.split('## Tool scope and host qualification\n',1)[1].split('## Communication boundaries',1)[0]
        for capability in ('Environment reads','File reads','File writes','Network calls','Shell and process execution'):
            self.assertIn(capability,scope)
        self.assertIn('[dependency declarations](dependencies.json)',scope)

    def test_no_tool_preapproval_or_runtime_enforcement_claim(self):
        text=SOURCE.read_text()
        frontmatter=text.split('---',2)[1]
        for field in ('allowed-tools:','permissions:'):
            self.assertNotIn(field,frontmatter)
        self.assertIn('Refuse when that required\nqualification is missing.',text)
        self.assertIn('does not supply or attest that host\nenforcement',text)
        self.assertIn('remains unknown until checked in the target runtime',text)
