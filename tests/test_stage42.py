"""Etapa 42: modelo.json escolhe openai, grok ou claude."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow.cycle import write_followup
from flow.llm import (
    ANTHROPIC_VERSION,
    CLAUDE_MAX_TOKENS,
    CLAUDE_MODEL,
    CLAUDE_URL,
    GROK_MODEL,
    GROK_URL,
    MODEL,
    CHAT_URL,
    CloudLLM,
    configured_model,
    load_model_settings,
)
from flow.store import open_database


def _entry(connection) -> int:
    client = connection.execute(
        "INSERT INTO cliente (nome, status) VALUES ('Bruno Dias', 'cliente')"
    ).lastrowid
    contact = connection.execute(
        "INSERT INTO contato (cliente_id, tipo, valor) VALUES (?, 'whatsapp', '+5511987654321')",
        (client,),
    ).lastrowid
    return connection.execute(
        """
        INSERT INTO entrada (
            cliente_id, contato_id, processo_id, recebido_em, texto, estado
        ) VALUES (NULL, ?, NULL, '2026-12-06T12:00:00', ?, 'nova')
        """,
        (contact, "Bruno, segue a petição da rescisão."),
    ).lastrowid


class ProviderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = open_database(self.data)
        self.entry = _entry(self.db)
        self.db.commit()
        self.seen: list[tuple[str, dict, dict]] = []

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def _transport(self, url: str, body: dict, headers: dict) -> dict:
        self.seen.append((url, body, headers))
        if url == CLAUDE_URL:
            return {"content": [{"type": "text", "text": "texto do claude"}]}
        return {"choices": [{"message": {"content": "texto pronto"}}]}

    def test_missing_provider_stays_on_openai(self) -> None:
        (self.data / "modelo.json").write_text(
            json.dumps({"api_key": " chave "}),
            encoding="utf-8",
        )
        settings = load_model_settings(self.data)
        self.assertEqual(settings.api_key, "chave")
        self.assertEqual(settings.provider, "openai")
        llm = configured_model(self.db, self.data, self._transport)
        self.assertEqual(llm.complete("classificacao", entry_id=self.entry), "texto pronto")
        self.assertEqual(self.seen[0][0], CHAT_URL)
        self.assertEqual(self.seen[0][1]["model"], MODEL)
        self.assertEqual(self.seen[0][2]["Authorization"], "Bearer chave")

    def test_grok_uses_the_same_shape_on_the_xai_address(self) -> None:
        llm = CloudLLM(self.db, transport=self._transport, api_key="chave-grok", provider="grok")
        self.assertEqual(llm.complete("classificacao", entry_id=self.entry), "texto pronto")
        url, body, headers = self.seen[0]
        self.assertEqual(url, GROK_URL)
        self.assertEqual(body["model"], GROK_MODEL)
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(headers["Authorization"], "Bearer chave-grok")
        self.assertNotIn("x-api-key", headers)

    def test_claude_uses_the_messages_api(self) -> None:
        llm = CloudLLM(self.db, transport=self._transport, api_key="chave-claude", provider="Claude")
        self.assertEqual(llm.complete("classificacao", entry_id=self.entry), "texto do claude")
        url, body, headers = self.seen[0]
        piece = json.loads(body["messages"][0]["content"])
        self.assertEqual(url, CLAUDE_URL)
        self.assertEqual(body["model"], CLAUDE_MODEL)
        self.assertEqual(body["max_tokens"], CLAUDE_MAX_TOKENS)
        self.assertEqual(body["messages"][0]["role"], "user")
        self.assertNotIn("system", {item["role"] for item in body["messages"]})
        self.assertIn("Não envie.", body["system"])
        self.assertEqual(piece["tarefa"], "classificacao")
        self.assertEqual(headers["x-api-key"], "chave-claude")
        self.assertEqual(headers["anthropic-version"], ANTHROPIC_VERSION)
        self.assertNotIn("Authorization", headers)

    def test_unknown_provider_does_not_call(self) -> None:
        def boom(*_args):
            raise AssertionError("a chamada não devia sair")

        llm = CloudLLM(self.db, transport=boom, api_key="chave", provider="outro")
        with self.assertRaises(RuntimeError) as caught:
            llm.complete("rascunho", client_id=1, message="oi", query="oi")
        self.assertIn("desconhecido", str(caught.exception))

    def test_followup_reads_grok_from_the_file(self) -> None:
        client = self.db.execute("SELECT id FROM cliente").fetchone()["id"]
        self.db.execute(
            "UPDATE entrada SET cliente_id = ? WHERE id = ?",
            (client, self.entry),
        )
        self.db.commit()
        (self.data / "modelo.json").write_text(
            json.dumps({"api_key": "chave", "provider": "grok"}),
            encoding="utf-8",
        )
        with patch("flow.llm.post_chat", self._transport):
            write_followup(self.db, self.data, self.entry, reopen_on_failure=False)
        self.assertEqual(self.seen[0][0], GROK_URL)
        self.assertEqual(self.seen[0][1]["model"], GROK_MODEL)
        row = self.db.execute(
            "SELECT texto, estado FROM rascunho WHERE entrada_id = ?",
            (self.entry,),
        ).fetchone()
        self.assertEqual(row["texto"], "texto pronto")
        self.assertEqual(row["estado"], "aguardando")
