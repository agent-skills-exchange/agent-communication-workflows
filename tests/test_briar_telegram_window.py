import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

fixture_path = Path(__file__).parents[1] / 'tests/fixtures/briar_telegram_site.py'
fixture_spec = importlib.util.spec_from_file_location('briar_telegram_site', fixture_path)
site = importlib.util.module_from_spec(fixture_spec)
sys.modules[fixture_spec.name] = site
fixture_spec.loader.exec_module(site)
SOURCE = Path(__file__).parents[1] / 'skills/briar/scripts/briar-telegram-window.py'
core_spec = importlib.util.spec_from_file_location('briar_comms_window', site.CORE)
core_module = importlib.util.module_from_spec(core_spec)
sys.modules[core_spec.name] = core_module
core_spec.loader.exec_module(core_module)
spec = importlib.util.spec_from_file_location('window_candidate', SOURCE)
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
NOW = datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc)

def grant():
    return {'schema': 'briar-comms-window-v1',
        'authority': {'signature_namespace': 'briar-comms-window-v1', 'verifier_identity': str(M.GUI),
            'non_transferable': True, 'non_delegable': True, 'nonce': 'test-window-1',
            'issued_at': '2026-10-05T10:00:00Z', 'expires_at': '2026-10-06T10:00:00Z'},
        'bindings': {'resource': {'transport': 'telegram', 'operation': 'send', 'recipient': 'example-group',
            'chat_id': -10099, 'message_thread_id': 9}, 'subject': 'current Codex root agent',
            'unix_uid': 1000, 'workspace': '/synthetic/workspace', 'executor': str(M.RUNTIME),
            'executor_sha256': 'source', 'dependencies': {'transport':'transport','gui':'gui','core':'core'}}}

def destination():
    return SimpleNamespace(alias='example-group', chat_id=-10099, default_message_thread_id=9, post_allowed=True)

def validate(g=None, d=None, now=NOW, message='Test. Posted by Briar, Alex’s AI assistant.', **overrides):
    args = dict(source_hash='source', dependencies={'transport':'transport','gui':'gui','core':'core'}, uid=1000, cwd=Path('/synthetic/workspace'))
    args.update(overrides)
    return M.validate_contract(g or grant(), d or destination(), message, now, **args)

class ContractTests(unittest.TestCase):
    def test_valid_24h(self):
        self.assertEqual(validate()[1], 'test-window-1')

    def test_wrong_bindings(self):
        for key in grant()['bindings']:
            with self.subTest(key=key):
                g = grant(); g['bindings'][key] = 'different'
                with self.assertRaises(M.Denied): validate(g)

    def test_expiry_start_and_maximum(self):
        for time in (NOW-timedelta(seconds=1), NOW+timedelta(hours=24)):
            with self.assertRaises(M.Denied): validate(now=time)
        g = grant(); g['authority']['expires_at'] = '2026-10-06T10:00:01Z'
        with self.assertRaises(M.Denied): validate(g)

    def test_live_destination_drift(self):
        for field, value in [('alias','other'), ('chat_id',-123), ('default_message_thread_id',10), ('post_allowed',False)]:
            d = destination(); setattr(d,field,value)
            with self.assertRaises(M.Denied): validate(d=d)

    def test_authority_contract(self):
        for field, value in [('signature_namespace','other'), ('verifier_identity','other'),
                              ('non_transferable',False),('non_delegable',False),('nonce','../escape')]:
            g = grant(); g['authority'][field] = value
            with self.assertRaises(M.Denied): validate(g)

    def test_schema_extra_binding_and_worker(self):
        g = grant(); g['schema']='other'
        with self.assertRaises(M.Denied): validate(g)
        g = grant(); g['bindings']['worker']='other'
        with self.assertRaises(M.Denied): validate(g)
        with self.assertRaises(M.Denied): validate(uid=1001)
        with self.assertRaises(M.Denied): validate(cwd=Path('/tmp'))

    def test_message_limits_and_attribution(self):
        for message in ('', 'unattributed', 'Briar AI assistant'+'x'*4096):
            with self.assertRaises(M.Denied): validate(message=message)

    def test_signature_failure_no_fallback(self):
        with patch.object(M.subprocess,'run',side_effect=M.subprocess.CalledProcessError(1,['verify'])):
            with self.assertRaises(M.Denied): M.verify_signature(Path('/tmp/grant'))

    def test_candidate_cannot_send(self):
        with patch.object(M, 'RUNTIME', Path('/tmp/not-installed-executor')):
            with self.assertRaises(M.Denied): M.prepare(Path('/tmp/grant'),Path('/tmp/text'))

    def test_common_contract_requires_exact_adapter_resource(self):
        g=grant()
        kwargs=dict(executor=str(M.RUNTIME),source_hash='source',dependencies=g['bindings']['dependencies'],
                    verifier=str(M.GUI),uid=1000,cwd=Path('/synthetic/workspace'))
        for key in g['bindings']['resource']:
            resource=dict(g['bindings']['resource']);resource[key]='different'
            with self.assertRaises(M.Denied): core_module.validate_contract(g,resource,NOW,**kwargs)

    def test_existing_ledger_replay_and_private_file_gates(self):
        T=M.load_transport()
        with tempfile.TemporaryDirectory() as directory:
            ledger=Path(directory)/'ledger.json'
            T._consume_nonce(ledger, 'request-hash', NOW)
            with self.assertRaises(T.BlockedError): T._consume_nonce(ledger,'request-hash',NOW)
            T._consume_nonce(ledger, 'other-message-hash', NOW)
            self.assertEqual(len(json.loads(ledger.read_text())['consumed']),2)
            message=Path(directory)/'message.txt'; message.write_text('test'); message.chmod(0o644)
            with self.assertRaises(T.BlockedError): T._read_private_text(message,'message')
            message.chmod(0o600)
            link=Path(directory)/'link'; link.symlink_to(message)
            with self.assertRaises(T.BlockedError): T._read_private_text(link,'message')

if __name__=='__main__': unittest.main()
