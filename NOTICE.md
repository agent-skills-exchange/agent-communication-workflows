# Notices

Original generic procedures and tests: GPL-3.0-or-later. Full licence: LICENSE.
The reused CI workflow and manifest-checker adapter retain GPL-3.0-only, marked
in their own headers. They come from agent-media-workflows at public commit
5147e48d5fb30bf0b99e9c6ce68c5c15a35ad2f2; no source licence is broadened.
Derived from the existing private harness procedures with private account,
identity, channel, endpoint, brand and project bindings retained privately.
No private source history or maintained upstream Agent Skill body is included.

rclone and pandoc are separately provisioned upstream tools, not bundled or
relicensed by this repository. Google Drive is an external service. Its API,
credential permissions and actual tool versions remain project-qualified inputs.
No external tool installation or service acceptance is established by these tests.

Voice-turn contracts are extracted from the private harness's three generic
voice-turn shims, with private paths, endpoints and personal voice bindings
excluded. The separately maintained GPL-3.0-or-later ask-question-mcp backend
is identified in the voice-turn reference; no backend code is vendored or
relicensed here. GUI/STT/audio dependencies stay with that existing owner.

Assisted-by: Briar

Briar bridge HTTP helper: unchanged generic source from the private harness.
Home-event target check: extracted from its Slack Home publisher; approved
private branding/copy and actual publication remain with the private owner.
These original first-party contributions retain GPL-3.0-or-later. Python's
standard library is separately installed, not vendored. No Slack SDK, bridge
server, transport service, credentials, private policy or source history bundled.
