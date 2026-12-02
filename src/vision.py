import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any

from gemini_gratuito import criar_cliente, propagar_bloqueio
from google.genai import types

from dossier import DossiePeca


EXTENSOES_VALIDAS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}


VISION_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "required": [
        "nome_visual_provavel",
        "marca_visivel",
        "fabricante_visivel",
        "codigo_oem_visivel",
        "codigos_visiveis",
        "numero_serie",
        "inscricoes_visiveis",
        "caracteristicas_visuais",
        "condicao_aparente",
        "danos_visiveis",
        "textos_parcialmente_legiveis",
        "duvidas_de_leitura",
    ],
    "properties": {
        "nome_visual_provavel": {
            "type": "STRING",
        },
        "marca_visivel": {
            "type": "STRING",
        },
        "fabricante_visivel": {
            "type": "STRING",
        },
        "codigo_oem_visivel": {
            "type": "OBJECT",
            "required": [
                "valor_principal",
                "candidatos",
                "trecho_duvidoso",
                "confianca_leitura",
            ],
            "properties": {
                "valor_principal": {
                    "type": "STRING",
                },
                "candidatos": {
                    "type": "ARRAY",
                    "items": {
                        "type": "STRING",
                    },
                },
                "trecho_duvidoso": {
                    "type": "STRING",
                },
                "confianca_leitura": {
                    "type": "STRING",
                    "enum": [
                        "ALTA",
                        "MEDIA",
                        "BAIXA",
                    ],
                },
            },
        },
        "codigos_visiveis": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
        "numero_serie": {
            "type": "STRING",
        },
        "inscricoes_visiveis": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
        "caracteristicas_visuais": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
        "condicao_aparente": {
            "type": "STRING",
        },
        "danos_visiveis": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
        "textos_parcialmente_legiveis": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
        "duvidas_de_leitura": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
            },
        },
    },
}



