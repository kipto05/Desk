import ipaddress
from collections.abc import AsyncIterable
from pathlib import Path
from urllib.parse import quote

import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from desktop.app.api.auth import PairingError, PairingManager, PairingRateLimited
from desktop.app.services.import_service import ImportService
from desktop.app.services.message_service import (
    MAX_MESSAGE_BYTES,
    InvalidMessageError,
    MessageService,
    MessageTooLargeError,
)
from desktop.app.services.presence import is_device_online
from desktop.app.storage.file_store import FileStore, FileTooLargeError, InvalidFileError
from desktop.app.storage.models import ManagedItem, MessageRecord, PairedDevice, TransferRecord

MAX_TEXT_PREVIEW_BYTES = 256 * 1024


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=8, max_length=64)
    device_name: str = Field(min_length=1, max_length=128)


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_MESSAGE_BYTES)


def _item_data(item: ManagedItem) -> dict[str, object]:
    return {
        "id": item.id,
        "name": item.name,
        "size": item.size,
        "mime_type": item.mime_type,
        "sha256": item.sha256,
        "created_at": item.created_at,
    }


def _transfer_data(transfer: TransferRecord) -> dict[str, object]:
    return {
        "id": transfer.id,
        "file_id": transfer.item_id,
        "direction": transfer.direction,
        "name": transfer.name,
        "size": transfer.size,
        "status": transfer.status,
        "created_at": transfer.created_at,
    }


