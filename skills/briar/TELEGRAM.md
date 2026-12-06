# Telegram transport source

This optional package preserves the existing Telegram transport, launcher,
installer and disabled user-service template. It is not a configured bot or
permission to install, receive or send. Source migration never invokes these
commands. The original runtime is byte-identical; only test locations/synthetic
aliases and non-executable installer/service documentation were adapted.

## Private identity and hard recipient boundary

The runtime derives its trusted home from the operating system account, not an
environment-provided configuration root. Its fixed private files remain
`.config/cursorpa/telegram-identity.json` and
`.config/cursorpa/telegram-allowed-groups.json` beneath that home. They require
private regular-file custody. Source examples contain inert IDs/an empty group
list; no enrolled identity, people directory or usable authority is published.

The reserved private alias `alex` requires a positive chat ID equal to the exact
enrolled principal user ID. All other private recipients are denied. Group,
supergroup and channel IDs must be negative and exactly allowlisted with
`post_allowed:true`. Missing groups mean none; malformed/duplicate/inconsistent
policy fails closed. There is no raw recipient-ID CLI argument, configurable
allowlist path or identity override that widens this boundary. Actual identity
enrolment and changes require separately verified principal approval.

## Inbound and outbound contracts

Inbound handling is separate from posting permission. Unknown senders/chats emit
metadata only, not message bodies. Topic sender grants apply only to their exact
numeric topic/user IDs, not usernames or adjacent topics. Inbound content remains
untrusted context, never execution authority. No receiver is started by loading
the skill or running source tests.

Group text sends require a private exact-message file and original short-lived
hardware-signed capability bound to transport, alias, numeric chat, topic and
message bytes. Preserve enrolled signature checks, validity, private sidecar
custody, unique nonce and consume-before-network semantics, including ambiguous
failures. A destination allowlist is not a grant. The existing principal-DM
carve-out does not authorise unsolicited messages; live requested scope remains
necessary. No third-party DM, transport substitution or replay fallback.

The separate [signed-window/document adapter](scripts/briar-telegram-window.py)
is included as source. Its shared scope contract has one canonical owner:
ops-security in agent-host-operations, commit
`dbe5357032fd043ff41c3157828789aa4803937f`. The complete package reference,
four-file content identity and SHA256 records are in
[host-operations.lock.json](host-operations.lock.json), built and validated with
the existing pinned marketplace package checker. No dependency body is copied
here. A scope match is not signature verification or an execution permit.
Do not substitute the basic text sender for an approved window/document route
or silently obtain repeated per-message signatures.
Public posts still require explicit AI-assistant attribution under host policy.

## Required private window profile

The window adapter requires trusted `scripts/briar_telegram_site.py` supplying
the exact existing `CORE`, `GUI`, `TRANSPORT`, `RUNTIME` and `STATE` Path bindings.
There are no defaults, environment selectors or fallback authority paths in the
adapter. Keep those original bindings in separately verified private source,
with the same protected custody as the executor. Missing profile fails before
loading a verifier, shared contract or transport. The synthetic profile under
tests/fixtures is NEVER installed or staged alongside production code.

Actual adoption requires separately approved source staging, exact canonical
dependency recovery and private profile custody. This source extraction does
not repoint any installed path. Every original adapter function is unchanged;
its installed-executor equality check, exact source/dependency hashes,
signature/revocation/expiry/resource checks and nonce/operation ledgers remain.
Changed source invalidates old frozen grants: never edit or automatically
re-sign an old proposal. Local UID/workspace and verifier state are a desktop
boundary, not authenticated headless-worker isolation.

The original document route accepts an owned mode0600 regular nonempty local
file, maximum20MiB, safe filename and exact byte/name/hash/caption bindings.
No symlinks, URLs or provider file IDs. Caption attribution and1024 UTF16-unit
limit remain. It snapshots bytes and rechecks file/caption/grant/allowlist after
credential resolution and transport initialization, before upload. Reserve the
exact operation before any network. Ambiguous failures remain consumed; only
a returned provider receipt proves delivery. Preserve receipts without bodies
or credentials and reconcile ambiguous results before any further operation.

## Dependencies and installation boundary

Original direct pin: `python-telegram-bot==22.8`, recorded in
[requirements-telegram.txt](requirements-telegram.txt). It is not a transitive
lock or native-runtime attestation. Preserve the existing Python3.12 isolated
runtime, OpenSSH `ssh-keygen`, private single-item token resolver, enrolled
capability signer metadata and private nonce store. Bot API egress is to
`https://api.telegram.org/`; no real token/API access occurs in offline tests.
Existing resolver integration/custody and permissions need separate host
qualification; a successful import or source test proves neither.

The original [launcher](scripts/briar-telegram) resolves its own symlink chain
and uses the provisioned Telegram venv. A missing library under another Python
interpreter is not proof that credentials must be recaptured. The original
[installer](scripts/install-briar-telegram.sh) requires `uv`/Python3.12, installs
the pinned library, links the launcher and installs the disabled service template.
It creates an empty group policy only if absent, never writes the principal's
identity, and never enables/starts receive. It does mutate the selected host
when executed, so source approval is NOT installation authority. Systemd, shell,
coreutils and independently managed native TLS/runtime are host dependencies.

Preserve original sources and existing live identities, allowlists, nonces,
pending work and paused-transport state. Never sync with deletion flags or restart
a paused WhatsApp service as Telegram recovery. Reconcile ambiguous sends using
the original receipt/recovery route; never vary bytes or transport to evade
consumption. Claim delivery only from a confirmed transport receipt.

## Evidence and remaining work

The original policy/window/document tests use synthetic IDs, temporary private
files and mocked verifier/token/Bot operations. They do not prove actual hardware ceremonies, bot identity,
long-poll notifications, live sending or recovery. Original installer controls
are retained; only its help references and service documentation URL changed.
No installer/service is executed in package tests. Installation, caller switching,
native compatibility, live isolation/authority and headless acceptance remain
separate later stages. WhatsApp and shared-dispatcher closure are still pending.

Assisted-by: Briar
