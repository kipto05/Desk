# Desk implementation plan

## Working rule

Deliver small, working increments. Complete and validate the Ubuntu desktop MVP before beginning Android implementation. A milestone is complete only when its behavior works beyond the UI and its tests and known limitations are recorded.

## Stage 0 — Environment and repository baseline

- Confirm Ubuntu/Python versions, available Qt/PySide6 support, current session type (X11 or Wayland), and packaging constraints.
- Keep Android toolchain checks informational until the desktop MVP is complete.
- Create the implementation structure and a reproducible Python development/test setup.
- Record decisions and commands that were actually verified; do not invent install instructions.

**Gate:** project can be set up reproducibly, the chosen GUI stack imports, and a minimal test command is documented.

**Current status:** Ubuntu 26.04.1, Python 3.14.4, GNOME, and a Wayland session were observed. The existing project-local `.venv` now has the declared package and test dependencies installed; editable installation, Qt/API imports, the test command, and the `desk` entry point were verified. Fresh-environment creation was not independently exercised, so reproducibility from a clean checkout remains to be confirmed.

## Milestone 1 — Desktop MVP

Implement, in this order:

1. Managed storage and SQLite metadata for imported files; unique IDs, duplicate display names, and safe copying.
2. Minimal PySide6 floating widget with expand/collapse, resize, position persistence, and opacity controls.
3. Drag-and-drop using the shared import service.
4. Clipboard paste for file URLs and images; after confirmation, treat text as a message rather than a file.
5. Recent-files view, success/error feedback, and tray access as feasible for the MVP.
6. Startup behavior only after the standalone application is reliable; document session-specific limits.

**Gate:** local import, persistence across restart, recent-item display, and source-file preservation work. Clipboard formats and window behavior have been checked on a real Ubuntu session; unsupported behavior is documented. See [testing.md](testing.md).

**Current status:** Complete and accepted with documented Wayland limitations. Storage, import service, widget, per-file removal, confirmed remove-all, a compact inactive-opacity settings menu, and a user-level application icon/launcher entry are implemented. The user verified the core desktop workflow and accepted that Mutter does not honor Always on top in this session; the widget's always-on-top control was removed at the user's request. XWayland opacity at 63% was visually effective; native Wayland does not support opacity. Recent phone-shared files are staged as safe copies for drag-out; live external-drop verification remains.

## Milestone 2 — Desktop API

- Add a versioned FastAPI service backed by the same storage layer.
- Implement authenticated pairing/device credentials, metadata listing, item details, streamed download, upload, deletion, and health/status behavior as defined in the evolving [API draft](api.md).
- Add atomic temporary uploads, limits, cancellation/disconnect cleanup, and transfer records.
- Use verified TLS for production LAN use; local development may use loopback-only HTTP with explicit development safeguards.

**Gate:** integration tests prove paired access works and unpaired/invalid/revoked access cannot read or modify files; interrupted operations leave no exposed partial items.

**Current status:** The API implements one-time code pairing, hashed device credentials, authenticated file/message/device/transfer-history routes, bounded previews, streamed uploads/downloads, authenticated deletion, upload limits, heartbeat presence, and loopback-only HTTP by default. The expanded widget starts a TLS server on a selected private IP only when Pair phone is clicked, then displays a short-lived QR; previously paired servers restore on launch. Remote plaintext/public clients are rejected. The desktop suite passes 72 tests, including deletion authorization, local TLS, messages, preview limits, QR lifecycle, and drag-out copies; the user previously confirmed phone pairing. Live Android deletion, file/message transfers, launcher appearance, and presence remain unverified, so the gate stays open.

## Milestone 3 — Android MVP

- Build a native Kotlin/Compose client, pairing UI, inbox, on-demand downloads, basic supported previews/open-with handoff, and selected-file uploads.
- Persist only necessary connection and local-download metadata; keep desktop inbox items remote until requested.

**Gate:** end-to-end transfer is demonstrated on a real Android device or emulator and documented with limitations. Do not claim OS-level preview or background behavior beyond tested formats/versions.

**Current status:** In progress. The Compose client scans pairing payloads, pins TLS identity, stores credentials encrypted, lists/searches files, previews small UTF-8 text/Markdown in-app, supports long-press text selection, synchronizes bounded messages, and can delete a selected Desk-managed file after confirmation. It downloads other files only on request, uploads selected files, and sends foreground heartbeats. The nine-test JVM suite and debug APK build pass with JDK 17 and Android SDK 36. The APK includes the centered monitor/phone shield-check icon in monochrome and color, with an in-app selector; visual appearance remains unverified. The user previously confirmed pairing, but real-device deletion, file-picker flows, message exchange, text selection, and online/offline presence remain to be checked, so the end-to-end gate stays open.

## Milestone 4 — Discovery and reliability

- Add desktop Zeroconf advertisement and Android NSD discovery, reconnect/address-change handling, progress, retry/cancel, optional notifications, and revocation UI.
- Test network loss/recovery and permission/background restrictions on target platform versions.

**Gate:** connection recovery and failed-transfer behavior are demonstrated, not only mocked.

## Milestone 5 — Packaging and release readiness

- Package/install the desktop app and add launcher/autostart integration.
- Document Android debug/release build steps and signing responsibilities.
- Add installation, upgrade, backup, storage migration, and troubleshooting instructions based on verified packaging behavior.

**Gate:** clean-machine installation and acceptance workflow pass; release artifacts and prerequisites are clearly documented.

## Acceptance workflow

The eventual end-to-end acceptance path is: start Ubuntu; show the widget; drop a file; confirm it persists; pair Android using the private-LAN QR; view the item without downloading; download and open it; choose one or more files on Android and send them back; confirm returned files appear in the desktop inbox. Verify online/offline presence, transfer cancellation, and dark-mode persistence, and record environment and limitations.

## Scope guardrails

- Do not start KDE Connect extensions (SMS, remote input, phone notifications, media control) before core file transfers are dependable.
- Do not build Android UI against mock-only behavior and describe it as integration complete.
- When an OS limitation blocks a requirement, record evidence and offer a practical fallback rather than silently dropping the requirement.
