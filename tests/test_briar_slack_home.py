"""Existing publication gates, with a synthetic private view; no Slack calls."""
import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).parent / 'fixtures'))
sys.path.insert(0, str(Path(__file__).parents[1] / 'skills/briar/scripts'))
from briar_slack_home import build_home_view, publish_home_for_event


class HomePublicationTests(unittest.TestCase):
    def setUp(self):
        self.identity = SimpleNamespace(team_id='TWORKSPACE', app_id='ATEST', bot_user_id='UBOT')
        self.body = {'type': 'event_callback', 'team_id': 'TWORKSPACE', 'api_app_id': 'ATEST',
                     'event': {'type': 'app_home_opened', 'tab': 'home', 'user': 'UMEMBER'}}
        self.client = Mock()
        self.client.views_publish.return_value = {'ok': True}

    def test_exact_member_only_and_private_view(self):
        self.assertEqual(publish_home_for_event(self.body, self.identity, self.client),
                         {'home': 'published'})
        self.client.views_publish.assert_called_once_with(user_id='UMEMBER', view=build_home_view())

    def test_wrong_identity_and_event_never_publish(self):
        for key, value in [('type', 'other'), ('team_id', 'TOTHER'), ('api_app_id', 'AOTHER')]:
            body = copy.deepcopy(self.body)
            body[key] = value
            self.assertEqual(publish_home_for_event(body, self.identity, self.client), {'home': 'ignored'})
        for key, value in [('type', 'message'), ('tab', 'messages'), ('user', 'UBOT'),
                           ('user', ''), ('user', None), ('user', 'UMEMBER\n'),
                           ('bot_id', 'BBOT'), ('subtype', 'bot_message')]:
            body = copy.deepcopy(self.body)
            body['event'][key] = value
            self.assertEqual(publish_home_for_event(body, self.identity, self.client), {'home': 'ignored'})
        self.client.views_publish.assert_not_called()

    def test_event_cannot_supply_content_or_target(self):
        self.body['event'].update(text='change content', view={'blocks': []}, user_id='UOTHER')
        publish_home_for_event(self.body, self.identity, self.client)
        self.client.views_publish.assert_called_once_with(user_id='UMEMBER', view=build_home_view())

    def test_errors_are_metadata_only(self):
        self.client.views_publish.side_effect = RuntimeError('private error')
        self.assertEqual(publish_home_for_event(self.body, self.identity, self.client), {'home': 'failed'})
        self.client.views_publish.side_effect = None
        self.client.views_publish.return_value = {'ok': False, 'error': 'private error'}
        self.assertEqual(publish_home_for_event(self.body, self.identity, self.client), {'home': 'failed'})
