"""Alpha Harness on a server with a public address, behind a password of its own.

The app was written for one person's own computer and answers whoever reaches it. Here the
whole internet can, so :class:`Gate` sits in front of every page, API route and socket, and
nothing starts without a password, an address and storage that survives a redeploy::

    python -m alpha_harness.hosted
"""

import asyncio
import hashlib
import hmac
import os
import time
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

import uvicorn
from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection, Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from . import slim
from .config import PUBLIC_HOST, Settings
from .sealing import load_or_create_key

if TYPE_CHECKING:
    from starlette.responses import Response
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

PASSWORD_VARIABLE = "ALPHA_HARNESS_PASSWORD"  # noqa: S105 - the variable's name
PASSWORD_MIN = 16
#: ``__Host-``: browsers keep it only over HTTPS, for this exact host.
COOKIE = "__Host-alpha-harness"
COOKIE_SECONDS = 30 * 24 * 3600
LOGIN_PATH = "/login"
HEALTH_PATH = "/healthz"
STORAGE_PATH = "/api/hosted/storage"
BODY_MAX = 4096
#: Wrong passwords are answered one at a time, this slowly, so guessing is hopeless.
WRONG_SECONDS = 1.0
WAITING_MAX = 5

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Alpha Harness</title>
<style>
:root{{color-scheme:light dark}}
body{{font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0}}
form{{display:grid;gap:12px;width:min(320px,86vw)}}
input,button{{font:inherit;padding:10px}}
p{{margin:0}}
</style></head><body>
<form method="post" action="/login">
<h1>Alpha Harness</h1>
<label for="password">Server password</label>
<input id="password" name="password" type="password" autocomplete="current-password"
 required autofocus>
<button>Open</button>
<p role="alert">{message}</p>
</form></body></html>"""

HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
}


class Gate:
    """Lets a signed-in browser through to the app, and shows anything else the password page."""

    def __init__(self, app: ASGIApp, *, password: str, key: bytes, origin: str) -> None:
        self.app = app
        self.password = password.encode()
        # Made from both, so changing the password signs every browser out.
        self.key = hmac.digest(key, b"hosted-login\0" + self.password, "sha256")
        self.origin = origin
        self._slow = asyncio.Lock()
        self._waiting = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        allowed = self.valid(HTTPConnection(scope).cookies.get(COOKIE))
        if scope["type"] == "websocket":
            if allowed:
                await self.app(scope, receive, send)
            else:
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            return

        async def guarded(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers[name] = value
            await send(message)

        path: str = scope["path"]
        if path == HEALTH_PATH:
            await PlainTextResponse("ok")(scope, receive, guarded)
        elif path == LOGIN_PATH:
            response = await self.login(Request(scope, receive), allowed)
            await response(scope, receive, guarded)
        elif allowed and path == STORAGE_PATH:
            await JSONResponse(slim.storage(Settings()))(scope, receive, guarded)
        elif allowed:
            await self.app(scope, receive, guarded)
        elif path.startswith("/api"):
            message = "This server needs its password again. Reload the page."
            refusal = JSONResponse(
                {"detail": {"code": "server_locked", "message": message}}, status_code=401
            )
            await refusal(scope, receive, guarded)
        else:
            await self.page("", 401)(scope, receive, guarded)

    async def login(self, request: Request, allowed: bool) -> Response:
        if request.method != "POST":
            return RedirectResponse("/", 303) if allowed else self.page("", 200)
        if request.headers.get("origin") != self.origin:
            return self.page("Open this page at its own address and try again.", 403)
        if self._waiting >= WAITING_MAX:
            return self.page("Too many attempts. Wait a moment and try again.", 429)
        self._waiting += 1
        try:
            async with self._slow:
                body = bytearray()
                async for chunk in request.stream():
                    body += chunk
                    if len(body) > BODY_MAX:
                        return self.page("That is too long.", 413)
                given = parse_qs(body.decode("utf-8", "replace")).get("password", [""])[0]
                if not hmac.compare_digest(given.encode(), self.password):
                    await asyncio.sleep(WRONG_SECONDS)
                    return self.page("That password is not right.", 401)
        finally:
            self._waiting -= 1
        response = RedirectResponse("/", 303)
        response.set_cookie(
            COOKIE,
            self.token(),
            max_age=COOKIE_SECONDS,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    def page(self, message: str, status: int) -> Response:
        return HTMLResponse(
            PAGE.format(message=message), status, headers={"Cache-Control": "no-store"}
        )

    def token(self) -> str:
        expires = str(int(time.time()) + COOKIE_SECONDS)
        return f"{expires}.{self._sign(expires)}"

    def valid(self, token: str | None) -> bool:
        expires, _, signature = (token or "").partition(".")
        if not (expires.isascii() and expires.isdigit() and len(expires) <= 12):
            return False
        if not hmac.compare_digest(signature.encode(), self._sign(expires).encode()):
            return False
        return int(expires) > time.time()

    def _sign(self, expires: str) -> str:
        return hmac.new(self.key, expires.encode(), hashlib.sha256).hexdigest()


def main() -> None:
    password = os.environ.get(PASSWORD_VARIABLE, "")
    if len(password) < PASSWORD_MIN:
        raise SystemExit(f"Set {PASSWORD_VARIABLE} to at least {PASSWORD_MIN} characters.")
    if not PUBLIC_HOST:
        raise SystemExit(
            "This server has no public address yet. Generate a domain, then redeploy. "
            "Off Railway, set ALPHA_HARNESS_PUBLIC_HOST."
        )
    settings = Settings()
    if os.environ.get("RAILWAY_ENVIRONMENT_ID"):
        volume = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
        folder = PurePosixPath(settings.data_dir)
        if not volume or not folder.is_relative_to(volume):
            raise SystemExit(
                f"Attach a volume mounted at {folder.parent}, then redeploy. Without it every "
                "redeploy would erase the BRAIN sign-in and the Alphas."
            )
    settings.ensure_data_dir()
    slim.start()

    from .main import app

    gate = Gate(
        app,
        password=password,
        key=load_or_create_key(settings.key_path),
        origin=f"https://{PUBLIC_HOST}",
    )
    server = uvicorn.Server(
        uvicorn.Config(
            gate,
            host="0.0.0.0",  # noqa: S104 - reached through the platform's proxy
            port=int(os.environ.get("PORT", "8080")),
            proxy_headers=False,
            server_header=False,
            timeout_graceful_shutdown=10,
        )
    )
    app.state.server = server
    server.run()
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
