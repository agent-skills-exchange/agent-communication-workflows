"""Queue recovery checks with only temporary files and mocked event delivery."""
from datetime import datetime, timedelta, timezone
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from whatsapp_fixture import configure, SCRIPTS

GROUP = '120000000000000005@g.us'
PERSON = '15550000006@s.whatsapp.net'


class WhatsappPendingBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = configure(self.root)
        spec = importlib.util.spec_from_file_location('offline_whatsapp_pending', SCRIPTS / 'cursorpa-pending.py')
        self.queue = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.queue)
        self.wake = {'messageId': 'SYNTHETIC-1', 'chatJID': GROUP, 'excerpt': 'Synthetic',
                     'trust': 'groups', 'group_converse': True, 'lease_owner_token': 'owner-a'}

    def leases(self, owner='owner-a', live=True):
        return SimpleNamespace(jid_key=lambda jid: jid.split('@', 1)[0],
            caller_is_owner=lambda chat, owner_token=None: (owner_token == owner, {'live': live}))

    def emit(self, leases, **kwargs):
        with mock.patch.dict(sys.modules, {'briar_leases': leases}), \
             mock.patch.object(self.queue, 'emit_line') as delivered:
            result = self.queue.catchup_emit(min_age_s=0, min_reemit_s=0,
                focus_jids=[GROUP], owner_token='owner-b', **kwargs)
        return result, delivered

    def test_force_replay_cannot_bypass_live_owner(self):
        self.queue.enqueue(self.wake)
        count, delivered = self.emit(self.leases('owner-a'), force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()

    def test_force_replay_cannot_bypass_expired_or_missing_live_lease(self):
        self.queue.enqueue(self.wake)
        count, delivered = self.emit(self.leases('owner-b', live=False), force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()

    def test_bare_emit_has_no_queue_creation_or_wake(self):
        with mock.patch.dict(os.environ, {'BRIAR_WATCH_FOCUS_JIDS': '', 'BRIAR_OWNER_TOKEN': ''}), \
             mock.patch.dict(sys.modules, {'briar_leases': self.leases()}), \
             mock.patch.object(self.queue, 'emit_line') as delivered:
            with self.assertRaises(SystemExit):
                self.queue.catchup_emit()
        delivered.assert_not_called()
        self.assertFalse(self.site.PENDING_STATE.exists())

    def test_lease_lookup_failure_does_not_deliver(self):
        self.queue.enqueue(self.wake)
        leases = self.leases()
        leases.caller_is_owner = mock.Mock(side_effect=RuntimeError('synthetic unavailable lease'))
        count, delivered = self.emit(leases, force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()

    def test_unfocused_message_is_not_delivered(self):
        self.wake['chatJID'] = '120000000000000006@g.us'
        self.queue.enqueue(self.wake)
        count, delivered = self.emit(self.leases('owner-b'), force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()

    def test_acknowledged_message_is_not_replayed_even_with_force(self):
        self.queue.enqueue(self.wake)
        self.assertTrue(self.queue.ack('SYNTHETIC-1'))
        count, delivered = self.emit(self.leases('owner-b'), force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()
        self.assertEqual(self.queue.list_pending(), [])
        self.assertEqual(len(self.queue.list_pending(include_acked=True)), 1)

    def test_max_emission_bound_still_applies_with_force(self):
        self.queue.enqueue(self.wake)
        count, delivered = self.emit(self.leases('owner-b'), force_reemit=True, max_emits=1)
        self.assertEqual(count, 0)
        delivered.assert_not_called()

    def test_monitor_only_group_is_acknowledged_without_delivery(self):
        self.wake.pop('group_converse')
        self.queue.enqueue(self.wake)
        count, delivered = self.emit(self.leases('owner-b'), force_reemit=True)
        self.assertEqual(count, 0)
        delivered.assert_not_called()
        self.assertEqual(self.queue.list_pending(), [])

    def test_seed_only_known_recent_inbound_and_does_not_replay_acknowledged_or_logged(self):
        self.site.PENDING_ALLOWLIST.write_text(json.dumps({'known': [{'jid': PERSON, 'name': 'Example'}]}))
        now = datetime.now(timezone.utc)
        with contextlib.closing(sqlite3.connect(self.site.MESSAGE_DB)) as database, database:
            database.execute('CREATE TABLE messages (id TEXT, chat_jid TEXT, sender TEXT, content TEXT, '
                             'media_type TEXT, timestamp TEXT, is_from_me INTEGER, deleted_at TEXT)')
            for mid, chat, age, outbound, deleted, media in (
                ('NEW', PERSON, 0, 0, None, 'audio'),
                ('ACKED', PERSON, 0, 0, None, ''),
                ('LOGGED', PERSON, 0, 0, None, ''),
                ('OLD', PERSON, 365, 0, None, ''),
                ('OUTBOUND', PERSON, 0, 1, None, ''),
                ('DELETED', PERSON, 0, 0, 'deleted', ''),
                ('UNKNOWN', '15550000007@s.whatsapp.net', 0, 0, None, ''),
                ('GROUP', GROUP, 0, 0, None, ''),
            ):
                database.execute('INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (mid, chat, chat, 'Synthetic body', media,
                     (now - timedelta(days=age)).isoformat(), outbound, deleted))
        self.queue.enqueue(dict(self.wake, messageId='ACKED', chatJID=PERSON))
        self.queue.ack('ACKED')
        (self.site.PENDING_SHARE / 'webhook-wake.log').write_text('AGENT_LOOP_WAKE_test {"messageId":"LOGGED"}\n')
        with mock.patch.object(self.queue, 'emit_line') as delivered:
            self.assertEqual(self.queue.seed_from_db(minutes=30), 1)
            self.assertEqual(self.queue.seed_from_db(minutes=30), 0)
        delivered.assert_not_called()
        rows = self.queue.list_pending()
        self.assertEqual([row['wake']['messageId'] for row in rows], ['NEW'])
        self.assertIn(self.site.PENDING_VOICE_GUIDANCE, rows[0]['wake']['prompt'])
        self.assertEqual(rows[0]['wake']['trust'], 'known')


if __name__ == '__main__':
    unittest.main()
