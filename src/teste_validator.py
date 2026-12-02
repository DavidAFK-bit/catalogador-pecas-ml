import json
from pathlib import Path

from critical_validator import CriticalValidator
from dossier import DossiePeca
from logger import HermesLogger
from research import ResearchAnalyzer
from vision import VisionAnalyzer


pasta_imagens = Path(
    r"C:\Users\ldavi\Downloads\teste-peca"
)

pasta_resultado = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-validator"
)

dossie = DossiePeca(
    pasta_resultado=pasta_resultado,
    nome_processo="teste-validator",
)

logger = HermesLogger(
    pasta_resultado=pasta_resultado
)

vision = VisionAnalyzer(
    project_id="vigilant-cider-504517-t0",
    location="global",
    model="gemini-2.5-flash",
)

research = ResearchAnalyzer(
    project_id="vigilant-cider-504517-t0",
    location="global",
    model="gemini-2.5-flash",
)

validator = CriticalValidator()

vision.analisar(
    pasta_imagens=pasta_imagens,
    dossie=dossie,
    logger=logger,
)

research.pesquisar(
    dossie=dossie,
    logger=logger,
)

resultado_validacao = validator.validar(
    dossie=dossie,
    logger=logger,
)

dossie.finalizar(
    status="VALIDACAO_CONCLUIDA"
)

dossie.salvar_json()
dossie.salvar_resumo()

print("\n--- RESULTADO VALIDAÇÃO ---")

print(
    json.dumps(
        resultado_validacao,
        ensure_ascii=False,
        indent=2,
    )
)