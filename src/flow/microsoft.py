"""Login Microsoft no navegador. O token fica no disco, fora do banco."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
from pathlib import Path

AUTHORIZE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize"
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
SCOPES = (
    "offline_access",
    "https://outlook.office.com/IMAP.AccessAsUser.All",
    "https://outlook.office.com/SMTP.Send",
)
_SKEW = timedelta(seconds=120)

# ID do app Flow registrado no Azure (veja o README). Não é segredo: num app
# desktop, quem protege o login é o PKCE. Vazio, o login avisa e não abre nada.
CLIENT_ID = ""
_NO_CLIENT_ID = "O Flow está sem o client_id da Microsoft. Veja o README."


class MicrosoftAuthError(Exception):
    """Frase curta. Não carrega token, código nem corpo da resposta."""


def xoauth2_payload(user: str, token: str) -> str:
    """SASL cru. imaplib e smtplib aplicam o base64."""
    try:
        user.encode("ascii")
        token.encode("ascii")
    except UnicodeEncodeError as exc:
        raise MicrosoftAuthError("O login da Microsoft falhou.") from exc
    return f"user={user}\x01auth=Bearer {token}\x01\x01"


def xoauth2_credential(user: str, token: str) -> str:
    """Forma documentada pela Microsoft: o SASL já em base64."""
    return base64.b64encode(xoauth2_payload(user, token).encode("ascii")).decode("ascii")


def imap_xoauth2(user: str, token: str):
    raw = xoauth2_payload(user, token).encode("ascii")

    def respond(challenge: bytes):
        if challenge:
            return None
        return raw

    return respond


def smtp_xoauth2(user: str, token: str):
    payload = xoauth2_payload(user, token)

    def respond(challenge=None):
        if challenge:
            return ""
        return payload

    return respond


def make_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(
    *, client_id: str, redirect_uri: str, state: str, code_challenge: str, login_hint: str = ""
) -> str:
    """Com `login_hint`, a Microsoft já abre na conta do `email.json`."""
    fields = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        fields["login_hint"] = login_hint
    return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(fields)}"


def post_form(url: str, form: dict) -> dict:
    data = urllib.parse.urlencode(form).encode("ascii")
    request = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeError) as exc:
        raise MicrosoftAuthError("O login da Microsoft falhou.") from exc
    return _payload(payload)


def ensure_access_token(data_dir: Path, *, now: datetime | None = None, post=None) -> str:
    """Renova o token se estiver vencido. Não abre o banco."""
    from flow.mail import load_mail_account

    account = load_mail_account(data_dir)
    if account is None or account.auth != "microsoft":
        raise MicrosoftAuthError("A conta de e-mail não está marcada como Microsoft.")
    stored = load_token(data_dir)
    if stored is None or stored.user != account.user:
        raise MicrosoftAuthError("Entre com a Microsoft para coletar o e-mail.")
    moment = now or datetime.now(timezone.utc)
    if stored.expires_at - _SKEW > moment:
        return stored.access_token
    if not account.client_id:
        raise MicrosoftAuthError(_NO_CLIENT_ID)
    sender = post or post_form
    refreshed = _refresh(account.client_id, stored.refresh_token, stored.user, sender, moment)
    save_token(data_dir, refreshed)
    return refreshed.access_token


def sign_in(data_dir: Path, *, open_browser=None, post=None, timeout: float = 180) -> None:
    """Abre o navegador em 127.0.0.1 e grava microsoft.json."""
    from flow.mail import load_mail_account

    account = load_mail_account(data_dir)
    if account is None or account.auth != "microsoft":
        raise MicrosoftAuthError("A conta de e-mail não está marcada como Microsoft.")
    if not account.client_id:
        raise MicrosoftAuthError(_NO_CLIENT_ID)
    opener = open_browser or webbrowser.open
    sender = post or post_form
    verifier, challenge = make_pkce()
    state = secrets.token_urlsafe(24)
    holder = _Callback()
    holder.state = state
    try:
        server = TCPServer(("127.0.0.1", 0), _handler(holder))
    except OSError as exc:
        raise MicrosoftAuthError("O login da Microsoft falhou.") from exc
    server.timeout = 0.2
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/"
    url = authorize_url(
        client_id=account.client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
        login_hint=account.user,
    )
    thread = threading.Thread(target=_serve, args=(server, holder, timeout), daemon=True)
    thread.start()
    try:
        opener(url)
        if not holder.done.wait(timeout):
            raise MicrosoftAuthError("O login da Microsoft expirou.")
    finally:
        holder.stop.set()
        thread.join(timeout + 1)
        server.server_close()
    if holder.error:
        raise MicrosoftAuthError(_public_error(holder.error))
    if not holder.code:
        raise MicrosoftAuthError("O login da Microsoft falhou.")
    token = _exchange(account.client_id, holder.code, redirect_uri, verifier, account.user, sender)
    save_token(data_dir, token)


@dataclass(frozen=True)
class MicrosoftToken:
    user: str
    access_token: str
    refresh_token: str
    expires_at: datetime


def load_token(data_dir: Path) -> MicrosoftToken | None:
    path = Path(data_dir) / "microsoft.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(data, dict):
        return None
    user = data.get("user")
    access = data.get("access_token")
    refresh = data.get("refresh_token")
    expires = data.get("expires_at")
    if not all(isinstance(item, str) and item for item in (user, access, refresh, expires)):
        return None
    try:
        moment = datetime.fromisoformat(expires)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return MicrosoftToken(user, access, refresh, moment)


def save_token(data_dir: Path, token: MicrosoftToken) -> None:
    path = Path(data_dir) / "microsoft.json"
    payload = {
        "user": token.user,
        "access_token": token.access_token,
        "refresh_token": token.refresh_token,
        "expires_at": token.expires_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
    }
    _write_json(path, payload)


class _Callback:
    def __init__(self) -> None:
        self.state = ""
        self.code = ""
        self.error = ""
        self.done = threading.Event()
        self.stop = threading.Event()


def _handler(holder: _Callback):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in {"", "/"}:
                self._reply(404, "")
                return
            query = urllib.parse.parse_qs(parsed.query)
            state = (query.get("state") or [""])[0]
            if state != holder.state:
                self._reply(400, "")
                return
            error = (query.get("error") or [""])[0]
            code = (query.get("code") or [""])[0]
            if error:
                holder.error = error
            elif code:
                holder.code = code
            holder.done.set()
            self._reply(200, "Pode fechar esta janela.")

        def log_message(self, fmt: str, *args) -> None:
            return

        def _reply(self, status: int, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def _serve(server: TCPServer, holder: _Callback, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not holder.done.is_set() and not holder.stop.is_set() and time.monotonic() < deadline:
        server.handle_request()


def _exchange(client_id, code, redirect_uri, verifier, user, post) -> MicrosoftToken:
    payload = _payload(
        post(
            TOKEN_URL,
            {
                "client_id": client_id,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
                "scope": " ".join(SCOPES),
            },
        )
    )
    return _token_from(user, payload, "")


def _refresh(client_id, refresh_token, user, post, now: datetime) -> MicrosoftToken:
    payload = _payload(
        post(
            TOKEN_URL,
            {
                "client_id": client_id,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "scope": " ".join(SCOPES),
            },
        )
    )
    return _token_from(user, payload, refresh_token, now)


def _payload(payload) -> dict:
    if not isinstance(payload, dict):
        raise MicrosoftAuthError("O login da Microsoft falhou.")
    error = payload.get("error")
    if error:
        raise MicrosoftAuthError(_public_error(str(error)))
    return payload


def _public_error(code: str) -> str:
    if code and all(character.isalnum() or character == "_" for character in code):
        return f"O login da Microsoft falhou ({code})."
    return "O login da Microsoft falhou."


def _token_from(user: str, payload: dict, previous_refresh: str, now: datetime | None = None) -> MicrosoftToken:
    access = payload.get("access_token")
    refresh = payload.get("refresh_token")
    if not isinstance(access, str) or not access:
        raise MicrosoftAuthError("O login da Microsoft falhou.")
    if not isinstance(refresh, str) or not refresh:
        refresh = previous_refresh
    if not refresh:
        raise MicrosoftAuthError("O login da Microsoft falhou.")
    try:
        expires_in = int(payload.get("expires_in"))
    except (TypeError, ValueError) as exc:
        raise MicrosoftAuthError("O login da Microsoft falhou.") from exc
    if expires_in <= 0:
        raise MicrosoftAuthError("O login da Microsoft falhou.")
    moment = now or datetime.now(timezone.utc)
    return MicrosoftToken(user, access, refresh, moment + timedelta(seconds=expires_in))


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