class VisionAnalyzer:
    """
    Analisa fotos da mesma peça automotiva usando Gemini Vision.

    Esta etapa extrai somente informações visíveis.
    Não pesquisa compatibilidade, preço ou Mercado Livre.
    """

    def __init__(
        self,
        project_id: str,
        location: str,
        model: str,
    ) -> None:
        self.client = criar_cliente()

        self.model = model

    @staticmethod
    def _erro_transitorio(erro: Exception) -> bool:
        texto = f"{type(erro).__name__}: {erro}".lower()
        return any(
            termo in texto
            for termo in (
                "resource_exhausted",
                "429",
                "quota",
                "temporarily unavailable",
                "503",
                "deadline exceeded",
                "timeout",
                "timed out",
                "500",
                "502",
                "504",
                "connection reset",
                "connection aborted",
            )
        )

    def _generate_content_com_retry(
        self,
        *,
        logger: Any = None,
        descricao: str,
        exigir_texto: bool = True,
        **kwargs: Any,
    ):
        atrasos = (0, 4, 12, 30)
        ultimo_erro: Exception | None = None

        for tentativa, atraso in enumerate(atrasos, start=1):
            if atraso:
                if logger:
                    logger.escrever(
                        f"{descricao}: nova tentativa em {atraso}s "
                        f"({tentativa}/{len(atrasos)})."
                    )
                time.sleep(atraso)

            try:
                resposta = self.client.models.generate_content(**kwargs)
                texto = getattr(resposta, "text", None)

                if not exigir_texto or (texto and str(texto).strip()):
                    return resposta

                ultimo_erro = RuntimeError(
                    f"{descricao}: resposta vazia do Gemini."
                )

            except Exception as erro:
                propagar_bloqueio(erro)
                ultimo_erro = erro
                if not self._erro_transitorio(erro):
                    raise

            if tentativa == len(atrasos):
                break

        if ultimo_erro:
            raise ultimo_erro

        raise RuntimeError(f"{descricao}: falha sem detalhe.")

    def localizar_imagens(
        self,
        pasta_imagens: Path,
    ) -> list[Path]:
        imagens = []

        for arquivo in pasta_imagens.iterdir():
            if (
                arquivo.is_file()
                and arquivo.suffix.lower() in EXTENSOES_VALIDAS
            ):
                imagens.append(arquivo)

        return sorted(imagens)

    def criar_partes_imagens(
        self,
        imagens: list[Path],
    ) -> list[types.Part]:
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


    def _extrair_json(self, texto: str) -> dict:
        """
        Interpreta respostas JSON mesmo quando o modelo inclui
        Markdown, texto extra ou caracteres de controle.
        """

        if not texto or not texto.strip():
            raise ValueError("Resposta vazia.")

        conteudo = texto.strip()

        conteudo = re.sub(
            r"^\s*```(?:json)?\s*",
            "",
            conteudo,
            flags=re.IGNORECASE,
        )

        conteudo = re.sub(
            r"\s*```\s*$",
            "",
            conteudo,
        )

        tentativas = [conteudo]

        inicio = conteudo.find("{")
        fim = conteudo.rfind("}")

        if inicio != -1 and fim != -1 and fim > inicio:
            tentativas.append(
                conteudo[inicio : fim + 1]
            )

        ultimo_erro: Exception | None = None

        for candidato in tentativas:
            candidato = candidato.replace(
                "\ufeff",
                "",
            )

            try:
                resultado = json.loads(
                    candidato,
                    strict=False,
                )

                if not isinstance(resultado, dict):
                    raise ValueError(
                        "O JSON retornado não é um objeto."
                    )

                return resultado

            except (
                json.JSONDecodeError,
                ValueError,
            ) as erro:
                ultimo_erro = erro

        raise ValueError(
            f"Não foi possível interpretar o JSON: {ultimo_erro}"
        )

    def _resultado_fallback(self) -> dict:
        """
        Resultado mínimo usado quando nem o JSON original nem
        a tentativa de reparo puderem ser interpretados.
        """

        return {
            "nome_visual_provavel": "",
            "marca_visivel": "",
            "fabricante_visivel": "",
            "codigo_oem_visivel": {
                "valor_principal": "",
                "candidatos": [],
                "trecho_duvidoso": "",
                "confianca_leitura": "BAIXA",
            },
            "codigos_visiveis": [],
            "numero_serie": "",
            "inscricoes_visiveis": [],
            "caracteristicas_visuais": [],
            "condicao_aparente": "",
            "danos_visiveis": [],
            "textos_parcialmente_legiveis": [],
            "duvidas_de_leitura": [
                (
                    "A resposta da análise visual não pôde ser "
                    "interpretada como JSON válido."
                )
            ],
        }

    def analisar(
        self,
        pasta_imagens: Path,
        dossie: DossiePeca,
        logger: Any = None,
    ) -> dict:
        imagens = self.localizar_imagens(pasta_imagens)

        if not imagens:
            raise FileNotFoundError(
                f"Nenhuma imagem encontrada em: {pasta_imagens}"
            )

        if logger:
            logger.etapa("Análise visual")
            logger.escrever(
                f"Foram encontradas {len(imagens)} imagens."
            )

        dossie.definir(
            "imagens.quantidade",
            len(imagens),
        )

        dossie.definir(
            "imagens.arquivos",
            [imagem.name for imagem in imagens],
        )

        prompt = """
Você é um especialista em identificação visual de peças automotivas.

Analise TODAS as imagens fornecidas considerando que mostram a mesma peça
em ângulos diferentes.

Nesta etapa, extraia SOMENTE informações realmente visíveis nas imagens.

Não pesquise na internet.
Não deduza compatibilidade com veículos.
Não estime preço.
Não defina categoria do Mercado Livre.
Não invente caracteres ilegíveis.

Extraia:

- nome visual provável da peça;
- marca visível;
- fabricante visível;
- código OEM visível;
- todos os códigos gravados;
- número de série;
- etiquetas;
- inscrições;
- logotipos;
- data de fabricação;
- conectores;
- quantidade de pinos, quando legível;
- formato;
- material;
- cor;
- condição aparente;
- danos visíveis;
- características físicas;
- textos parcialmente legíveis;
- dúvidas de leitura.

Regras obrigatórias para o código OEM:

1. Se todos os caracteres estiverem claramente legíveis, retorne o código
   em "valor_principal", repita-o em "candidatos" e use confiança "ALTA".

2. Se houver dúvida em **menos de 20% dos caracteres** (código majoritariamente legível),
   retorne a leitura mais provável em "valor_principal", liste alternativas em "candidatos"
   e use confiança "ALTA" — a peça tem OEM visível, não perfeição absoluta.

3. Quando houver duas ou mais leituras possíveis com dúvida significativa,
   coloque todas em "candidatos".

4. Em "trecho_duvidoso", explique exatamente qual caractere ou trecho
   está incerto.

5. Use "MEDIA" quando o código estiver legível mas houver dúvida em
   trecho relevante (ex: sufixo, prefixo) que muda a aplicação.

6. Use "BAIXA" quando vários caracteres estiverem ilegíveis.

7. Não trate como confirmado um código com confiança média ou baixa.

Exemplo de leitura majoritariamente legível (confiança ALTA):

{
  "valor_principal": "J7BT-18D815-FJ",
  "candidatos": ["J7BT-18D815-FJ", "J7BT-18D815-EJ"],
  "trecho_duvidoso": "Última letra do sufixo: F ou E (restante nítido)",
  "confianca_leitura": "ALTA"
}

Exemplo de leitura duvidosa (confiança MEDIA):

{
  "valor_principal": "J7BT-18D815-FJ",
  "candidatos": ["J7BT-18D815-FJ", "J7BT-18D815-EJ", "J7BT-18D815-GJ"],
  "trecho_duvidoso": "Sufixo ilegível: F, E ou G — muda aplicação",
  "confianca_leitura": "MEDIA"
}

Retorne somente JSON válido neste formato:

{
  "nome_visual_provavel": "",
  "marca_visivel": "",
  "fabricante_visivel": "",
  "codigo_oem_visivel": {
    "valor_principal": "",
    "candidatos": [],
    "trecho_duvidoso": "",
    "confianca_leitura": "ALTA"
  },
  "codigos_visiveis": [],
  "numero_serie": "",
  "inscricoes_visiveis": [],
  "caracteristicas_visuais": [],
  "condicao_aparente": "",
  "danos_visiveis": [],
  "textos_parcialmente_legiveis": [],
  "duvidas_de_leitura": []
}
"""

        partes = [
            types.Part.from_text(text=prompt),
            *self.criar_partes_imagens(imagens),
        ]

        conteudo = types.Content(
            role="user",
            parts=partes,
        )

        resposta = self._generate_content_com_retry(
            logger=logger,
            descricao="Análise visual",
            model=self.model,
            contents=[conteudo],
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
                response_schema=VISION_RESPONSE_SCHEMA,
                max_output_tokens=8192,
            ),
        )

        if not resposta.text:
            raise RuntimeError(
                "O Gemini não retornou resultado da análise visual."
            )

        arquivo_bruto = (
            dossie.pasta_resultado
            / "resposta_vision_bruta.txt"
        )

        arquivo_bruto.write_text(
            resposta.text,
            encoding="utf-8",
        )

        try:
            resultado = self._extrair_json(
                resposta.text
            )

        except ValueError as primeiro_erro:
            if logger:
                logger.escrever(
                    "JSON visual inválido. "
                    "Tentando reparo automático."
                )

            prompt_reparo = f"""
Corrija o conteúdo abaixo e retorne somente um objeto JSON válido.

Regras:
- não analise novamente as imagens;
- não acrescente informações;
- não use Markdown;
- não escreva explicações;
- preserve somente os dados já presentes;
- remova vírgulas finais;
- feche corretamente objetos, listas e strings;
- o resultado deve começar com {{ e terminar com }}.

CONTEÚDO:

{resposta.text}
"""

            resposta_reparo = self._generate_content_com_retry(
                logger=logger,
                descricao="Reparo do JSON visual",
                model=self.model,
                contents=prompt_reparo,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                    response_schema=VISION_RESPONSE_SCHEMA,
                    max_output_tokens=8192,
                ),
            )

            texto_reparado = (
                resposta_reparo.text
                if resposta_reparo.text
                else ""
            )

            arquivo_reparado = (
                dossie.pasta_resultado
                / "resposta_vision_reparada.txt"
            )

            arquivo_reparado.write_text(
                texto_reparado,
                encoding="utf-8",
            )

            try:
                resultado = self._extrair_json(
                    texto_reparado
                )

                if logger:
                    logger.escrever(
                        "JSON visual reparado com sucesso."
                    )

            except ValueError as segundo_erro:
                if logger:
                    logger.escrever(
                        "O reparo do JSON visual também falhou. "
                        "O pipeline continuará com resultado mínimo."
                    )

                dossie.adicionar_aviso(
                    mensagem=(
                        "A análise visual retornou JSON inválido "
                        "mesmo após tentativa de reparo. "
                        "Foi usado um resultado mínimo para permitir "
                        "a continuação do pipeline."
                    ),
                    etapa="vision",
                )

                dossie.adicionar_aviso(
                    mensagem=(
                        f"Erro inicial: {primeiro_erro}. "
                        f"Erro após reparo: {segundo_erro}."
                    ),
                    etapa="vision",
                )

                resultado = self._resultado_fallback()

        self._preencher_dossie(
            dossie=dossie,
            resultado=resultado,
        )

        if logger:
            logger.escrever(
                "Análise visual concluída."
            )

            codigo = resultado.get(
                "codigo_oem_visivel",
                {},
            )

            if isinstance(codigo, dict):
                principal = codigo.get("valor_principal")
                candidatos = codigo.get("candidatos", [])
                confianca = codigo.get(
                    "confianca_leitura",
                    "BAIXA",
                )

                logger.escrever(
                    "Código OEM visual principal: "
                    f"{principal or 'não confirmado'}"
                )

                logger.escrever(
                    f"Candidatos de leitura: {candidatos}"
                )

                logger.escrever(
                    f"Confiança da leitura: {confianca}"
                )

            elif codigo:
                logger.escrever(
                    f"Código OEM visual encontrado: {codigo}"
                )

        return resultado

    def _preencher_dossie(
        self,
        dossie: DossiePeca,
        resultado: dict,
    ) -> None:
        dossie.definir(
            "identificacao.nome_tecnico",
            resultado.get("nome_visual_provavel") or None,
        )

        dossie.definir(
            "identificacao.marca",
            resultado.get("marca_visivel") or None,
        )

        dossie.definir(
            "identificacao.fabricante",
            resultado.get("fabricante_visivel") or None,
        )

        codigo_oem = resultado.get(
            "codigo_oem_visivel",
            {},
        )

        if isinstance(codigo_oem, dict):
            valor_principal = (
                codigo_oem.get("valor_principal")
                or None
            )

            candidatos = codigo_oem.get(
                "candidatos",
                [],
            )

            confianca = codigo_oem.get(
                "confianca_leitura",
                "BAIXA",
            )

            trecho_duvidoso = codigo_oem.get(
                "trecho_duvidoso",
                "",
            )

            dossie.definir(
                "identificacao.codigo_oem",
                valor_principal,
            )

            dossie.definir(
                "identificacao.codigo_oem_candidatos",
                candidatos,
            )

            dossie.definir(
                "identificacao.confianca_leitura_oem",
                confianca,
            )

            if trecho_duvidoso:
                dossie.adicionar_aviso(
                    mensagem=(
                        "Leitura duvidosa no código OEM: "
                        f"{trecho_duvidoso}. "
                        f"Candidatos: {candidatos}"
                    ),
                    etapa="vision",
                )

        else:
            dossie.definir(
                "identificacao.codigo_oem",
                codigo_oem or None,
            )

            dossie.definir(
                "identificacao.codigo_oem_candidatos",
                [codigo_oem] if codigo_oem else [],
            )

            dossie.definir(
                "identificacao.confianca_leitura_oem",
                "PENDENTE",
            )

        dossie.definir(
            "identificacao.codigos_visiveis",
            resultado.get("codigos_visiveis", []),
        )

        dossie.definir(
            "identificacao.numero_serie",
            resultado.get("numero_serie") or None,
        )

        dossie.definir(
            "identificacao.inscricoes_visiveis",
            resultado.get("inscricoes_visiveis", []),
        )

        dossie.definir(
            "identificacao.caracteristicas_visuais",
            resultado.get("caracteristicas_visuais", []),
        )

        dossie.definir(
            "identificacao.condicao_aparente",
            resultado.get("condicao_aparente") or None,
        )

        for dano in resultado.get(
            "danos_visiveis",
            [],
        ):
            dossie.adicionar_unico(
                "imagens.observacoes",
                f"Dano visível: {dano}",
            )

        for texto in resultado.get(
            "textos_parcialmente_legiveis",
            [],
        ):
            dossie.adicionar_unico(
                "imagens.observacoes",
                f"Texto parcialmente legível: {texto}",
            )

        for duvida in resultado.get(
            "duvidas_de_leitura",
            [],
        ):
            dossie.adicionar_aviso(
                mensagem=duvida,
                etapa="vision",
            )
