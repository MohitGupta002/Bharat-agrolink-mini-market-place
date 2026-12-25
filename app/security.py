"""Security middleware, CSRF origin checks, rate limiting, image validation, and audit logging."""

from collections import defaultdict, deque
import json
import logging
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request

audit_logger = logging.getLogger("agrolink.audit")

MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMAGE_BYTES = 1 * 1024 * 1024  # 1 MB
ALLOWED_IMAGE_EXTENSIONS = {".png": ".png", ".jpg": ".jpg", ".jpeg": ".jpg"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"
SAFE_UPLOAD_NAME_RE = re.compile(r"^[a-f0-9]{32}\.(png|jpg)$")

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)


class SecurityHeadersMiddleware:
    """ASGI middleware attaching strict security response headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                raw_headers.extend(
                    [
                        (b"content-security-policy", CSP_HEADER.encode("latin-1")),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"strict-origin-when-cross-origin"),
                        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                    ]
                )
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodySizeLimitMiddleware:
    """Reject HTTP requests whose body exceeds MAX_BODY_BYTES (Content-Length or streamed)."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        headers = dict(scope.get("headers", []))
        raw_cl = headers.get(b"content-length")
        if raw_cl is not None:
            try:
                if int(raw_cl.decode("latin-1")) > self.max_bytes:
                    await self._send_413(send)
                    return
            except ValueError:
                await self._send_413(send)
                return

        if method in ("GET", "HEAD", "OPTIONS") and raw_cl in (None, b"0"):
            if b"transfer-encoding" not in headers:
                await self.app(scope, receive, send)
                return

        received_total = 0
        chunks: list[dict] = []
        while True:
            message = await receive()
            if message["type"] != "http.request":
                chunks.append(message)
                break
            body = message.get("body", b"")
            received_total += len(body)
            if received_total > self.max_bytes:
                await self._send_413(send)
                return
            chunks.append(message)
            if not message.get("more_body", False):
                break

        iterator = iter(chunks)

        async def replay_receive():
            item = next(iterator, None)
            if item is not None:
                return item
            # Wait on the real channel instead of faking http.disconnect (which aborts FileResponse).
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _send_413(send):
        payload = json.dumps({"detail": "Request body exceeds the 2 MB limit."}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-security-policy", CSP_HEADER.encode("latin-1")),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})


def enforce_same_origin(request: Request) -> None:
    """Reject cross-origin state-changing requests when an Origin header is supplied."""
    origin = request.headers.get("origin")
    if origin is None:
        return

    expected_host = request.headers.get("host", "").lower()
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    expected_scheme = (
        "https"
        if (request.url.scheme.lower() == "https" or forwarded_proto == "https")
        else request.url.scheme.lower()
    )
    parsed = urlparse(origin)
    if (
        origin == "null"
        or parsed.scheme.lower() != expected_scheme
        or parsed.netloc.lower() != expected_host
    ):
        audit_logger.warning(
            "Rejected cross-origin write method=%s path=%s origin=%s",
            request.method,
            request.url.path,
            origin,
        )
        raise HTTPException(status_code=403, detail="Cross-origin request rejected.")


class SlidingWindowRateLimiter:
    """Simple thread-safe per-key sliding-window rate limiter."""

    def __init__(self, max_requests: int = 20, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


def validate_and_save_image(filename: str, content: bytes, uploads_dir: Path) -> str:
    """Validate uploaded PNG/JPG by filename rules, size (<=1 MB), and magic bytes."""
    if not filename or "\x00" in filename:
        raise ValueError("Invalid image filename.")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError("Image filename must not contain path traversal characters.")

    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("Only PNG and JPG images are allowed.")

    if not content:
        raise ValueError("Uploaded image file is empty.")
    if len(content) > MAX_IMAGE_BYTES:
        raise ValueError("Image must be 1 MB or smaller.")

    normalized_ext = ALLOWED_IMAGE_EXTENSIONS[suffix]
    if normalized_ext == ".png" and not content.startswith(PNG_SIGNATURE):
        raise ValueError("File contents do not match a valid PNG image.")
    if normalized_ext == ".jpg" and not content.startswith(JPEG_SIGNATURE):
        raise ValueError("File contents do not match a valid JPG image.")

    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{secrets.token_hex(16)}{normalized_ext}"
    target = (uploads_dir / safe_name).resolve()
    if target.parent != uploads_dir.resolve():
        raise ValueError("Invalid upload destination path.")

    target.write_bytes(content)
    return f"/api/uploads/{safe_name}"
