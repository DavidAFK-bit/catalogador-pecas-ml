import json
import mimetypes
import re
import sys
from datetime import datetime
from pathlib import Path

from google import genai
from google.genai import types


PROJECT_ID = "vigilant-cider-504517-t0"
LOCATION = "global"
MODEL = "gemini-2.5-flash"

EXTENSOES_PERMITIDAS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}


def localizar_imagens(pasta: Path) -> list[Path]:
    """
    Encontra todas as imagens válidas dentro da pasta.
    """

    imagens = []

    for arquivo in pasta.iterdir():
        if (
            arquivo.is_file()
            and arquivo.suffix.lower() in EXTENSOES_PERMITIDAS
        ):
            imagens.append(arquivo)

    return sorted(imagens)


def criar_partes_das_imagens(
    imagens: list[Path],
) -> list[types.Part]:
    """
    Transforma as imagens locais em partes que podem ser enviadas
    para o Gemini.
    """

    partes = []

    for imagem in imagens:
        mime_type, _ = mimetypes.guess_type(str(imagem))

        if not mime_type:
            mime_type = "image/jpeg"

        with imagem.open("rb") as arquivo:
            dados = arquivo.read()

        partes.append(
            types.Part.from_bytes(
                data=dados,
                mime_type=mime_type,
            )
        )

    return partes


def limpar_json(texto: str) -> str:
    """
    Remove marcações Markdown, como ```json, caso o Gemini as inclua.
    """

    texto = texto.strip()

    if texto.startswith("```json"):
        texto = texto[7:]

    elif texto.startswith("```"):
        texto = texto[3:]

    if texto.endswith("```"):
        texto = texto[:-3]

    return texto.strip()


def texto_preenchido(valor) -> bool:
    """
    Verifica se um campo contém um texto útil.
    """

    return isinstance(valor, str) and bool(valor.strip())


def lista_preenchida(valor) -> bool:
    """
    Verifica se uma lista possui pelo menos um item válido.
    """

    return isinstance(valor, list) and len(valor) > 0


def codigo_parece_valido(codigo: str) -> bool:
    """
    Verifica se um código possui características comuns de um
    número de peça, como letras, números e hífens.
    """

    if not texto_preenchido(codigo):
        return False

    codigo = codigo.strip()

    if len(codigo) < 5:
        return False

    possui_numero = bool(re.search(r"\d", codigo))
    possui_letra = bool(re.search(r"[A-Za-z]", codigo))

    return possui_numero and possui_letra


def contar_aplicacoes_validas(resultado: dict) -> int:
    """
    Conta somente aplicações que possuem montadora e modelo.
    """

    aplicacoes = resultado.get("aplicacoes_confirmadas", [])

    if not isinstance(aplicacoes, list):
        return 0

    quantidade = 0

    for aplicacao in aplicacoes:
        if not isinstance(aplicacao, dict):
            continue

        montadora = aplicacao.get("montadora")
        modelo = aplicacao.get("modelo")

        if texto_preenchido(montadora) and texto_preenchido(modelo):
            quantidade += 1

    return quantidade


