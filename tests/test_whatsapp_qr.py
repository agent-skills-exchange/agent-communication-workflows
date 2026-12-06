"""Pairing source tests with fake GUI/dependencies; never opens a real window."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

from whatsapp_fixture import configure, SCRIPTS


class WhatsappQrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.site = configure(Path(self.tmp.name))
        self.tk = ModuleType('tkinter')
        self.tk.Tk = mock.Mock()
        self.tk.font = ModuleType('tkinter.font')
        self.qrcode = ModuleType('qrcode')
        self.qrcode.QRCode = mock.Mock()
        self.qrcode.constants = SimpleNamespace(ERROR_CORRECT_L=1)
        self.pil = ModuleType('PIL')
        self.pil.ImageTk = ModuleType('PIL.ImageTk')
        self.pil.ImageTk.PhotoImage = mock.Mock()

    def load(self):
        spec = importlib.util.spec_from_file_location('offline_whatsapp_qr', SCRIPTS / 'briar-link-qr.py')
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {'tkinter': self.tk, 'tkinter.font': self.tk.font,
                'qrcode': self.qrcode, 'PIL': self.pil, 'PIL.ImageTk': self.pil.ImageTk}):
            spec.loader.exec_module(module)
        return module

    def window(self, module):
        window = object.__new__(module.LinkWindow)
        window.root = mock.Mock()
        window.status = mock.Mock()
        window.image_label = mock.Mock()
        window.current_code = None
        window.code_seen_at = 0.0
        window.read_code = mock.Mock(return_value='synthetic-not-a-pairing-code')
        window.render = mock.Mock()
        return window

    def test_pause_blocks_before_dependency_loading_or_reexec(self):
        Path(self.site.QR_PAUSE_FLAG).write_text('Synthetic pause')
        spec = importlib.util.spec_from_file_location('offline_whatsapp_qr_paused', SCRIPTS / 'briar-link-qr.py')
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {'qrcode': None, 'tkinter': None, 'PIL': None}), \
             mock.patch('os.execve') as reexec, contextlib.redirect_stderr(io.StringIO()), \
             self.assertRaises(SystemExit) as stopped:
            spec.loader.exec_module(module)
        self.assertEqual(stopped.exception.code, 3)
        reexec.assert_not_called()
        self.assertTrue(Path(self.site.QR_PAUSE_FLAG).is_file())

    def test_import_with_fake_dependencies_never_opens_window_or_reexecutes(self):
        with mock.patch('os.execve') as reexec:
            self.load()
        reexec.assert_not_called()
        self.tk.Tk.assert_not_called()

    def test_missing_device_database_does_not_open_sqlite(self):
        module = self.load()
        with mock.patch.object(module.sqlite3, 'connect') as connect:
            self.assertFalse(module.device_is_paired())
        connect.assert_not_called()

    def test_pairing_state_query_uses_readonly_uri_and_no_real_database(self):
        module = self.load()
        Path(self.site.QR_DEVICE_DB).touch()
        connection = mock.MagicMock()
        connection.__enter__.return_value = connection
        connection.execute.return_value.fetchone.return_value = (1,)
        with mock.patch.object(module.sqlite3, 'connect', return_value=connection) as connect:
            self.assertTrue(module.device_is_paired())
        connect.assert_called_once_with('file:' + self.site.QR_DEVICE_DB + '?mode=ro', uri=True, timeout=1.0)

    def test_read_code_reads_only_synthetic_fixture(self):
        module = self.load()
        window = object.__new__(module.LinkWindow)
        self.assertIsNone(window.read_code())
        Path(self.site.QR_FILE).write_text(' synthetic-not-a-pairing-code \n')
        self.assertEqual(window.read_code(), 'synthetic-not-a-pairing-code')

    def test_new_code_renders_and_schedules_refresh_without_gui(self):
        module = self.load()
        window = self.window(module)
        with mock.patch.object(module, 'device_is_paired', return_value=False), \
             mock.patch.object(module.time, 'monotonic', return_value=10.0):
            window.tick()
        window.render.assert_called_once_with('synthetic-not-a-pairing-code')
        window.root.after.assert_called_once_with(window.POLL_MS, window.tick)
        self.assertEqual(window.code_seen_at, 10.0)
        self.tk.Tk.assert_not_called()

    def test_paired_state_schedules_close_without_reading_or_rendering_code(self):
        module = self.load()
        window = self.window(module)
        with mock.patch.object(module, 'device_is_paired', return_value=True):
            window.tick()
        window.root.after.assert_called_once_with(2500, window.root.destroy)
        window.read_code.assert_not_called()
        window.render.assert_not_called()

    def test_stale_code_reports_age_without_regenerating_same_code(self):
        module = self.load()
        window = self.window(module)
        window.current_code = 'synthetic-not-a-pairing-code'
        with mock.patch.object(module, 'device_is_paired', return_value=False), \
             mock.patch.object(module.time, 'monotonic', return_value=30.0):
            window.tick()
        window.render.assert_not_called()
        self.assertIn('30s old', window.status.configure.call_args.kwargs['text'])


if __name__ == '__main__':
    unittest.main()
