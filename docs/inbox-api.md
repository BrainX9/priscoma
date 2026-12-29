# Document inbox API

Each user can create personal Inbox API keys in **Settings → Inbox API keys**. Priscoma stores only a SHA-256 hash of each key and displays the full key once. Keys can be revoked from the same page. Inbox API keys are deliberately excluded from backups; create new keys after restoring a backup.

Upload one file with `multipart/form-data` to `POST /api/v1/inbox/documents/` and send the key as a bearer token:

```sh
curl -X POST \
  -H 'Authorization: Bearer priscoma_inbox_REPLACE_WITH_YOUR_KEY' \
  -F 'file=@contract.pdf' \
  https://priscoma.example/api/v1/inbox/documents/
```

Supported extensions are PDF, JPG/JPEG, PNG, WebP, TXT and EML, up to 20 MB. The file contents are checked for PDF and image uploads. Office files are rejected and are not passed to the document reader or AI. Uploading the same content twice for the same user returns `409 duplicate_document`.

Success returns `201` with the inbox item ID and status. Missing, invalid or revoked keys return `401`; invalid files return `400`; files over the limit return `413`. The key can upload only to its owner's inbox. It cannot read inbox content or access contracts.

AI analysis is optional and user initiated from the web interface. It sends the document text and a limited set of contract facts visible to that user to the configured AI provider. AI results are suggestions only. A person must accept a suggestion before a contract is changed or a document is assigned.