def calcular_confianca(resultado: dict) -> dict:
    """
    Calcula a confiança usando regras objetivas.

    O Gemini não escolhe mais sozinho a porcentagem.
    """

    pontuacao = 0
    criterios = []
    alertas = []

    identificacao = resultado.get("identificacao", {})
    pesquisa = resultado.get("pesquisa", {})
    anuncio = resultado.get("anuncio_mercado_livre", {})

    if not isinstance(identificacao, dict):
        identificacao = {}

    if not isinstance(pesquisa, dict):
        pesquisa = {}

    if not isinstance(anuncio, dict):
        anuncio = {}

    nome_peca = identificacao.get("nome_da_peca", "")
    marca = identificacao.get("marca", "")
    fabricante = identificacao.get("fabricante", "")
    codigo_oem = identificacao.get("codigo_oem", "")
    codigos_visiveis = identificacao.get("codigos_visiveis", [])
    inscricoes = identificacao.get("inscricoes_visiveis", [])
    caracteristicas = identificacao.get(
        "caracteristicas_visuais",
        [],
    )

    fontes = pesquisa.get("fontes_encontradas", [])
    consultas = pesquisa.get("consultas_realizadas", [])
    conflitos = pesquisa.get("conflitos_entre_fontes", [])
    dados_nao_confirmados = resultado.get(
        "dados_nao_confirmados",
        [],
    )

    quantidade_aplicacoes = contar_aplicacoes_validas(resultado)

    # Nome da peça identificado
    if texto_preenchido(nome_peca):
        pontuacao += 10
        criterios.append("Nome da peça identificado: +10")
    else:
        alertas.append("O nome da peça não foi identificado.")

    # Marca identificada
    if texto_preenchido(marca):
        pontuacao += 8
        criterios.append("Marca identificada: +8")
    else:
        alertas.append("A marca não foi identificada.")

    # Fabricante identificado
    if texto_preenchido(fabricante):
        pontuacao += 7
        criterios.append("Fabricante identificado: +7")

    # Código OEM
    if codigo_parece_valido(codigo_oem):
        pontuacao += 25
        criterios.append("Código OEM válido encontrado: +25")
    else:
        alertas.append(
            "Nenhum código OEM suficientemente confiável foi encontrado."
        )

    # Códigos visíveis nas fotos
    if lista_preenchida(codigos_visiveis):
        quantidade_codigos = len(codigos_visiveis)

        if quantidade_codigos >= 3:
            pontuacao += 10
            criterios.append(
                "Três ou mais códigos visíveis encontrados: +10"
            )
        else:
            pontuacao += 5
            criterios.append(
                "Um ou dois códigos visíveis encontrados: +5"
            )
    else:
        alertas.append("Nenhum código foi lido nas imagens.")

    # Inscrições visíveis
    if lista_preenchida(inscricoes):
        pontuacao += 5
        criterios.append("Inscrições visíveis identificadas: +5")

    # Características visuais
    if lista_preenchida(caracteristicas):
        pontuacao += 5
        criterios.append("Características visuais analisadas: +5")

    # Aplicações
    if quantidade_aplicacoes >= 2:
        pontuacao += 15
        criterios.append(
            "Duas ou mais aplicações identificadas: +15"
        )

    elif quantidade_aplicacoes == 1:
        pontuacao += 10
        criterios.append("Uma aplicação identificada: +10")

    else:
        alertas.append(
            "Nenhuma aplicação com montadora e modelo foi confirmada."
        )

    # Fontes encontradas
    if isinstance(fontes, list):
        quantidade_fontes = len(fontes)

        if quantidade_fontes >= 3:
            pontuacao += 10
            criterios.append("Três ou mais fontes encontradas: +10")

        elif quantidade_fontes >= 1:
            pontuacao += 5
            criterios.append("Pelo menos uma fonte encontrada: +5")

        else:
            alertas.append("Nenhuma fonte de pesquisa foi registrada.")

    # Consultas realizadas
    if isinstance(consultas, list) and len(consultas) >= 3:
        pontuacao += 5
        criterios.append("Pesquisa com várias consultas: +5")

    # Anúncio gerado
    titulo = anuncio.get("titulo", "")
    descricao = anuncio.get("descricao", "")

    if texto_preenchido(titulo) and texto_preenchido(descricao):
        pontuacao += 5
        criterios.append("Título e descrição foram gerados: +5")

    # Penalidade por conflitos
    if isinstance(conflitos, list) and conflitos:
        penalidade = min(len(conflitos) * 5, 15)
        pontuacao -= penalidade

        criterios.append(
            f"Conflitos encontrados entre fontes: -{penalidade}"
        )

        alertas.append(
            "Existem divergências entre algumas fontes pesquisadas."
        )

    # Penalidade por dados não confirmados
    if (
        isinstance(dados_nao_confirmados, list)
        and len(dados_nao_confirmados) >= 3
    ):
        pontuacao -= 10
        criterios.append(
            "Muitos dados permanecem não confirmados: -10"
        )

    elif (
        isinstance(dados_nao_confirmados, list)
        and len(dados_nao_confirmados) > 0
    ):
        pontuacao -= 5
        criterios.append(
            "Existem dados não confirmados: -5"
        )

    pontuacao = max(0, min(100, pontuacao))

    if pontuacao >= 80:
        classificacao = "ALTA"
        status = "PRONTO_PARA_REVISAO_FINAL"

    elif pontuacao >= 60:
        classificacao = "MEDIA"
        status = "RASCUNHO_PARA_REVISAO"

    else:
        classificacao = "BAIXA"
        status = "IDENTIFICACAO_NAO_CONFIRMADA"

    return {
        "pontuacao": pontuacao,
        "classificacao": classificacao,
        "status": status,
        "criterios": criterios,
        "alertas": alertas,
    }


