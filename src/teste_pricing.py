import json
from pathlib import Path

from dossier import DossiePeca
from logger import HermesLogger
from pricing import PricingAnalyzer


pasta_resultado = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-pricing"
)

dossie = DossiePeca(
    pasta_resultado=pasta_resultado,
    nome_processo="teste-pricing",
)

logger = HermesLogger(
    pasta_resultado=pasta_resultado
)

dossie.definir(
    "mercado_livre.anuncios_validos",
    [
        {
            "titulo": "Rádio Ford Ka usado",
            "preco": 450.00,
            "condicao": "Usado",
            "comparavel": True,
        },
        {
            "titulo": "Rádio original Ford Ka",
            "preco": 500.00,
            "condicao": "Usado",
            "comparavel": True,
        },
        {
            "titulo": "Rádio Ford Ka J7BT",
            "preco": 550.00,
            "condicao": "Usado",
            "comparavel": True,
        },
        {
            "titulo": "Rádio Ford Ka completo",
            "preco": 600.00,
            "condicao": "Usado",
            "comparavel": True,
        },
    ],
)

pricing = PricingAnalyzer(
    desconto_percentual=14,
    minimo_amostra=3,
)

resultado = pricing.calcular(
    dossie=dossie,
    logger=logger,
)

dossie.finalizar(
    status="PRICING_CONCLUIDO"
)

dossie.salvar_json()
dossie.salvar_resumo()

print("\n--- RESULTADO PRICING ---")

print(
    json.dumps(
        resultado,
        ensure_ascii=False,
        indent=2,
    )
)