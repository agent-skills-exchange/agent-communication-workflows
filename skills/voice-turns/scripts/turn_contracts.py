"""Extracted voice-turn sequencing and result contracts; backend supplied by host.

No GUI, microphone, service, imports from a backend or persistence is performed
on import. Calling capture_turn invokes the separately approved supplied backend.
"""

import json


def confirmation_request(text, *, title='Voice turn', agent, speak=False,
                         timeout_sec=300):
    """Existing choice/edit request; caller supplies the approved UI function."""
    text = (text or '').strip()
    if not text:
        raise ValueError('empty transcript')
    short = ' '.join(text.split())
    if len(short) > 200:
        short = short[:199] + '…'
    return {
        'question': f'Heard: “{short}” Use that?',
        'options': [
            {'id': 'use', 'label': 'Use this (recommended)'},
            {'id': 'again', 'label': 'Re-record…', 'opens_entry': True,
             'auto_listen': True},
            {'id': 'type', 'label': 'Edit text…', 'opens_entry': True}],
        'recommended_id': 'use', 'allow_other': True, 'speak': bool(speak),
        'title': title, 'agent': agent, 'entry_seed': text,
        'timeout_sec': timeout_sec}


def session_result(stdout, stderr=''):
    """Decode the original launcher's final-line JSON, without starting a UI."""
    raw = (stdout or '').strip()
    if not raw:
        return {'ok': False, 'cancelled': True,
                'error': (stderr or '').strip() or 'no gtk output'}, 1
    try:
        data = json.loads(raw.splitlines()[-1])
    except json.JSONDecodeError:
        return {'ok': False, 'cancelled': True, 'error': 'invalid session JSON'}, 1
    if not isinstance(data, dict):
        return {'ok': False, 'cancelled': True, 'error': 'invalid session envelope'}, 1
    return data, session_status(data)


def session_payload(*, prompt='Speak your reply, then pause.', title='Voice turn',
                    agent, max_seconds=90.0, silence_ms=2000,
                    start_timeout_sec=12.0, speak_prompt=True):
    return {'prompt': prompt, 'title': title, 'agent': agent,
            'max_sec': max_seconds, 'silence_ms': silence_ms,
            'start_timeout_sec': start_timeout_sec, 'speak_prompt': speak_prompt}


def session_status(data):
    """Interpret the session's confirmed-text envelope, never action authority."""
    if data.get('ok') is True and isinstance(data.get('accepted_text'), str) and data['accepted_text'].strip():
        return 0
    error = data.get('error', '')
    return 2 if isinstance(error, str) and error.startswith('STT health') else 1


def confirmation_result(text, result):
    """Normalize the confirmed use/edit response; cancelled/empty is not accept."""
    text = (text or '').strip()
    result = dict(result)
    result.pop('accepted_text', None)
    if not text or result.get('cancelled'):
        return result, 1
    if result.get('id') == 'use' and not result.get('freeform_text'):
        result['accepted_text'] = text
    elif isinstance(result.get('freeform_text'), str) and result['freeform_text'].strip():
        result['accepted_text'] = result['freeform_text'].strip()
    return result, 0 if result.get('accepted_text') else 1


def capture_turn(backend, *, max_seconds=90.0, silence_ms=2000, start_timeout_sec=12.0):
    """Original health/source/record/transcribe/finally sequence, not consent.

    The host must show its visible listening UI and verify scope before calling.
    backend supplies stt_healthy, ensure_bluetooth_capture_source,
    record_until_silence and transcribe_wav. Restoration is original best-effort,
    not verified device restoration. No transcript is confirmed by this function.
    """
    if not backend.stt_healthy():
        return {'ok': False, 'error': 'STT health failed'}, 2
    target, restore = backend.ensure_bluetooth_capture_source()
    try:
        wav, meta = backend.record_until_silence(
            max_sec=max_seconds, silence_ms=silence_ms, min_speech_ms=400,
            start_timeout_sec=start_timeout_sec, target=target, restore_profile=None)
        if wav is None:
            return {'ok': False, 'error': meta.get('error') or 'no audio', 'record': meta}, 1
        text = (backend.transcribe_wav(wav) or '').strip()
        result = {'ok': bool(text), 'text': text, 'wav': str(wav),
                  'record': meta, 'source': meta.get('target') or target}
        if not text:
            result['error'] = 'empty transcript'
        return result, 0 if text else 1
    finally:
        if restore:
            try:
                restore()
            except Exception:
                pass
