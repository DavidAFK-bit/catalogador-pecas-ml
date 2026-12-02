from typing import Any

from dossier import DossiePeca


class CriticalValidator:
    """
    Avalia criticamente as informações coletadas.

    O validador não faz novas pesquisas.
    Ele analisa as evidências já presentes no dossiê.
    """

    CLASSIFICACAO_ALTA = "ALTA"
    CLASSIFICACAO_MEDIA = "MEDIA"
    CLASSIFICACAO_BAIXA = "BAIXA"
    CLASSIFICACAO_INSUFICIENTE = "INSUFICIENTE"

    def validar(
        self,
        dossie: DossiePeca,
        logger: Any = None,
    ) -> dict:
        if logger:
            logger.etapa("Validação crítica")

        pontuacao = 0
        evidencias_favoraveis = []
        evidencias_contrarias = []
        dados_faltantes = []
        hipoteses_alternativas = []

        identificacao = dossie.obter(
            "identificacao",
            {},
        )

        pesquisa = dossie.obter(
            "pesquisa",
            {},
        )

        compatibilidades = dossie.obter(
            "compatibilidades",
            {},
        )

        mercado_livre = dossie.obter(
            "mercado_livre",
            {},
        )

        avisos = dossie.obter(
            "processamento.avisos",
            [],
        )

        codigo_oem = identificacao.get(
            "codigo_oem"
        )

        candidatos_oem = identificacao.get(
            "codigo_oem_candidatos",
            [],
        )

        # Repeated readings of an identical code are not separate hypotheses.
        vistos=set(); unicos=[]
        for c in candidatos_oem if isinstance(candidatos_oem,list) else []:
            chave=''.join(x for x in str(c).upper() if x.isalnum())
            if chave and chave not in vistos:
                vistos.add(chave);unicos.append(c)
        candidatos_oem=unicos
        dossie.definir('identificacao.codigo_oem_candidatos', candidatos_oem)

        confianca_oem = identificacao.get(
            "confianca_leitura_oem",
            "PENDENTE",
        )

        nome_mercado = identificacao.get(
            "nome_mercado"
        )

        marca = identificacao.get(
            "marca"
        )

        fabricante = identificacao.get(
            "fabricante"
        )

        fontes = pesquisa.get(
            "fontes",
            [],
        )

        conflitos = pesquisa.get(
            "conflitos",
            [],
        )

        confirmadas = compatibilidades.get(
            "confirmadas",
            [],
        )

        provaveis = compatibilidades.get(
            "provaveis",
            [],
        )

        anuncios_validos = mercado_livre.get(
            "anuncios_validos",
            [],
        )

        # Código OEM identificado.
        if codigo_oem:
            pontuacao += 20

            evidencias_favoraveis.append(
                f"Código OEM identificado: {codigo_oem}."
            )
        else:
            dados_faltantes.append(
                "Código OEM não identificado."
            )

        # Confiança da leitura visual.
        if confianca_oem == "ALTA":
            pontuacao += 15

            evidencias_favoraveis.append(
                "Leitura visual do código OEM com confiança alta."
            )

        elif confianca_oem == "MEDIA":
            pontuacao += 8

            evidencias_contrarias.append(
                "A leitura visual do código OEM possui confiança média."
            )

        elif confianca_oem == "BAIXA":
            pontuacao += 2

            evidencias_contrarias.append(
                "A leitura visual do código OEM possui confiança baixa."
            )

        else:
            dados_faltantes.append(
                "Confiança da leitura OEM não foi definida."
            )

        # Mais de um candidato indica dúvida visual.
        if len(candidatos_oem) > 1:
            pontuacao -= 10

            evidencias_contrarias.append(
                "Existem múltiplos candidatos para o código OEM."
            )

            hipoteses_alternativas.extend(
                candidatos_oem
            )

        # Nome, marca e fabricante.
        if nome_mercado:
            pontuacao += 8

            evidencias_favoraveis.append(
                f"Nome de mercado identificado: {nome_mercado}."
            )
        else:
            dados_faltantes.append(
                "Nome de mercado não identificado."
            )

        if marca:
            pontuacao += 5

            evidencias_favoraveis.append(
                f"Marca normalizada: {marca}."
            )
        else:
            dados_faltantes.append(
                "Marca não identificada."
            )

        if fabricante:
            pontuacao += 4

            evidencias_favoraveis.append(
                f"Fabricante identificado: {fabricante}."
            )

        # Fontes.
        fontes_alta = [
            fonte
            for fonte in fontes
            if fonte.get("confiabilidade") == "ALTA"
        ]

        fontes_media = [
            fonte
            for fonte in fontes
            if fonte.get("confiabilidade") == "MEDIA"
        ]

        if fontes_alta:
            pontos_fontes = min(
                len(fontes_alta) * 5,
                15,
            )

            pontuacao += pontos_fontes

            evidencias_favoraveis.append(
                f"Foram encontradas {len(fontes_alta)} "
                "fontes de alta confiabilidade."
            )

        elif fontes_media:
            pontos_fontes = min(
                len(fontes_media) * 2,
                8,
            )

            pontuacao += pontos_fontes

            evidencias_favoraveis.append(
                f"Foram encontradas {len(fontes_media)} "
                "fontes de confiabilidade média."
            )

        else:
            dados_faltantes.append(
                "Nenhuma fonte confiável foi registrada."
            )

        # Compatibilidade.
        if confirmadas:
            pontuacao += 15

            evidencias_favoraveis.append(
                f"Foram registradas {len(confirmadas)} "
                "compatibilidades confirmadas."
            )
        else:
            dados_faltantes.append(
                "Nenhuma compatibilidade foi confirmada."
            )

        if provaveis:
            evidencias_contrarias.append(
                f"Existem {len(provaveis)} compatibilidades "
                "ainda classificadas apenas como prováveis."
            )

            for compatibilidade in provaveis:
                modelo = compatibilidade.get(
                    "modelo",
                    "Modelo não informado",
                )

                hipoteses_alternativas.append(
                    f"Compatibilidade provável: {modelo}"
                )

        # Mercado Livre.
        if anuncios_validos:
            pontos_anuncios = min(
                len(anuncios_validos) * 2,
                10,
            )

            pontuacao += pontos_anuncios

            evidencias_favoraveis.append(
                f"Foram encontrados {len(anuncios_validos)} "
                "anúncios comparáveis."
            )
        else:
            dados_faltantes.append(
                "Nenhum anúncio comparável foi encontrado."
            )

        # Conflitos da pesquisa.
        if conflitos:
            penalidade = min(
                len(conflitos) * 5,
                20,
            )

            pontuacao -= penalidade

            evidencias_contrarias.append(
                f"A pesquisa apresentou {len(conflitos)} conflitos."
            )

        # Avisos.
        if avisos:
            penalidade = min(
                len(avisos) * 2,
                10,
            )

            pontuacao -= penalidade

            evidencias_contrarias.append(
                f"O processamento possui {len(avisos)} avisos."
            )

        # Limita entre 0 e 100.
        pontuacao = max(
            0,
            min(100, pontuacao),
        )

        classificacao = self._classificar(
            pontuacao=pontuacao,
            codigo_oem=codigo_oem,
            fontes=fontes,
        )

        liberado_para_revisao = (
            pontuacao >= 50
            and codigo_oem is not None
            and nome_mercado is not None
            and len(confirmadas) > 0
        )

        conclusao = self._gerar_conclusao(
            classificacao=classificacao,
            pontuacao=pontuacao,
            codigo_oem=codigo_oem,
            nome_mercado=nome_mercado,
            liberado=liberado_para_revisao,
        )

        resultado = {
            "conclusao_principal": conclusao,
            "evidencias_favoraveis": evidencias_favoraveis,
            "evidencias_contrarias": evidencias_contrarias,
            "hipoteses_alternativas": list(
                dict.fromkeys(
                    hipoteses_alternativas
                )
            ),
            "dados_faltantes": dados_faltantes,
            "classificacao": classificacao,
            "pontuacao": pontuacao,
            "liberado_para_revisao": liberado_para_revisao,
        }

        self._preencher_dossie(
            dossie=dossie,
            resultado=resultado,
        )

        if logger:
            logger.escrever(
                f"Pontuação final: {pontuacao}%"
            )

            logger.escrever(
                f"Classificação: {classificacao}"
            )

            logger.escrever(
                "Liberado para revisão: "
                f"{'Sim' if liberado_para_revisao else 'Não'}"
            )

        return resultado

    @staticmethod
    def _classificar(
        pontuacao: int,
        codigo_oem: str | None,
        fontes: list,
    ) -> str:
        if not codigo_oem or not fontes:
            return CriticalValidator.CLASSIFICACAO_INSUFICIENTE

        if pontuacao >= 80:
            return CriticalValidator.CLASSIFICACAO_ALTA

        if pontuacao >= 60:
            return CriticalValidator.CLASSIFICACAO_MEDIA

        if pontuacao >= 40:
            return CriticalValidator.CLASSIFICACAO_BAIXA

        return CriticalValidator.CLASSIFICACAO_INSUFICIENTE

    @staticmethod
    def _gerar_conclusao(
        classificacao: str,
        pontuacao: int,
        codigo_oem: str | None,
        nome_mercado: str | None,
        liberado: bool,
    ) -> str:
        codigo = codigo_oem or "não identificado"
        nome = nome_mercado or "peça não identificada"

        if liberado:
            return (
                f"A peça foi identificada como {nome}, "
                f"código OEM {codigo}, com confiança "
                f"{classificacao.lower()} e pontuação de "
                f"{pontuacao}%. O item pode seguir para revisão."
            )

        return (
            f"A identificação da peça como {nome}, código OEM "
            f"{codigo}, obteve confiança {classificacao.lower()} "
            f"e pontuação de {pontuacao}%. Ainda existem dados "
            "insuficientes para liberar o item para revisão."
        )

    @staticmethod
    def _preencher_dossie(
        dossie: DossiePeca,
        resultado: dict,
    ) -> None:
        dossie.definir(
            "validacao_critica.conclusao_principal",
            resultado["conclusao_principal"],
        )

        dossie.definir(
            "validacao_critica.evidencias_favoraveis",
            resultado["evidencias_favoraveis"],
        )

        dossie.definir(
            "validacao_critica.evidencias_contrarias",
            resultado["evidencias_contrarias"],
        )

        dossie.definir(
            "validacao_critica.hipoteses_alternativas",
            resultado["hipoteses_alternativas"],
        )

        dossie.definir(
            "validacao_critica.dados_faltantes",
            resultado["dados_faltantes"],
        )

        dossie.definir(
            "validacao_critica.classificacao",
            resultado["classificacao"],
        )

        dossie.definir(
            "validacao_critica.pontuacao",
            resultado["pontuacao"],
        )

        dossie.definir(
            "validacao_critica.liberado_para_revisao",
            resultado["liberado_para_revisao"],
        )