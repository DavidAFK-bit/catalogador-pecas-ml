import json
from pathlib import Path

from dossier import DossiePeca
from logger import HermesLogger
from mercadolivre import MercadoLivreAnalyzer


PASTA_RESULTADO = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-mercadolivre"
)


def main() -> None:
    dossie = DossiePeca(
        pasta_resultado=PASTA_RESULTADO,
        nome_processo="teste-mercadolivre",
    )

    logger = HermesLogger(
        pasta_resultado=PASTA_RESULTADO
    )

    dossie.definir(
        "identificacao.codigo_oem",
        "J7BT-18D815-FJ",
    )

    dossie.definir(
        "identificacao.nome_mercado",
        "Central Multimídia Original Ford Ka com Tela",
    )

    mercado_livre = MercadoLivreAnalyzer(
        limite_resultados=20,
    )

    try:
        resultado = mercado_livre.pesquisar(
            dossie=dossie,
            logger=logger,
        )

        dossie.finalizar(
            status="MERCADO_LIVRE_CONCLUIDO"
        )

    except Exception as erro:
        resultado = []

        dossie.adicionar_erro(
            mensagem=f"{type(erro).__name__}: {erro}",
            etapa="teste_mercadolivre",
        )

        dossie.finalizar(
            status="ERRO"
        )

        print(
            f"\nERRO: {type(erro).__name__}: {erro}"
        )

    finally:
        dossie.salvar_json()
        dossie.salvar_resumo()

    print("\n--- ANÚNCIOS VÁLIDOS ---")

    print(
        json.dumps(
            resultado,
            ensure_ascii=False,
            indent=2,
        )
    )

    print("\n--- CATEGORIA IDENTIFICADA ---")

    print(
        json.dumps(
            {
                "domain_id": dossie.obter(
                    "mercado_livre.domain_id"
                ),
                "domain_name": dossie.obter(
                    "mercado_livre.domain_name"
                ),
                "category_id": dossie.obter(
                    "mercado_livre.category_id"
                ),
                "categoria_sugerida": dossie.obter(
                    "mercado_livre.categoria_sugerida"
                ),
                "categoria_validada": dossie.obter(
                    "mercado_livre.categoria_validada",
                    False,
                ),
                "autenticado": dossie.obter(
                    "mercado_livre.autenticado",
                    False,
                ),
                "user_id": dossie.obter(
                    "mercado_livre.user_id"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()