# Security and privacy requirements

Security is part of the product's functional behavior, not a later polish task. The API defaults to loopback HTTP; the user-triggered Pair phone action binds TLS to a selected private IP and displays a QR with its fingerprint and one-use pairing code. The user confirmed phone pairing; Android includes certificate/IP pinning and Keystore-backed credential encryption, and local pinned-TLS transfer tests pass. Live file-picker transfers, presence expiry, and other LAN acceptance checks remain outstanding, so the network feature is not yet accepted for production use.

## Trust boundaries and data

Desk handles files supplied from local applications and, in later milestones, from another device on a LAN. Treat remote filenames, MIME types, IDs, pairing requests, and file bytes as untrusted. Keep files on the user's computer by default; do not add cloud uploads, telemetry, or public exposure without an explicit product decision and user consent.

## Pairing and authentication

- No unauthenticated client may list, download, upload, or delete files.
- Message history and message creation also require an authenticated paired-device credential; text is stored separately from managed file content and is never included in transfer records.
- Pair devices only after a user-visible approval using a short-lived, unpredictable one-time code or QR-mediated equivalent. Loopback development prints the code locally; the widget's private-LAN Pair phone action shows a QR containing the TLS certificate fingerprint, server URL, and code. The code expires after two minutes and pairing attempts are rate-limited.
- Rate-limit and expire pairing attempts; avoid revealing whether a code is valid through overly detailed errors.
- Issue per-device random credentials, store only their SHA-256 verifier in SQLite, and support revocation. The current API checks credentials on each request so a revoked credential stops working immediately.
- The first paired device is recorded as owner; only it can list or revoke paired devices, and it cannot revoke itself. The API authorization behavior is covered by the passing automated suite; this does not verify production TLS or LAN exposure.
- Store Android credentials using platform-provided secure storage. Never store or emit credentials in plain logs, screenshots, analytics, or ordinary preference files.
- mDNS is discovery only; a discovered service is not trusted until pairing and certificate identity checks succeed.

## Network transport and exposure

- Production LAN communication must use TLS with client-side certificate/identity verification. The Android client pins the QR-provided certificate and verifies its IP subject alternative name; the user confirmed pairing, but live transfer and certificate-rotation behavior still need validation. Never disable verification to make self-signed certificates convenient; treat certificate rotation as a trust change that requires explicit client approval.
- Plain HTTP is acceptable only for explicitly marked local development bound to loopback. Authenticated plaintext on a shared Wi-Fi network is not an acceptable production substitute for TLS.
- Do not expose the server to the public internet by default. The opt-in server accepts only a selected private IP and rejects public bind/client addresses; document firewall behavior and avoid router/port-forwarding instructions.
- Do not put tokens, pairing codes, or sensitive file metadata in mDNS records or URLs.

## Filesystem and upload safety

- The API addresses managed files by opaque IDs and never accepts arbitrary filesystem paths.
- Sanitize display names and prevent traversal, absolute paths, reserved names, and unsafe header construction. Store content under generated internal names.
- Enforce upload-size and storage limits before and during transfer; stream to a temporary location and publish atomically only after successful completion.
- Limit phone text messages to 16 KiB of UTF-8 and inline text/Markdown previews to 256 KiB. Validate preview names and UTF-8 content, read only from the managed root, and send previews with `no-store`/`nosniff` headers.
- Handle duplicate names without overwriting. Verify that every resolved storage object remains inside the configured managed root.
- Do not execute or automatically extract received files. MIME sniffing or an extension is not a security verdict.
- Keep the original local source untouched. Deletion affects only Desk-managed copies, after clear user intent.
- Clean incomplete temporary transfers without following attacker-controlled symlinks or deleting outside the managed directory.

## Logging, retention, and user control

- Never log file contents, authentication headers, tokens, pairing codes, or sensitive local paths.
- Make deletion and retention behavior explicit. Automatic cleanup must be configurable and must not remove source files.
- Provide device revocation and clear feedback about what is stored locally and what is downloaded to Android.
- Avoid analytics and cloud dependencies by default.

## Security verification gates

Before production LAN use, test missing/invalid/revoked credentials, expired/reused pairing codes, path traversal attempts, oversized uploads/messages/previews, interrupted uploads, malformed metadata, and deletion boundaries. Local tests verify trusted TLS and reject an untrusted certificate; nine Android JVM tests cover pinning, transfers, and preview-client behavior. Phone pairing is user-confirmed, while live transfers, rotation approval, and log review remain required. See [testing.md](testing.md).
