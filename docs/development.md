# Development workflow

## Current state

The desktop MVP is accepted with documented Wayland opacity and GNOME topmost limitations. The project-local `.venv`, 72-test suite, `desk` entry point, Python wheel build, and Wayland/XWayland checks are verified. Android's nine JVM tests and debug APK build pass with the user-local JDK 17/Android SDK 36; live drag-out, launcher appearance/selection, phone deletion, file transfers, and presence still need verification.

## Environment reconnaissance

Environment observed for the initial implementation:

- Ubuntu 26.04.1 LTS; Python 3.14.4 in the selected project-local `.venv`, based on system Python 3.14.4.
- GNOME on Wayland (`XDG_SESSION_TYPE=wayland`).
- PySide6 6.12.1, FastAPI 0.168.3, pytest 9.2.0, cryptography 47.0.0, and segno 1.6.6 installed in the project-local `.venv`; the application and tests import successfully.
- Relevant packaging constraints and available system libraries.
- User-local JDK 17 and Android SDK command-line tools were installed under `~/.local/share/desk-toolchain/`; the Android app uses API 36 and the Gradle wrapper. System `java`, `gradle`, and `adb` are not added to `PATH`.

Do not make desktop behavior depend on Android tooling. Avoid system-wide package changes when a project-local Python environment is sufficient.

## Suggested repository layout

Adapt this layout as implementation needs become clear; do not create empty packages solely to match a diagram.

```text
desktop/
  app/
    ui/          # Qt windows, widgets, tray integration
    storage/     # database and managed-file operations
    services/    # shared import and transfer logic
    api/         # FastAPI app and request/auth boundaries (later)
    discovery/   # Zeroconf service (later)
  tests/
android/         # Kotlin/Compose phone client
docs/
README.md
```

Keep UI, storage, and network concerns separated. Public operations should call a shared service layer rather than duplicating file handling in UI and API routes. The current implementation routes UI and API imports through `ImportService`.

## Incremental workflow

1. Confirm the change belongs to the active milestone and inspect nearby code before editing.
2. Add or update a focused test with behavior changes; for a bug, establish a reproducer before fixing it when practical.
3. Make the smallest cohesive change and keep the interface responsive during I/O.
4. Run the narrow relevant test first, then broaden validation in proportion to risk.
5. For UI/OS integration, record the desktop session, steps, and observed result; automated tests alone cannot prove compositor behavior.
6. Update relevant documentation and this guide when commands or platform support become known.

## Implementation conventions

- Keep Python dependencies and Android libraries purposeful and documented.
- Use opaque identifiers for managed content and never expose filesystem paths through the public API.
- Treat names, MIME types, network payloads, and clipboard data as untrusted input.
- Keep credentials and file contents out of logs.
- Use clear user-visible errors for permission, storage, network, and unsupported-format failures.
- Never report transfer success until data and metadata are committed and readable.

## Commands and setup

Verified from the repository root in the existing project-local environment:

```sh
./.venv/bin/python -m pip install -e '.[test]'
./.venv/bin/python -m pytest desktop/tests -q
./.venv/bin/python -m pip wheel --no-deps --wheel-dir dist .
cd android && JAVA_HOME="$HOME/.local/share/desk-toolchain/jdk-17" PATH="$HOME/.local/share/desk-toolchain/jdk-17/bin:$PATH" ./gradlew --no-daemon clean testDebugUnitTest assembleDebug
desk
```

The latest terminal test command reports 72 passing desktop tests and one Starlette `TestClient` deprecation warning; the Android command reports 9 passing JVM tests and builds the debug APK with both launcher icon variants. The wheel is a Python package, not a standalone Ubuntu installer. The JDK 17 and Android SDK 36 used here are under `~/.local/share/desk-toolchain/`; ADB had no attached device during verification. Android tests cover pinned HTTPS and authenticated deletion requests, but live-device launcher appearance/selection, deletion, file-picker transfers, and presence are not yet verified. The desktop drag-out copy behavior is tested; live external-drop acceptance remains outstanding. The `desk` command is linked in this user's `~/.local/bin` to this checkout's `.venv` entry point; this link is local machine state, not a tracked installer. The user accepts the GNOME Wayland topmost limitation; XWayland opacity is visibly effective at 63%.
