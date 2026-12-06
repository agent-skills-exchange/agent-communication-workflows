# Shared helper boundary

## Fixed local bridge

Python 3.11+ standard library on Linux/POSIX with O_NOFOLLOW/O_NONBLOCK.
The caller supplies its existing trusted token file and urllib Request.
No backend is installed or started; no credential path or recipient is supplied.
read_bridge_token requires an owned, owner-only regular file and nonempty
printable ASCII token of at most 4096 characters. It refuses final-component
symlinks and special files. It does not prove parent-directory custody or that
the token grants the requested operation. Never print its returned credential.

validate_bridge_url/open_bridge preserve the original fixed port 18080,
http/https, loopback names, /api/ path, no URL credentials/fragments or decoded
parent traversal. No proxy environment or redirects; timeout is an integer in
the original 1–120 second range. This is the existing bridge's compatibility
boundary, not a configurable remote client or a new universal timeout rule.
It does not enforce recipients, send authority, leases, media policy or response
limits. Those remain the actual bridge/caller's required controls. In particular,
the accepted localhost name requires trusted host name resolution; this helper
does not pin DNS results or prove the identity of a local listener. Its trust
boundary is the approved host, not a defence against a compromised host account.

Calling open_bridge is a real network operation: obtain live scope first, use
only an already qualified local bridge and attach only its own credential.
Do not run live probes/sends as package tests. The dependency manifest declares
the existing local destination, not authorisation or service availability.

## Slack Home event

home_event_target extracts the existing workspace/app/event/tab/human-member
checks from the branded Home publisher. identity is the already enrolled host
identity with team_id, app_id and bot_user_id. Only the matching Home-open event's
user can be returned. Bot/subtyped events and malformed users are rejected.
The mapping itself is not proof of Slack origin; authenticate the real inbound
event through the separately approved Socket Mode/transport first.

This pure function does not publish, generate a view or import a Slack client.
Private approved branding, logo and fixed copy remain private. The original
publisher's metadata-only outcomes and trusted view construction must survive
the later thin-caller integration. Chat text must never select view content,
target, arbitrary tool, operator privilege or a host-side signed-post command.
No generic Slack SDK, model, credential or API call is needed for this check.

## Remaining transport source

Slack worker sandbox, conversation-only proxy, exact-event reply journal,
single-use host-post proof, independently pinned privilege verifier, durable
queue/admission and per-conversation locking remain mandatory existing controls.
Admin/member labels do not confer the principal's authority. Telegram windows
and WhatsApp hard recipient/capability rules retain their own verifiers.
This slice does not replace or attest any of these implementations.
Installed setup, live event validation, credential custody, recording, deployment,
headless acceptance and source-to-caller switch require their separate stages.
