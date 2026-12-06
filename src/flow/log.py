"""Log do dia, ao lado do banco.

Antes de configure_log, nada é gravado. A linha traz a hora local, o nível e a frase.
Não entra texto de mensagem, chave nem token.
"""

from __future__ import annotations

import re
import threading
from datetime import date, datetime
from pathlib import Path

RETENTION_DAYS = 14
_NAME = re.compile(r"^flow-(\d{4}-\d{2}-\d{2})\.log$")
_gate = threading.Lock()
_current: _Daily | None = None


def configure_log(
    data_dir: Path,
    *,
    clock=None,
    retention_days: int = RETENTION_DAYS,
) -> bool:
    """Abre a pasta logs e esquece os arquivos com mais de 14 dias."""
    daily = _Daily(Path(data_dir) / "logs", clock or _local_now, retention_days)
    try:
        daily.prepare()
    except OSError:
        daily.close()
        return False
    with _gate:
        global _current
        previous = _current
        _current = daily
    if previous is not None:
        previous.close()
    return True


def reset_log() -> None:
    """Fecha o arquivo. Usado para isolar um teste do outro."""
    with _gate:
        global _current
        previous = _current
        _current = None
    if previous is not None:
        previous.close()


def info(message: str) -> None:
    _emit("INFO", message)


def warn(message: str) -> None:
    _emit("WARN", message)


def error(message: str) -> None:
    _emit("ERROR", message)


def _emit(level: str, message: str) -> None:
    with _gate:
        daily = _current
    if daily is None:
        return
    try:
        daily.write(level, message)
    except OSError:
        return


def _local_now() -> datetime:
    return datetime.now().astimezone()


class _Daily:
    def __init__(self, folder: Path, clock, retention_days: int) -> None:
        self._dir = folder
        self._clock = clock
        self._retention = retention_days
        self._lock = threading.Lock()
        self._day: date | None = None
        self._file = None

    def prepare(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        self.prune(self._today())

    def write(self, level: str, message: str) -> None:
        text = " ".join(str(message).split())
        if not text:
            return
        with self._lock:
            now = self._clock()
            day = now.date()
            if self._file is None or self._day != day:
                self._open(day)
                self.prune(day)
            stamp = now.strftime("%Y-%m-%d %H:%M:%S")
            assert self._file is not None
            self._file.write(f"{stamp} {level} {text}\n")
            self._file.flush()

    def prune(self, today: date) -> None:
        if not self._dir.is_dir():
            return
        for path in self._dir.glob("flow-*.log"):
            match = _NAME.match(path.name)
            if match is None:
                continue
            try:
                day = date.fromisoformat(match.group(1))
            except ValueError:
                continue
            if (today - day).days > self._retention:
                path.unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None
                self._day = None

    def _open(self, day: date) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        self._dir.mkdir(parents=True, exist_ok=True)
        self._file = (self._dir / f"flow-{day.isoformat()}.log").open("a", encoding="utf-8")
        self._day = day

    def _today(self) -> date:
        return self._clock().date()
