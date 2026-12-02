import json
from pathlib import Path

import requests

BASE_DIR = Path(r"C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src")
TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")
STATE_PATH = BASE_DIR / "drive_processados.json"
API_BASE = "https://api.mercadolibre.com"


def carregar_token():
    if not TOKEN_PATH.exists():
        raise FileNotFoundError(f"Token não encontrado: {TOKEN_PATH}")

    dados = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    token = str(dados.get("access_token") or "").strip()

    if not token:
        raise RuntimeError("access_token não encontrado em ml_tokens.json.")

    return token


def carregar_itens_publicados():
    if not STATE_PATH.exists():
        raise FileNotFoundError(f"Histórico não encontrado: {STATE_PATH}")

    dados = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    pastas = dados.get("pastas") or {}

    resultados = []

    for folder_id, registro in pastas.items():
        if not isinstance(registro, dict):
            continue

        if registro.get("status") != "PUBLICADO":
            continue

        item_id = str(registro.get("item_id") or "").strip()
        if not item_id:
            continue

        resultados.append({
            "folder_id": folder_id,
            "nome_pasta": str(registro.get("nome") or "").strip(),
            "item_id": item_id,
        })

    return resultados


def extrair_sku(item):
    candidatos = []

    for chave in ("seller_sku", "seller_custom_field"):
        valor = item.get(chave)
        if valor not in (None, ""):
            candidatos.append((chave, str(valor).strip()))

    for atributo in item.get("attributes") or []:
        if not isinstance(atributo, dict):
            continue
        if str(atributo.get("id") or "").upper() == "SELLER_SKU":
            valor = atributo.get("value_name")
            if valor in (None, ""):
                valor = atributo.get("value_id")
            if valor not in (None, ""):
                candidatos.append(("attributes.SELLER_SKU", str(valor).strip()))

    for indice, variacao in enumerate(item.get("variations") or [], start=1):
        if not isinstance(variacao, dict):
            continue

        valor = variacao.get("seller_custom_field")
        if valor not in (None, ""):
            candidatos.append(
                (f"variations[{indice}].seller_custom_field", str(valor).strip())
            )

        for atributo in variacao.get("attributes") or []:
            if not isinstance(atributo, dict):
                continue
            if str(atributo.get("id") or "").upper() == "SELLER_SKU":
                valor = atributo.get("value_name")
                if valor in (None, ""):
                    valor = atributo.get("value_id")
                if valor not in (None, ""):
                    candidatos.append(
                        (
                            f"variations[{indice}].attributes.SELLER_SKU",
                            str(valor).strip(),
                        )
                    )

    vistos = set()
    unicos = []
    for origem, valor in candidatos:
        chave = (origem, valor)
        if chave not in vistos:
            vistos.add(chave)
            unicos.append((origem, valor))

    return unicos


def consultar_item(item_id, token):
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
            f"HTTP {resposta.status_code}: {resposta.text[:500]}"
        )

    return resposta.json()


def main():
    token = carregar_token()
    itens = carregar_itens_publicados()

    if not itens:
        print("Nenhum item PUBLICADO com item_id foi encontrado em drive_processados.json.")
        return

    print("=" * 78)
    print("TESTE - TÍTULO E SKU REAIS DO MERCADO LIVRE")
    print("=" * 78)
    print(f"Itens encontrados no histórico: {len(itens)}")
    print()

    for registro in itens:
        item_id = registro["item_id"]

        print("-" * 78)
        print(f"PASTA ATUAL: {registro['nome_pasta']}")
        print(f"ITEM: {item_id}")

        try:
            item = consultar_item(item_id, token)

            titulo = str(item.get("title") or "").strip()
            skus = extrair_sku(item)

            print(f"TÍTULO REAL: {titulo or '[SEM TÍTULO]'}")

            if skus:
                for origem, sku in skus:
                    print(f"SKU: {sku}")
                    print(f"ORIGEM DO SKU: {origem}")
            else:
                print("SKU: [NÃO ENCONTRADO NO ANÚNCIO]")

            print(f"STATUS ML: {item.get('status')}")
        except Exception as erro:
            print(f"ERRO: {erro}")

        print()

    print("=" * 78)
    print("TESTE FINALIZADO - NENHUMA PASTA FOI RENOMEADA")
    print("=" * 78)


if __name__ == "__main__":
    main()