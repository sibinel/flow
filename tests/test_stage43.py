"""Etapa 43: log do dia em logs, com INFO, WARN e ERRO."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from flow.cycle import CycleConfig, DayCycle
from flow.llm import CloudLLM
from flow.log import configure_log, error, info, reset_log, warn
from flow.notice import publish_notice, read_notice
from flow.store import open_database


class DailyLogTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_log()
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.moment = datetime(2026, 12, 6, 23, 50, 0)
        self.db = open_database(self.data)

    def tearDown(self) -> None:
        self.db.close()
        reset_log()
        self.tmp.cleanup()

    def _clock(self) -> datetime:
        return self.moment

    def _open(self, retention_days: int = 14) -> None:
        self.assertTrue(
            configure_log(self.data, clock=self._clock, retention_days=retention_days)
        )

    def _text(self, day: str = "2026-12-06") -> str:
        return (self.data / "logs" / f"flow-{day}.log").read_text(encoding="utf-8")

    def test_without_configure_nothing_is_written(self) -> None:
        info("não grava")
        warn("não grava")
        error("não grava")
        self.assertFalse((self.data / "logs").exists())

    def test_levels_land_in_the_day_file(self) -> None:
        self._open()
        info("Flow aberto")
        warn("aviso amarelo")
        error("ciclo falhou: rede")
        lines = self._text().splitlines()
        self.assertEqual(
            lines,
            [
                "2026-12-06 23:50:00 INFO Flow aberto",
                "2026-12-06 23:50:00 WARN aviso amarelo",
                "2026-12-06 23:50:00 ERROR ciclo falhou: rede",
            ],
        )

    def test_notice_stays_on_screen_and_in_the_log(self) -> None:
        self._open()
        publish_notice(self.data, "linha um\nlinha dois")
        self.assertEqual(read_notice(self.data), "linha um\nlinha dois")
        self.assertIn("WARN linha um linha dois", self._text())

    def test_midnight_opens_the_next_file_and_drops_old_ones(self) -> None:
        folder = self.data / "logs"
        folder.mkdir()
        (folder / "flow-2026-11-21.log").write_text("velho\n", encoding="utf-8")
        (folder / "flow-2026-11-23.log").write_text("fica\n", encoding="utf-8")
        (folder / "notas.txt").write_text("fora do padrão\n", encoding="utf-8")
        self._open()
        self.assertFalse((folder / "flow-2026-11-21.log").exists())
        info("antes da meia-noite")
        self.moment = datetime(2026, 12, 7, 0, 0, 1)
        info("depois da meia-noite")
        self.assertIn("INFO antes da meia-noite", self._text())
        self.assertIn("INFO depois da meia-noite", self._text("2026-12-07"))
        self.assertEqual((folder / "flow-2026-11-23.log").read_text(encoding="utf-8"), "fica\n")
        self.assertEqual((folder / "notas.txt").read_text(encoding="utf-8"), "fora do padrão\n")

    def test_cycle_and_model_leave_the_message_and_the_key_out(self) -> None:
        self._open()
        secret = "texto secreto do cliente"
        key = "chave-secreta-xyz"
        DayCycle(self.db, self.data, CycleConfig()).run(datetime(2026, 12, 6, 8, 0))
        DayCycle(self.db, self.data, CycleConfig()).run(datetime(2026, 12, 6, 9, 0))

        def transport(url, body, headers):
            self.assertIn(secret, str(body))
            self.assertIn(key, str(headers))
            return {"choices": [{"message": {"content": "rascunho pronto"}}]}

        llm = CloudLLM(self.db, transport=transport, api_key=key, provider="grok")
        self.assertEqual(
            llm.complete("rascunho", client_id=1, message=secret, query=secret),
            "rascunho pronto",
        )
        text = self._text()
        self.assertEqual(text.count("ciclo iniciado"), 1)
        self.assertIn("INFO ciclo concluído: 0 rascunhos, 0 pendências, 0 envios", text)
        self.assertIn("INFO modelo grok rascunho", text)
        self.assertIn("INFO modelo grok rascunho ok", text)
        self.assertNotIn(secret, text)
        self.assertNotIn(key, text)
