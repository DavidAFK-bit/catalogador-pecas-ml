import json
from pathlib import Path

from dossier import DossiePeca
from logger import HermesLogger
from vision import VisionAnalyzer


pasta_imagens = Path(
    r"C:\Users\ldavi\Downloads\teste-peca"
)

pasta_resultado = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-vision"
)

dossie = DossiePeca(
    pasta_resultado=pasta_resultado,
    nome_processo="teste-vision",
)

logger = HermesLogger(
    pasta_resultado=pasta_resultado
)

vision = VisionAnalyzer(
    project_id="vigilant-cider-504517-t0",
    location="global",
    model="gemini-2.5-flash",
)

resultado = vision.analisar(
    pasta_imagens=pasta_imagens,
    dossie=dossie,
    logger=logger,
)

dossie.finalizar(
    status="VISION_CONCLUIDA"
)

dossie.salvar_json()
dossie.salvar_resumo()

print("\n--- RESULTADO VISION ---")
print(
    json.dumps(
        resultado,
        ensure_ascii=False,
        indent=2,
    )
)