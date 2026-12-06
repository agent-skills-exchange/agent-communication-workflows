# Agent communication workflows

Optional, independently loadable communication procedures. Nothing here is an
always-loaded Briar core component or permission to operate a service.

- [Confidential Drive sharing](skills/google-drive-confidential-sharing/SKILL.md):
  canonical repository masters, explicitly scoped exports/mirrors and named-user
  review, with complete procedure references.
- [Specialist chat channels](skills/specialist-chat-channels/SKILL.md): follow an
  explicit private channel/skill/compute assignment without worker or watcher fan-out.

Use the complete selected skill directory, including its dependency declaration
and references. No runtime, uploader, router, comment fetcher, credentials, real
channel map or project export script is bundled. Tools/services in the Drive
workflow are separately project-provisioned and unqualified here; pure guidance
needs no service. This source collection does not demonstrate a real upload,
named-user access, installed discovery or headless operation.

Run offline checks with Python3.11+: `python3 -I -B -m unittest discover -s tests -v`.
Original generic work is GPL-3.0-or-later; reused CI/checker files retain their
GPL-3.0-only headers. See LICENSE and NOTICE.md.
No maintained upstream skill bodies or private operational history are vendored.

Assisted-by: Briar
