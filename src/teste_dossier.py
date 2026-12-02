from pathlib import Path

from dossier import DossiePeca


pasta = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
    r"\teste-dossie"
)

dossie = DossiePeca(
    pasta_resultado=pasta,
    nome_processo="teste-dossie",
)

dossie.definir(
    "identificacao.nome_mercado",
    "Rádio Original Ford",
)

dossie.definir(
    "identificacao.marca",
    "Ford",
)

dossie.definir(
    "identificacao.fabricante",
    "Panasonic",
)

dossie.definir(
    "identificacao.codigo_oem",
    "J7BT-18D815-EJ",
)

dossie.adicionar_unico(
    "identificacao.codigos_visiveis",
    "J7BT-18D815-EJ",
)

dossie.definir(
    "mercado_livre.titulo_sugerido",
    "Rádio Original Ford Ka J7BT-18D815-EJ",
)

dossie.definir(
    "preco.preco_mediano",
    400.00,
)

dossie.definir(
    "preco.desconto_percentual",
    14,
)

dossie.definir(
    "preco.preco_sugerido",
    344.00,
)

dossie.definir(
    "validacao_critica.classificacao",
    "ALTA",
)

dossie.definir(
    "validacao_critica.pontuacao",
    88,
)

dossie.definir(
    "validacao_critica.liberado_para_revisao",
    True,
)

dossie.definir(
    "validacao_critica.conclusao_principal",
    "A peça foi identificada com boa evidência.",
)

dossie.finalizar()

arquivo_json = dossie.salvar_json()
arquivo_resumo = dossie.salvar_resumo()

print("Dossiê salvo em:")
print(arquivo_json)

print("\nResumo salvo em:")
print(arquivo_resumo)