def analisar_peca(pasta_imagens: Path) -> dict:
    """
    Envia as imagens ao Gemini, pesquisa no Google e devolve
    os dados estruturados.
    """

    client = genai.Client(
        vertexai=True,
        project=PROJECT_ID,
        location=LOCATION,
    )

    imagens = localizar_imagens(pasta_imagens)

    if not imagens:
        raise FileNotFoundError(
            f"Nenhuma imagem encontrada em: {pasta_imagens}"
        )

    print(f"\nForam encontradas {len(imagens)} imagens:")

    for imagem in imagens:
        print(f"  - {imagem.name}")

    prompt = """
Você é um especialista em identificação e catalogação de peças
automotivas.

Analise TODAS as imagens fornecidas. Considere que todas mostram a
mesma peça em ângulos diferentes.

Primeiro, observe cuidadosamente as imagens e extraia apenas aquilo
que estiver realmente visível:

- códigos gravados;
- números;
- nomes;
- marcas;
- logotipos;
- etiquetas;
- inscrições;
- quantidade de pinos;
- formato dos conectores;
- lado ou posição aparente;
- material;
- características físicas relevantes.

Depois, use a Pesquisa Google para investigar os códigos e as
informações encontradas.

Tente descobrir:

- nome correto da peça;
- fabricante;
- código OEM;
- códigos equivalentes;
- montadoras;
- modelos de veículos;
- motores;
- anos inicial e final;
- posição ou lado;
- compatibilidade;
- categoria adequada para Mercado Livre.

Regras obrigatórias:

1. Não invente códigos.
2. Não invente aplicações.
3. Diferencie fatos visíveis, dados encontrados na internet e
   hipóteses.
4. Quando as fontes divergirem, informe a divergência.
5. Não considere uma aplicação confirmada usando apenas uma fonte
   duvidosa.
6. Não determine uma porcentagem de confiança.
7. O programa calculará a confiança posteriormente.
8. Não inclua links inventados.
9. Gere um anúncio em formato de rascunho.
10. Retorne somente JSON válido, sem texto antes ou depois.

Use exatamente esta estrutura:

{
  "identificacao": {
    "nome_da_peca": "",
    "marca": "",
    "fabricante": "",
    "codigos_visiveis": [],
    "codigo_oem": "",
    "codigos_equivalentes": [],
    "inscricoes_visiveis": [],
    "caracteristicas_visuais": [],
    "condicao_aparente": ""
  },
  "aplicacoes_confirmadas": [
    {
      "montadora": "",
      "modelo": "",
      "motor": "",
      "ano_inicial": "",
      "ano_final": "",
      "observacoes": ""
    }
  ],
  "hipoteses": [],
  "dados_nao_confirmados": [],
  "anuncio_mercado_livre": {
    "titulo": "",
    "categoria_sugerida": "",
    "marca": "",
    "numero_da_peca": "",
    "condicao": "",
    "descricao": "",
    "caracteristicas_tecnicas": [],
    "conteudo_da_embalagem": [],
    "aviso_de_compatibilidade": "",
    "perguntas_frequentes": [],
    "palavras_chave": []
  },
  "pesquisa": {
    "consultas_realizadas": [],
    "fontes_encontradas": [],
    "conflitos_entre_fontes": []
  }
}
"""

    partes = [
        types.Part.from_text(text=prompt),
        *criar_partes_das_imagens(imagens),
    ]

    conteudo = types.Content(
        role="user",
        parts=partes,
    )

    print("\nAnalisando as imagens e pesquisando no Google...")

    resposta = client.models.generate_content(
        model=MODEL,
        contents=[conteudo],
        config=types.GenerateContentConfig(
            tools=[
                types.Tool(
                    google_search=types.GoogleSearch()
                )
            ],
            temperature=0.1,
        ),
    )

    if not resposta.text:
        raise RuntimeError(
            "O Gemini não retornou nenhum conteúdo."
        )

    texto_json = limpar_json(resposta.text)

    try:
        resultado = json.loads(texto_json)

    except json.JSONDecodeError as erro:
        arquivo_erro = pasta_imagens / "resposta_bruta.txt"

        arquivo_erro.write_text(
            resposta.text,
            encoding="utf-8",
        )

        raise ValueError(
            "O Gemini respondeu, mas o resultado não era um JSON "
            f"válido. Resposta salva em: {arquivo_erro}"
        ) from erro

    # Confiança calculada pelo programa, e não pelo Gemini
    resultado["avaliacao_confianca"] = calcular_confianca(
        resultado
    )

    return resultado


