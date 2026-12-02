import json
from pathlib import Path

from dossier import DossiePeca
from logger import HermesLogger
from vision import VisionAnalyzer
from research import ResearchAnalyzer


pasta_imagens = Path(
    r"C:\Users\ldavi\Downloads\teste-peca"
)

pasta_resultado = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-research"
)

dossie = DossiePeca(
    pasta_resultado=pasta_resultado,
    nome_processo="teste-research",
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

vision.analisar(
    pasta_imagens=pasta_imagens,
    dossie=dossie,
    logger=logger,
)

resultado_pesquisa = research.pesquisar(
    dossie=dossie,
    logger=logger,
)

dossie.finalizar(
    status="RESEARCH_CONCLUIDA"
)

dossie.salvar_json()
dossie.salvar_resumo()

print("\n--- RESULTADO RESEARCH ---")
print(
    json.dumps(
        resultado_pesquisa,
        ensure_ascii=False,
        indent=2,
    )
)