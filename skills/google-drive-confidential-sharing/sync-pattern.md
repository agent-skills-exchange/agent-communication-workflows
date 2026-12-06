# Project-owned sync script contract

Retain one existing per-project script. This package defines its inputs/checks;
it does not ship a ready uploader or discover the operator's accounts.

1. Define the exact selected remote/account and destination folder. Resolve
   identity/access explicitly; never choose another account because it exists.
2. Keep the approved source files in explicit arrays/a manifest, including the
   review index and stable per-source destination names/subfolders.
3. Use a named disposable staging directory with project-approved cleanup scope;
   recreate only that staging, preserving repository masters and private notes.
4. Export one DOCX per source. Keep the review-pack index in For Review/ only.
   Inspect actual rendered files for confidential/internal content before upload.
5. Upload only under current verified file/destination/recipient scope; preserve
   useful service errors and require successful completion/receipt.
6. Verify resulting destination bytes/content and intended named-user access.
   Preserve existing native IDs where required by the project's mirror contract;
   use its actual supported update operation, not filename matching as proof.

Dry-run/export-only and explicit-remote modes should remain available where the
project script already supports them. A dry run proves no actual upload or
sharing result. Opening the folder is optional UI convenience, not acceptance.
Replace stable review copies, not dated review sprawl. Removing obsolete remote
files is a separate named deletion decision with recovery, not implied by copy
or refresh. Never generate a public link for a confidential pack.