def _message_data(message: MessageRecord) -> dict[str, str]:
    return {
        "id": message.id,
        "text": message.text,
        "sender": message.sender,
        "created_at": message.created_at,
    }


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def create_app(
        store: FileStore,
        importer: ImportService,
        pairing: PairingManager,
        max_upload_size: int = 100 * 1024 * 1024,
        max_concurrent_uploads: int = 2,
        allow_remote: bool = False,
) -> FastAPI:
    if max_upload_size <= 0 or max_concurrent_uploads <= 0:
        raise ValueError("Upload size and concurrency limits must be positive")
    app = FastAPI(title="Desk API", docs_url=None, redoc_url=None, openapi_url=None)
    upload_slots = anyio.Semaphore(max_concurrent_uploads)
    messages = MessageService(store.database)

    @app.middleware("http")
    async def restrict_to_loopback(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        try:
            client_address = ipaddress.ip_address(client_host)
        except ValueError:
            if client_host == "testclient":
                client_address = ipaddress.ip_address("127.0.0.1")
            else:
                client_address = None
        if client_address is not None and isinstance(client_address, ipaddress.IPv6Address):
            client_address = client_address.ipv4_mapped or client_address
        is_loopback = client_address is not None and client_address.is_loopback
        if is_loopback:
            return await call_next(request)
        if not allow_remote:
            return JSONResponse(
                status_code=403,
                content={"error": {"code": "loopback_only", "message": "This API is available only on loopback"}},
            )
        if client_address is None or not client_address.is_private or client_address.is_link_local:
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "private_network_only",
                        "message": "This API is limited to private networks",
                    }
                },
            )
        if request.url.scheme != "https":
            return JSONResponse(
                status_code=403,
                content={
                    "error": {"code": "tls_required", "message": "LAN requests require HTTPS"}
                },
            )
        return await call_next(request)

    def require_device(request: Request) -> PairedDevice:
        header = request.headers.get("authorization", "")
        scheme, separator, credential = header.partition(" ")
        if not separator or scheme.lower() != "bearer" or not credential or " " in credential:
            raise _error(401, "unauthorized", "Authentication required")
        device = pairing.authenticate(credential)
        if device is None:
            raise _error(401, "unauthorized", "Authentication required")
        store.database.touch_device(device.id)
        return device

    def require_owner(device: PairedDevice = Depends(require_device)) -> PairedDevice:
        if not device.is_owner:
            raise _error(403, "owner_required", "Device administration requires the paired owner device")
        return device

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, error: HTTPException) -> JSONResponse:
        detail = error.detail
        if isinstance(detail, dict) and "code" in detail and "message" in detail:
            body = {"error": detail}
        else:
            body = {"error": {"code": "request_failed", "message": "Request could not be completed"}}
        return JSONResponse(status_code=error.status_code, content=body, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "invalid_request", "message": "Request validation failed"}},
        )

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": "1"}

    @app.post("/api/v1/pair", status_code=201)
    def pair_device(payload: PairRequest, request: Request) -> dict[str, str | bool]:
        client_key = request.client.host if request.client else "unknown"
        try:
            device, token = pairing.exchange(payload.code, payload.device_name, client_key)
        except PairingRateLimited:
            raise _error(429, "pairing_rate_limited", "Too many pairing attempts") from None
        except PairingError:
            raise _error(401, "pairing_failed", "Pairing code is invalid or expired") from None
        return {
            "device_id": device.id,
            "device_name": device.name,
            "is_owner": device.is_owner,
            "token": token,
            "token_type": "Bearer",
        }

    @app.get("/api/v1/devices")
    def list_devices(device: PairedDevice = Depends(require_owner)) -> dict[str, list[dict[str, object]]]:
        return {
            "devices": [
                {
                    "id": paired.id,
                    "name": paired.name,
                    "created_at": paired.created_at,
                    "is_owner": paired.is_owner,
                    "last_seen_at": paired.last_seen_at,
                    "online": is_device_online(paired.last_seen_at),
                }
                for paired in store.database.list_devices()
            ]
        }

    @app.post("/api/v1/devices/me/heartbeat")
    def heartbeat(device: PairedDevice = Depends(require_device)) -> dict[str, object]:
        last_seen_at = store.database.touch_device(device.id)
        if last_seen_at is None:
            raise _error(401, "unauthorized", "Authentication required")
        return {
            "device_id": device.id,
            "last_seen_at": last_seen_at,
            "online": is_device_online(last_seen_at),
        }

    @app.delete("/api/v1/devices/{device_id}", status_code=204)
    def revoke_device(device_id: str, device: PairedDevice = Depends(require_owner)) -> Response:
        if device_id == device.id:
            raise _error(409, "owner_device_required", "The active owner device cannot revoke itself")
        if not store.database.delete_device(device_id):
            raise _error(404, "not_found", "Device not found")
        return Response(status_code=204)

    @app.get("/api/v1/files")
    def list_files(
            limit: int = 50,
            offset: int = 0,
            search: str | None = None,
            device: PairedDevice = Depends(require_device),
    ) -> dict[str, object]:
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        bounded_search = search[:128] if search else None
        items = store.list_items(limit=bounded_limit, offset=bounded_offset, search=bounded_search)
        return {"items": [_item_data(item) for item in items], "limit": bounded_limit, "offset": bounded_offset}

    @app.get("/api/v1/messages")
    def list_messages(
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        device: PairedDevice = Depends(require_device),
    ) -> dict[str, object]:
        results = messages.list_messages(limit, offset)
        return {"items": [_message_data(message) for message in results], "limit": limit, "offset": offset}

    @app.post("/api/v1/messages", status_code=201)
    def create_message(payload: MessageRequest, device: PairedDevice = Depends(require_device)) -> dict[str, str]:
        try:
            message = messages.create_message(payload.text, sender="phone")
        except MessageTooLargeError:
            raise _error(413, "message_too_large", "Messages are limited to 16 KiB") from None
        except InvalidMessageError:
            raise _error(400, "invalid_message", "Message must contain non-empty text without NUL characters") from None
        return _message_data(message)

    @app.delete("/api/v1/messages/{message_id}", status_code=204)
    def delete_message(message_id: str, device: PairedDevice = Depends(require_device)) -> Response:
        if not messages.delete_message(message_id):
            raise _error(404, "not_found", "Message not found")
        return Response(status_code=204)

    @app.get("/api/v1/transfers")
    def list_transfers(
            limit: int = 50,
            offset: int = 0,
            device: PairedDevice = Depends(require_device),
    ) -> dict[str, object]:
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        transfers = store.database.list_transfers(limit=bounded_limit, offset=bounded_offset)
        return {
            "transfers": [_transfer_data(transfer) for transfer in transfers],
            "limit": bounded_limit,
            "offset": bounded_offset,
        }

    @app.post("/api/v1/files", status_code=201)
    async def upload_file(
            request: Request,
            filename: str = Header(alias="X-Desk-Filename", min_length=1, max_length=255),
            device: PairedDevice = Depends(require_device),
    ) -> dict[str, object]:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_upload_size:
                    raise _error(413, "file_too_large", "File exceeds the upload limit")
            except ValueError:
                raise _error(400, "invalid_request", "Invalid content length") from None

        async def chunks() -> AsyncIterable[bytes]:
            async for chunk in request.stream():
                if chunk:
                    yield chunk

        try:
            async with upload_slots:
                item = await importer.import_async_chunks(
                    chunks(), filename, max_size=max_upload_size, transfer_direction="upload"
                )
        except FileTooLargeError:
            raise _error(413, "file_too_large", "File exceeds the upload limit") from None
        except InvalidFileError:
            raise _error(400, "invalid_file", "File could not be imported") from None
        except OSError:
            raise _error(500, "storage_error", "File could not be stored") from None
        return _item_data(item)

    def find_item(item_id: str) -> ManagedItem:
        item = store.get_item(item_id)
        if item is None:
            raise _error(404, "not_found", "File not found")
        return item

    @app.get("/api/v1/files/{file_id}")
    def get_file(file_id: str, device: PairedDevice = Depends(require_device)) -> dict[str, object]:
        return _item_data(find_item(file_id))

    @app.get("/api/v1/files/{file_id}/preview")
    def preview_file(file_id: str, device: PairedDevice = Depends(require_device)) -> Response:
        item = find_item(file_id)
        if Path(item.name).suffix.casefold() not in {".txt", ".md"}:
            raise _error(415, "preview_not_supported", "Only UTF-8 text and Markdown files can be previewed")
        if item.size > MAX_TEXT_PREVIEW_BYTES:
            raise _error(413, "preview_too_large", "Text previews are limited to 256 KiB")
        try:
            with store.open_file(item.id) as source:
                content = source.read(MAX_TEXT_PREVIEW_BYTES + 1)
        except InvalidFileError:
            raise _error(404, "not_found", "File not found") from None
        if len(content) > MAX_TEXT_PREVIEW_BYTES:
            raise _error(413, "preview_too_large", "Text previews are limited to 256 KiB")
        if len(content) != item.size:
            raise _error(409, "file_changed", "File changed before the preview could be read")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise _error(415, "preview_not_supported", "File is not valid UTF-8 text") from None
        if "\x00" in text:
            raise _error(415, "preview_not_supported", "File is not valid UTF-8 text")
        return Response(
            content=text,
            media_type="text/plain",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/v1/files/{file_id}/download")
    def download_file(file_id: str, device: PairedDevice = Depends(require_device)) -> StreamingResponse:
        item = find_item(file_id)
        try:
            store.open_path(item.id)
        except InvalidFileError:
            raise _error(404, "not_found", "File not found") from None
        filename = quote(item.name, safe="")
        transfer_id = store.database.create_download_transfer(item)

        def content():
            completed = False
            try:
                with store.open_file(item.id) as source:
                    while block := source.read(1024 * 1024):
                        yield block
                completed = True
            finally:
                store.database.finish_transfer(
                    transfer_id, "completed" if completed else "interrupted"
                )

        return StreamingResponse(
            content(),
            media_type=item.mime_type,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
                "Content-Length": str(item.size),
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.delete("/api/v1/files/{file_id}", status_code=204)
    def delete_file(file_id: str, device: PairedDevice = Depends(require_device)) -> Response:
        if not store.delete_item(file_id):
            raise _error(404, "not_found", "File not found")
        return Response(status_code=204)

    return app
