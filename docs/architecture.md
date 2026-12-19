# Desk architecture

## Status and scope

The desktop MVP is accepted with documented GNOME Wayland/XWayland window limitations; 72 desktop and 9 Android JVM tests pass. In a live XWayland check opacity at 63% was visibly effective, but Mutter did not keep Desk above other windows, so the widget no longer exposes an always-on-top control. The API defaults to loopback; the expanded widget starts private-IP TLS only on explicit Pair phone action and displays the QR in a dialog. The user confirmed phone pairing; live drag-out, launcher appearance, LAN transfers, and production acceptance remain to be checked.

## Product shape

The Ubuntu computer owns the managed file library, message history, and metadata. The desktop widget is the primary local input surface; an authenticated API exposes managed files and text messages to explicitly paired devices. Android is a client/inbox that previews small text files without downloading, downloads other files only when requested, uploads selected files or sends messages back, and can delete selected Desk-managed files after confirmation. Deletion affects neither original source files nor phone-local downloads.

```text
Ubuntu desktop
  Qt widget ──> import/storage service ──> managed files + SQLite
      │                                      ▲
      └── tray/settings                     │ authenticated API
                                             │
Android app ── paired API ───────────────────┘
```

## Component boundaries

### Desktop UI

- PySide6 owns the widget, tray integration, settings, and user-facing transfer status.
- Keep filesystem, database, HTTP, and discovery operations out of widget event handlers; call services with clear inputs/results.
- Handle Qt UI updates on the GUI thread. Long-running copies, hashing, and network operations must not freeze the interface.
- Drag-and-drop, file URLs, and clipboard images share the import service so validation, naming, persistence, and history behave consistently.
- After explicit confirmation, clipboard text is stored through `MessageService` as a message, never as a managed file or guessed path. Clipboard file formats vary across Linux file managers and need real-session testing.
- The small settings button exposes the saved inactive opacity; the widget returns to full opacity while focused or while its settings menu is open. Phone-shared recent items can be dragged out as display-named copies staged outside managed storage. The user-level `desk.desktop` entry and colored monitor/phone shield-check icon are installed under XDG data directories when the `desk` command starts.

### Desktop services and storage

- `desktop/app/services/import_service.py` validates local file/folder selections and API streams, copies bytes into managed storage, determines metadata, and creates a database record.
- Use an opaque unique ID (UUID or equivalent) for each managed item. Keep the original display filename as metadata; do not derive storage paths from untrusted remote names.
- Store metadata in SQLite and file content under the configured data directory. The default is `~/.local/share/desk/`.
- Use a temporary file in the managed storage filesystem, then atomically rename it into its final opaque-ID location. Persist metadata transactionally and reconcile incomplete files and records at startup; filesystem and SQLite updates cannot form one atomic transaction.
- Deletion must target only the item's managed content and metadata. Never delete or alter the original source file.

### Desktop API and discovery

- FastAPI/Uvicorn expose versioned operations on managed items, bounded text previews, messages, device presence, and transfer history; API handlers call shared storage/services. The server defaults to loopback HTTP; selecting a private IP opts into TLS, and the app rejects remote plaintext and public clients.
- Zeroconf advertises the service; mDNS is discovery, not authentication. Advertisements must not contain credentials or sensitive file metadata.
- Authenticated requests and the heartbeat endpoint update `last_seen_at`; devices are online for 45 seconds after activity. Android sends a foreground heartbeat every 15 seconds in source, but live presence has not been verified.
- LAN TLS certificates and a first-pair QR fingerprint are implemented and locally tested. The user confirmed phone pairing. The widget stops the embedded server on close and restores it on later launches after a successful pairing. Android certificate pinning is covered by local tests; mDNS discovery, firewall behavior, address changes, live file transfers, and presence expiry remain unverified, so do not treat LAN use as production-ready.
- Keep API server lifecycle under application control so shutdown is orderly and incomplete transfers can be cleaned up.

### Android client

- Kotlin/Compose owns inbox, pairing, search, inline text/Markdown preview, messages, transfer UI, and confirmed per-file deletion from Desk. `SelectionContainer` makes displayed screen text selectable with Android's standard selection actions.
- Android's adaptive launcher icon uses the selected monitor/shield/phone artwork with safely centered foreground elements; the user can choose the monochrome or colored variant in the app.
- Android NSD discovers the desktop; persist a pairing per desktop and securely store credentials using Android platform facilities.
- Use the Storage Access Framework for user-selected uploads and Android-supported viewers for downloaded content. Do not download the full inbox automatically.

## Storage layout

```text
~/.local/share/desk/
├── files/       # managed content, addressed internally by opaque IDs
├── thumbnails/  # generated preview assets (optional/later)
├── database/    # SQLite file/device/message metadata and transfer history
├── tls/         # opt-in LAN certificate and private key (directory 0700, key 0600)
├── logs/        # bounded application logs; never log tokens or file contents
└── temp/         # incomplete transfers; cleaned safely on startup/shutdown
```

A future configurable root should preserve the same logical layout. Database records should include at least opaque ID, original filename, byte size, detected MIME type, creation/import timestamps, and optional checksum. MIME type and extension are hints, not proof of content safety.

## Import and transfer flow

1. UI obtains a local file, file URL, or clipboard image through a supported Qt MIME representation.
2. Import service rejects unsupported/unreadable inputs with a useful error and never interprets arbitrary clipboard text as a path.
3. Data is copied to a temporary managed file; the source remains untouched.
4. The service finalizes the managed blob and commits metadata, handling duplicate display names without overwriting existing items.
5. The recent-items view reflects the persisted record, not an in-memory-only success state.
6. A paired Android client requests an item by ID; the API streams only that managed blob. Android-to-desktop uploads go through the same import path.
7. Confirmed clipboard text and phone-composed text are committed as bounded message records, separate from managed files. Paired clients list and post messages through authenticated API routes.

## Platform caveats

Qt exposes window flags and opacity APIs, but compositor/window-manager behavior differs. The user visually verified opacity at 63% under XWayland; Mutter still allowed other windows to cover Desk, so the user accepts the topmost limitation. The opacity slider remains available in compact mode when the backend supports it; native Wayland does not support opacity. XWayland now starts after the user installed `libxcb-cursor0`, `libxcb-icccm4`, and `libxcb-keysyms1`; do not assume topmost behavior from Qt's window flags alone.

## Decision record

- **Desktop first:** reduce integration risk and ensure Android connects to a working source of truth.
- **Managed local storage:** make downloads and deletion predictable without exposing arbitrary paths.
- **Shared import service:** avoid divergent behavior between drop, paste, and later network uploads.
- **LAN discovery is separate from trust:** mDNS helps locate a service but never authorizes access.
- **Production TLS:** authenticated plaintext does not protect file contents or credentials from LAN observation; production clients must verify the server certificate.
