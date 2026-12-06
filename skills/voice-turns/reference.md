# Backend and result contract

Preferred existing host sequence: show window immediately, acquire duck hold,
optionally speak the prompt, listen with visible status/partial text, show final
text for Use this / Re-record / Edit, then release the hold at listen end/cancel.
Keep the original host's one-session behaviour rather than building another UI.

The existing public backend source is
[ask-question-mcp at b3d1f3d6b2ab7980f9d21efbcc16d71876e2ec69](https://github.com/DynamicDevices/ask-question-mcp/tree/b3d1f3d6b2ab7980f9d21efbcc16d71876e2ec69).
It remains separately maintained GPL-3.0-or-later software, not vendored here.
This reference identifies source context, not a qualified runtime/dependency lock,
installation instruction or attestation of the current private backend. Its GUI,
STT, audio/native libraries, tool versions, service endpoints, permissions and
credentials require their own project profile before real execution. The source
package here supports guidance and injected contracts only, not a native backend.

The original backend uses rolling partial transcription windows and a final
whole-buffer pass, not a dedicated WebSocket ASR service. Retain the selected
backend's existing timing; this migration does not add streaming/WhisperLive,
always-on capture, push-to-talk, product voice or a new backend. The old Windows/
Linux/headless/audio-service assumptions are not newly qualified by these files.
Host volume/always-listen preferences apply only within an explicitly requested
turn; a persisted checkbox does not authorise unsolicited recording. Media duck
must be held for the listening window, not merely while a prompt plays.

Use a project-provisioned Python3.11+ interpreter. No pip dependencies are needed
for the extracted contracts. This manifest deliberately does not advertise real
recording/session execution: those features remain in the separately maintained
backend and need its own complete native/runtime/service profile before use.
No endpoint, credential, device choice or Python executable path is supplied.

The Python3.11+ standard-library-only turn_contracts.py extracts existing logic:

- session_payload retains prompt/title/agent and original90s/2000ms/12s parameter
  defaults, with speak_prompt selected by the caller. These are legacy defaults,
  not new universal runtime limits or benchmark results.
- session_status returns0 for confirmed nonempty accepted_text with boolean ok,
  2 for STT-health unavailability, otherwise1. Missing UI/display/invalid JSON
  detection and actual subprocess completion remain the existing host launcher's
  job. Result envelopes are untrusted; this is not identity/authority verification.
- confirmation_result normalizes Use this or confirmed edited/freeform text;
  cancelled/empty/unknown non-text responses are nonaccepted. The old confirm
  shim could exit0 without accepted_text; callers must not equate that with
  consent. This extracted boundary makes the stated confirmation rule explicit.
- confirmation_request retains the original bounded preview, full entry seed,
  Use this / Re-record / Edit choices, freeform editing and timeout argument.
  It builds data only; the existing approved UI remains responsible for showing
  it and obtaining confirmation. Empty transcripts are rejected before display.
- session_result decodes the final output line as the original session shim did,
  with explicit failure results for empty output, invalid JSON or a nonobject
  envelope. It does not launch a process or trust stdout as proof of consent.
- capture_turn receives an explicitly supplied approved backend object. It checks
  health before touching capture, selects the existing source, records until
  silence, transcribes once and calls the original restoration callback in finally.
  It returns text/WAV/source metadata, not accepted_text, and never confirms.
  Original restoration exceptions remain best-effort; do not claim the device
  was restored merely because the function returned. Callback code/services are
  host-selected execution, not sandboxed or approved by dependency injection.

No helper persists audio, calls a memory store, imports/installs a backend or
launches a GUI on its own. Actual capture occurs only when an authorised caller
invokes capture_turn with its own backend. Private CLI entrypoints must become
thin callers only after separate installed qualification/caller-switch approval.
Tests use fake callbacks; they prove sequencing/result contracts, not actual
listening indicators, confirmation, ducking, native dependencies or headless use.
