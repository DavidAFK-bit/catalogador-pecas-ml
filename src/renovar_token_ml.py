from __future__ import annotations

import getpass
import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
USER_URL = "https://api.mercadolibre.com/users/me"


def ler_json(caminho: Path) -> dict[str, Any]:
    with caminho.open("r", encoding="utf-8") as arquivo:
        dados = json.load(arquivo)

    if not isinstance(dados, dict):
        raise ValueError("O arquivo de tokens não contém um objeto JSON.")

    return dados


def requisicao_json(
    url: str,
    *,
    dados: dict[str, str] | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    corpo = None
    headers = {
        "Accept": "application/json",
        "User-Agent": "catalogador-pecas-ml/1.0",
    }

    if dados is not None:
        corpo = urllib.parse.urlencode(dados).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    if token:
        headers["Authorization"] = f"Bearer {token}"

    requisicao = urllib.request.Request(
        url,
        data=corpo,
        headers=headers,
        method="POST" if dados is not None else "GET",
    )

    try:
        with urllib.request.urlopen(requisicao, timeout=30) as resposta:
            texto = resposta.read().decode("utf-8")
            return json.loads(texto)

    except urllib.error.HTTPError as erro:
        corpo_erro = erro.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Mercado Livre respondeu HTTP {erro.code}: {corpo_erro}"
        ) from erro

    except urllib.error.URLError as erro:
        raise RuntimeError(
            f"Falha de conexão com o Mercado Livre: {erro.reason}"
        ) from erro


def main() -> None:
    print("=" * 60)
    print("RENOVAÇÃO DO TOKEN DO MERCADO LIVRE")
    print("=" * 60)

    if not TOKEN_PATH.is_file():
        raise FileNotFoundError(
            f"Arquivo de tokens não encontrado: {TOKEN_PATH}"
        )

    tokens_atuais = ler_json(TOKEN_PATH)
    refresh_token = tokens_atuais.get("refresh_token")

    if not refresh_token:
        raise ValueError(
            "O arquivo ml_tokens.json não possui refresh_token."
        )

    client_id = input("Cole o Client ID e pressione Enter: ").strip()
    client_secret = getpass.getpass(
        "Cole a nova Chave Secreta e pressione Enter "
        "(ela não aparecerá na tela): "
    ).strip()

    if not client_id:
        raise ValueError("O Client ID não pode ficar vazio.")

    if not client_secret:
        raise ValueError("A Chave Secreta não pode ficar vazia.")

    print("\nRenovando token...")

    novos_tokens = requisicao_json(
        TOKEN_URL,
        dados={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": str(refresh_token),
        },
    )

    if not novos_tokens.get("access_token"):
        raise RuntimeError(
            "A resposta não contém um novo access_token."
        )

    if not novos_tokens.get("refresh_token"):
        raise RuntimeError(
            "A resposta não contém um novo refresh_token."
        )

    carimbo = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = TOKEN_PATH.with_name(
        f"ml_tokens_backup_{carimbo}.json"
    )

    shutil.copy2(TOKEN_PATH, backup)

    TOKEN_PATH.write_text(
        json.dumps(
            novos_tokens,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("Novo token salvo.")
    print(f"Backup criado: {backup}")
    print("Validando o novo acesso...")

    usuario = requisicao_json(
        USER_URL,
        token=str(novos_tokens["access_token"]),
    )

    print("\nTOKEN RENOVADO COM SUCESSO")
    print(f"Usuário validado: {usuario.get('id')}")
    print(f"Apelido: {usuario.get('nickname', 'não informado')}")
    print(f"Validade informada: {novos_tokens.get('expires_in')} segundos")
    print("\nNão compartilhe o arquivo ml_tokens.json nem a Chave Secreta.")


if __name__ == "__main__":
    try:
        main()
    except Exception as erro:
        print("\nERRO AO RENOVAR O TOKEN")
        print(f"{type(erro).__name__}: {erro}")
        raise SystemExit(1)
