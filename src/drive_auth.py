from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.oauth2 import service_account
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


BASE_DIR = Path(__file__).resolve().parent

CONFIG_PATH = BASE_DIR / "drive_config.json"
OAUTH_TOKEN_PATH = BASE_DIR / "drive_oauth_token.json"

DRIVE_SCOPES = [
    # Ler/baixar as fotos.
    "https://www.googleapis.com/auth/drive.readonly",
    # Alterar somente metadados, como o nome das pastas.
    "https://www.googleapis.com/auth/drive.metadata",
    # Criar pastas e arquivos.
    "https://www.googleapis.com/auth/drive.file",
]


def carregar_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}

    dados = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )

    if not isinstance(dados, dict):
        raise ValueError(
            "drive_config.json precisa conter um objeto JSON."
        )

    return dados


def salvar_config(config: dict[str, Any]) -> None:
    CONFIG_PATH.write_text(
        json.dumps(
            config,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def resolver_caminho(valor: str | None) -> Path | None:
    if not valor:
        return None

    caminho = Path(valor).expanduser()

    if not caminho.is_absolute():
        caminho = BASE_DIR / caminho

    return caminho.resolve()


def credenciais_oauth(
    oauth_client_file: str,
) -> Credentials:
    client_path = resolver_caminho(
        oauth_client_file
    )

    if client_path is None or not client_path.is_file():
        raise FileNotFoundError(
            "Arquivo OAuth Client não encontrado: "
            f"{client_path}"
        )

    credenciais: Credentials | None = None

    if OAUTH_TOKEN_PATH.is_file():
        try:
            credenciais = (
                Credentials.from_authorized_user_file(
                    str(OAUTH_TOKEN_PATH)
                )
            )
        except Exception:
            credenciais = None

    # Se o token antigo não tiver os novos escopos (por exemplo,
    # drive.metadata para renomear pastas), força uma nova autorização.
    if credenciais and not credenciais.has_scopes(DRIVE_SCOPES):
        credenciais = None

    if credenciais and credenciais.expired and credenciais.refresh_token:
        credenciais.refresh(
            Request()
        )

    if not credenciais or not credenciais.valid:
        fluxo = InstalledAppFlow.from_client_secrets_file(
            str(client_path),
            DRIVE_SCOPES,
        )

        credenciais = fluxo.run_local_server(
            port=0,
            prompt="consent",
            access_type="offline",
        )

    OAUTH_TOKEN_PATH.write_text(
        credenciais.to_json(),
        encoding="utf-8",
    )

    return credenciais


def credenciais_service_account(
    service_account_file: str,
):
    json_path = resolver_caminho(
        service_account_file
    )

    if json_path is None or not json_path.is_file():
        raise FileNotFoundError(
            "Arquivo da Service Account não encontrado: "
            f"{json_path}"
        )

    return (
        service_account.Credentials
        .from_service_account_file(
            str(json_path),
            scopes=DRIVE_SCOPES,
        )
    )


def criar_credenciais_drive(
    config: dict[str, Any] | None = None,
):
    config = config or carregar_config()

    auth_mode = str(
        config.get(
            "auth_mode",
            "auto",
        )
    ).strip().lower()

    oauth_file = config.get(
        "oauth_client_file"
    )

    service_file = config.get(
        "service_account_file"
    )

    if auth_mode == "oauth":
        if not oauth_file:
            raise RuntimeError(
                "auth_mode está como 'oauth', mas "
                "oauth_client_file não foi configurado."
            )

        return credenciais_oauth(
            str(oauth_file)
        )

    if auth_mode == "service_account":
        if not service_file:
            raise RuntimeError(
                "auth_mode está como 'service_account', mas "
                "service_account_file não foi configurado."
            )

        return credenciais_service_account(
            str(service_file)
        )

    if auth_mode != "auto":
        raise ValueError(
            "auth_mode inválido. Use: auto, oauth "
            "ou service_account."
        )

    erros: list[str] = []

    if oauth_file:
        try:
            return credenciais_oauth(
                str(oauth_file)
            )
        except Exception as erro:
            erros.append(
                f"OAuth: {type(erro).__name__}: {erro}"
            )

    if service_file:
        try:
            return credenciais_service_account(
                str(service_file)
            )
        except Exception as erro:
            erros.append(
                "Service Account: "
                f"{type(erro).__name__}: {erro}"
            )

    detalhes = (
        " | ".join(erros)
        if erros
        else "nenhuma credencial foi configurada"
    )

    raise RuntimeError(
        "Não foi possível autenticar no Google Drive "
        f"em modo auto: {detalhes}."
    )


def criar_drive_service(
    config: dict[str, Any] | None = None,
):
    credenciais = criar_credenciais_drive(
        config=config
    )

    return build(
        "drive",
        "v3",
        credentials=credenciais,
        cache_discovery=False,
    )