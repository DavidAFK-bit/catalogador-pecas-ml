from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

from main import executar_pipeline


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Ponte entre o Hermes e o backend de catalogação de peças. "
            "Aceita uma pasta de imagens, uma pasta de resultado ou "
            "um arquivo anuncio.json já gerado."
        )
    )

    parser.add_argument(
        "caminho",
        type=Path,
        help=(
            "Pasta com imagens, pasta de resultado ou caminho "
            "para um arquivo anuncio.json."
        ),
    )

    parser.add_argument(
        "--desconto",
        type=float,
        default=14.0,
        help="Desconto percentual aplicado à mediana.",
    )

    parser.add_argument(
        "--minimo-amostra",
        type=int,
        default=3,
        help="Quantidade mínima de preços para precificação.",
    )

    parser.add_argument(
        "--sem-mercado-livre",
        action="store_true",
        help="Não consulta diretamente a API do Mercado Livre.",
    )

    return parser


def localizar_anuncio_existente(caminho: Path) -> Path | None:
    """
    Localiza um anuncio.json já processado.

    Retorna None quando o caminho parece ser apenas uma pasta de imagens.
    """

    caminho = caminho.expanduser().resolve()

    if caminho.is_file():
        if caminho.name.lower() == "anuncio.json":
            return caminho
        return None

    if not caminho.is_dir():
        return None

    anuncio_direto = caminho / "anuncio.json"
    if anuncio_direto.is_file():
        return anuncio_direto

    return None


def carregar_anuncio_existente(caminho_anuncio: Path) -> dict[str, Any]:
    """
    Carrega um anuncio.json sem executar novamente análise e pesquisa.
    """

    with caminho_anuncio.open("r", encoding="utf-8") as arquivo:
        anuncio = json.load(arquivo)

    bloco_anuncio = anuncio.get("anuncio", {})
    identificacao = anuncio.get("identificacao", {})
    validacao = anuncio.get("validacao", {})

    pronto_hermes = bool(
        anuncio.get("pronto_para_hermes", False)
    )
    pronto_publicacao = bool(
        anuncio.get("pronto_para_publicacao", False)
    )

    return {
        "codigo_saida": 0,
        "status": anuncio.get(
            "status_processamento",
            "RESULTADO_CARREGADO",
        ),
        "erro": None,
        "modo": "RESULTADO_EXISTENTE",
        "pasta_resultado": str(caminho_anuncio.parent),
        "arquivos": {
            "anuncio": str(caminho_anuncio),
        },
        "codigo_oem": identificacao.get("codigo_oem"),
        "nome_mercado": identificacao.get("nome_mercado"),
        "pontuacao": validacao.get("pontuacao", 0),
        "classificacao": validacao.get(
            "classificacao",
            "INSUFICIENTE",
        ),
        "preco_sugerido": bloco_anuncio.get("preco"),
        "pronto_para_hermes": pronto_hermes,
        "pronto_para_publicacao": pronto_publicacao,
        "pendencias": anuncio.get("pendencias", []),
        "anuncio_completo": anuncio,
        "logs_console": (
            "Resultado existente carregado. "
            "A pesquisa não foi executada novamente."
        ),
    }


def executar_para_hermes(
    caminho: Path,
    desconto: float = 14.0,
    minimo_amostra: int = 3,
    consultar_mercado_livre: bool = True,
    drive_folder_id: str | None = None,
    metadados_estado: dict | None = None,
) -> dict[str, Any]:
    """
    Usa um resultado já pronto quando existir.

    A análise completa só é executada quando o caminho recebido for
    uma pasta de imagens sem anuncio.json.
    """

    saida_pipeline = io.StringIO()

    try:
        caminho = caminho.expanduser().resolve()

        if not caminho.exists():
            raise FileNotFoundError(
                f"O caminho informado não existe: {caminho}"
            )

        anuncio_existente = localizar_anuncio_existente(caminho)

        if anuncio_existente is not None:
            return carregar_anuncio_existente(anuncio_existente)

        if not caminho.is_dir():
            raise ValueError(
                "Informe uma pasta de imagens, uma pasta de resultado "
                "ou um arquivo anuncio.json."
            )

        with contextlib.redirect_stdout(saida_pipeline):
            resultado = executar_pipeline(
                pasta_imagens=caminho,
                desconto=desconto,
                minimo_amostra=minimo_amostra,
                consultar_mercado_livre=consultar_mercado_livre,
                drive_folder_id=drive_folder_id,
                metadados_estado=metadados_estado,
            )

        resultado["modo"] = "NOVO_PROCESSAMENTO"
        resultado["logs_console"] = saida_pipeline.getvalue()

        return resultado

    except Exception as erro:
        return {
            "codigo_saida": 1,
            "status": "ERRO",
            "erro": f"{type(erro).__name__}: {erro}",
            "modo": "ERRO",
            "pasta_resultado": None,
            "arquivos": {},
            "codigo_oem": None,
            "nome_mercado": None,
            "pontuacao": 0,
            "classificacao": "INSUFICIENTE",
            "preco_sugerido": None,
            "pronto_para_hermes": False,
            "pronto_para_publicacao": False,
            "pendencias": [str(erro)],
            "logs_console": saida_pipeline.getvalue(),
        }


def main() -> None:
    parser = criar_parser()
    argumentos = parser.parse_args()

    resultado = executar_para_hermes(
        caminho=argumentos.caminho,
        desconto=argumentos.desconto,
        minimo_amostra=argumentos.minimo_amostra,
        consultar_mercado_livre=(
            not argumentos.sem_mercado_livre
        ),
    )

    print(
        json.dumps(
            resultado,
            ensure_ascii=False,
        )
    )

    sys.exit(
        resultado.get(
            "codigo_saida",
            1,
        )
    )


if __name__ == "__main__":
    main()
