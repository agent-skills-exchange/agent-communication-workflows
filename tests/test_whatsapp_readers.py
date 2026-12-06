"""Local-reader and mocked replay tests: synthetic DB/profile only."""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from whatsapp_fixture import configure, run_cli, SCRIPTS

PERSON = '15550000008@s.whatsapp.net'
OTHER = '15550000009@s.whatsapp.net'
EMPTY = '15550000010@s.whatsapp.net'


class WhatsappReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = configure(self.root)
        import briar_leases
        self.leases = importlib.reload(briar_leases)
        self.site.READER_ALLOWLIST.write_text(json.dumps({
            'known': [{'jid': PERSON, 'name': 'Example Person'}],
            'work': [{'jid': OTHER, 'name': 'Other Person'}]}))
        now = datetime.now(timezone.utc)
        with contextlib.closing(sqlite3.connect(self.site.MESSAGE_DB)) as database, database:
            database.execute('CREATE TABLE chats (jid TEXT, name TEXT, last_message_time TEXT)')
            database.execute('CREATE TABLE messages (id TEXT, chat_jid TEXT, timestamp TEXT, is_from_me INTEGER, '
                'content TEXT, media_type TEXT, filename TEXT, url TEXT, deleted_at TEXT)')
            for index, (jid, name) in enumerate(((PERSON, ''), (OTHER, 'Other Person'), (EMPTY, 'Empty'),
                (self.site.READER_BOT + '@s.whatsapp.net', 'Bot'), ('0@system', 'System'))):
                database.execute('INSERT INTO chats VALUES (?, ?, ?)',
                    (jid, name, (now - timedelta(minutes=index)).isoformat()))
            for mid, jid, offset, outbound, content, deleted in (
                ('IN', PERSON, 0, 0, 'topic incoming', None),
                ('OUT', PERSON, 1, 1, 'topic outgoing', None),
                ('BLANK', PERSON, 2, 0, '   ', None),
                ('DELETED', PERSON, -1, 0, 'topic deleted', 'deleted'),
                ('OTHER-OUT', OTHER, 3, 1, 'unrelated', None),
                ('BOT', self.site.READER_BOT + '@s.whatsapp.net', 4, 1, 'bot', None),
                ('SYSTEM', '0@system', 5, 0, 'system', None),
            ):
                database.execute('INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (mid, jid, (now - timedelta(minutes=offset)).isoformat(), outbound, content, '', '', '', deleted))
        self.modules = {}
        for key, filename in [('search', 'briar-search.py'), ('who', 'cursorpa-who.py'), ('last', 'cursorpa-last-sent.py')]:
            spec = importlib.util.spec_from_file_location('offline_whatsapp_reader_' + key, SCRIPTS / filename)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.modules[key] = module

    def test_search_filters_deleted_blank_and_unselected_chats(self):
        search = self.modules['search']
        with contextlib.closing(search.open_db()) as database:
            rows = search.search_messages(database, query='', chat_jids=[PERSON], days=1, limit=30)
        self.assertEqual({row['id'] for row in rows}, {'IN', 'OUT'})

    def test_search_parameterizes_query_and_chat_filter(self):
        search = self.modules['search']
        with contextlib.closing(search.open_db()) as database:
            self.assertEqual(search.search_messages(database, query="%' OR 1=1 --", chat_jids=[PERSON], days=None, limit=30), [])
            self.assertEqual(search.search_messages(database, query='topic', chat_jids=[], days=None, limit=30), [])
            rows = search.search_messages(database, query='TOPIC', chat_jids=[PERSON], days=None, limit=1)
        self.assertEqual([row['id'] for row in rows], ['IN'])

    def test_search_single_term_and_ambiguous_contact_are_refused(self):
        with self.assertRaises(SystemExit):
            self.modules['search'].parse_args(['topic'])
        result = run_cli(SCRIPTS / 'briar-search.py', self.root, 'Person', 'topic', '--json')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('Ambiguous contact', result.stderr)

    def test_who_filters_bot_system_empty_and_outbound_only_as_requested(self):
        who = self.modules['who']
        with contextlib.closing(who.open_db()) as database:
            active = who.fetch_rows(database, limit=30, days=None, active_only=True, inbound_only=False)
            inbound = who.fetch_rows(database, limit=30, days=None, active_only=False, inbound_only=True)
            all_rows = who.fetch_rows(database, limit=30, days=None, active_only=False, inbound_only=False)
        self.assertEqual({row['jid'] for row in active}, {PERSON, OTHER})
        self.assertEqual([row['jid'] for row in inbound], [PERSON])
        self.assertEqual({row['jid'] for row in all_rows}, {PERSON, OTHER, EMPTY})
        self.assertEqual(inbound[0]['inbound'], 2)
        self.assertEqual(inbound[0]['outbound'], 1)
        self.assertNotIn('deleted', inbound[0]['last_excerpt'])

    def test_who_uses_allowlist_name_and_extractive_chronological_synopsis(self):
        who = self.modules['who']
        with contextlib.closing(who.open_db()) as database:
            rows = who.fetch_rows(database, limit=30, days=None, active_only=True, inbound_only=False)
            records = who.build_chat_records(database, rows, who.load_tiers(), names=who.load_names(), synopsis=True, msg_window=2)
            messages = who.fetch_messages(database, PERSON, limit=2)
        person = next(row for row in records if row['jid'] == PERSON)
        self.assertEqual(person['name'], 'Example Person')
        self.assertEqual(person['trust'], 'known')
        self.assertIn('topic incoming', person['synopsis'])
        self.assertEqual([row['is_from_me'] for row in messages], [1, 0])
        self.assertTrue(who.one_line_synopsis([{'is_from_me': True, 'content': 'Synthetic'}]).startswith('outbound only:'))

    def test_last_sent_json_is_local_only_and_does_not_invoke_replay(self):
        last = self.modules['last']
        output = io.StringIO()
        with mock.patch.object(sys, 'argv', ['last-sent', 'Example Person', '--json']), \
             mock.patch.object(last, 'bridge_send') as send, contextlib.redirect_stdout(output):
            self.assertEqual(last.main(), 0)
        send.assert_not_called()
        payload = json.loads(output.getvalue())
        self.assertEqual(payload['jid'], PERSON)
        self.assertEqual(payload['message_id'], 'OUT')
        self.assertEqual(payload['content'], 'topic outgoing')

    def test_mocked_text_replay_targets_only_private_principal_not_original_recipient(self):
        last = self.modules['last']
        with mock.patch.object(sys, 'argv', ['last-sent', 'Example Person', '--to-me']), \
             mock.patch.object(last, 'bridge_send', return_value='synthetic-ok') as send, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(last.main(), 0)
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs['recipient'], self.site.REPLAY_PRINCIPAL)
        self.assertNotEqual(send.call_args.kwargs['recipient'], PERSON)
        self.assertIn('topic outgoing', send.call_args.kwargs['message'])

    def test_mocked_media_replay_uses_temporary_outbox_and_principal_for_both_calls(self):
        last = self.modules['last']
        self.site.REPLAY_OUTBOX.mkdir()
        media = self.site.REPLAY_OUTBOX / 'synthetic.ogg'
        media.write_bytes(b'not-real-media')
        with contextlib.closing(sqlite3.connect(self.site.MESSAGE_DB)) as database, database:
            database.execute("UPDATE messages SET filename='synthetic.ogg', media_type='audio' WHERE id='OUT'")
        with mock.patch.object(sys, 'argv', ['last-sent', 'Example Person', '--to-me']), \
             mock.patch.object(last, 'bridge_send', return_value='synthetic-ok') as send, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(last.main(), 0)
        self.assertEqual(send.call_count, 2)
        self.assertTrue(all(call.kwargs['recipient'] == self.site.REPLAY_PRINCIPAL for call in send.call_args_list))
        self.assertEqual(send.call_args_list[1].kwargs['media_path'], str(media))

    def test_replay_owner_refusal_happens_before_token_read_or_http(self):
        last = self.modules['last']
        with mock.patch.dict(os.environ, {'BRIAR_OWNER_TOKEN': '', 'BRIAR_LEASE_TOKEN_FILE': ''}), \
             mock.patch.object(self.leases, 'assert_may_send', side_effect=SystemExit('not owner')), \
             mock.patch.object(last, 'read_bridge_token') as token, mock.patch.object(last, 'open_bridge') as http:
            with self.assertRaises(SystemExit):
                last.bridge_send(recipient=PERSON, message='Synthetic')
        token.assert_not_called()
        http.assert_not_called()

    def test_replay_bridge_boundary_uses_mocked_fixed_local_request(self):
        last = self.modules['last']
        with mock.patch.dict(os.environ, {'BRIAR_OWNER_TOKEN': 'synthetic-owner', 'BRIAR_LEASE_TOKEN_FILE': ''}), \
             mock.patch.object(self.leases, 'assert_may_send') as lease, \
             mock.patch.object(last, 'read_bridge_token', return_value='synthetic-token') as token, \
             mock.patch.object(last, 'open_bridge', return_value=contextlib.closing(io.BytesIO(b'synthetic-ok'))) as http:
            self.assertEqual(last.bridge_send(recipient=self.site.REPLAY_PRINCIPAL, message='Synthetic'), 'synthetic-ok')
        lease.assert_called_once_with(self.site.REPLAY_PRINCIPAL, owner_token='synthetic-owner')
        token.assert_called_once_with(self.site.REPLAY_TOKEN_FILE)
        request = http.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:18080/api/send')
        self.assertEqual(json.loads(request.data)['lease_owner_token'], 'synthetic-owner')
        self.assertEqual(http.call_args.kwargs, {'timeout': 120})


if __name__ == '__main__':
    unittest.main()
