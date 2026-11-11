"""Hugging Face sign-in for the hosted rater tool (#74). It replaces `--rater`: a rater is
whoever signed in, by their Hugging Face username.

Every page needs a signed-in member of the allowed Hugging Face organization: transcripts
are private data. A request without one is sent to `/login` (a page) or refused with 401 (an
API call). `/login` goes to Hugging Face's consent page; `/login/callback` reads the user's
profile and organizations (scopes `openid profile read-memberships`) and keeps the username
in a signed session cookie; `/logout` forgets it. `/healthz` answers without sign-in, for the
host's health check, and says nothing else.

The OAuth app's ID and secret come from `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET`, the names
Hugging Face uses: create the app in your Hugging Face settings (Connected Apps) with the
redirect URL `<public URL>/login/callback`.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable
from html import escape
from typing import Any, Protocol
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

log = logging.getLogger(__name__)

OPENID_PROVIDER_URL = "https://huggingface.co"
SCOPES = "openid profile read-memberships"
RATER_KEY = "rater"
OPEN_PATHS = {"/login", "/login/callback", "/logout", "/healthz"}
SESSION_DAYS = 14
RATER_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")


class LoginClient(Protocol):
    """What sign-in needs from the OAuth provider (`HuggingFaceLogin`, or a test's fake)."""

    async def redirect(self, request: Request, redirect_uri: str): ...

    async def user(self, request: Request) -> dict[str, Any]: ...


class HuggingFaceLogin:
    """Hugging Face's OpenID provider, through Authlib (which checks the `state` that ties a
    callback to the sign-in it answers). `transport` is for tests: a fake provider."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        provider: str = OPENID_PROVIDER_URL,
        transport=None,
    ):
        from authlib.integrations.starlette_client import OAuth

        oauth = OAuth()
        oauth.register(
            "huggingface",
            client_id=client_id,
            client_secret=client_secret,
            server_metadata_url=f"{provider}/.well-known/openid-configuration",
            client_kwargs={"scope": SCOPES, **({"transport": transport} if transport else {})},
        )
        self.client = oauth.huggingface

    async def redirect(self, request: Request, redirect_uri: str):
        return await self.client.authorize_redirect(request, redirect_uri)

    async def user(self, request: Request) -> dict[str, Any]:
        token = await self.client.authorize_access_token(request)
        # The ID token has no organizations; the userinfo endpoint does.
        return dict(await self.client.userinfo(token=token))


def member_of(user: dict[str, Any], org: str) -> bool:
    """Whether the Hugging Face user belongs to `org`, by the organization's username: the
    `groups` claim, or `preferred_username` in the `orgs` details. Never by an org's `name`,
    its full name, which any organization can choose (#107 review)."""
    if org in (user.get("groups") or []):
        return True
    return any(o.get("preferred_username") == org for o in user.get("orgs") or [])


def session_secret(client_secret: str) -> str:
    """The session cookie's signing key, from the OAuth secret, so there's one secret less."""
    return hashlib.sha256(f"rater-tool-session:{client_secret}".encode()).hexdigest()


def rater_of(request: Request) -> str | None:
    return request.session.get(RATER_KEY)


def add_login(
    app: FastAPI,
    login: LoginClient,
    *,
    public_url: str | None,
    org: str,
    secret: str,
    closed_paths: set[str] = frozenset(),
    home: str | None = None,
) -> None:
    """Require sign-in on every page of `app`. `public_url` is the tool's address as raters
    open it; without one, it's https:// and the address the request came to (a Lambda
    function URL). `closed_paths` answer 404 even when signed in (pages that only make sense
    on a rater's own machine); `home` is where `/` goes."""
    public_url = public_url.rstrip("/") if public_url else None

    def callback_url(request: Request) -> str:
        # Hugging Face only sends a rater back to a redirect URL registered on the OAuth app,
        # so a request naming another host can't sign anyone in there.
        base = public_url or f"https://{request.headers.get('host', '')}"
        return f"{base}/login/callback"

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        return "ok"

    @app.get("/login")
    async def login_page(request: Request):
        target = request.query_params.get("next", "/queue")
        local = target.startswith("/") and not target.startswith("//")  # never another site
        request.session["next"] = target if local else "/queue"
        try:
            return await login.redirect(request, callback_url(request))
        except Exception:
            log.exception("Couldn't start sign-in")
            return _page("Couldn't reach Hugging Face to sign in. Try again in a minute.", 502)

    @app.get("/login/callback")
    async def login_callback(request: Request):
        try:
            user = await login.user(request)
        except Exception:  # a stale or forged callback: start again
            log.warning("A sign-in callback was refused", exc_info=True)
            request.session.clear()
            return _page(
                "Sign-in didn't complete. <a href='/login'>Try again</a>.", status_code=400
            )
        name = user.get("preferred_username") or ""
        if not member_of(user, org):
            request.session.clear()
            return _page(
                f"You're signed in to Hugging Face as {_safe(name)}, who isn't a member of "
                f"{_safe(org)}. Ask the PI to add you, then <a href='/login'>sign in again</a>.",
                status_code=403,
            )
        if not RATER_NAME.match(name):
            request.session.clear()
            return _page("Your Hugging Face username can't be used as a rater name.", 403)
        target = request.session.pop("next", "/queue")
        request.session[RATER_KEY] = name
        return RedirectResponse(target, status_code=303)

    @app.get("/logout")
    def logout(request: Request):
        request.session.clear()
        return _page("Signed out. <a href='/login'>Sign in again</a>.")

    async def gate(request: Request, call_next: Callable[[Request], Awaitable]):
        path = request.url.path
        if path in closed_paths:
            return PlainTextResponse("Not found", status_code=404)
        if path in OPEN_PATHS:
            return await call_next(request)
        if rater_of(request):
            if path == "/" and home:
                return RedirectResponse(home, status_code=303)
            return await call_next(request)
        if request.method == "GET":
            target = path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)
        return JSONResponse({"detail": "Sign in first"}, status_code=401)

    # Added last, so the session is read before the gate runs.
    app.middleware("http")(gate)
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="rater_session",
        max_age=SESSION_DAYS * 24 * 3600,
        same_site="lax",
        https_only=(public_url or "https://").startswith("https://"),
    )


def _safe(text: str) -> str:
    return escape(text)


def _page(body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>Rater tool</title>"
        f"<body style='font-family:system-ui;margin:3rem'><p>{body}</p></body>",
        status_code=status_code,
    )
