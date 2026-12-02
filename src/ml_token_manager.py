from __future__ import annotations

import ctypes
import json
import os
import shutil
import tempfile
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

CLIENT_ID = "5929981842070806"
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
USER_URL = "https://api.mercadolibre.com/users/me"
TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")
SECRET_PATH = Path(r"C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\ml_client_secret.bin")

class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]

crypt32 = ctypes.windll.crypt32
kernel32 = ctypes.windll.kernel32

def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return DATA_BLOB(
        len(data),
        ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
    ), buffer

def desproteger(data: bytes) -> bytes:
    entrada, _buffer = _blob(data)
    saida = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(entrada),
        None, None, None, None, 0,
        ctypes.byref(saida),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        kernel32.LocalFree(saida.pbData)

def carregar_client_secret() -> str:
    env = os.environ.get("ML_CLIENT_SECRET", "").strip()
    if env:
        return env
    if not SECRET_PATH.is_file():
        raise RuntimeError(
            "Chave Secreta automática não configurada. "
            "Execute configurar_segredo_ml.py uma única vez."
        )
    segredo = desproteger(SECRET_PATH.read_bytes()).decode("utf-8").strip()
    if not segredo:
        raise RuntimeError("Chave Secreta protegida está vazia.")
    return segredo

def carregar_tokens() -> dict[str, Any]:
    if not TOKEN_PATH.is_file():
        raise RuntimeError(f"Arquivo não encontrado: {TOKEN_PATH}")
    dados = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    if not isinstance(dados, dict):
        raise RuntimeError("ml_tokens.json inválido.")
    return dados

def salvar_tokens(novos: dict[str, Any], antigos: dict[str, Any]) -> None:
    combinado = dict(antigos)
    combinado.update(novos)
    if not combinado.get("access_token"):
        raise RuntimeError("Novo access_token ausente.")
    if not combinado.get("refresh_token"):
        raise RuntimeError("Novo refresh_token ausente.")

    combinado["_atualizado_em"] = datetime.now(timezone.utc).isoformat()

    if TOKEN_PATH.exists():
        backup = TOKEN_PATH.with_name(
            "ml_tokens_backup_" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
        )
        shutil.copy2(TOKEN_PATH, backup)

    fd, temp = tempfile.mkstemp(
        prefix="ml_tokens_",
        suffix=".tmp",
        dir=str(TOKEN_PATH.parent),
        text=True,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            json.dump(combinado, arquivo, ensure_ascii=False, indent=2)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temp, TOKEN_PATH)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def validar(access_token: str, timeout: int = 30) -> tuple[bool, int]:
    r = requests.get(
        USER_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
        timeout=timeout,
    )
    return r.status_code == 200, r.status_code

def renovar_access_token(
    tokens_atuais: dict[str, Any] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    tokens = tokens_atuais or carregar_tokens()
    refresh_token = str(tokens.get("refresh_token") or "").strip()
    if not refresh_token:
        raise RuntimeError(
            "Refresh token ausente. É necessária nova autorização manual."
        )

    resposta = requests.post(
        TOKEN_URL,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "client_secret": carregar_client_secret(),
            "refresh_token": refresh_token,
        },
        timeout=timeout,
    )

    if resposta.status_code != 200:
        raise RuntimeError(
            f"Falha ao renovar token. HTTP {resposta.status_code}: {resposta.text}"
        )

    novos = resposta.json()
    if not novos.get("access_token"):
        raise RuntimeError("Mercado Livre não retornou novo access_token.")

    salvar_tokens(novos, tokens)
    return carregar_tokens()

def obter_token_valido(
    renovar_se_necessario: bool = True,
    timeout: int = 30,
) -> str:
    tokens = carregar_tokens()
    access_token = str(tokens.get("access_token") or "").strip()

    if access_token:
        ok, status = validar(access_token, timeout)
        if ok:
            return access_token
        if status != 401:
            raise RuntimeError(
                f"Falha ao validar token do Mercado Livre. HTTP {status}."
            )

    if not renovar_se_necessario:
        raise RuntimeError("Access token expirado ou inválido.")

    tokens = renovar_access_token(tokens, timeout)
    access_token = str(tokens.get("access_token") or "").strip()

    ok, status = validar(access_token, timeout)
    if not ok:
        raise RuntimeError(
            f"Token renovado, mas validação final falhou. HTTP {status}."
        )

    return access_token

if __name__ == "__main__":
    try:
        obter_token_valido()
        print("TOKEN VÁLIDO.")
        print("RENOVAÇÃO AUTOMÁTICA FUNCIONANDO.")
    except Exception as exc:
        print("ERRO NO TOKEN DO MERCADO LIVRE")
        print(f"{type(exc).__name__}: {exc}")
        raise SystemExit(1)