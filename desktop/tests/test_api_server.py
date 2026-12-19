from __future__ import annotations

from pathlib import Path
import sys
from typing import cast
from urllib.parse import unquote, urlparse

import pytest

from desktop.app.api.server import main


def test_lan_server_cli_enables_tls_and_opens_temporary_pairing_qr(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    data_directory = tmp_path / "desk-data"
    opened_qr_paths: list[Path] = []
    server_options: dict[str, object] = {}

    def open_qr(uri: str) -> bool:
        qr_path = Path(unquote(urlparse(uri).path))
        assert qr_path.is_file()
        assert "<svg" in qr_path.read_text(encoding="utf-8")
        opened_qr_paths.append(qr_path)
        return False

    def run_server(app, **options) -> None:
        server_options["app"] = app
        server_options.update(options)

    monkeypatch.setattr(
        sys,
        "argv",
        ["desk-api", "--data-dir", str(data_directory), "--host", "192.168.1.25", "--port", "8765"],
    )
    monkeypatch.setattr("desktop.app.api.server.webbrowser.open", open_qr)
    monkeypatch.setattr("desktop.app.api.server.uvicorn.run", run_server)

    main()

    assert server_options["host"] == "192.168.1.25"
    assert server_options["port"] == 8765
    assert server_options["app"] is not None
    assert server_options["proxy_headers"] is False
    assert Path(cast(str, server_options["ssl_certfile"])).is_file()
    assert Path(cast(str, server_options["ssl_keyfile"])).is_file()
    assert "Desk TLS identity SHA-256:" in capsys.readouterr().out
    assert opened_qr_paths and not opened_qr_paths[0].exists()


def test_server_cli_rejects_public_addresses_before_creating_data(
    tmp_path: Path,
    monkeypatch,
) -> None:
    data_directory = tmp_path / "desk-data"
    monkeypatch.setattr(
        sys,
        "argv",
        ["desk-api", "--data-dir", str(data_directory), "--host", "8.8.8.8"],
    )

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 2
    assert not data_directory.exists()