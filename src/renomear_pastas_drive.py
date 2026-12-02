from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

from drive_auth import criar_drive_service
from ml_token_manager import obter_token_valido


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "drive_config.json"
RESUMO_LOTE_PATH = BASE_DIR.parent / "resumo_lote.json"
STATE_PATH = BASE_DIR / "drive_processados.json"
API_BASE = "https://api.mercadolibre.com"


def carregar_json(caminho: Path) -> dict[str, Any]:
    if not caminho.is_file():
        raise FileNotFoundError(f"Arquivo não encontrado: {caminho}")
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    if not isinstance(dados, dict):
        raise RuntimeError(f"JSON inválido: {caminho}")
    return dados


def criar_drive():
    config = carregar_json(CONFIG_PATH)
    return criar_drive_service(config=config)


def limpar_nome(valor: str, limite: int = 180) -> str:
    nome = re.sub(r"[\r\n\t]+", " ", str(valor or ""))
    nome = re.sub(r"\s+", " ", nome).strip()
    return nome[:limite].strip()


def consultar_item_ml(item_id: str, token: str) -> dict[str, Any]:
    resposta = requests.get(
        f"{API_BASE}/items/{item_id}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
        params={"include_attributes": "all"},
        timeout=30,
    )
    if resposta.status_code != 200:
        raise RuntimeError(
            f"Mercado Livre HTTP {resposta.status_code}: {resposta.text[:400]}"
        )
    dados = resposta.json()
    if not isinstance(dados, dict):
        raise RuntimeError("Resposta inválida do Mercado Livre.")
    return dados


def extrair_sku(item: dict[str, Any]) -> str:
    for chave in ("seller_sku", "seller_custom_field"):
        valor = str(item.get(chave) or "").strip()
        if valor:
            return valor

    for atributo in item.get("attributes") or []:
        if not isinstance(atributo, dict):
            continue
        if str(atributo.get("id") or "").strip().upper() == "SELLER_SKU":
            valor = str(
                atributo.get("value_name")
                or atributo.get("value_id")
                or ""
            ).strip()
            if valor:
                return valor

    for variacao in item.get("variations") or []:
        if not isinstance(variacao, dict):
            continue

        valor = str(variacao.get("seller_custom_field") or "").strip()
        if valor:
            return valor

        for atributo in variacao.get("attributes") or []:
            if not isinstance(atributo, dict):
                continue
            if str(atributo.get("id") or "").strip().upper() == "SELLER_SKU":
                valor = str(
                    atributo.get("value_name")
                    or atributo.get("value_id")
                    or ""
                ).strip()
                if valor:
                    return valor

    return ""


def montar_nome_final(titulo: str, sku: str) -> str:
    titulo = limpar_nome(titulo, 150)
    sku = limpar_nome(sku, 25)
    if not titulo or not sku:
        return ""
    return limpar_nome(f"{titulo} - {sku}", 180)


