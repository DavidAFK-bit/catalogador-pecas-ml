from __future__ import annotations

"""Bloqueia criacao de anuncios fora do worker unico autorizado.

O token de execucao e local/efemero, nao e credencial do Mercado Livre.
O Python filho deve ter como pai o worker cujo PID esta no lock.
"""

import json
import os
import secrets
from pathlib import Path

CHAVE_TOKEN = "CATALOGADOR_EXECUTOR_TOKEN"
LOCK_PATH = Path(__file__).resolve().parent.parent / "estado_lotes" / "lote_ativo.json"


def validar_execucao_autorizada() -> None:
    recebido = os.environ.get(CHAVE_TOKEN, "")
    if len(recebido) < 32:
        raise RuntimeError(
            "PUBLICACAO_BLOQUEADA: use apenas executar_lote_silencioso.py "
            "com SKU; o publicador direto nao pode criar anuncios."
        )
    try:
        registro = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        token = registro.get("worker_token", "")
        pid = int(registro.get("pid") or 0)
        status = registro.get("status")
        valido = (
            isinstance(token, str)
            and len(token) >= 32
            and secrets.compare_digest(recebido, token)
            and pid > 0
            and pid == os.getppid()
            and status == "EM_EXECUCAO"
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        valido = False
    if not valido:
        raise RuntimeError(
            "PUBLICACAO_BLOQUEADA: nao existe worker autorizado como "
            "processo pai, ou o lote foi encerrado. Nenhum anuncio foi criado."
        )
