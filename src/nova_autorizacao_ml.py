from __future__ import annotations

import base64
import getpass
import hashlib
import json
import secrets
import string
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

import requests

CLIENT_ID = "5929981842070806"
REDIRECT_URI = "https://eatery-caddy-synopses.ngrok-free.dev/callback"
AUTH_URL = "https://auth.mercadolivre.com.br/authorization"
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")


def gerar_code_verifier(tamanho: int = 64) -> str:
    alfabeto = string.ascii_letters + string.digits + "-._~"
    return "".join(secrets.choice(alfabeto) for _ in range(tamanho))


def gerar_code_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def main() -> None:
    print("=" * 68)
    print("NOVA AUTORIZAÇÃO DO MERCADO LIVRE COM PKCE")
    print("=" * 68)

    client_secret = getpass.getpass(
        "Cole a Chave Secreta atual e pressione Enter "
        "(ela não aparecerá na tela): "
    ).strip()

    if not client_secret:
        raise RuntimeError("A Chave Secreta não foi informada.")

    code_verifier = gerar_code_verifier()
    code_challenge = gerar_code_challenge(code_verifier)
    state = secrets.token_urlsafe(24)

    parametros = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }

    url = AUTH_URL + "?" + urlencode(parametros)

    print()
    print("Abrindo a autorização do Mercado Livre no navegador...")
    print()
    print("Se o navegador não abrir, copie esta URL:")
    print(url)
    print()

    try:
        webbrowser.open(url)
    except Exception:
        pass

    codigo = input(
        "Depois de autorizar, cole SOMENTE o valor depois de code= "
        "e pressione Enter: "
    ).strip()

    if not codigo:
        raise RuntimeError("O código de autorização não foi informado.")

    resposta = requests.post(
        TOKEN_URL,
        headers={
            "accept": "application/json",
            "content-type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "client_secret": client_secret,
            "code": codigo,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": code_verifier,
        },
        timeout=60,
    )

    if resposta.status_code != 200:
        raise RuntimeError(
            f"Mercado Livre respondeu HTTP {resposta.status_code}: "
            f"{resposta.text}"
        )

    dados = resposta.json()

    if not dados.get("access_token"):
        raise RuntimeError("O Mercado Livre não retornou access_token.")

    TOKEN_PATH.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print()
    print("AUTORIZAÇÃO CONCLUÍDA COM SUCESSO.")
    print(f"Tokens salvos em: {TOKEN_PATH}")
    print("Você já pode voltar ao fluxo de publicação.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print()
        print("ERRO AO AUTORIZAR O MERCADO LIVRE")
        print(f"{type(exc).__name__}: {exc}")