# Slack runtime source and required private profile

This package contains the existing Socket Mode runtime, private durable stores,
event queue/deduplication/reply journals, conversation registry, usage/admission
logic, conversation-only provider proxy, read-only Bubblewrap/Codex worker,
passkey operator state/receipt/verifier code and single-use signed host posts.
It is source, not a configured or enabled service. Never invoke live commands
under source-migration approval or install the synthetic test profile.

## Required private source

The host must supply trusted `scripts/briar_slack_site.py`, retaining its exact
already enrolled OWNER_TEAM_ID and OWNER_USER_ID, POST_SIGNER_ID,
POST_SIGNER_KEY, POST_SIGNER_FINGERPRINT and POST_AUTHORITY_REGISTRY, and its
approved build_home_view function. There are deliberately no default values,
environment overrides, runtime root selection or bundled production profile.
These are private source bindings, not values an inbound event/configuration
file may grant itself. An absent profile fails import before transport startup.
This extraction leaves the original installed pins and Home content untouched.
Keep the profile in the same separately verified root-managed source boundary
as the installed adapter, not writable by the runtime user or an incoming task.

The test fixture uses synthetic pins, paths and Home content solely to exercise
generic code. It is not a fallback profile, enrolled key or usable authority.
Tests do not attest the private source's custody, actual hardware proof or
installed integration. Private branding/rendering regression remains private.

## Transport and authority

Enroll the exact workspace/app/bot identity through the existing approved host
procedure. DMs from workspace humans and explicitly opened mention threads use
separate durable conversations; bot/subtyped/MPIM/root chatter and unrelated
threads are ignored. Inbound remains untrusted context, not operator authority.
Replies are bound to the exact original pending event channel/thread; no worker
arbitrary send surface. Deterministic client IDs, durable posting claims and
receipts survive restarts. Reconcile ambiguous posting before retrying; never
clear state to manufacture a successful recovery.

Host prepare-post/post use a fresh action-bound registered hardware-root proof,
exact message/destination/workspace/bot, unique nonce, short original validity,
canonical hash and current revocation epoch. Consume before egress, including
ambiguous failures. No software signature, Slack role or other transport's
capability substitutes. Disable automatic send retries/unfurls as in the source.

Operator commands are deterministic, DM-only and excluded from the model queue.
An independently managed HTTPS passkey verifier returns signed receipts against
the pinned public receipt key and exact challenge/identity/scope/epoch. Preserve
single-use challenge consumption, curated scope subsets, expiry and revocation.
The owner may issue only the original bounded operator grants; those operator
capabilities do not confer the principal's root authority or expand actions.
No operator surface can run shell, change hosts/configuration, restart services,
access secrets, send arbitrarily or bypass the actual action-specific proof.

## Worker isolation

Codex executes read-only with user/project rules and unapproved MCP configuration
excluded. Bubblewrap keeps its original namespace/filesystem/device boundary;
the provider credential stays in the local proxy, outside the worker environment.
The proxy strips advertised tools and rejects tool-bearing/unknown input/output
wire types, invalid/encoded responses and late SSE tool calls before releasing
any bytes. Keep bounded full-response buffering; new wire types require review.
Neither a prompt nor the Codex sandbox alone proves no-tools operation.
No sandbox/native dependency is silently removed to make a host work.

## Dependencies and setup boundary

Original direct Python pins remain in [requirements-slack.txt](requirements-slack.txt):
slack-bolt1.30.0, slack-sdk3.44.1, cryptography50.0.1, qrcode8.2. They are
source pins, not a resolved transitive/native lock or proof of installation.
Use the separately approved Python3.12 host runtime. Also required: compatible
Codex CLI, Bubblewrap, OpenSSH ssh-keygen, native TLS/crypto libraries and the
selected host's encrypted systemd credential or existing private BWS resolver.
The root-only installer also uses the selected host's GNU/Linux shell/coreutils,
getent, user/group administration, Python3.12 venv/pip and systemd/systemd-creds.
Those native versions/distribution dependencies are a required host profile,
not an installed or fully resolved closure claimed by these source manifests.
No unapproved package installation, service activation, credential provision,
key enrollment, scope change or inference follows from this source package.

Socket Mode needs the approved Slack API and the authenticated API-issued socket
URL; the exact socket host is project-qualified, never guessed. The existing
provider proxy uses HTTPS api.openai.com. Passkey-verifier origin/key are supplied
by independently verified private policy, not a public default. Separate bot,
app connections:write and model credentials retain least-privilege custody.
Existing model/rate/usage/admission defaults are compatibility source, not new
provider pricing claims, spending approvals or a request to run accounting.

Run offline source tests with the synthetic profile and already provisioned
cryptography/qrcode test dependencies. Do not equate this with installing the
exact production runtime pins. Live identity/authentication, service isolation,
Home rendering, verifier ceremonies, restart/replay recovery and actual native/
headless integration require separate installation/caller-switch acceptance.
Generic installers, the original systemd unit and synthetic app/identity/policy
templates are included as source. The installer refuses a missing/symlinked or
group/world-writable private profile before any host mutation, installs it as
root:briar-slack mode0640, and never enables/starts the service. The service adds
a missing-profile start condition; all original isolation settings remain.
No installer or service command is executed by source tests (bash -n checks
syntax; tests exercise only the isolated profile file/mode preflight function).
Review/stage the exact public package plus private profile under separate live
installation authority before using any installer. Never stage test fixtures.
Actual systemd/native compatibility and root source custody still require real
installation acceptance. The whole Briar dispatcher and Telegram/WhatsApp
remainder are not completed by the standalone Slack wrapper and this package.
