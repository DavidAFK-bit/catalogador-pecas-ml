from __future__ import annotations

import unicodedata
import re
from statistics import mean, median
from typing import Any

from dossier import DossiePeca
from seguranca_preco import avaliar
from preco_generico import PRECO_GENERICO


class PricingAnalyzer:
    """
    Calcula o preço sugerido de uma peça automotiva.

    Estratégias:
    - 3 ou mais preços: mediana com desconto;
    - 1 ou 2 preços: média aproximada com desconto;
    - nenhum preço: estimativa pelo tipo da peça.
    """

    def __init__(
        self,
        desconto_percentual: float = 14.0,
        minimo_amostra: int = 3,
    ) -> None:
        if desconto_percentual < 0 or desconto_percentual >= 100:
            raise ValueError(
                "O desconto percentual deve estar entre 0 e 100."
            )

        if minimo_amostra < 1:
            raise ValueError(
                "O mínimo da amostra deve ser maior que zero."
            )

        self.desconto_percentual = desconto_percentual
        self.minimo_amostra = minimo_amostra

    def calcular(
        self,
        dossie: DossiePeca,
        logger: Any = None,
    ) -> dict:
        if logger:
            logger.etapa("Precificação")

        anuncios = dossie.obter(
            "mercado_livre.anuncios_validos",
            [],
        )

        # Only independently API-verified competitors of the same full code.
        codigo=re.sub(r'[^A-Z0-9]', '', str(dossie.obter('identificacao.codigo_oem', '') or '').upper())
        aceitos=[]; descartados=[]
        for item in anuncios:
            mesmo_codigo=re.sub(r'[^A-Z0-9]', '', str(item.get('codigo_oem') or '').upper())==codigo if isinstance(item,dict) else False
            if (isinstance(item,dict) and codigo and mesmo_codigo
                and item.get('fonte')=='mercado_livre_api_concorrente'
                and item.get('preco_verificado_api') is True
                and item.get('comparavel') is True
                and item.get('status')=='active'):
                aceitos.append(item)
            else:
                descartados.append(item)
        dossie.definir('mercado_livre.referencias_rejeitadas_precificacao', descartados)
        dossie.definir('mercado_livre.anuncios_validos', aceitos)
        anuncios=aceitos

        precos = self._extrair_precos_validos(
            anuncios
        )

        fator_desconto = (
            1 - self.desconto_percentual / 100
        )

        # Três ou mais preços: cálculo confiável.
        if len(precos) >= self.minimo_amostra:
            preco_minimo = min(precos)
            preco_maximo = max(precos)
            preco_medio = mean(precos)
            preco_mediano = median(precos)

            preco_sugerido = round(
                preco_mediano * fator_desconto,
                2,
            )

            resultado = {
                "condicao_comparada": self._identificar_condicao(
                    anuncios
                ),
                "quantidade_amostra": len(precos),
                "preco_minimo": round(preco_minimo, 2),
                "preco_mediano": round(preco_mediano, 2),
                "preco_medio": round(preco_medio, 2),
                "preco_maximo": round(preco_maximo, 2),
                "desconto_percentual": self.desconto_percentual,
                "preco_sugerido": preco_sugerido,
                "preco_aproximado": False,
                "origem_preco": "AMOSTRA_CONFIAVEL",
                "revisao_preco_recomendada": False,
                "estrategia": (
                    "Mediana dos anúncios comparáveis "
                    f"com desconto de {self.desconto_percentual}%."
                ),
            }

            self._preencher_dossie(
                dossie=dossie,
                resultado=resultado,
            )

            if logger:
                logger.escrever(
                    f"Amostra válida: {len(precos)} anúncios."
                )
                logger.escrever(
                    f"Preço mediano: R$ {preco_mediano:.2f}"
                )
                logger.escrever(
                    f"Preço sugerido: R$ {preco_sugerido:.2f}"
                )

            return resultado

        # Um ou dois preços: usa média aproximada.
        if precos:
            preco_minimo = min(precos)
            preco_maximo = max(precos)
            preco_medio = mean(precos)
            preco_mediano = median(precos)

            preco_sugerido = round(
                preco_medio * fator_desconto,
                2,
            )

            mensagem = (
                "Preço aproximado calculado com amostra reduzida. "
                f"Amostra válida: {len(precos)}."
            )

            dossie.adicionar_aviso(
                mensagem=mensagem,
                etapa="pricing",
            )

            resultado = {
                "condicao_comparada": self._identificar_condicao(
                    anuncios
                ),
                "quantidade_amostra": len(precos),
                "preco_minimo": round(preco_minimo, 2),
                "preco_mediano": round(preco_mediano, 2),
                "preco_medio": round(preco_medio, 2),
                "preco_maximo": round(preco_maximo, 2),
                "desconto_percentual": self.desconto_percentual,
                "preco_sugerido": preco_sugerido,
                "preco_aproximado": True,
                "origem_preco": "AMOSTRA_REDUZIDA",
                "revisao_preco_recomendada": True,
                "estrategia": (
                    "Média dos preços disponíveis com desconto de "
                    f"{self.desconto_percentual}%. "
                    "Valor aproximado para revisão no Mercado Livre."
                ),
            }

            self._preencher_dossie(
                dossie=dossie,
                resultado=resultado,
            )

            if logger:
                logger.escrever(mensagem)
                logger.escrever(
                    f"Preço aproximado: R$ {preco_sugerido:.2f}"
                )

            return resultado

        # Nenhum preço encontrado: usa estimativa por tipo de peça para rascunho pausado.
        nome_mercado = dossie.obter(
            "identificacao.nome_mercado",
            "",
        )

        categoria = dossie.obter(
            "mercado_livre.categoria_sugerida",
            "",
        )

        preco_estimado = self._estimar_por_tipo(nome_mercado, categoria)

        mensagem = (
            "Nenhum preço comparável confirmado. "
            "Estimativa por tipo de peça para rascunho pausado (sem auditoria de concorrentes)."
        )

        dossie.adicionar_aviso(
            mensagem=mensagem,
            etapa="pricing",
        )

        resultado = {
            "condicao_comparada": (
                self._identificar_condicao(anuncios)
                if anuncios
                else "Usado"
            ),
            "quantidade_amostra": 0,
            "preco_minimo": None,
            "preco_mediano": None,
            "preco_medio": None,
            "preco_maximo": None,
            "desconto_percentual": 0,
            "preco_sugerido": preco_estimado,
            "preco_generico": True,
            "preco_aproximado": True,
            "origem_preco": "ESTIMATIVA_POR_TIPO",
            "modo_pausado": True,
            "revisao_preco_recomendada": True,
            "estrategia": (
                "Estimativa por tipo de peça (sem auditoria de concorrentes). "
                "Criação apenas como rascunho pausado; definir preço real antes de ativar."
            ),
        }

        self._preencher_dossie(
            dossie=dossie,
            resultado=resultado,
        )

        if logger:
            logger.escrever(mensagem)
            logger.escrever(
                "Sem preço confirmado: preenchimento manual necessário."
            )

        return resultado

    @staticmethod
    def _normalizar_texto(texto: str) -> str:
        texto = unicodedata.normalize(
            "NFKD",
            str(texto),
        )

        texto = "".join(
            caractere
            for caractere in texto
            if not unicodedata.combining(caractere)
        )

        return texto.lower()

    def _estimar_por_tipo(self, nome_mercado: str, categoria: str) -> float:
        """Estimativa por tipo de peça para publicação pausada (sem auditoria de concorrentes)."""
        texto = self._normalizar_texto(
            f"{nome_mercado} {categoria}"
        )

        if any(
            termo in texto
            for termo in (
                "multimidia",
                "radio",
                "aparelho de som",
            )
        ):
            return 299.90

        if any(
            termo in texto
            for termo in (
                "lanterna",
                "farol",
                "farois traseiros",
            )
        ):
            return 179.90

        # Kit Code / Imobilizador / Chave codificada = preço alto (DEVE VIR ANTES de "modulo")
        if any(
            termo in texto
            for termo in (
                "kit code",
                "kit codigo",
                "imobilizador",
                "chave codificada",
                "chave programada",
                "kit imobilizador",
            )
        ):
            return 1899.90

        if any(
            termo in texto
            for termo in (
                "modulo",
                "central eletronica",
                "central de injecao",
            )
        ):
            return 249.90

        if "retrovisor" in texto:
            return 199.90

        if any(
            termo in texto
            for termo in (
                "alternador",
                "motor de partida",
                "compressor",
            )
        ):
            return 349.90

        if any(
            termo in texto
            for termo in (
                "sensor",
                "interruptor",
                "macaneta",
                "botao",
            )
        ):
            return 99.90

        return 149.90

    @staticmethod
    def _extrair_precos_validos(
        anuncios: list[dict],
    ) -> list[float]:
        precos = []

        for anuncio in anuncios:
            preco = anuncio.get("preco")

            if (
                isinstance(preco, (int, float))
                and preco > 0
            ):
                precos.append(
                    float(preco)
                )

        return precos

    @staticmethod
    def _identificar_condicao(
        anuncios: list[dict],
    ) -> str:
        condicoes = [
            anuncio.get("condicao")
            for anuncio in anuncios
            if anuncio.get("condicao")
        ]

        if not condicoes:
            return "Não informada"

        contagem = {}

        for condicao in condicoes:
            contagem[condicao] = (
                contagem.get(condicao, 0) + 1
            )

        return max(
            contagem,
            key=contagem.get,
        )

    @staticmethod
    def _preencher_dossie(
        dossie: DossiePeca,
        resultado: dict,
    ) -> None:
        # A origem declarada pelo modelo não comprova o preço. Esta auditoria
        # exige amostras independentes e valores verificados diretamente na API.
        seguranca = avaliar(
            resultado,
            dossie.obter("mercado_livre.anuncios_validos", []),
            dossie.obter("identificacao", {}),
        )
        resultado.update(seguranca)
        if seguranca["revisao_preco_obrigatoria"]:
            dossie.adicionar_aviso(
                mensagem="TRAVA DE PREÇO: " + "; ".join(seguranca["motivos_revisao_preco"]),
                etapa="pricing",
            )
        for campo, valor in resultado.items():
            dossie.definir(
                f"preco.{campo}",
                valor,
            )