def salvar_resultado(
    resultado: dict,
    pasta_imagens: Path,
) -> Path:
    """
    Salva o JSON final na pasta de resultados.
    """

    pasta_resultados = Path(
        r"C:\Users\ldavi\.hermes\skills"
        r"\catalogador-pecas-ml\resultados"
    )

    pasta_resultados.mkdir(
        parents=True,
        exist_ok=True,
    )

    horario = datetime.now().strftime(
        "%Y-%m-%d_%H-%M-%S"
    )

    nome_pasta = pasta_imagens.name.replace(
        " ",
        "_",
    )

    arquivo_saida = (
        pasta_resultados
        / f"{nome_pasta}_{horario}.json"
    )

    arquivo_saida.write_text(
        json.dumps(
            resultado,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return arquivo_saida


def mostrar_resultado(resultado: dict) -> None:
    """
    Mostra no terminal uma prévia segura da análise.
    """

    anuncio = resultado.get(
        "anuncio_mercado_livre",
        {},
    )

    identificacao = resultado.get(
        "identificacao",
        {},
    )

    avaliacao = resultado.get(
        "avaliacao_confianca",
        {},
    )

    confianca = avaliacao.get(
        "pontuacao",
        0,
    )

    classificacao = avaliacao.get(
        "classificacao",
        "DESCONHECIDA",
    )

    status = avaliacao.get(
        "status",
        "DESCONHECIDO",
    )

    print("\n--- RESULTADO DA ANÁLISE ---")

    print(
        "Peça identificada: "
        f"{identificacao.get('nome_da_peca', 'Não identificada')}"
    )

    print(
        "Código OEM: "
        f"{identificacao.get('codigo_oem', 'Não encontrado')}"
    )

    print(f"Confiança calculada: {confianca}%")
    print(f"Classificação: {classificacao}")
    print(f"Status: {status}")

    if confianca >= 80:
        print("\n--- ANÚNCIO PARA REVISÃO FINAL ---")
        print(
            "Título: "
            f"{anuncio.get('titulo', 'Não gerado')}"
        )

        print(
            "\nO resultado possui boa quantidade de evidências, "
            "mas ainda deve ser revisado antes da publicação."
        )

    elif confianca >= 60:
        print("\n--- RASCUNHO PARA REVISÃO ---")
        print(
            "Título provisório: "
            f"{anuncio.get('titulo', 'Não gerado')}"
        )

        print(
            "\nExistem informações úteis, mas a compatibilidade "
            "precisa ser confirmada."
        )

    else:
        print("\n--- IDENTIFICAÇÃO NÃO CONFIRMADA ---")

        print(
            "O anúncio não deve ser publicado automaticamente."
        )

        print(
            "Tire fotos mais próximas da etiqueta, códigos, "
            "conectores e marcações."
        )

    alertas = avaliacao.get("alertas", [])

    if alertas:
        print("\nAlertas:")

        for alerta in alertas:
            print(f"  - {alerta}")


def main() -> None:
    """
    Ponto de entrada do programa.
    """

    if len(sys.argv) < 2:
        print("\nUso correto:")

        print(
            'python catalogador_pecas.py '
            '"C:\\caminho\\da\\pasta\\com\\fotos"'
        )

        return

    pasta_imagens = Path(
        sys.argv[1]
    ).expanduser().resolve()

    if not pasta_imagens.exists():
        print(
            f"\n[ERRO] A pasta não existe: "
            f"{pasta_imagens}"
        )
        return

    if not pasta_imagens.is_dir():
        print(
            f"\n[ERRO] O caminho não é uma pasta: "
            f"{pasta_imagens}"
        )
        return

    try:
        resultado = analisar_peca(
            pasta_imagens
        )

        arquivo_saida = salvar_resultado(
            resultado,
            pasta_imagens,
        )

        print("\nAnálise concluída!")

        print(
            "Resultado salvo em:\n"
            f"{arquivo_saida}"
        )

        mostrar_resultado(resultado)

    except Exception as erro:
        print(f"\n[ERRO] {erro}")


if __name__ == "__main__":
    main()