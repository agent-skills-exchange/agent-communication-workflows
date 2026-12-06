"""Synthetic event-ordering regressions; no credentials or provider calls."""
import importlib.util
import argparse
import contextlib
import json
import multiprocessing
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPTS = Path(__file__).parents[1] / "skills" / "briar" / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("slack_queue_test", SCRIPTS / "briar-slack.py")
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


def message(event_id="synthetic-event"):
    return {"event": "message", "untrusted": True, "event_id": event_id}


def enqueue(directory, journal, barrier, output):
    barrier.wait(timeout=5)
    output.put(module.queue_event_once(Path(directory), Path(journal), "synthetic-event", message()))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.pending = self.root / "pending"
        self.journal = self.root / "events.json"

    def queue(self):
        return module.queue_event_once(self.pending, self.journal, "synthetic-event", message())

    def test_success_journals_before_ack_and_rejects_duplicate(self):
        self.assertTrue(self.queue())
        self.assertTrue(module.event_id_seen(self.journal, "synthetic-event"))
        self.assertFalse(self.queue())
        self.assertEqual(len(module.pending_all(self.pending)), 1)
        module.pending_ack(self.pending, "synthetic-event", event_ids_path=self.journal)
        self.assertFalse(self.queue())
        self.assertEqual(module.pending_all(self.pending), [])

    def test_queue_failure_does_not_mark_seen(self):
        with mock.patch.object(module, "queue_pending_once", side_effect=OSError("synthetic")):
            with self.assertRaises(module.BriarSlackError):
                self.queue()
        self.assertFalse(module.event_id_seen(self.journal, "synthetic-event"))

    def test_mismatched_identity_fails_before_queue(self):
        with self.assertRaises(module.BriarSlackError):
            module.queue_event_once(self.pending, self.journal, "synthetic-event", message("other"))
        self.assertFalse(self.pending.exists())

    def test_recovery_sync_failure_does_not_mark_seen(self):
        module.queue_pending_once(self.pending, "synthetic-event", message())
        with mock.patch.object(module.os, "fsync", side_effect=OSError("synthetic")):
            with self.assertRaises(module.BriarSlackError):
                self.queue()
        self.assertFalse(module.event_id_seen(self.journal, "synthetic-event"))
        self.assertTrue(self.queue())
        self.assertTrue(module.event_id_seen(self.journal, "synthetic-event"))

    def test_journal_failure_preserves_work_and_retry_recovers(self):
        with mock.patch.object(module, "_store_body", side_effect=OSError("synthetic")):
            with self.assertRaises(module.BriarSlackError):
                self.queue()
        self.assertEqual(len(module.pending_all(self.pending)), 1)
        self.assertFalse(module.event_id_seen(self.journal, "synthetic-event"))
        self.assertTrue(self.queue())
        self.assertTrue(module.event_id_seen(self.journal, "synthetic-event"))
        self.assertEqual(len(module.pending_all(self.pending)), 1)

    def test_socket_retry_submits_recovered_unjournaled_pending_event(self):
        with mock.patch.object(module, "_store_body", side_effect=OSError("synthetic")):
            with self.assertRaises(module.BriarSlackError):
                self.queue()
        with mock.patch.object(module, "classify_event", return_value=message()):
            result = module.process_socket_event(
                {"event_id": "synthetic-event"},
                mock.Mock(),
                pending_dir=self.pending,
                event_ids_path=self.journal,
            )
        self.assertEqual(result.get("event"), "message")
        self.assertTrue(module.event_id_seen(self.journal, "synthetic-event"))
        self.assertEqual(len(module.pending_all(self.pending)), 1)
        self.assertFalse(self.queue())

    def test_cross_process_first_sight_is_unique(self):
        context = multiprocessing.get_context("fork")
        barrier = context.Barrier(2)
        output = context.Queue()
        processes = [context.Process(target=enqueue, args=(str(self.pending), str(self.journal), barrier, output)) for _ in range(2)]
        try:
            for process in processes:
                process.start()
            for process in processes:
                process.join(timeout=10)
                self.assertEqual(process.exitcode, 0)
            self.assertEqual(sorted([output.get(timeout=2), output.get(timeout=2)]), [False, True])
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=2)
            output.close()
        self.assertEqual(len(module.pending_all(self.pending)), 1)
        self.assertEqual(list(json.loads(self.journal.read_text())["events"]), ["synthetic-event"])

    def test_post_replace_directory_sync_failure_retry_offers_pending_work(self):
        real_sync = module.os.fsync
        failed = False

        def fail_after_replace(descriptor):
            nonlocal failed
            if self.journal.exists() and not failed:
                failed = True
                raise OSError("synthetic post-replace directory fsync")
            return real_sync(descriptor)

        with mock.patch.object(module.os, "fsync", side_effect=fail_after_replace):
            with self.assertRaises(module.BriarSlackError):
                self.queue()
        self.assertTrue(failed)
        self.assertTrue(module.event_id_seen(self.journal, "synthetic-event"))
        with mock.patch.object(module, "classify_event", return_value=message()):
            result = module.process_socket_event(
                {"event_id": "synthetic-event"}, mock.Mock(),
                pending_dir=self.pending, event_ids_path=self.journal)
        self.assertEqual(result, message())
        self.assertEqual(len(module.pending_all(self.pending)), 1)

    def test_duplicate_retry_sync_error_stops_before_dispatch(self):
        self.queue()
        with (
            mock.patch.object(module, "classify_event", return_value=message()),
            mock.patch.object(module.os, "fsync", side_effect=OSError("synthetic")),
        ):
            with self.assertRaises(module.BriarSlackError):
                module.process_socket_event(
                    {"event_id": "synthetic-event"}, mock.Mock(),
                    pending_dir=self.pending, event_ids_path=self.journal)

    def test_changed_duplicate_does_not_offer_pending_work(self):
        self.queue()
        changed = dict(message(), text="different payload")
        with mock.patch.object(module, "classify_event", return_value=changed):
            result = module.process_socket_event(
                {"event_id": "synthetic-event"}, mock.Mock(),
                pending_dir=self.pending, event_ids_path=self.journal)
        self.assertEqual(result.get("reason"), "duplicate_event")


class ReconciliationTests(unittest.TestCase):
    def test_not_sent_reconciliation_uses_constant_time_id_check(self):
        event = dict(message(), team_id="TSYNTHETIC", channel_id="DSYNTHETIC", sender_id="USYNTHETIC")
        arguments = argparse.Namespace(command="reconcile", event_id=event["event_id"],
            client_message_id=module._reply_client_message_id(event["event_id"]),
            outcome="not-sent", channel=None, ts=None)
        with (
            mock.patch.object(module, "parse_args", return_value=arguments),
            mock.patch.object(module, "pending_get", return_value=event),
            mock.patch.object(module, "_route_process_lock", return_value=contextlib.nullcontext()),
            mock.patch.object(module, "_reply_receipt_state", return_value="posting"),
            mock.patch.object(module, "_clear_posting_reply_claim") as clear,
            mock.patch.object(module.secrets, "compare_digest", wraps=module.secrets.compare_digest) as compare,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(module.main(), 0)
        compare.assert_called_once()
        clear.assert_called_once_with(module.REPLY_RECEIPTS_PATH, event["event_id"])


if __name__ == "__main__":
    unittest.main()

