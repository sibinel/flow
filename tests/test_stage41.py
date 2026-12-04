"""Etapa 41: a pendência cria processo e pode pedir rascunho."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from flow.controller import Controller
from flow.notice import read_notice
from flow.store import open_database


def _client(connection, name: str) -> int:
    return connection.execute(
        "INSERT INTO cliente (nome, status) VALUES (?, 'cliente')",
        (name,),
    ).lastrowid


def _contact(connection, client_id: int | None, value: str) -> int:
    return connection.execute(
        "INSERT INTO contato (cliente_id, tipo, valor) VALUES (?, 'whatsapp', ?)",
        (client_id, value),
    ).lastrowid


def _pending(connection, contact_id: int, text: str) -> int:
    entry = connection.execute(
        """
        INSERT INTO entrada (
            cliente_id, contato_id, processo_id, recebido_em, texto, estado
        ) VALUES (NULL, ?, NULL, '2026-12-03T18:00:00', ?, 'pendente')
        """,
        (contact_id, text),
    ).lastrowid
    connection.execute(
        "INSERT INTO pendencia (entrada_id, motivo) VALUES (?, 'processo não citado')",
        (entry,),
    )
    return int(entry)


def _model(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}]}


def _settle(controller: Controller) -> None:
    thread = controller._reply_thread
    if thread is not None:
        thread.join(5)
        if thread.is_alive():
            raise AssertionError("a resposta não terminou")
    app = QCoreApplication.instance()
    if app is not None:
        app.processEvents()


class PendingProcessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.controller = Controller(self.data)
        self.db = open_database(self.data)

    def tearDown(self) -> None:
        _settle(self.controller)
        self.db.close()
        self.controller.close()
        self.tmp.cleanup()

    def test_number_and_title_create_the_process_without_a_draft(self) -> None:
        rogerio = _client(self.db, "Rogerio")
        contact = _contact(self.db, None, "+5511972993423")
        entry = _pending(self.db, contact, "O número do processo é 1234567889")
        self.db.commit()

        self.assertTrue(
            self.controller.indicatePending(entry, rogerio, 0, "1234567889", "Inventário", False)
        )
        self.assertIsNone(self.controller._reply_thread)

        row = self.db.execute(
            """
            SELECT entrada.estado, entrada.processo_id, processo."número", processo."título"
            FROM entrada
            JOIN processo ON processo.id = entrada.processo_id
            WHERE entrada.id = ?
            """,
            (entry,),
        ).fetchone()
        self.assertEqual(row["estado"], "arquivada")
        self.assertEqual(row["número"], "1234567889")
        self.assertEqual(row["título"], "Inventário")
        self.assertIsNone(
            self.db.execute("SELECT 1 FROM rascunho WHERE entrada_id = ?", (entry,)).fetchone()
        )
        self.assertIsNone(
            self.db.execute("SELECT 1 FROM pendencia WHERE entrada_id = ?", (entry,)).fetchone()
        )
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM envio").fetchone()[0], 0)

    def test_generic_title_is_kept_and_warned(self) -> None:
        rogerio = _client(self.db, "Rogerio")
        contact = _contact(self.db, None, "+5511972993423")
        entry = _pending(self.db, contact, "sobre o processo")
        self.db.commit()

        self.assertTrue(self.controller.indicatePending(entry, rogerio, 0, "123", "Processo", False))
        title = self.db.execute('SELECT "título" FROM processo').fetchone()["título"]
        self.assertEqual(title, "Processo")
        self.assertIn("genérico", read_notice(self.data))

    def test_one_field_alone_does_not_file(self) -> None:
        rogerio = _client(self.db, "Rogerio")
        contact = _contact(self.db, None, "+5511972993423")
        entry = _pending(self.db, contact, "O número do processo é 1234567889")
        self.db.commit()

        self.assertFalse(self.controller.indicatePending(entry, rogerio, 0, "1234567889", "", False))
        state = self.db.execute("SELECT estado FROM entrada WHERE id = ?", (entry,)).fetchone()
        self.assertEqual(state["estado"], "pendente")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM processo").fetchone()[0], 0)
        self.assertIn("entram juntos", read_notice(self.data))

    def test_same_number_for_the_client_is_reused(self) -> None:
        rogerio = _client(self.db, "Rogerio")
        other = _client(self.db, "Ana Lima")
        contact = _contact(self.db, rogerio, "+5511972993423")
        first = _pending(self.db, contact, "primeiro")
        second = _pending(self.db, contact, "segundo")
        self.db.commit()

        self.assertTrue(
            self.controller.indicatePending(first, rogerio, 0, "1234567889", "Inventário", False)
        )
        self.assertTrue(
            self.controller.indicatePending(second, rogerio, 0, "1234567889", "Outro título", False)
        )
        self.assertTrue(
            self.controller.indicatePending(
                _pending_after(self.db, other),
                other,
                0,
                "1234567889",
                "O caso da Ana",
                False,
            )
        )
        titles = [
            row["título"]
            for row in self.db.execute(
                'SELECT cliente_id, "título" FROM processo WHERE "número" = ? ORDER BY id',
                ("1234567889",),
            )
        ]
        self.assertEqual(titles, ["Inventário", "O caso da Ana"])
        self.assertIn("reaproveitado", read_notice(self.data).casefold())

    def test_reply_writes_a_draft_and_a_failure_keeps_the_filing(self) -> None:
        (self.data / "modelo.json").write_text(json.dumps({"api_key": "teste"}), encoding="utf-8")
        rogerio = _client(self.db, "Rogerio")
        contact = _contact(self.db, None, "+5511972993423")
        entry = _pending(self.db, contact, "O número do processo é 1234567889")
        failed = _pending(self.db, contact, "sem resposta do modelo")
        self.db.commit()

        with patch("flow.llm.post_chat", return_value=_model("Posso protocolar o inventário.")):
            self.assertTrue(
                self.controller.indicatePending(entry, rogerio, 0, "", "", True)
            )
            _settle(self.controller)
        draft = self.db.execute(
            "SELECT texto, estado FROM rascunho WHERE entrada_id = ?",
            (entry,),
        ).fetchone()
        filed = self.db.execute(
            "SELECT estado, processo_id FROM entrada WHERE id = ?",
            (entry,),
        ).fetchone()
        self.assertEqual(draft["estado"], "aguardando")
        self.assertEqual(draft["texto"], "Posso protocolar o inventário.")
        self.assertEqual(filed["estado"], "arquivada")
        self.assertIsNone(filed["processo_id"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM envio").fetchone()[0], 0)

        with patch("flow.llm.post_chat", side_effect=RuntimeError("modelo caiu")):
            self.assertTrue(self.controller.indicatePending(failed, rogerio, 0, "", "", True))
            _settle(self.controller)
        self.assertEqual(
            self.db.execute("SELECT estado FROM entrada WHERE id = ?", (failed,)).fetchone()["estado"],
            "arquivada",
        )
        self.assertIsNone(
            self.db.execute("SELECT 1 FROM rascunho WHERE entrada_id = ?", (failed,)).fetchone()
        )
        self.assertIn("modelo caiu", read_notice(self.data))


def _pending_after(connection, client_id: int) -> int:
    contact = _contact(connection, client_id, "+5511987000000")
    entry = _pending(connection, contact, "outro cliente")
    connection.commit()
    return entry
