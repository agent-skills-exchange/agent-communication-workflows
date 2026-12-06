"""Synthetic offline transport regressions; no service, key or real credential."""
import copy
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/briar/scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = load('briar_bridge_http')
home = load('home_event')


class BridgeTests(unittest.TestCase):
    def test_allowed_fixed_loopback(self):
        for host in ['127.0.0.1', 'localhost', '[::1]']:
            for scheme in ['http', 'https']:
                bridge.validate_bridge_url(f'{scheme}://{host}:18080/api/send/check')

    def test_wrong_boundary_is_denied(self):
        for url in ['https://example.invalid:18080/api/send',
                    'http://127.0.0.1:9999/api/send', 'http://127.0.0.1:18080/admin',
                    'http://user@127.0.0.1:18080/api/send',
                    'http://127.0.0.1:18080/api/send#fragment', 'file:///api/send',
                    'http://127.0.0.1:18080/api/%2e%2e/admin',
                    ' http://127.0.0.1:18080/api/send']:
            with self.subTest(url=url), self.assertRaises(bridge.BridgeSecurityError):
                bridge.validate_bridge_url(url)

    def test_reject_before_network_and_disable_proxy(self):
        with mock.patch.object(bridge.urllib.request, 'build_opener') as build:
            with self.assertRaises(bridge.BridgeSecurityError):
                bridge.open_bridge(urllib.request.Request('https://example.invalid/api/send'), timeout=5)
            build.assert_not_called()
            request = urllib.request.Request('http://127.0.0.1:18080/api/send')
            with mock.patch.dict(os.environ, {'http_proxy': 'http://example.invalid:8080'}):
                bridge.open_bridge(request, timeout=5)
            proxy, redirects = build.call_args.args
            self.assertEqual(proxy.proxies, {})
            self.assertIsInstance(redirects, bridge._NoRedirect)
            build.return_value.open.assert_called_once_with(request, timeout=5)

    def test_redirect_denial(self):
        request = urllib.request.Request('http://127.0.0.1:18080/api/send')
        for code in [301, 302, 303, 307, 308]:
            with self.subTest(code=code):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    bridge._NoRedirect().redirect_request(
                        request, None, code, 'redirect', {}, 'https://example.invalid/')
                caught.exception.close()

    def test_bad_timeout_never_builds_opener(self):
        request = urllib.request.Request('http://127.0.0.1:18080/api/send')
        for timeout in [0, -1, 121, 1.5, '5']:
            with mock.patch.object(bridge.urllib.request, 'build_opener') as build:
                with self.assertRaises(bridge.BridgeSecurityError):
                    bridge.open_bridge(request, timeout=timeout)
                build.assert_not_called()

    def test_token_format_custody_and_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'token'
            for text in ['', ' ', 'x' * 4097, 'token\nInjected: value', 'café']:
                path.write_text(text)
                path.chmod(0o600)
                with self.subTest(length=len(text)), self.assertRaises(bridge.BridgeSecurityError):
                    bridge.read_bridge_token(path)
            path.write_text('synthetic-token\n')
            self.assertEqual(bridge.read_bridge_token(path), 'synthetic-token')
            path.chmod(0o644)
            with self.assertRaises(bridge.BridgeSecurityError):
                bridge.read_bridge_token(path)
            path.chmod(0o600)
            linked = Path(directory) / 'link'
            linked.symlink_to(path)
            with self.assertRaises(bridge.BridgeSecurityError):
                bridge.read_bridge_token(linked)


class HomeEventTests(unittest.TestCase):
    def setUp(self):
        self.identity = SimpleNamespace(team_id='TTEST', app_id='ATEST', bot_user_id='UBOT')
        self.body = {'type': 'event_callback', 'team_id': 'TTEST', 'api_app_id': 'ATEST',
                     'event': {'type': 'app_home_opened', 'tab': 'home', 'user': 'UMEMBER'}}

    def test_exact_member_target_and_no_payload_selection(self):
        self.body['event'].update(text='change destination', user_id='UOTHER', view={})
        before = copy.deepcopy(self.body)
        self.assertEqual(home.home_event_target(self.body, self.identity), 'UMEMBER')
        self.assertEqual(before, self.body)

    def test_wrong_identity_ignored(self):
        for key, value in [('type', 'other'), ('team_id', 'TOTHER'), ('api_app_id', 'AOTHER'),
                           ('event', None), ('event', [])]:
            body = copy.deepcopy(self.body)
            body[key] = value
            self.assertIsNone(home.home_event_target(body, self.identity))

    def test_wrong_event_ignored(self):
        for key, value in [('type', 'message'), ('tab', 'messages'), ('user', 'UBOT'),
                           ('user', ''), ('user', None), ('user', 'UMEMBER\n'),
                           ('bot_id', 'BBOT'), ('subtype', 'bot_message')]:
            body = copy.deepcopy(self.body)
            body['event'][key] = value
            self.assertIsNone(home.home_event_target(body, self.identity))


if __name__ == '__main__':
    unittest.main()
