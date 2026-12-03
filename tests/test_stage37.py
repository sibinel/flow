"""Etapa 37: login Microsoft no navegador, sem senha de aplicativo."""

from __future__ import annotations

import base64
import hashlib
import imaplib
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from flow.controller import Controller
from flow.mail import ImapReader, load_mail_account
from flow.microsoft import (
    MicrosoftAuthError,
    ensure_access_token,
    save_token,
    sign_in,
    xoauth2_credential,
    xoauth2_payload,
    MicrosoftToken,
)
from flow.notice import read_notice
from flow.send import _deliver
from flow.store import open_database


def _mail(root: Path, *, auth: str = "password", password: str = "segredo", client_id: str = "cliente-app") -> None:
    data = {
        "user": "voce@hotmail.com",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
    }
    if auth == "password":
        data["password"] = password
    else:
        data["auth"] = auth
        data["client_id"] = client_id
    (root / "email.json").write_text(json.dumps(data), encoding="utf-8")


def _token(root: Path, access: str, refresh: str, expires_at: datetime, user: str = "voce@hotmail.com") -> None:
    save_token(root, MicrosoftToken(user, access, refresh, expires_at))


def _get(url: str) -> None:
    try:
        urllib.request.urlopen(url, timeout=2).read()
    except urllib.error.HTTPError:
        return


def _finish(url: str, *, code: str = "auth-code", error: str = "", wrong_state: bool = False) -> None:
    def hit() -> None:
        time.sleep(0.1)
        parsed = urllib.parse.urlparse(url)
        query = urllib.parse.parse_qs(parsed.query)
        redirect = query["redirect_uri"][0]
        state = query["state"][0]
        base = redirect.rstrip("/")
        _get(base + "/favicon.ico")
        if wrong_state:
            _get(base + "/?code=outro&state=errado")
        params = {"state": state}
        if error:
            params["error"] = error
        else:
            params["code"] = code
        _get(base + "/?" + urllib.parse.urlencode(params))

    threading.Thread(target=hit, daemon=True).start()


def _posted_tokens(form: dict) -> dict:
    if form.get("grant_type") == "refresh_token":
        return {"access_token": "acesso-novo", "expires_in": 3600, "refresh_token": "refresh-novo"}
    return {"access_token": "acesso-1", "refresh_token": "refresh-1", "expires_in": 3600}


