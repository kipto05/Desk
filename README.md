# Desk

Desk is a private, local-network inbox: an Ubuntu desktop drop zone stores files and text messages on the computer, and the Android app browses those files, previews small text/Markdown files, downloads other files on demand, sends selected phone files or messages back, and can delete Desk-managed files after confirmation. Messages can be deleted without confirmation by swiping either direction or using the message actions menu. The desktop is the source of truth; phone deletion does not remove original inputs or copies already saved to the phone. No cloud account or internet service is part of the core design.

> **Project status:** The desktop suite passes 72 tests (one Starlette deprecation warning), and a desktop Python wheel builds successfully. Android's nine JVM tests pass and the debug APK builds successfully with centered monochrome and colored launcher icons plus an in-app selector. The desktop MVP is accepted with the user's documented GNOME Wayland opacity/topmost limitations; the widget no longer exposes an always-on-top control. Pairing was previously confirmed. Live drag-out, launcher appearance/selection, phone file/message deletion, message exchange, text selection, file-picker transfers, and presence behavior still need verification.

## First milestone

The desktop includes a floating/resizable Qt widget, local file/folder drop, clipboard file/image paste, managed storage, recent files, and a separate message view. Confirmed clipboard text is stored as a message, not a file. A compact settings icon controls inactive opacity; the widget is full opacity while active and fades to the saved level while idle where the Qt backend supports opacity. Recent phone-shared files can be dragged from the widget to other applications as safe staged copies. Desk uses a colored monitor/phone shield-check desktop icon; Android includes centered monochrome and colored versions, selectable in the app. The user accepts the GNOME Wayland topmost limitation; XWayland opacity at 63% was visually effective, but Mutter lets other windows cover Desk.

## Intended technology

- Desktop: Python 3.12+, PySide6 / Qt 6, FastAPI, Uvicorn, SQLite, and Zeroconf.
- Android: Kotlin, Jetpack Compose, QR pairing, and native document access; NSD discovery remains later work.
- Shared behavior: versioned REST API, explicit device pairing, and authenticated local-network transfers.

Architecture decisions and platform caveats are in [docs/architecture.md](docs/architecture.md). Milestone scope is in [docs/implementation-plan.md](docs/implementation-plan.md).

## Documentation map

- [Architecture](docs/architecture.md) — component boundaries, data flow, storage, and platform constraints.
- [Implementation plan](docs/implementation-plan.md) — ordered milestones and completion gates.
- [Development workflow](docs/development.md) — environment checks, code organization, and contributor expectations.
- [API contract](docs/api.md) — implemented v1 endpoints and behavioral contract; update it alongside implementation.
- [Security and privacy](docs/security.md) — non-negotiable safeguards for pairing, transfers, and storage.
- [Testing strategy](docs/testing.md) — automated, platform-specific, and manual verification expectations.

## Planned data location

The default managed data directory is `~/.local/share/desk/`, with separate areas for files, thumbnails, the SQLite database, opt-in TLS identity, logs, and temporary transfer data. The user must be able to select another storage location. Original files are copied into managed storage, never moved or modified.

## Running the project

The following commands were verified from the repository root in the existing project-local environment:

```sh
./.venv/bin/python -m pip install -e '.[test]'
./.venv/bin/python -m pytest desktop/tests -q
./.venv/bin/python -m pip wheel --no-deps --wheel-dir dist .
cd android && JAVA_HOME="$HOME/.local/share/desk-toolchain/jdk-17" PATH="$HOME/.local/share/desk-toolchain/jdk-17/bin:$PATH" ./gradlew --no-daemon clean testDebugUnitTest assembleDebug
desk
```

The latest desktop run reports 72 passing cases (with one Starlette `TestClient` deprecation warning); CLI tests verify clean Ctrl+C shutdown and user-level desktop-entry/icon generation. The wheel at `dist/desk_inbox-0.1.0-py3-none-any.whl` is a Python package, not a self-contained Ubuntu installer; it includes the `desk` and `desk-api` entry points and required assets. Android has 9 passing JVM tests, and the Android build produces `android/app/build/outputs/apk/debug/app-debug.apk` with the user-local JDK 17 and Android SDK 36. The APK packages centered monochrome and colored adaptive launcher icons with an in-app selector; visual checks remain. The APK is debug-signed, not a Play Store release. Drag-out copies are tested, but live desktop acceptance and phone deletion, message exchange, file-picker transfers, selection toolbar, and online/offline presence still need device checks. No Android device was attached to ADB during verification. The `desk` command is a user-level link in `~/.local/bin` and must be recreated if this checkout moves.

## Project principles

1. Finish and validate the desktop MVP before building the Android companion.
2. Keep the desktop computer authoritative; Android downloads are on demand.
3. Keep the core useful without internet access or a cloud account.
4. Never expose files without explicit pairing and authentication; production LAN traffic must use verified TLS.
5. Prefer small testable increments and document actual platform limitations, especially GNOME X11/Wayland behavior.
6. Do not claim a feature is complete because a screen or endpoint exists; verify the underlying behavior.
