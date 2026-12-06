"""Transcription client tests use a fake curl; never upload or call a model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from whatsapp_fixture import SCRIPTS


class TranscriptionClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.audio = self.root / 'synthetic input.ogg'
        self.audio.write_text('synthetic file, not recorded audio')
        self.trace = self.root / 'curl.json'
        curl = self.root / 'curl'
        curl.write_text('#!' + sys.executable + '\nimport json,os,sys\n'
            'from pathlib import Path\n'
            'Path(os.environ["STT_TEST_TRACE"]).write_text(json.dumps(sys.argv[1:]))\n'
            'print(os.environ["STT_TEST_RESPONSE"])\n'
            'sys.exit(int(os.environ.get("STT_TEST_EXIT", "0")))\n')
        curl.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ.get('PATH', ''),
            STT_URL='http://synthetic.invalid/transcribe', STT_TEST_TRACE=str(self.trace),
            STT_TEST_RESPONSE='{"text":"synthetic transcript"}', STT_DEBUG='0')

    def run_client(self, *args, **changes):
        env = dict(self.env, **changes)
        return subprocess.run(['/usr/bin/bash', str(SCRIPTS / 'stt-transcribe.sh'), *args],
            capture_output=True, text=True, env=env, timeout=5)

    def test_text_formats_and_segments(self):
        for key in ('text', 'transcript', 'transcription'):
            result = self.run_client(str(self.audio), STT_TEST_RESPONSE=json.dumps({key: ' synthetic transcript '}))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'synthetic transcript')
        result = self.run_client(str(self.audio), STT_TEST_RESPONSE=json.dumps(
            {'segments': [{'text': ' one '}, {'text': ''}, {'text': 'two'}, None]}))
        self.assertEqual(result.stdout.strip(), 'one two')

    def test_explicit_endpoint_and_space_containing_file_remain_one_argument(self):
        result = self.run_client(str(self.audio))
        self.assertEqual(result.returncode, 0, result.stderr)
        args = json.loads(self.trace.read_text())
        self.assertIn('file=@' + str(self.audio), args)
        self.assertEqual(args[-1], self.env['STT_URL'])
        self.assertIn('120', args)

    def test_missing_endpoint_refuses_before_curl(self):
        result = self.run_client(str(self.audio), STT_URL='')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('separately authorised', result.stderr)
        self.assertFalse(self.trace.exists())

    def test_missing_file_refuses_before_curl(self):
        for args in ((), (str(self.root / 'missing.ogg'),)):
            result = self.run_client(*args)
            self.assertEqual(result.returncode, 2)
            self.assertIn('usage:', result.stderr)
        self.assertFalse(self.trace.exists())

    def test_curl_failure_is_not_reported_as_transcript_success(self):
        result = self.run_client(str(self.audio), STT_TEST_EXIT='22')
        self.assertEqual(result.returncode, 22)
        self.assertEqual(result.stdout, '')

    def test_plain_text_fallback_is_preserved(self):
        result = self.run_client(str(self.audio), STT_TEST_RESPONSE=' plain synthetic transcript ')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'plain synthetic transcript')

    def test_debug_is_explicit_and_contains_only_fake_response(self):
        result = self.run_client(str(self.audio), STT_DEBUG='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.env['STT_TEST_RESPONSE'], result.stderr)


if __name__ == '__main__':
    unittest.main()