def main() -> None:
    resumo = carregar_json(RESUMO_LOTE_PATH)

    if not resumo.get("concluido"):
        raise RuntimeError(
            "O lote ainda não está marcado como concluído. "
            "Nenhuma pasta será renomeada."
        )

    resultados = resumo.get("resultados", [])
    if not isinstance(resultados, list):
        raise RuntimeError("resumo_lote.json não possui resultados válidos.")

    estado = {"pastas": {}}
    if STATE_PATH.is_file():
        try:
            carregado = carregar_json(STATE_PATH)
            if isinstance(carregado.get("pastas"), dict):
                estado = carregado
        except Exception:
            pass

    candidatos: list[dict[str, str]] = []

    for item in resultados:
        if not isinstance(item, dict):
            continue

        status = str(item.get("status") or "").strip()
        if status not in {"PUBLICADO", "JA_PUBLICADA"}:
            continue

        pasta_id = str(item.get("drive_folder_id") or "").strip()
        registro = (
            estado.get("pastas", {}).get(pasta_id, {})
            if pasta_id
            else {}
        )
        if not isinstance(registro, dict):
            registro = {}

        item_id = str(
            item.get("item_id")
            or registro.get("item_id")
            or ""
        ).strip()

        if pasta_id and item_id:
            candidatos.append(
                {
                    "drive_folder_id": pasta_id,
                    "item_id": item_id,
                }
            )

    if not candidatos:
        print("Nenhuma pasta publicada precisa ser verificada para renomeação.")
        return

    token = obter_token_valido(
        renovar_se_necessario=True,
        timeout=30,
    )
    drive = criar_drive()

    concluidos = []
    ignorados = []
    erros = []

    for candidato in candidatos:
        pasta_id = candidato["drive_folder_id"]
        item_id = candidato["item_id"]

        try:
            item_ml = consultar_item_ml(item_id, token)
            titulo_real = limpar_nome(str(item_ml.get("title") or ""))
            sku_real = extrair_sku(item_ml)

            if not titulo_real:
                ignorados.append(
                    {
                        "drive_folder_id": pasta_id,
                        "item_id": item_id,
                        "motivo": "anúncio sem título retornado pelo Mercado Livre",
                    }
                )
                continue

            if not sku_real:
                ignorados.append(
                    {
                        "drive_folder_id": pasta_id,
                        "item_id": item_id,
                        "motivo": "anúncio ainda não possui SKU no Mercado Livre",
                    }
                )
                continue

            novo_nome = montar_nome_final(titulo_real, sku_real)
            if not novo_nome:
                ignorados.append(
                    {
                        "drive_folder_id": pasta_id,
                        "item_id": item_id,
                        "motivo": "não foi possível montar título + SKU",
                    }
                )
                continue

            atual = (
                drive.files()
                .get(
                    fileId=pasta_id,
                    fields="id,name,mimeType,capabilities(canRename)",
                    supportsAllDrives=True,
                )
                .execute()
            )

            nome_antigo = str(atual.get("name") or "")
            capabilities = atual.get("capabilities") or {}

            if capabilities.get("canRename") is False:
                raise RuntimeError(
                    "a conta não tem permissão para renomear esta pasta"
                )

            if nome_antigo == novo_nome:
                concluidos.append(
                    {
                        "drive_folder_id": pasta_id,
                        "de": nome_antigo,
                        "para": novo_nome,
                        "status": "JA_RENOMEADA",
                        "sku": sku_real,
                    }
                )
                continue

            atualizado = (
                drive.files()
                .update(
                    fileId=pasta_id,
                    body={"name": novo_nome},
                    fields="id,name",
                    supportsAllDrives=True,
                )
                .execute()
            )

            concluidos.append(
                {
                    "drive_folder_id": pasta_id,
                    "de": nome_antigo,
                    "para": str(atualizado.get("name") or novo_nome),
                    "status": "RENOMEADA",
                    "sku": sku_real,
                }
            )

        except Exception as exc:
            erros.append(
                {
                    "drive_folder_id": pasta_id,
                    "item_id": item_id,
                    "status": "ERRO",
                    "erro": f"{type(exc).__name__}: {exc}",
                }
            )

    print("RENOMEAÇÃO DO LOTE")
    for item in concluidos:
        print(f'- {item["de"]} -> {item["para"]} [{item["status"]}]')
    for item in ignorados:
        print(
            f'- {item["item_id"]} [NÃO RENOMEADA: {item["motivo"]}]'
        )
    for item in erros:
        print(
            f'- {item["item_id"]} [ERRO: {item["erro"]}]'
        )

    print(
        f"Concluídas: {len(concluidos)} | "
        f"Sem SKU/título: {len(ignorados)} | "
        f"Erros: {len(erros)}"
    )

    if erros:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERRO AO RENOMEAR: {type(exc).__name__}: {exc}")
        raise SystemExit(1)