class AccountFileTest(unittest.TestCase):
    def test_password_file_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root)
            account = load_mail_account(root)
            self.assertIsNotNone(account)
            assert account is not None
            self.assertEqual(account.auth, "password")
            self.assertEqual(account.password, "segredo")
            self.assertEqual(account.client_id, "")

    def test_microsoft_file_loads_without_password(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            account = load_mail_account(root)
            self.assertIsNotNone(account)
            assert account is not None
            self.assertEqual(account.auth, "microsoft")
            self.assertEqual(account.password, "")
            self.assertEqual(account.client_id, "cliente-app")
            self.assertEqual(account.user, "voce@hotmail.com")

    def test_microsoft_without_client_id_uses_the_flow_app(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft", client_id="")
            with patch("flow.mail.CLIENT_ID", "app-do-flow"):
                account = load_mail_account(root)
        assert account is not None
        self.assertEqual(account.client_id, "app-do-flow")

    def test_client_id_in_the_file_replaces_the_flow_app(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft", client_id="outro-app")
            with patch("flow.mail.CLIENT_ID", "app-do-flow"):
                account = load_mail_account(root)
        assert account is not None
        self.assertEqual(account.client_id, "outro-app")

    def test_unknown_auth_does_not_load(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="outra")
            self.assertIsNone(load_mail_account(root))


class XoauthTest(unittest.TestCase):
    def test_credential_is_the_documented_base64(self) -> None:
        raw = xoauth2_payload("voce@hotmail.com", "token-1")
        self.assertEqual(raw, "user=voce@hotmail.com\x01auth=Bearer token-1\x01\x01")
        encoded = base64.b64encode(raw.encode("ascii")).decode("ascii")
        self.assertEqual(xoauth2_credential("voce@hotmail.com", "token-1"), encoded)

    def test_imap_uses_xoauth2_and_auth_failure_keeps_the_cursor(self) -> None:
        seen: list[tuple] = []

        class Box:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def authenticate(self, mechanism, authobject):
                seen.append((mechanism, authobject(b""), authobject(b"erro")))
                raise imaplib.IMAP4.error("NO")

            def login(self, user, password):
                raise AssertionError("login")

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            db = open_database(root)
            def meta():
                return [
                    (row["key"], row["value"])
                    for row in db.execute("SELECT key, value FROM store_meta ORDER BY key")
                ]

            before = meta()
            with patch("flow.mail.imaplib.IMAP4_SSL", return_value=Box()):
                with self.assertRaises(imaplib.IMAP4.error):
                    ImapReader(db, root).ingest(
                        "outlook.office365.com", 993, "voce@hotmail.com", "", "token-1"
                    )
            after = meta()
            db.close()
        self.assertEqual(after, before)
        self.assertFalse(any(key.startswith("imap_cursor:") for key, _value in after))
        self.assertEqual(seen[0][0], "XOAUTH2")
        self.assertEqual(seen[0][1], xoauth2_payload("voce@hotmail.com", "token-1").encode("ascii"))
        self.assertIsNone(seen[0][2])

    def test_password_imap_still_uses_login(self) -> None:
        seen: list[tuple] = []

        class Box:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def login(self, user, password):
                seen.append((user, password))
                raise imaplib.IMAP4.error("NO")

            def authenticate(self, mechanism, authobject):
                raise AssertionError("xoauth")

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            db = open_database(root)
            with patch("flow.mail.imaplib.IMAP4_SSL", return_value=Box()):
                with self.assertRaises(imaplib.IMAP4.error):
                    ImapReader(db, root).ingest("imap.gmail.com", 993, "ana@gmail.com", "app-pass")
            db.close()
        self.assertEqual(seen, [("ana@gmail.com", "app-pass")])


class SmtpXoauthTest(unittest.TestCase):
    def test_port_587_sends_xoauth2_after_starttls(self) -> None:
        smtp = _FakeSmtp()
        with patch("flow.send.smtplib.SMTP", return_value=smtp):
            delivered = _deliver(
                "smtp-mail.outlook.com",
                587,
                "voce@hotmail.com",
                "cliente@example.com",
                "texto",
                "",
                "Re: oi",
                "",
                "token-1",
            )
        self.assertTrue(delivered)
        self.assertIn("starttls", smtp.steps)
        auth = next(step for step in smtp.steps if isinstance(step, tuple))
        self.assertEqual(auth[0], "XOAUTH2")
        self.assertEqual(auth[1], xoauth2_payload("voce@hotmail.com", "token-1"))
        self.assertLess(smtp.steps.index("starttls"), smtp.steps.index(auth))
        self.assertNotIn("login", [step[0] if isinstance(step, tuple) else step for step in smtp.steps])

    def test_password_still_uses_login(self) -> None:
        smtp = _FakeSmtp()
        with patch("flow.send.smtplib.SMTP", return_value=smtp):
            _deliver(
                "smtp.gmail.com",
                587,
                "ana@gmail.com",
                "cliente@example.com",
                "texto",
                "app-pass",
            )
        self.assertIn(("login", "ana@gmail.com", "app-pass"), smtp.steps)

    def test_loopback_stays_clear(self) -> None:
        smtp = _FakeSmtp()
        with patch("flow.send.smtplib.SMTP", return_value=smtp):
            delivered = _deliver(
                "127.0.0.1",
                2525,
                "ana@gmail.com",
                "cliente@example.com",
                "texto",
                "segredo",
                access_token="token-1",
            )
        self.assertTrue(delivered)
        self.assertNotIn("starttls", smtp.steps)
        self.assertFalse(any(isinstance(step, tuple) for step in smtp.steps))


class _FakeSmtp:
    def __init__(self) -> None:
        self.steps: list = []

    def ehlo(self) -> None:
        self.steps.append("ehlo")

    def starttls(self, context=None) -> None:
        self.steps.append("starttls")

    def auth(self, mechanism, authobject, *, initial_response_ok=True):
        self.steps.append((mechanism, authobject()))
        return (235, b"ok")

    def login(self, user, password) -> None:
        self.steps.append(("login", user, password))

    def send_message(self, message):
        self.steps.append("sent")
        return {}

    def quit(self) -> None:
        return None

    def close(self) -> None:
        return None


class BrowserLoginTest(unittest.TestCase):
    def test_sign_in_saves_the_token_from_the_loopback(self) -> None:
        forms: list[dict] = []
        opened: list[str] = []

        def post(url, form):
            forms.append(form)
            return _posted_tokens(form)

        def open_browser(url):
            opened.append(url)
            _finish(url, wrong_state=True)

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            sign_in(root, open_browser=open_browser, post=post, timeout=3)
            stored = json.loads((root / "microsoft.json").read_text(encoding="utf-8"))
            mode = (root / "microsoft.json").stat().st_mode & 0o777
        self.assertEqual(stored["access_token"], "acesso-1")
        self.assertEqual(stored["refresh_token"], "refresh-1")
        self.assertEqual(stored["user"], "voce@hotmail.com")
        self.assertEqual(mode, 0o600)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(opened[0]).query)
        self.assertEqual(query["client_id"], ["cliente-app"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query["redirect_uri"][0].startswith("http://127.0.0.1:"))
        self.assertEqual(query["login_hint"], ["voce@hotmail.com"])
        scopes = set(query["scope"][0].split())
        self.assertEqual(
            scopes,
            {
                "offline_access",
                "https://outlook.office.com/IMAP.AccessAsUser.All",
                "https://outlook.office.com/SMTP.Send",
            },
        )
        verifier = forms[0]["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        self.assertEqual(query["code_challenge"], [challenge])
        self.assertEqual(forms[0]["code"], "auth-code")
        self.assertNotIn("auth-code", json.dumps(stored))

    def test_missing_client_id_does_not_open_the_browser(self) -> None:
        opened: list[str] = []
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft", client_id="")
            with patch("flow.mail.CLIENT_ID", ""):
                with self.assertRaises(MicrosoftAuthError) as caught:
                    sign_in(root, open_browser=opened.append, post=lambda url, form: {}, timeout=1)
        self.assertEqual(opened, [])
        self.assertIn("sem o client_id", str(caught.exception))

    def test_missing_client_id_does_not_refresh(self) -> None:
        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)

        def post(url, form):
            raise AssertionError("renovou")

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft", client_id="")
            _token(root, "acesso-velho", "refresh-velho", now - timedelta(minutes=1))
            with patch("flow.mail.CLIENT_ID", ""):
                with self.assertRaises(MicrosoftAuthError) as caught:
                    ensure_access_token(root, now=now, post=post)
        self.assertIn("sem o client_id", str(caught.exception))

    def test_denied_login_is_a_short_sentence(self) -> None:
        def post(url, form):
            return {"error": "invalid_grant", "error_description": "refresh=segredo-longo"}

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            with self.assertRaises(MicrosoftAuthError) as caught:
                sign_in(root, open_browser=_finish, post=post, timeout=3)
            self.assertFalse((root / "microsoft.json").exists())
        self.assertEqual(str(caught.exception), "O login da Microsoft falhou (invalid_grant).")
        self.assertNotIn("segredo-longo", str(caught.exception))

    def test_expired_token_asks_for_another(self) -> None:
        forms: list[dict] = []

        def post(url, form):
            forms.append(dict(form))
            return _posted_tokens(form)

        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            _token(root, "acesso-velho", "refresh-velho", now - timedelta(seconds=5))
            access = ensure_access_token(root, now=now, post=post)
            stored = json.loads((root / "microsoft.json").read_text(encoding="utf-8"))
        self.assertEqual(access, "acesso-novo")
        self.assertEqual(forms[0]["grant_type"], "refresh_token")
        self.assertEqual(forms[0]["refresh_token"], "refresh-velho")
        self.assertEqual(stored["access_token"], "acesso-novo")

    def test_fresh_token_is_reused(self) -> None:
        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)

        def post(url, form):
            raise AssertionError("renovou")

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            _token(root, "acesso-vivo", "refresh-vivo", now + timedelta(hours=1))
            self.assertEqual(ensure_access_token(root, now=now, post=post), "acesso-vivo")

    def test_token_inside_the_skew_is_renewed(self) -> None:
        forms: list[dict] = []
        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)

        def post(url, form):
            forms.append(form["grant_type"])
            return _posted_tokens(form)

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            _token(root, "acesso-curto", "refresh-curto", now + timedelta(seconds=30))
            self.assertEqual(ensure_access_token(root, now=now, post=post), "acesso-novo")
        self.assertEqual(forms, ["refresh_token"])

    def test_refresh_error_hides_the_body(self) -> None:
        def post(url, form):
            return {"error": "invalid_grant", "error_description": "token=super-secreto"}

        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            _token(root, "acesso-velho", "refresh-velho", now - timedelta(minutes=1))
            with self.assertRaises(MicrosoftAuthError) as caught:
                ensure_access_token(root, now=now, post=post)
            stored = json.loads((root / "microsoft.json").read_text(encoding="utf-8"))
        self.assertEqual(str(caught.exception), "O login da Microsoft falhou (invalid_grant).")
        self.assertNotIn("super-secreto", str(caught.exception))
        self.assertEqual(stored["refresh_token"], "refresh-velho")

    def test_other_user_needs_a_new_login(self) -> None:
        now = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            _mail(root, auth="microsoft")
            _token(root, "acesso", "refresh", now + timedelta(hours=1), user="outra@hotmail.com")
            with self.assertRaises(MicrosoftAuthError) as caught:
                ensure_access_token(root, now=now, post=lambda url, form: {})
        self.assertEqual(str(caught.exception), "Entre com a Microsoft para coletar o e-mail.")


class CycleMicrosoftTest(unittest.TestCase):
    def test_password_cycle_does_not_open_microsoft(self) -> None:
        seen: list[str] = []

        def collect(self, host, port, user, password):
            seen.append(password)
            return []

        def boom(*args, **kwargs):
            raise AssertionError("microsoft")

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root)
            with (
                patch("flow.controller.ensure_access_token", boom),
                patch("flow.controller.ImapReader.ingest", collect),
                patch("webbrowser.open", boom),
            ):
                self.assertTrue(controller._collect())
        self.assertEqual(seen, ["segredo"])

    def test_cycle_refreshes_and_collects(self) -> None:
        seen: list[str] = []
        forms: list[str] = []

        def collect(self, host, port, user, password, access_token=""):
            seen.append(access_token)
            return []

        def post(url, form):
            forms.append(form["grant_type"])
            return _posted_tokens(form)

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root, auth="microsoft")
            _token(root, "acesso-velho", "refresh-velho", datetime.now(timezone.utc) - timedelta(minutes=1))
            with (
                patch("flow.controller.ImapReader.ingest", collect),
                patch("flow.microsoft.post_form", post),
            ):
                self.assertTrue(controller._collect())
        self.assertEqual(forms, ["refresh_token"])
        self.assertEqual(seen, ["acesso-novo"])

    def test_refresh_failure_skips_mail_and_keeps_whatsapp(self) -> None:
        seen: list[str] = []

        def collect(self, host, port, user, password, access_token=""):
            seen.append("imap")
            return []

        def whatsapp(self):
            seen.append("whatsapp")
            return []

        def post(url, form):
            return {"error": "invalid_grant", "error_description": "token=super-secreto"}

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root, auth="microsoft")
            _token(root, "acesso-velho", "refresh-velho", datetime.now(timezone.utc) - timedelta(minutes=1))
            with (
                patch("flow.controller.ImapReader.ingest", collect),
                patch("flow.controller.WhatsAppReader.ingest", whatsapp),
                patch("flow.controller.session_ready", return_value=True),
                patch("flow.microsoft.post_form", post),
            ):
                self.assertFalse(controller._collect())
            notice = read_notice(root)
        self.assertEqual(seen, ["whatsapp"])
        self.assertIn("invalid_grant", notice)
        self.assertNotIn("super-secreto", notice)

    def test_send_uses_the_token(self) -> None:
        seen: list[str] = []

        def send(self, draft_id, host, port, sender, password, access_token=""):
            seen.append(access_token)
            return True

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root, auth="microsoft")
            _token(root, "acesso-vivo", "refresh-vivo", datetime.now(timezone.utc) + timedelta(hours=1))
            with patch("flow.controller.SmtpSender.send", send):
                self.assertTrue(controller._dispatch_approved(1, "email"))
        self.assertEqual(seen, ["acesso-vivo"])

    def test_button_writes_the_token_file(self) -> None:
        def post(url, form):
            return _posted_tokens(form)

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root, auth="microsoft")
            self.assertTrue(controller.microsoftAccount)
            with (
                patch("webbrowser.open", lambda url: _finish(url)),
                patch("flow.microsoft.post_form", post),
            ):
                controller.signInMicrosoft()
                assert controller._signin_thread is not None
                controller._signin_thread.join(5)
            stored = json.loads((root / "microsoft.json").read_text(encoding="utf-8"))
            self.assertEqual(read_notice(root), "Conta Microsoft conectada.")
        self.assertEqual(stored["access_token"], "acesso-1")
        self.assertNotIn("auth-code", json.dumps(stored))

    def test_password_account_does_not_open_the_browser(self) -> None:
        opened: list[str] = []

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            controller = Controller(root)
            _mail(root)
            self.assertFalse(controller.microsoftAccount)
            with patch("webbrowser.open", lambda url: opened.append(url)):
                controller.signInMicrosoft()
                assert controller._signin_thread is not None
                controller._signin_thread.join(5)
            self.assertEqual(read_notice(root), "A conta de e-mail não está marcada como Microsoft.")
        self.assertEqual(opened, [])
