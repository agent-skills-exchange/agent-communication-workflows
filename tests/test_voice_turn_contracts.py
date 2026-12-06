"""Offline extracted contracts; no microphone, GUI, network or host imports."""
import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'skills/voice-turns/scripts/turn_contracts.py'
SPEC = importlib.util.spec_from_file_location('turn_contracts', SOURCE)
contracts = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(contracts)


class Backend:
    def __init__(self, *, healthy=True, wav='turn.wav', text=' hello ', fail=None):
        self.healthy, self.wav, self.text, self.fail = healthy, wav, text, fail
        self.events = []

    def stt_healthy(self):
        self.events.append('health')
        return self.healthy

    def ensure_bluetooth_capture_source(self):
        self.events.append('source')
        return 'mic', self.restore

    def restore(self):
        self.events.append('restore')
        if self.fail == 'restore':
            raise RuntimeError('restore failed')

    def record_until_silence(self, **kwargs):
        self.events.append(('record', kwargs))
        if self.fail == 'record':
            raise RuntimeError('record failed')
        return self.wav, {'target': 'actual-mic'}

    def transcribe_wav(self, wav):
        self.events.append(('transcribe', wav))
        if self.fail == 'transcribe':
            raise RuntimeError('transcribe failed')
        return self.text


class VoiceTurnTests(unittest.TestCase):
    def test_confirmation_request_keeps_full_seed_and_bounded_preview(self):
        text = 'word ' * 100
        request = contracts.confirmation_request(text, agent='test')
        self.assertEqual(request['entry_seed'], text.strip())
        self.assertEqual(request['recommended_id'], 'use')
        self.assertEqual([o['id'] for o in request['options']], ['use', 'again', 'type'])
        self.assertTrue(request['options'][1]['auto_listen'])
        self.assertTrue(request['options'][2]['opens_entry'])
        self.assertIn('…', request['question'])
        self.assertLess(len(request['question']), 230)
        with self.assertRaises(ValueError):
            contracts.confirmation_request(' ', agent='test')

    def test_session_output_decoder(self):
        result, status = contracts.session_result(
            'diagnostic\n{"ok": true, "accepted_text": "confirmed"}\n')
        self.assertEqual((status, result['accepted_text']), (0, 'confirmed'))
        for raw in ['', 'not json', '[]', 'null', 'true']:
            with self.subTest(raw=raw):
                result, status = contracts.session_result(raw)
                self.assertEqual(status, 1)
                self.assertFalse(result['ok'])
        self.assertEqual(contracts.session_result('', 'backend failed')[0]['error'],
                         'backend failed')

    def test_session_payload_preserves_existing_defaults(self):
        self.assertEqual(contracts.session_payload(agent='test'), {
            'prompt': 'Speak your reply, then pause.', 'title': 'Voice turn',
            'agent': 'test', 'max_sec': 90.0, 'silence_ms': 2000,
            'start_timeout_sec': 12.0, 'speak_prompt': True})

    def test_session_outcomes(self):
        for data, expected in [
                ({'ok': True, 'accepted_text': 'confirmed'}, 0),
                ({'ok': True, 'accepted_text': ' '}, 1),
                ({'ok': False, 'accepted_text': 'unconfirmed'}, 1),
                ({'error': 'STT health failed'}, 2),
                ({'error': 'cancelled'}, 1)]:
            with self.subTest(data=data):
                self.assertEqual(contracts.session_status(data), expected)

    def test_confirmation_use_and_edit(self):
        for response, text in [({'id': 'use'}, 'original'),
                               ({'id': 'type', 'freeform_text': ' edited '}, 'edited')]:
            result, status = contracts.confirmation_result(' original ', response)
            self.assertEqual((result['accepted_text'], status), (text, 0))
            self.assertNotIn('accepted_text', response)

    def test_confirmation_cannot_reuse_stale_acceptance(self):
        for response in [{'cancelled': True, 'id': 'use'}, {'id': 'again'},
                         {'id': 'type', 'freeform_text': ' '}]:
            response['accepted_text'] = 'stale'
            result, status = contracts.confirmation_result('original', response)
            self.assertEqual(status, 1)
            self.assertNotIn('accepted_text', result)

    def test_empty_original_is_not_accepted(self):
        self.assertEqual(contracts.confirmation_result(' ', {'id': 'use'})[1], 1)

    def test_unhealthy_backend_never_selects_or_records(self):
        backend = Backend(healthy=False)
        result, status = contracts.capture_turn(backend)
        self.assertEqual(status, 2)
        self.assertFalse(result['ok'])
        self.assertEqual(backend.events, ['health'])

    def test_capture_sequence_parameters_and_unconfirmed_result(self):
        backend = Backend()
        result, status = contracts.capture_turn(
            backend, max_seconds=20, silence_ms=500, start_timeout_sec=3)
        self.assertEqual(status, 0)
        self.assertEqual(result['text'], 'hello')
        self.assertEqual(result['source'], 'actual-mic')
        self.assertNotIn('accepted_text', result)
        self.assertEqual(backend.events, ['health', 'source', ('record', {
            'max_sec': 20, 'silence_ms': 500, 'min_speech_ms': 400,
            'start_timeout_sec': 3, 'target': 'mic', 'restore_profile': None}),
            ('transcribe', 'turn.wav'), 'restore'])

    def test_no_audio_restores_without_transcription(self):
        backend = Backend(wav=None)
        result, status = contracts.capture_turn(backend)
        self.assertEqual((status, result['error']), (1, 'no audio'))
        self.assertEqual(backend.events[-1], 'restore')
        self.assertFalse(any(isinstance(e, tuple) and e[0] == 'transcribe'
                             for e in backend.events))

    def test_empty_transcript_restores(self):
        backend = Backend(text=' ')
        result, status = contracts.capture_turn(backend)
        self.assertEqual((status, result['error']), (1, 'empty transcript'))
        self.assertEqual(backend.events[-1], 'restore')

    def test_record_and_transcribe_exceptions_restore_then_propagate(self):
        for phase in ['record', 'transcribe']:
            backend = Backend(fail=phase)
            with self.subTest(phase=phase), self.assertRaises(RuntimeError):
                contracts.capture_turn(backend)
            self.assertEqual(backend.events[-1], 'restore')

    def test_restore_failure_preserves_original_best_effort_behaviour(self):
        result, status = contracts.capture_turn(Backend(fail='restore'))
        self.assertTrue(result['ok'])
        self.assertEqual(status, 0)


if __name__ == '__main__':
    unittest.main()
