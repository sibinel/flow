"""LLM na nuvem. O provedor vem de modelo.json: openai, grok ou claude.

O texto do cliente sai da máquina só nesta chamada, e só o pedaço da tarefa.
A classificação leva a mensagem, o nome, os contatos e a lista de processos.
O rascunho e a busca levam os trechos daquele cliente e a mensagem atual.
A chamada não envia, não cria cliente e não executa tool.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from flow.log import error, info
from flow.store import search_trechos_do_cliente, search_trechos_relevantes

CHAT_URL = "https://api.openai.com/v1/chat/completions"
MODEL = "gpt-4o-mini"
GROK_URL = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = "grok-4.7"
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = "claude-sonnet-5-5"
ANTHROPIC_VERSION = "2026-10-21"
CLAUDE_MAX_TOKENS = 1024
_PROVIDERS = frozenset({"openai", "grok", "claude"})

_SYSTEM = {
    "classificacao": (
        "Você vê só a mensagem, o nome, os contatos e a lista de processos. "
        "Não escolha um processo que o texto não cita. Não crie cliente. Não envie."
    ),
    "rascunho": (
        "Redija só com os trechos deste cliente e a mensagem atual. "
        "Não use outro cliente. Não envie."
    ),
    "busca": (
        "Responda só com os trechos deste cliente e a mensagem atual. "
        "Não use outro cliente. Não envie."
    ),
}


@dataclass(frozen=True)
class ModelSettings:
    api_key: str
    provider: str


def load_model_settings(data_dir: Path) -> ModelSettings:
    """Chave e provedor no arquivo local. Sem provedor, fica a OpenAI."""
    path = Path(data_dir) / "modelo.json"
    if not path.is_file():
        return ModelSettings("", "openai")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return ModelSettings("", "openai")
    if not isinstance(data, dict):
        return ModelSettings("", "openai")
    key = data.get("api_key")
    api_key = key.strip() if isinstance(key, str) else ""
    raw = data.get("provider")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return ModelSettings(api_key, "openai")
    if not isinstance(raw, str):
        return ModelSettings(api_key, "")
    return ModelSettings(api_key, raw.strip().casefold())


def load_model_key(data_dir: Path) -> str:
    """Chave no arquivo local. Sem o arquivo, a chamada não sai."""
    return load_model_settings(data_dir).api_key


def configured_model(connection: sqlite3.Connection, data_dir: Path, transport=None) -> CloudLLM:
    """O modelo que o arquivo pede. A janela não escolhe o provedor."""
    settings = load_model_settings(data_dir)
    return CloudLLM(
        connection,
        transport=transport,
        api_key=settings.api_key,
        provider=settings.provider,
    )


class CloudLLM:
    def __init__(
        self,
        connection: sqlite3.Connection,
        transport=None,
        api_key: str = "",
        provider: str = "openai",
    ) -> None:
        self._db = connection
        self._transport = transport or post_chat
        self._api_key = api_key
        self._provider = str(provider or "openai").strip().casefold()

    def tool_names(self) -> tuple[str, ...]:
        return ()

    def complete(
        self,
        task: str,
        *,
        entry_id: int = 0,
        client_id: int = 0,
        message: str = "",
        query: str = "",
    ) -> str:
        if task not in _SYSTEM:
            raise ValueError("tarefa desconhecida")
        provider = self._provider
        if not self._api_key:
            error(f"modelo {provider} {task} falhou: chave do modelo ausente")
            raise RuntimeError("chave do modelo ausente")
        if provider not in _PROVIDERS:
            error(f"modelo {provider} {task} falhou: provedor do modelo desconhecido")
            raise RuntimeError("provedor do modelo desconhecido")
        info(f"modelo {provider} {task}")
        try:
            piece = _piece(self._db, task, entry_id, client_id, message, query)
            if provider == "claude":
                response = self._transport(
                    CLAUDE_URL,
                    _claude_body(task, piece),
                    _claude_headers(self._api_key),
                )
                text = _claude_text(response)
            else:
                url = GROK_URL if provider == "grok" else CHAT_URL
                model = GROK_MODEL if provider == "grok" else MODEL
                response = self._transport(
                    url, _chat_body(model, task, piece), _headers(self._api_key)
                )
                text = _text(response)
        except Exception as exc:
            error(f"modelo {provider} {task} falhou: {exc}")
            raise
        info(f"modelo {provider} {task} ok")
        return text


def post_chat(url: str, body: dict, headers: dict) -> dict:
    """POST no padrão chat completions. Falha de rede sobe; não envia mensagem."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError):
        raise


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _chat_body(model: str, task: str, piece: dict) -> dict:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM[task]},
            {"role": "user", "content": json.dumps(piece, ensure_ascii=False)},
        ],
    }


