---
name: voice-turns
description: Request one visible, explicitly confirmed spoken turn without always-on listening or treating speech as action authority.
disable-model-invocation: true
metadata:
  agent-skills-exchange-dependencies: dependencies.json
---

# One confirmed spoken turn

Offer for requested dictation or a longer freeform reply, not as an always-on
listener or a replacement for every typed turn. Listen only for a currently
requested turn, whether the principal asks to speak or accepts an agent's offer.
Do not add a separate ready-to-listen question before an already requested turn.

Show the session window when listening starts, before audio capture. Keep the
prompt and listening status visible, show live partial text when the selected
backend supports it, and hold media ducking throughout listening. Prefer one
window for prompt, microphone, transcript and Use this / Re-record / Edit.
Optional spoken prompts and playback gain are host-selected, not personal voice
defaults bundled here. Release ducking when listening ends/confirmation/cancel.

Always obtain explicit transcript confirmation before treating STT as the
principal's message. A successful transcription is not confirmation, and a
confirmed sentence is not cryptographic authority to send, erase, change trust
or act on another resource. Preserve the actual action-specific gates.
Secrets go through the established secret-capture route, never ordinary voice.
Keep dangerous decisions in the host's supported explicit click/typed approval
route; short yes/no questions use the existing bounded choice mechanism where
appropriate. Do not infer identity or authority from a voice match.

The host's existing approved backend owns GUI, device, STT and optional speech
output. This skill supplies only the extracted [turn contracts](scripts/turn_contracts.py)
and [integration contract](reference.md), not a GUI/server, installed backend or
an automatically executing launcher. Do not start a microphone by loading it.
Capture+confirm may be split for an approved custom UI, but the caller must
provide the visible listening indication and still confirm before use.

Keep WAVs/transcripts in ephemeral private custody; no memory filing or upload
by default. People-related filing needs its separately approved destination and
privacy scope. On unavailable GUI/STT, fall back to typing or the qualified
visible capture/confirm route, not silent capture or fabricated confirmation.
