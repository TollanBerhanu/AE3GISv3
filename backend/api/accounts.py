"""Sign-in, sign-up and the caller's own account (``/api/v1/auth``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings
from api.schemas import (
    ApiTokenCreated,
    ApiTokenIn,
    ApiTokenOut,
    LoginIn,
    MeOut,
    PasswordChangeIn,
    SessionOut,
    SignupIn,
    UserOut,
)
from auth import WEBUI_COOKIE, WEBUI_COOKIE_PATH, current_identity, parse_bearer
from config import Settings
from services import accounts, api_tokens
from services.accounts import Identity, SignIn
from services.agent import mcp as agent_mcp

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _user_out(identity: Identity) -> UserOut:
    return UserOut(
        id=identity.user_id,
        username=identity.username,
        role=identity.role,
        must_change_password=identity.must_change_password,
        env_managed=identity.env_managed,
    )


def _session_out(db: Session, sign_in: SignIn) -> SessionOut:
    return SessionOut(
        token=sign_in.token,
        expires_at=sign_in.expires_at,
        user=_user_out(accounts.identity_of(db, sign_in.user)),
    )


def client_address(request: Request, settings: Settings) -> str:
    """Who is calling: behind ``proxy_hops`` proxies, the address the outermost
    of them saw. Anything further left in the header is the caller's own claim."""
    if settings.proxy_hops:
        seen = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
        if len(seen) >= settings.proxy_hops and (it := seen[-settings.proxy_hops].strip()):
            return it
    return request.client.host if request.client else ""


@router.post("/login", response_model=SessionOut)
def login(
    body: LoginIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Sign in. 401 ``bad_credentials``; 429 ``too_many_attempts`` after
    repeated failures; 409 ``accounts_off`` when the instance has no accounts."""
    client = client_address(request, settings)
    sign_in = accounts.login(
        db,
        settings,
        request.app.state.login_limiter,
        username=body.username,
        password=body.password,
        client=client,
    )
    return _session_out(db, sign_in)


@router.post("/signup", response_model=SessionOut, status_code=201)
def signup(
    body: SignupIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Create a student account in the class whose join code this is, and sign
    in. 403 ``signup_closed`` / ``bad_join_code``; 409 ``username_taken``;
    422 ``invalid_username`` / ``weak_password``; 429 ``too_many_attempts``
    after repeated wrong codes."""
    client = client_address(request, settings)
    sign_in = accounts.signup(
        db,
        settings,
        request.app.state.login_limiter,
        username=body.username,
        password=body.password,
        join_code=body.join_code,
        client=client,
    )
    return _session_out(db, sign_in)


@router.post("/logout", status_code=204)
def logout(
    response: Response,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """End this sign-in (a no-op for an unknown token)."""
    accounts.end_session(db, parse_bearer(authorization))
    response.delete_cookie(WEBUI_COOKIE, path=WEBUI_COOKIE_PATH)
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
def me(identity: Identity = Depends(current_identity), settings: Settings = Depends(get_settings)):
    return MeOut(user=_user_out(identity), auth_required=settings.auth_required)


@router.post("/password", status_code=204)
def change_password(
    body: PasswordChangeIn,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
):
    """Change your own password (a temporary one included); your other
    sign-ins end. The environment's admin's is set by the environment (409
    ``managed_by_env``)."""
    accounts.change_password(
        db, identity, current=body.current, new=body.new, keep_token=parse_bearer(authorization)
    )
    return Response(status_code=204)


@router.post("/webui-cookie", status_code=204)
def webui_cookie(
    response: Response,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    _: Identity = Depends(current_identity),
):
    """Let the node web-UI relay's iframe pages authenticate: they cannot send
    a header, so this sign-in's token goes into an HttpOnly, SameSite=Strict
    cookie that only the relay routes accept. Call it before opening one."""
    token = parse_bearer(authorization)
    if settings.auth_required and token:
        response.set_cookie(
            WEBUI_COOKIE,
            token,
            path=WEBUI_COOKIE_PATH,
            httponly=True,
            samesite="strict",
            max_age=int(settings.session_ttl_hours * 3600),
        )
    response.status_code = 204
    return response


# ── API tokens (for external agents over MCP, and scripts) ──


@router.get("/tokens", response_model=list[ApiTokenOut])
def list_tokens(db: Session = Depends(get_db), identity: Identity = Depends(current_identity)):
    """Your API tokens (staff). The tokens themselves are never shown again."""
    return api_tokens.list_tokens(db, identity)


@router.post("/tokens", response_model=ApiTokenCreated, status_code=201)
def create_token(
    body: ApiTokenIn, db: Session = Depends(get_db), identity: Identity = Depends(current_identity)
):
    """A bearer token (shown once) that acts as you, e.g. for an external agent
    on ``/api/v1/mcp``. It lasts 90 days; a password change ends it."""
    token, info = api_tokens.create_token(db, identity, body.label)
    return ApiTokenCreated(token=token, info=ApiTokenOut(**info), mcp_path=agent_mcp.PATH)


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(
    token_id: str, db: Session = Depends(get_db), identity: Identity = Depends(current_identity)
):
    api_tokens.revoke_token(db, identity, token_id)
    return Response(status_code=204)
