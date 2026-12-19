# Testing strategy

## Status

The desktop suite passes 72 tests, including drag-out copy preparation and icon/control regressions; one Starlette deprecation warning remains. Android's 9 JVM tests pass, and the debug APK packages centered monochrome and colored adaptive launcher icons with an in-app selector. Live drag-out, launcher appearance/selection, phone file deletion, message exchange, file-picker transfers, text selection, and online/offline presence remain to be checked. CLI tests verify Ctrl+C/window-close shutdown and user-level desktop-entry/icon generation.

## Test layers

### Unit tests

Cover pure logic such as filename handling, ID generation, MIME metadata, settings validation, storage limits, and database operations. Use a temporary managed root and isolated SQLite database. Assert source inputs are unchanged and duplicate display names never overwrite content.

### Storage and service integration tests

Exercise import, persistence after reopen, checksum/size consistency, deletion boundaries, failed writes, and recovery of temporary/orphaned data. Verify that incomplete imports never appear as complete recent items.

### API integration tests

Use an in-process test client and temporary storage. Cover listing, upload/download streaming and transfer history, authenticated per-file deletion, duplicate names, size limits, malformed IDs, not-found behavior, authentication failures, revocation, pairing expiry/replay, and interrupted uploads. Tests also cover authenticated, bounded text previews and separate authenticated messages, reject remote HTTP/public clients, and verify trusted versus untrusted TLS identities.

### Qt/UI tests

The widget tests select Qt's offscreen platform for deterministic import, compact-strip clipboard/drop/settings access, active-versus-idle opacity, text-as-message behavior, app icon/desktop-entry registration, deletion, QR rendering, platform-capability checks, and safe drag-out copies. Automated GUI tests do not establish file-manager clipboard interoperability, launcher-menu appearance, external drag acceptance, or GNOME compositor behavior. The user visually verified XWayland opacity, but Mutter did not honor Always on top; the widget control has been removed at the user's request. Native Wayland does not support opacity, and tray Add files/Paste remain an intake fallback when the widget is obscured.

### Android tests

Nine JVM tests cover pairing payload/error handling, supported preview extensions, and a local HTTPS handshake that rejects a wrong pin/hostname. A local pinned-TLS integration test exercises authenticated uploads/downloads, previews, and file/message deletion request authentication, invalid IDs, and unauthorized responses; this is not a live-device deletion test. Verify Android Keystore persistence, file-picker upload/download, confirmed file deletion, inline preview, long-press selection actions, message exchange, and persisted dark mode on a real device; pairing was previously confirmed by the user.

## Desktop MVP manual checks

On each supported Ubuntu session type, record Ubuntu/GNOME version and X11/Wayland session, then verify:

- Widget launch, resize, move, collapse/expand, persistence after restart, and tray Add files/Paste fallback.
- Verify Pair phone starts TLS only after explicit user action, displays a QR in the Desk dialog, restores the server after pairing, and stops it when Desk exits.
- In compact mode, confirm Paste is visible and file/folder drops still import copies; confirm the original sources remain unchanged.
- In compact mode, verify the opacity slider remains usable on XWayland; on native Wayland, confirm opacity is unavailable. The current live XWayland result is translucent at 63%, but other windows can cover Desk.
- Check the settings gear in compact mode: adjust inactive opacity, then focus/unfocus Desk and confirm full opacity while active and the saved value while idle. Confirm the settings slider is unavailable on native Wayland.
- Launch `desk` and confirm the application switcher/menu identifies it as Desk with the colored device-and-shield icon rather than PyCharm.
- Drag a file shared from the phone out of Recent files to a file manager or another accepting application; verify it arrives with its display name and remains in Desk.
- Confirm the desktop icon remains colored and the Android launcher icon can be switched between monochrome and color in app settings; inspect both icons for clipping after installation.
- Pairing has been confirmed on a phone; still verify that an untrusted or rotated identity is rejected before production LAN use.
- Verify a desktop file can be selected and downloaded to the phone, and one or more phone files can be sent to Desk without altering the phone originals; confirm progress, cancellation, and checksum failures are reported safely.
- Verify foreground heartbeats mark the paired phone online and that it becomes offline after the 45-second presence window when the app is stopped.
- Install the current debug APK, refresh the inbox, cancel one per-file delete confirmation, then confirm deletion of a test managed item. Confirm the item disappears from Desk and the phone after refresh, and that its original source file remains unchanged.
- Verify the dark theme is the default, the light/dark toggle changes the screen, and the choice survives an app restart.
- Dragging one file and multiple files imports copies and leaves sources unchanged.
- Remove one recent file and remove all files; confirm the original inputs remain unchanged and each action requires confirmation.
- Duplicate names remain distinct and recent items survive restart.
- Clipboard file URLs, multi-file clipboard data, clipboard images, and plain text are handled deliberately; arbitrary text is never treated as a path.
- Confirm/cancel clipboard text and verify accepted text appears in Messages, not in managed files; try copied URL text as well.
- On Android, expand a `.txt` and `.md` item in the inbox without downloading; exercise long-press selection/copy on labels, message text, and preview content. Send messages in both directions and verify they appear without adding files. Delete disposable files and messages by swiping either direction; no delete hint should be visible before deletion, and only a progress indicator should appear while deletion is in progress. Verify long-press file actions still require confirmation, while message actions delete without confirmation.
- Unreadable/removed files, low disk space, and invalid inputs produce a clear failure without a false success record.
- Window remains responsive during a sufficiently large local copy.

Record unsupported compositor or clipboard behavior as a known limitation and test the fallback.

## Network and end-to-end checks (later milestones)

Verify discovery across changing addresses, pairing and revocation, TLS identity validation, reconnect after Wi-Fi loss, transfer progress/cancel/retry, and on-demand download behavior. The final acceptance workflow is described in [implementation-plan.md](implementation-plan.md). Test without internet access to confirm the core local-network path does not depend on cloud services.

## Reporting

For each meaningful change, run the narrow relevant test and then expand the suite in proportion to risk. Report the exact command, outcome, and any environment limitation. Never mark a feature complete based only on a mock or visible control; include evidence that its underlying behavior works.
