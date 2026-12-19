# Desk API v1

> **Status:** See [testing.md](testing.md) for current automated results. The API defaults to loopback HTTP; the widget can explicitly start private-IP TLS and show a QR containing the URL, certificate SHA-256 fingerprint, and one-use code. The user confirmed pairing on a phone. Real-phone transfers, phone presence, and production LAN acceptance remain unverified.

## Principles

- Prefix public routes with `/api/v1`.
- Operate only on managed items addressed by opaque IDs; never accept an arbitrary server filesystem path.
- Require a paired device credential for file metadata and content operations. The pairing exchange is the narrow exception and must require a short-lived, high-entropy code with rate limits and user approval.
- Use HTTPS with normal certificate and hostname/identity verification in production. Never make production verification optional or silently fall back to plaintext.
- Stream file bodies; do not load large files wholly into memory.
- Return consistent JSON errors for API failures and avoid leaking internal paths or stack traces.

## Implemented v1 endpoints

| Method | Path | Purpose | Access |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | Minimal service readiness/version response | May be unauthenticated; reveal no sensitive system details |
| `POST` | `/api/v1/pair` | Exchange a valid one-time pairing code after desktop approval for a device credential | Pairing code, short expiry, throttling, explicit approval |
| `GET` | `/api/v1/devices` | List paired devices and status for device management | Owner device only |
| `POST` | `/api/v1/devices/me/heartbeat` | Refresh authenticated device presence | Authenticated |
| `DELETE` | `/api/v1/devices/{device_id}` | Revoke a paired device and its credentials | Owner device only; cannot revoke itself |
| `GET` | `/api/v1/files` | Paginated list with optional search/type filters and stable sorting | Authenticated |
| `POST` | `/api/v1/files` | Upload one item as a managed file | Authenticated; bounded and streamed |
| `GET` | `/api/v1/files/{file_id}` | Fetch metadata for one item | Authenticated |
| `GET` | `/api/v1/files/{file_id}/preview` | Read a small UTF-8 `.txt` or `.md` item without downloading it | Authenticated; maximum 256 KiB |
| `GET` | `/api/v1/files/{file_id}/download` | Stream the managed file content | Authenticated |
| `DELETE` | `/api/v1/files/{file_id}` | Delete managed item after client confirmation | Authenticated; explicit action |
| `GET` | `/api/v1/messages` | Paginated message history | Authenticated |
| `POST` | `/api/v1/messages` | Save a phone-originated text message | Authenticated; 16 KiB UTF-8 limit |
| `DELETE` | `/api/v1/messages/{message_id}` | Delete one message by opaque ID | Authenticated; 404 if missing |
| `GET` | `/api/v1/transfers` | Query recent transfer records/status | Authenticated |

A separate transfer-creation endpoint is not required if file upload itself creates a transfer record. Android reports byte progress locally while streaming and cancels by closing the active request; there is no server progress endpoint or resumable transfer protocol.

## Suggested data shapes

A file-list item should expose only client-useful metadata, for example:

```json
{
  "id": "opaque-id",
  "name": "report.pdf",
  "size": 2457600,
  "mime_type": "application/pdf",
  "created_at": "2026-01-01T12:00:00Z",
  "sha256": "optional-checksum"
}
```

Do not expose storage paths, local usernames, or unrelated filesystem metadata. Timestamps should use a documented timezone representation (prefer UTC ISO 8601). Treat MIME type and filename as descriptive metadata, not trusted evidence about file content.

Use the common error envelope `{"error":{"code":"not_found","message":"File not found"}}`, with appropriate HTTP status codes. Keep detailed diagnostic information in protected local logs, sanitized of secrets and payloads.

## Current implementation details (automated TLS tests pass; live LAN behavior is not verified)

