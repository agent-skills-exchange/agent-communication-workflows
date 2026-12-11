# Agent communication workflows

Optional, independently loadable communication procedures. Nothing here is an
always-loaded Briar core component or permission to operate a service.

- [Confidential Drive sharing](skills/google-drive-confidential-sharing/SKILL.md):
  canonical repository masters, explicitly scoped exports/mirrors and named-user
  review, with complete procedure references.
- [Specialist chat channels](skills/specialist-chat-channels/SKILL.md): follow an
  explicit private channel/skill/compute assignment without worker or watcher fan-out.
- [Voice turns](skills/voice-turns/SKILL.md): visible, confirmed spoken-turn
  procedure and extracted Python contracts for an existing approved backend.
- [Briar transport source](skills/briar/SKILL.md): fixed-local-bridge helpers,
  Home-event target check, Slack source and basic Telegram transport source.
  Telegram signed-window/document source uses a pinned shared dependency and
  mandatory private source profile. WhatsApp and shared dispatcher remain open.

Use the complete selected skill directory, including its dependency declaration
and references. No installed runtime, uploader, router, comment fetcher, credentials, real
channel map or project export script is bundled. Tools/services in the Drive
workflow are separately project-provisioned and unqualified here; pure guidance
needs no service. This source collection does not demonstrate a real upload,
named-user access, installed discovery or headless operation.
The voice-turn helpers contain sequencing and result handling, not a GUI,
microphone implementation, speech model or service launcher. Their offline tests
do not establish real audio/UI behaviour or backend installation.

Run offline checks with Python3.11+ and separately provisioned cryptography/qrcode:
`python3 -I -B -m unittest discover -s tests -v`.
Slack's original direct runtime pins are in its requirements-slack.txt; CI uses
those pins and requirements-telegram.txt in an isolated test venv. Basic Telegram
tests require the separately provisioned python-telegram-bot22.8 dependency.
Window/document tests additionally require the pinned agent-host-operations
checkout; set BRIAR_TEST_HOST_OPERATIONS to that checkout for synthetic tests
only. This does not select production authority paths or install a profile.
The synthetic profile verifies every file in `skills/briar/host-operations.lock.json`
before loading the shared contract. That complete lock must agree with the
dependency declaration and CI checkout; matching only the helper is insufficient.
Neither source tests nor CI attests a native
installed backend, transitive deployment lock or production configuration.
Slack's shared launcher accepts `BRIAR_SLACK_ENTRYPOINT` for a separately trusted
private bootstrap. A private wrapper should bind its own absolute bootstrap path
explicitly rather than inherit an arbitrary override. This selects source; it is
not approval, integrity verification or permission to operate Slack. Missing
bootstraps and broken runtimes fail before execution.

The existing Slack LXC installer preserves the private adapters and canonical
Slack scripts under `skills/communication/briar` and
`skills/packages/agent-communication-workflows`, with compatibility links at the
installation root. It no longer flattens delegates away from their package source.
Its source directory must include the complete private Slack adapter set and
non-writable private profile. The profile remains root-owned and runtime-group
readable only after installation; service hardening and encrypted credentials are
unchanged. Deployment still requires its own live authority and full dependency/
review qualification. The offline payload rehearsal writes synthetic files only
to a disposable directory; it does not install a host service or start Slack.

Original generic work is GPL-3.0-or-later; reused CI/checker files retain their
GPL-3.0-only headers. See LICENSE and NOTICE.md.
No maintained upstream skill bodies or private operational history are vendored.

Assisted-by: Briar