def _claude_headers(api_key: str) -> dict[str, str]:
    return {
        "content-type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
    }


def _claude_body(task: str, piece: dict) -> dict:
    return {
        "model": CLAUDE_MODEL,
        "max_tokens": CLAUDE_MAX_TOKENS,
        "system": _SYSTEM[task],
        "messages": [
            {"role": "user", "content": json.dumps(piece, ensure_ascii=False)},
        ],
    }


def _claude_text(payload: dict) -> str:
    parts: list[str] = []
    for block in payload.get("content") or []:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    if not parts:
        raise RuntimeError("o modelo não devolveu texto")
    return "".join(parts)


def _piece(
    connection: sqlite3.Connection,
    task: str,
    entry_id: int,
    client_id: int,
    message: str,
    query: str,
) -> dict:
    if task == "classificacao":
        return _classification(connection, entry_id)
    return _draft(connection, task, client_id, message, query)


def _classification(connection: sqlite3.Connection, entry_id: int) -> dict:
    entry = connection.execute(
        "SELECT texto, contato_id FROM entrada WHERE id = ?",
        (entry_id,),
    ).fetchone()
    if entry is None:
        raise ValueError("entrada não existe")
    contact = connection.execute(
        "SELECT cliente_id FROM contato WHERE id = ?",
        (entry["contato_id"],),
    ).fetchone()
    if contact is None:
        raise ValueError("contato não existe")
    client = connection.execute(
        "SELECT nome FROM cliente WHERE id = ?",
        (contact["cliente_id"],),
    ).fetchone()
    if client is None:
        raise ValueError("cliente não existe")
    owner = contact["cliente_id"]
    contacts = [
        {"tipo": row["tipo"], "valor": row["valor"]}
        for row in connection.execute(
            "SELECT tipo, valor FROM contato WHERE cliente_id = ? ORDER BY id",
            (owner,),
        )
    ]
    processes = [
        {"número": row["número"], "título": row["título"]}
        for row in connection.execute(
            'SELECT "número", "título" FROM processo WHERE cliente_id = ? ORDER BY id',
            (owner,),
        )
    ]
    return {
        "tarefa": "classificacao",
        "mensagem": entry["texto"],
        "nome": client["nome"],
        "contatos": contacts,
        "processos": processes,
    }


def _draft(
    connection: sqlite3.Connection,
    task: str,
    client_id: int,
    message: str,
    query: str,
) -> dict:
    if task == "rascunho":
        # O rascunho busca por qualquer palavra; a busca por tema exige todas.
        rows = search_trechos_relevantes(connection, client_id, query)
    else:
        rows = search_trechos_do_cliente(connection, client_id, query)
    current = (message or "").strip()
    return {
        "tarefa": task,
        "mensagem": message,
        # A mensagem atual já vai em "mensagem"; o trecho dela não se repete.
        "trechos": [row["texto"] for row in rows if row["texto"].strip() != current],
    }


def _text(payload: dict) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("resposta vazia do modelo")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content:
        raise RuntimeError("o modelo não devolveu texto")
    return content
