from __future__ import annotations

import mimetypes
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlparse

import httpx

from .config import get_settings

MEDIA_DIR = Path("backend/media_store")
MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def _extension_for(content_type: str | None, fallback_url: str | None = None) -> str:
    content_type = (content_type or "").split(";")[0].strip().lower()
    preferred = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "audio/aac": ".aac",
        "application/pdf": ".pdf",
        "application/zip": ".zip",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/msword": ".doc",
    }
    if content_type in preferred:
        return preferred[content_type]
    guessed = mimetypes.guess_extension(content_type) if content_type else None
    if guessed:
        return guessed
    if fallback_url:
        suffix = Path(urlparse(fallback_url).path).suffix
        if suffix and len(suffix) <= 10:
            return suffix
    return ".bin"


def public_media_url(filename: str) -> str:
    settings = get_settings()
    base = (settings.public_base_url or "http://localhost:8000").rstrip("/")
    return f"{base}/media/{filename}"


def is_twilio_whatsapp_supported(content_type: str | None) -> bool:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in {"image/jpeg", "image/jpg", "image/png", "image/webp", "application/pdf"}:
        return True
    if ct in {"video/mp4", "text/vcard", "text/x-vcard"}:
        return True
    if ct in {"audio/ogg", "audio/amr", "audio/3gpp", "audio/aac", "audio/mpeg"}:
        return True
    if ct in {
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }:
        return True
    return False


async def cache_remote_media(
    url: str,
    *,
    content_type: str | None = None,
    filename_hint: str | None = None,
    auth: tuple[str, str] | None = None,
) -> dict:
    """Download a platform media URL once and expose it through LoopIn's public tunnel.

    Telegram and Twilio media URLs may expire or require auth. For cross-platform
    relay, LoopIn creates a temporary public copy under /media so the destination
    platform can fetch it safely during the demo.
    """
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        response = await client.get(url, auth=auth)
        response.raise_for_status()
        final_content_type = content_type or response.headers.get("content-type") or "application/octet-stream"
        ext = _extension_for(final_content_type, filename_hint or url)
        safe_name = f"{uuid4().hex}{ext}"
        path = MEDIA_DIR / safe_name
        path.write_bytes(response.content)
        return {
            "filename": safe_name,
            "local_path": str(path),
            "media_public_url": public_media_url(safe_name),
            "content_type": final_content_type.split(";")[0].strip().lower(),
            "size_bytes": len(response.content),
        }
