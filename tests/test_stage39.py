"""Etapa 39: o ciclo do dia é uma faixa de horários."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flow.cycle import CycleConfig, DayCycle, load_config, save_config
from flow.store import open_database


def _at(hour: int, minute: int = 0):
    from datetime import datetime

    return datetime(2026, 11, 23, hour, minute)


class RangeScheduleTest(unittest.TestCase):
    def test_hourly_range_includes_the_end(self) -> None:
        config = CycleConfig(start="08:00", end="20:00", interval_minutes=60)
        self.assertEqual(config.slots()[0], "08:00")
        self.assertEqual(config.slots()[-1], "20:00")
        self.assertEqual(len(config.slots()), 13)

    def test_end_off_the_step_stays_out(self) -> None:
        config = CycleConfig(start="08:00", end="18:00", interval_minutes=90)
        self.assertEqual(
            config.slots(),
            ("08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00"),
        )

    def test_same_start_and_end_is_one_slot(self) -> None:
        self.assertEqual(
            CycleConfig(start="08:00", end="08:00", interval_minutes=60).slots(),
            ("08:00",),
        )

    def test_interval_wider_than_the_range_keeps_the_start(self) -> None:
        self.assertEqual(
            CycleConfig(start="08:00", end="09:00", interval_minutes=120).slots(),
            ("08:00",),
        )

    def test_end_before_start_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CycleConfig(start="18:00", end="08:00", interval_minutes=60)

    def test_interval_below_one_minute_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CycleConfig(start="08:00", end="18:00", interval_minutes=0)


class ScheduleFileTest(unittest.TestCase):
    def test_missing_file_is_the_morning_range(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            config = load_config(root)
            self.assertEqual(config.slots(), ("08:00",))
            db = open_database(root)
            DayCycle(db, root)
            db.close()
            saved = json.loads((root / "ciclo.json").read_text(encoding="utf-8"))
        self.assertEqual(
            saved,
            {"horaInicio": "08:00", "horaFim": "08:00", "intervaloEmMinutos": 60},
        )

    def test_old_file_keeps_its_shape(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "ciclo.json").write_text(
                json.dumps(
                    {"quantidade": 2, "horarios": ["14:00", "08:00"], "ultimo": "2026-11-22T08:00:00"},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            config = load_config(root)
            self.assertEqual(config.slots(), ("08:00", "14:00"))
            save_config(root, config)
            saved = json.loads((root / "ciclo.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["quantidade"], 2)
        self.assertEqual(saved["horarios"], ["14:00", "08:00"])
        self.assertEqual(saved["ultimo"], "2026-11-22T08:00:00")
        self.assertNotIn("horaInicio", saved)

    def test_new_fields_win_when_both_shapes_are_present(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "ciclo.json").write_text(
                json.dumps(
                    {
                        "quantidade": 1,
                        "horarios": ["07:00"],
                        "horaInicio": "09:00",
                        "horaFim": "11:00",
                        "intervaloEmMinutos": 60,
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(load_config(root).slots(), ("09:00", "10:00", "11:00"))

    def test_range_runs_each_open_slot_once(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "ciclo.json").write_text(
                json.dumps(
                    {"horaInicio": "08:00", "horaFim": "10:00", "intervaloEmMinutos": 60}
                ),
                encoding="utf-8",
            )
            db = open_database(root)
            ran = [
                DayCycle(db, root).run(moment).ran
                for moment in (_at(8, 30), _at(9, 0), _at(9, 30), _at(10, 30), _at(11, 0))
            ]
            db.close()
        self.assertEqual(ran, [True, True, False, True, False])
