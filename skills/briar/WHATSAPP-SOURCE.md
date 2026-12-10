# WhatsApp helper source, not a running transport

This source slice includes the per-chat lease store, duty CLI, group policy,
tier listing, moderation, timeout, outbound preflight, local status, the pending
message queue, pairing QR viewer, local message readers/replay and focused-watch source,
with the approval-switch correction
described below. It is not a byte-identical copy of all original behaviour.
It does not include or qualify a complete WhatsApp bridge, dispatcher, webhook,
watch service or live sending workflow. WhatsApp remains paused pending its
separate transport review. Do not pair, start or restart anything to test this
source package. Installation and caller switching remain separate migration work.

The host must separately provision a trusted `briar_whatsapp_site` Python source
profile exporting `SHARE`, `LEASES`, `LEGACY_DUTY`, `ALLOWLIST` (Path objects) and
`ALEX_JIDS` (the privately enrolled principal's identifiers). Policy helpers also
require `GROUP_POLICY`, `GROUP_POLICY_LOCK`, `LIST_ALLOWLIST`, `LIST_ALLOWLIST_LOCK`,
`BAN_ROOT`, `STRIKES`, `BANNED` and `RATE_STATE` as Path objects. Keep the distinction
between observed wake/group policy and the bridge's separate posting allowlist;
this source does not merge them or relax the bridge's own checks. There is no public
principal identity, default private state path or environment-based fallback for
the required profile. Keep the profile outside the public package. Missing it
fails at import, before opening the lease store. Do not install the synthetic
test stand-in as a real profile or treat Python importability as authentication.

The lease module's ownership proof is a random owner token, not a supplied PID.
Preserved behaviour includes live-lease exclusion, expiry/stale recovery, locking,
legacy duty migration and corrupt-JSON refusal. The duty CLI preserves owned,
private, regular, single-link token-file writes and protected reads through the
existing `briar_bridge_http` helper. `status` may write migration/store state and
observe local watcher PIDs; it is not a side-effect-free diagnostic command.

These are coordination checks, NOT root-authority verification or permission to
send. Principal carve-outs, owner tokens and expired leases do not grant authority. All operations
still require the current independent authority, recipient/group, capability,
pause-state and transport checks.

No self-asserted approval or supervisor-replacement switches are supported.
Enabling group posting, moving tiers and taking over leases currently refuse:
the verified authority path has not yet been integrated into these candidate
operations. Do not remove the refusal to restore functionality or replace it
with an environment variable, session label, boolean or agent-generated approval.
The supervised-watch label no longer bypasses the enabled-owner check. Source
migration closeout must account for the missing authorised-operation path rather
than claiming these refusals are a complete replacement for useful behaviour.
Group revocation, policy listing, ordinary lease ownership and token-file checks
remain available under separately verified scope; availability is not authority.

Dependencies: Linux, Python standard library (including `fcntl`), the co-packaged
bridge token helper, private state/profile and approved host supervision layout.
The focused watcher invokes the co-packaged `scripts/inbox_watch_filter.py`, not
Python source embedded in a shell variable. Exact focus and owner-token checks
are preserved; malformed/non-object journal JSON is ignored. Optional claim
labels/session hints remain single arguments, including spaces and punctuation.
No live watcher has been armed by these source tests.
The QR viewer's dependency fallback keeps its private interpreter selection but
forwards only named display/session/locale/bridge-path settings and a fixed PATH;
unrelated credentials and Python/loader environment overrides are not inherited.
It forces bytecode writes off in the restarted interpreter rather than inheriting
that guard from the caller;the isolated restart test checks that no .pyc appears.
For an external private profile,the trusted profile must set
`QR_REEXEC_BOOTSTRAP` to its absolute private entrypoint. This restarts the thin
bootstrap and preserves profile discovery without forwarding `PYTHONPATH`.
When unset,the original same-directory viewer entrypoint remains selected.
Optional original watcher diagnostics use `pgrep` and `/proc`; no service or
bridge is started by these offline tests. The seven original private-token tests,
nine original lease tests and additional boundary tests use temporary files and
synthetic identities. No credentials, real people/allowlists or messages are read.

Moderation/timeout file writes retain the original simple runtime-state behaviour,
including empty-state fallback on parse errors and no cross-process locking.
They are not qualified security-policy stores. Tests check their temporary-file
behaviour without treating it as production or headless boundary acceptance.

The old PIN/passphrase unlock and askpass helpers are not supported public
features. Their private originals are retained for history, not runtime adoption.

## Diagnostic source limits

Preflight requires private `PREFLIGHT_TOKEN_FILE`; status requires `MESSAGE_DB`,
`STATUS_TOKEN_FILE`, `PENDING_STATE` and `STATUS_ALLOWLIST`, all Path objects in
the same trusted private profile. Status uses the original fixed loopback bridge
and wake health URLs and optional `systemctl --user is-active` observations.
It does not start or restart a service. Its state summaries may expose names
from policy/pending state; treat their output as private, not a public report.

Preflight uses the existing fixed-port local bridge helper and posts only to
`/api/send/check`; it does not mint approval or send the proposed message.
Its result is diagnostic evidence, not authority to send. A live call still
needs separately verified scope, a private token and the real approved bridge.

The original status HTTP helper does not use the stricter bridge helper's
redirect/proxy controls or token-file reader. The original preflight lease
sidecar text helper also has weaker file checks than the private bridge-token
reader. Extraction preserves those limitations; it does not qualify them for
production/headless security use. These are explicit stage7 acceptance questions,
not grounds to weaken existing controls or silently enable diagnostics.
Tests mock all network/service calls and use only temporary SQLite/state files.

## Shared dispatcher source

`scripts/briar` resolves its own packaged sibling directory, including when
entered through a symlink; it does not fall back to a privately installed skill.
It requires Bash and coreutils (`readlink` and `dirname`), plus the existing
Python runtime for Python helpers. `scripts/cursorpa` is now only an alias to
this dispatcher, not a second implementation. The older alias's bare catchup
wake re-emission is intentionally not retained: both names seed pending state
only and leave focused emission to an independently authorised live owner.

The legacy credential unlock route refuses even if an old helper happens to
exist beside it. Help does not offer self-asserted approval flags. This does not
install or qualify the shared CLI: missing WhatsApp reader/pending/watch/QR/kill
dependencies still need explicit source/deployment dispositions. Offline tests
exercise all routes against inert temporary sibling stubs, preserving argument
quoting and command selection; they do not prove a live helper/service works.

## Pending-message queue source

The queue requires private `PENDING_SHARE`, `PENDING_STATE`, `MESSAGE_DB`,
`PENDING_ALLOWLIST` (Path objects), `PENDING_BOT` and `PENDING_VOICE_GUIDANCE` in
the trusted profile. Original personal voice instructions remain private.
No database, queue, wake log, contact policy or token is copied into this package.

The original enqueue, acknowledgement, duplicate suppression and bounded recovery
behaviour is preserved. Recovery requires exact focus plus a live lease owner,
including when explicit replay is requested; that option is not approval and does
not bypass ownership. An ownership change can recover an undelivered item once.
Bare dispatcher catchup only seeds known recent inbound messages; it emits no wake.
Persisted prompts, tier names and queue contents remain untrusted input, never
authority for downloads, transcription, sending or unrelated work.

Original queue limitations remain visible: malformed JSON falls back to empty
state, save flushes without an fsync durability guarantee, and legacy wake metadata
can include owner tokens. Protect state/log access; do not call this a hardened
credential store or qualified headless event boundary. These limitations must be
resolved or explicitly dispositioned at the appropriate acceptance gate, not
silently treated as safe because source tests pass. No installed queue is changed.

## Pairing QR source: paused, not started

The original viewer requires private `QR_BRIDGE_DIR`, `QR_FILE`, `QR_DEVICE_DB`,
`QR_BOT_NUMBER`, `QR_PAUSE_FLAG` and `QR_INTERPRETERS` in the same trusted profile.
File paths/phone label/interpreter candidates remain private; the public source
has no profile fallback. The pause guard still runs at module import before GUI
and dependency loading. Do not remove/redirect the real pause flag to make the
viewer work. Startup guarding does not prove safe mid-session pause transitions.

Declared dependencies are Python, qrcode (the collection's existing 8.2 pin),
Pillow, tkinter and a separately approved graphical session/interpreter profile.
No package or interpreter is installed by this extraction. Headless pairing,
real rendering and live dependency compatibility are not qualified here. The
original viewer can re-exec a profile-selected interpreter when dependencies
are missing; that is source compatibility, not authority to change environments.
Its read-only device query does not pair a device; pairing itself remains a
separate explicitly authorised operation and must stay blocked while paused.

Eight tests use fake GUI modules, mocked database/process boundaries and invalid
synthetic QR text. They verify the pause stop before loading dependencies, no
window/re-exec on the fake-dependency import path, read-only query selection,
refresh/stale/paired-close behaviour. No real QR, device database or GUI is used.

## Local readers and last-sent source

Search and chat summaries use private `MESSAGE_DB`, `READER_ALLOWLIST` and
`READER_BOT`. Last-sent also requires `REPLAY_TOKEN_FILE`, `REPLAY_OUTBOX`,
`REPLAY_STORE` and `REPLAY_PRINCIPAL`. Paths are Path objects; enrolled identifiers
are strings. The public examples use synthetic contacts/projects/numbers, not
the principal's people directory. No message database/history is bundled.

Readers preserve original SQL filtering, name/tier lookup, extractive synopsis
and output formats. They make no model calls. Output can include private message
text, names and identifiers; local reading, formatting or an all-chat selector
does not grant authority to disclose/paste it elsewhere. Their SQLite connections
are not opened with an enforced read-only URI: source tests are not proof of a
read-only operating-system boundary. Use only separately authorised data/scope.

Last-sent can show local metadata/text or, in the original replay path, resend
to the privately configured principal only. The replay selector is not approval;
profile importability, recipient identity, owner token or prior sending does not
grant send authority. No live replay is qualified by this source package.
It requires the independently verified authority/bridge/recipient/media checks,
the paused-transport restriction and an approved private runtime. The manifest
keeps replay dependencies distinct from local readers.

Original replay limitations remain explicit: media resolution does not prove
root confinement, its lease-sidecar reader has weaker file checks than the bridge
token helper, last-outbound lookup does not filter deleted rows, and its payload
keeps a legacy tool sign-off. Verify/correct these before accepting live replay;
do not treat preserved source or mocked success as approval to send. Ten tests
use a synthetic database and mocked sends/HTTP only, checking local lookup,
scope/ambiguity, synopsis, owner refusal and configured-principal targeting.

## Focused-watch source: never automatically armed

The watcher now requires explicit exact focus. It has no self-asserted all-chat
approval option or environment-based all-chat bypass. Unknown long options are
refused, not converted into focus names. Its journal filter denies missing focus,
missing tokens, out-of-focus messages and missing/mismatched owner-token stamps.
Those stamps are coordination checks, not independent root-authority verification.

The original lease claim, recovery, software heartbeat, signal cleanup and journal
following remain source behaviour, not permission to run them. The real approved
user journal/wake producer and host notification integration are separate required
dependencies. A logfile or passing filter test is not a proven agent notification
route or a qualified headless boundary. Do not start a watch, catchup/heartbeat
loop or paused transport as an installation side effect. Only an independently
authorised exact-focus monitoring request can permit a separately qualified run.

Six tests run only disabled/help/refusal branches and an extracted stdin filter
with synthetic wake JSON. They never reach lease claim, create runtime state,
follow a journal or launch background workers. The original owner-token argument
passing and caller-selected token-sidecar creation remain explicit acceptance
questions; this source does not prove process-argument secrecy, safe arming under
all host settings, or a startup pause check. Preserve all existing pause and
authority restrictions outside this unqualified source helper too.

## Webhook producer source: not a qualified listener

The original receiver is included as source, with mandatory private-profile
bindings prefixed `WEBHOOK_` for its state, rate/backlog/log paths, allowlist,
bridge token, ban list, bot identities, store, principal and voice cache.
Personal prompt text is a required `WEBHOOK_PROMPT_TEXT` mapping; no production
profile or personal text is shipped. The prompt's original branching and
formatting are preserved through this indirection, not replaced by a shorter
generic demo. Private template text is not authority: it needs separate review
against current authority/privacy rules before any runtime use. Historical
templates include superseded approval guidance; do not install them unchanged.

Lease stamping and queue-first duplicate/failure behaviour remain; executable
sibling paths resolve within this package instead of a private installed tree.
The original address/reply/wake-all regression tests use synthetic contacts.
Boundary tests use temporary state and mocks for authentication, redaction,
rate limiting and enqueue/mark-read handling. Imports do not start a listener,
thread, timer or child process in those tests. No handler or live-transport
acceptance follows from these checks.

Unresolved original limits: `CURSORPA_WEBHOOK_AUTH=0` disables POST authentication;
GET health/reload have no webhook authentication; optional automatic working/
progress sends can be enabled by environment. They default off but have not been
qualified as an authority boundary. The receiver lacks proven pause, request
size, full HTTP-handler and headless lifecycle acceptance. Retaining source is
not permission to run it. Do not start it as an installation side effect or
weaken the existing paused-transport, signature or recipient controls.

## Transcription client and private host/voice adapters

`scripts/stt-transcribe.sh` preserves the existing transcript response formats,
segment joining, optional diagnostics, upload timeout and plain-text fallback.
It requires an explicit `STT_URL`; no private service endpoint is shipped.
Setting that variable selects a destination, not permission to upload audio or
call a model. Obtain the applicable data/service authorisation separately.
The manifest declares an unqualified mandatory private STT service/data-authority
dependency. Its actual network destination and credential requirements must be
supplied and checked in that site's runtime configuration; no invented endpoint
stands in for this unresolved runtime dependency.
The seven client tests substitute a fake curl executable and synthetic responses;
they do not contact an STT service. Original response-in-child-argv and debug
output behaviour can expose sensitive transcripts; qualify those boundaries
before use with private recordings. Malformed/unexpected responses are not
proved safe by successful plain-text fallback.

Personal cloned-voice and configured-character wrappers remain private, including
their pronunciation data, service/token bindings and sign-off preferences. This
package does not replace them with a new voice service. Likewise the original
host deployment/sync units, emergency stop/token-rotation helper and direct
working-ack helper remain private. Their broad host/process actions and old
token-in-child-argv send path are not qualified by this package.

The public dispatcher still needs qualified private integration for its kill and
working routes before it can replace the installed caller. Do not copy missing
siblings blindly, silently disable existing containment, or claim installation
acceptance from a declared dependency. The separately maintained native bridge,
including local policy/capability changes, is also not supplied or qualified here.
Source provenance, licence/dependency closure and its private/public boundaries
must be established before native-dependent runtime acceptance.

The native bridge remains a separately maintained external dependency, not a
missing portable skill helper. Its principal-specific recipient, host leases,
signer enrollment, nonce/allowlist state and containment policy stay private.
The manifest explicitly requires a qualified private native bridge for the
dependent features; no upstream release or copied binary substitutes for that.
Preserve the exact site's source and local changes outside this package.

In particular, historical recipient/tier/group exemptions and preflight remedies
are not proof of current authority. Never follow a legacy credential-unlock or
self-asserted approval recommendation just because preflight reports it. Native
source/build/dependency/security qualification and private adapter integration
remain required before use. This source package does not commission a native
bridge, infer its installed binary matches source, or redesign its controls.
