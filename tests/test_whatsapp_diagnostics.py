"""Original diagnostic behaviour exercised with synthetic state and mocked I/O."""
import contextlib
import importlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
import urllib.error

from whatsapp_fixture import configure, SCRIPTS


class WhatsappDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = configure(self.root)
        import briar_leases
        importlib.reload(briar_leases)
        self.modules = {}
        for name in ('preflight', 'status'):
            spec = importlib.util.spec_from_file_location('offline_whatsapp_' + name,
                SCRIPTS / ('briar-' + name + '.py'))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.modules[name] = module

    def test_preflight_sends_only_check_payload_through_fixed_bridge_helper(self):
        preflight = self.modules['preflight']
        payload = {'recipient': '120000000000000004@g.us', 'message': 'Synthetic check'}
        response = io.StringIO('{"ok": false, "gates": []}')
        with mock.patch.object(preflight, 'read_bridge_token', return_value='synthetic-token') as token, \
             mock.patch.object(preflight, 'open_bridge', return_value=contextlib.closing(response)) as opened:
            self.assertFalse(preflight.request_preflight(payload)['ok'])
        token.assert_called_once_with(self.site.PREFLIGHT_TOKEN_FILE)
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:18080/api/send/check')
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(json.loads(request.data), payload)
        self.assertEqual(request.get_header('Authorization'), 'Bearer synthetic-token')
        self.assertEqual(opened.call_args.kwargs, {'timeout': 5})

    def test_preflight_refuses_nonprivate_token_file_before_http(self):
        preflight = self.modules['preflight']
        self.site.PREFLIGHT_TOKEN_FILE.write_text('synthetic-token')
        self.site.PREFLIGHT_TOKEN_FILE.chmod(0o644)
        with mock.patch.object(preflight, 'open_bridge') as opened:
            with self.assertRaises(ValueError):
                preflight.request_preflight({'recipient': '15550000004@s.whatsapp.net'})
            opened.assert_not_called()

    def test_preflight_http_error_does_not_retry_or_send(self):
        preflight = self.modules['preflight']
        failure = urllib.error.HTTPError('http://127.0.0.1:18080/api/send/check', 403, 'Denied', {}, None)
        with mock.patch.object(preflight, 'read_bridge_token', return_value='synthetic-token'), \
             mock.patch.object(preflight, 'open_bridge', side_effect=failure) as opened:
            with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
                preflight.request_preflight({})
            opened.assert_called_once()

    def test_preflight_human_report_does_not_print_proposed_message_or_token(self):
        result = {'ok': False, 'recipient': '15550000004@s.whatsapp.net', 'tier': 'known',
            'message': 'do-not-print-message', 'lease_owner_token': 'do-not-print-token',
            'gates': [{'id': 'lease_owner', 'pass': False, 'reason': 'not owner',
                       'details': {'matching_token_held': False}}]}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.modules['preflight'].print_human(result, 'Example')
        self.assertIn('BLOCKED', output.getvalue())
        self.assertNotIn('do-not-print', output.getvalue())

    def test_status_pending_summary_filters_acknowledged_and_corrupt_state(self):
        status = self.modules['status']
        self.site.PENDING_STATE.parent.mkdir(parents=True)
        self.site.PENDING_STATE.write_text(json.dumps({
            'open': {'wake': {'name': 'Example'}},
            'done': {'acked_at': '2026-01-01', 'wake': {'name': 'Handled'}}}))
        self.assertEqual(status.pending_summary()['count'], 1)
        self.assertEqual(status.pending_summary()['sample'], ['Example'])
        self.site.PENDING_STATE.write_text('{')
        self.assertEqual(status.pending_summary()['count'], -1)

    def test_status_group_policy_reports_duplicate_and_missing_explicit_permission(self):
        status = self.modules['status']
        self.site.STATUS_ALLOWLIST.write_text(json.dumps({'groups': [
            {'jid': '120000000000000004@g.us', 'name': 'Example', 'post_allowed': True},
            {'jid': '120000000000000004@g.us', 'name': 'Duplicate'}]}))
        report = status.group_policy_summary()
        self.assertFalse(report['ok'])
        self.assertEqual(report['post_allowed'], 1)
        self.assertTrue(any('duplicate JID' in error for error in report['errors']))
        self.assertTrue(any('explicit true/false' in error for error in report['errors']))

    def test_status_database_summary_uses_only_temporary_synthetic_database(self):
        with contextlib.closing(sqlite3.connect(self.site.MESSAGE_DB)) as database, database:
            database.execute('CREATE TABLE chats (jid TEXT)')
            database.execute('CREATE TABLE messages (timestamp TEXT, deleted_at TEXT)')
            database.execute("INSERT INTO chats VALUES ('synthetic')")
            database.execute("INSERT INTO messages VALUES ('2026-01-01', NULL)")
            database.execute("INSERT INTO messages VALUES ('2026-01-02', 'deleted')")
        report = self.modules['status'].db_summary()
        self.assertTrue(report['exists'])
        self.assertEqual(report['chats'], 1)
        self.assertEqual(report['messages'], 1)
        self.assertEqual(report['last_message'], '2026-01-01')

    def test_status_collect_uses_mocked_network_and_service_observations(self):
        status = self.modules['status']
        with mock.patch.object(status, 'unit_active', return_value='active') as units, \
             mock.patch.object(status, 'http_json', return_value={'ok': True}) as http, \
             mock.patch.object(status, 'pending_summary', return_value={'count': 0}), \
             mock.patch.object(status, 'db_summary', return_value={'exists': True}), \
             mock.patch.object(status, 'group_policy_summary', return_value={'ok': True}):
            self.assertTrue(status.collect()['ok'])
        self.assertEqual(units.call_count, len(status.UNITS))
        self.assertEqual(http.call_count, 2)


if __name__ == '__main__':
    unittest.main()
