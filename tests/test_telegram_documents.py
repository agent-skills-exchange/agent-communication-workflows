import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime, timezone

fixture_path = Path(__file__).parents[1] / 'tests/fixtures/briar_telegram_site.py'
fixture_spec = importlib.util.spec_from_file_location('briar_telegram_site', fixture_path)
site = importlib.util.module_from_spec(fixture_spec)
sys.modules[fixture_spec.name] = site
fixture_spec.loader.exec_module(site)
ROOT = Path(__file__).parents[1] / 'skills/briar/scripts'
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); sys.modules[name] = module
    spec.loader.exec_module(module); return module
T = load('document_transport', ROOT / 'briar-telegram.py')
W = load('document_window', ROOT / 'briar-telegram-window.py')
NOW = datetime(2026,10,17,18,0,tzinfo=timezone.utc)
CAPTION = 'Synthetic brief. Posted by Briar, the principal’s AI assistant.'
DEST = SimpleNamespace(alias='example-group',chat_id=-10099,
    default_message_thread_id=9,post_allowed=True,default_topic_name='Example topic')

class Documents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.doc = self.root/'brief.pdf'
        self.doc.write_bytes(b'%PDF-1.4\nSynthetic test PDF'); self.doc.chmod(0o600)
    def test_snapshot_stays_pinned_and_hash_changes(self):
        before=T.read_document(self.doc); self.doc.write_bytes(b'changed')
        self.assertNotEqual(before.binding(),T.read_document(self.doc).binding())
        self.assertTrue(before.data.startswith(b'%PDF'))
    def test_private_regular_nonempty_limit_and_symlink(self):
        self.doc.chmod(0o644)
        with self.assertRaises(T.BlockedError):T.read_document(self.doc)
        self.doc.chmod(0o600); link=self.root/'linked.pdf';link.symlink_to(self.doc)
        with self.assertRaises(T.BlockedError):T.read_document(link)
        self.doc.write_bytes(b'')
        with self.assertRaises(T.BlockedError):T.read_document(self.doc)
        with self.doc.open('wb') as f:f.truncate(T.MAX_DOCUMENT_BYTES+1)
        with self.assertRaises(T.BlockedError):T.read_document(self.doc)
        fifo=self.root/'pipe';os.mkfifo(fifo)
        with self.assertRaises(T.BlockedError):T.read_document(fifo)
    def test_filename_control_rejected(self):
        bad=self.root/'bad\nname.pdf';bad.write_bytes(b'x');bad.chmod(0o600)
        with self.assertRaises(T.BlockedError):T.read_document(bad)
    def test_document_hash_binds_name_bytes_caption_and_target(self):
        document=T.read_document(self.doc)
        base=T._canonical_json(T.telegram_document_request(DEST,CAPTION,document))
        variants=[T.DocumentSnapshot('renamed.pdf',document.data),T.DocumentSnapshot(document.filename,b'new')]
        for variant in variants:
            self.assertNotEqual(base,T._canonical_json(T.telegram_document_request(DEST,CAPTION,variant)))
        self.assertNotEqual(base,T._canonical_json(T.telegram_document_request(DEST,CAPTION+'!',document)))
    def fixture(self):
        caption=self.root/'caption.txt';caption.write_text(CAPTION);caption.chmod(0o600)
        document=T.read_document(self.doc)
        resource={'transport':'telegram','operation':'send_document','recipient':DEST.alias,
            'chat_id':DEST.chat_id,'message_thread_id':9,'document':document.binding(),
            'caption_sha256':W.hashlib.sha256(CAPTION.encode()).hexdigest()}
        dependencies={str(W.TRANSPORT):W.digest(ROOT/'briar-telegram.py'),str(W.GUI):W.digest(W.GUI),str(W.CORE):W.digest(W.CORE)}
        # TRANSPORT will be pinned to the candidate for this isolated test only.
        dependencies[str(ROOT/'briar-telegram.py')]=dependencies.pop(str(W.TRANSPORT))
        grant={'schema':'briar-comms-window-v1','proposal_sha256':'test-only',
            'authority':{'signature_namespace':'briar-comms-window-v1','verifier_identity':str(W.GUI),
            'non_transferable':True,'non_delegable':True,'nonce':'document-test',
            'issued_at':'2026-10-17T18:00:00Z','expires_at':'2026-10-17T19:00:00Z'},
            'bindings':{'resource':resource,'subject':'current Codex root agent','unix_uid':os.getuid(),
            'workspace':str(Path.cwd()),'executor':str(ROOT/'briar-telegram-window.py'),
            'executor_sha256':W.digest(ROOT/'briar-telegram-window.py'),'dependencies':dependencies}}
        gp=self.root/'grant.json';gp.write_text(json.dumps(grant));gp.chmod(0o600)
        state=self.root/'state';state.mkdir()
        calls=[]
        class Bot:
            def __init__(self,token):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def send_document(self,**kwargs):
                calls.append(kwargs);return SimpleNamespace(message_id=123,chat=SimpleNamespace(id=DEST.chat_id),message_thread_id=9)
        patches=[patch.object(W,'TRANSPORT',ROOT/'briar-telegram.py'),patch.object(W,'RUNTIME',ROOT/'briar-telegram-window.py'),
            patch.object(W,'STATE',state),patch.object(W,'utc',return_value=NOW),patch.object(W,'verify_signature'),
            patch.object(W,'load_transport',return_value=T),patch.object(T,'load_allowlist',return_value=None),
            patch.object(T,'resolve_send_destination',return_value=DEST),patch.object(T,'resolve_token',return_value='test-token'),patch.object(T,'Bot',Bot)]
        for p in patches:p.start();self.addCleanup(p.stop)
        return gp,caption,state,calls,grant
    def test_send_document_receipt_and_replay(self):
        gp,caption,state,calls,g=self.fixture();W.send(gp,caption,self.doc)
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['document'],self.doc.read_bytes())
        self.assertEqual(calls[0]['message_thread_id'],9)
        receipt=json.loads(next(state.glob('*.receipt.json')).read_text());self.assertEqual(receipt['status'],'sent')
        with self.assertRaises(T.BlockedError):W.send(gp,caption,self.doc)
        self.assertEqual(len(calls),1)
    def test_old_text_grant_cannot_send_document(self):
        gp,caption,state,calls,g=self.fixture();r=g['bindings']['resource'];r['operation']='send';r.pop('document');r.pop('caption_sha256');gp.write_text(json.dumps(g))
        with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
        T.resolve_token.assert_not_called();self.assertFalse(calls)
    def test_changed_file_during_secret_resolution_consumed_no_upload(self):
        gp,caption,state,calls,g=self.fixture()
        def changed(*args):self.doc.write_bytes(b'replaced');return 'test-token'
        T.resolve_token.side_effect=changed
        with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
        self.assertFalse(calls)
        receipt=json.loads(next(state.glob('*.receipt.json')).read_text());self.assertEqual(receipt['status'],'failed_or_ambiguous_do_not_retry')
    def test_file_changed_during_bot_initialization_no_upload(self):
        gp,caption,state,calls,g=self.fixture()
        class ChangingBot:
            def __init__(inner,token):pass
            async def __aenter__(inner):self.doc.write_bytes(b'changed at initialize');return inner
            async def __aexit__(inner,*args):pass
            async def send_document(inner,**kwargs):calls.append(kwargs)
        with patch.object(T,'Bot',ChangingBot):
            with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
        self.assertFalse(calls)
    def test_ambiguous_provider_failure_stays_consumed(self):
        gp,caption,state,calls,g=self.fixture()
        class FailingBot:
            def __init__(inner,token):pass
            async def __aenter__(inner):return inner
            async def __aexit__(inner,*args):pass
            async def send_document(inner,**kwargs):calls.append(kwargs);raise RuntimeError('ambiguous')
        with patch.object(T,'Bot',FailingBot):
            with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
            with self.assertRaises(T.BlockedError):W.send(gp,caption,self.doc)
        self.assertEqual(len(calls),1)

    def test_changed_caption_denied_before_credentials(self):
        gp,caption,state,calls,g=self.fixture();caption.write_text(CAPTION+' changed')
        with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
        T.resolve_token.assert_not_called()
    def test_caption_length_limit_before_credentials(self):
        gp,caption,state,calls,g=self.fixture();caption.write_text(CAPTION+'x'*1024)
        with self.assertRaises(W.Denied):W.send(gp,caption,self.doc)
        T.resolve_token.assert_not_called()

if __name__=='__main__':unittest.main()
