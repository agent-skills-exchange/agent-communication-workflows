# Setup and tooling

This procedure uses project-provisioned rclone for upload and pandoc for markdown
to DOCX. Do not substitute gcloud as the primary Drive synchroniser. The package
is instruction-only; tool versions, native libraries and authentication are not
provisioned or qualified here. The project must record actual selected versions,
their installation/source and successful offline export before claiming support.
No floating installer or copied upstream implementation is supplied.

Use an explicitly selected Drive remote/account, destination folder and named
recipient set. The host's private remote/account map stays private. A remote's
existence or name is not proof of the connected identity or destination access.
If the intended identity cannot be verified, stop: do not fall back to another
available account. Account creation, OAuth/browser consent and credential changes
are separate authorised setup actions, not implied by upload permission.

OAuth configuration belongs in the host's secret/private custody. Never commit
it or print configuration dumps/tokens into chat, command output or agent logs.
Use the established scoped credential route; do not request secrets in prose.

Prefer the project-approved single-file copy path for a large artifact; use
supported transfer-rate/chunk settings selected for the actual service and
artifact, not copied laptop tuning as a verified universal default. Capture
completion/exit status without a tail/head pipeline that obscures a failed or
hung transfer. An apparent100% progress display is not delivery proof.
On a rate-limit failure retain the error, use the actual service retry guidance
and a bounded authorised retry; do not run an unchanged watcher or retry loop.
Stop only the identified hung job under its scope, not unrelated transfers.

Do not invoke rclone link for confidential material. Verify named-user access
through the approved Drive API/UI route. Upload success neither creates correct
sharing automatically nor proves there is no inherited/public access.