- The server binds to loopback by default. An explicitly selected private IP enables TLS; public, unspecified, and link-local bind addresses are rejected, and requests from public clients or remote HTTP are denied.
- The expanded widget's Pair phone action prompts for a private LAN IP, starts the TLS API, and displays the QR in a dialog. After a successful pairing, the API resumes on the saved private IP at later Desk starts; closing Desk stops it.
- LAN TLS uses a self-signed, host-bound certificate stored with mode `0600` in the Desk data directory. The QR includes its SHA-256 fingerprint and server URL; the one-use code expires after 120 seconds. The standalone `desk-api` CLI removes its temporary QR file at expiry or shutdown. Identity rotation requires clients to approve the new fingerprint.
- Loopback development prints the 128-bit random, one-use pairing code to the local terminal. Pairing is rate-limited to five attempts per client address per 60 seconds.
- The first paired device is the owner. Only that device can list or revoke paired devices; it cannot revoke itself. All paired devices can use the file API.
- Authenticated API requests refresh `last_seen_at`; the explicit heartbeat endpoint is used by Android every 15 seconds while foregrounded. A device is online for 45 seconds after its last activity.
- Device tokens are random and returned only by the pairing response; SQLite stores only their SHA-256 hashes. Revocation is checked on every request.
- File uploads use a raw request body and the `X-Desk-Filename` header. The default API limit is 100 MiB, enforced against streamed bytes as well as `Content-Length`.
- List responses use `items`, `limit`, and `offset`; `limit` is clamped to 1–100 and `offset` to zero or greater. Optional `search` filters names.
- Text previews are limited to `.txt` and `.md` names, valid UTF-8, and 256 KiB. They use a validated managed-file descriptor, return `text/plain` with `no-store` and `nosniff`, and do not create download-transfer history.
- Message list responses use `items`, `limit`, and `offset`, newest first. Message objects contain an opaque ID, UTF-8 `text`, `sender` (`desk` or `phone`), and UTC `created_at`; message data is stored separately from managed files and transfer history. Phone-originated messages require the same paired-device bearer authentication and are limited to 16 KiB of UTF-8 data.
- Authenticated `DELETE /api/v1/messages/{message_id}` permanently deletes only that message; it does not affect managed files or other messages.
- Downloads use an attachment disposition, `X-Content-Type-Options: nosniff`, and stream from a validated managed file descriptor.
- `GET /api/v1/transfers` returns authenticated, paginated transfer records. Completed uploads are committed with their file metadata; downloads are recorded as in progress and finalized as completed or interrupted when streaming ends. Deleting a file retains its history while clearing the associated `file_id`.
- The TLS identity, in-widget QR lifecycle, and trusted/untrusted TLS handshakes are tested locally. The user confirmed QR pairing on a phone. Android validates/pins the certificate and IP hostname; 9 JVM tests pass, including local pinned-HTTPS upload/download/preview checks. Live phone file selection/transfers, message exchange, presence expiry, discovery, and certificate-rotation approval are not verified; do not treat LAN use as production-ready yet.

## Transfer behavior

- Uploads have configured size limits and a sanitized display filename, while the managed content uses an opaque internal key.
- Write to a temporary file and publish the item only after the stream completes and content/metadata validation succeeds.
- Disconnects, cancellation, and server restart must not leave partial files listed as complete; clean temporary data safely.
- Downloads stream from the managed store and cannot escape it through identifiers or path manipulation.
- Android stages downloads in app-private storage, verifies byte count and the advertised SHA-256 before copying to the user-selected destination, and compares the desktop's committed upload size/checksum with the selected content stream.
- Android previews small supported text and Markdown files in the inbox without saving them, supports selection/copy for screen text, and synchronizes messages while its Messages view is open. Preview and chat use authenticated TLS requests; no file is downloaded for a preview.
- Deletion removes only the managed object and its record, with defined behavior for cleanup failures.

## Compatibility and change policy

Treat v1 field names, pagination, sorting, limits, authentication, and error responses as a versioned contract. Add contract tests and update this document with implementation changes. Do not expose experimental endpoints as stable without documenting their status.
