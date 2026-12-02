from __future__ import annotations

"""Trava de preço independente do texto ou da confiança declarada por IA.

Somente dados comprovados diretamente por API de concorrentes poderão liberar
publicação automática. A integração que confirma esses registros deve preencher
fonte='mercado_livre_api_concorrente' e preco_verificado_api=True.
O pesquisador por IA atual NÃO produz essa comprovação: portanto, é revisão.
"""

import math
import re
import unicodedata
from statistics import median
from typing import Any


LIMITE_DISPERSAO = 1.8


def _texto(valor: Any) -> str:
    texto = unicodedata.normalize('NFKD', str(valor or ''))
    return ''.join(c for c in texto if not unicodedata.combining(c)).casefold()


def _codigo(valor: Any) -> str:
    return re.sub(r'[^a-z0-9]', '', _texto(valor))


def _numero(valor: Any) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    valor = float(valor)
    return valor if math.isfinite(valor) and valor > 0 else None


def avaliar(precificacao: dict | None, anuncios: list | None,
            identificacao: dict | None) -> dict:
    precificacao = precificacao if isinstance(precificacao, dict) else {}
    anuncios = anuncios if isinstance(anuncios, list) else []
    identificacao = identificacao if isinstance(identificacao, dict) else {}
    motivos: list[str] = []
    origem = str(precificacao.get('origem_preco') or '')
    preco = _numero(precificacao.get('preco_sugerido'))
    amostra = precificacao.get('quantidade_amostra', 0)
    if preco is None:
        motivos.append('Preço sugerido inexistente ou inválido.')

    # MODO PAUSADO: aceita preço de tabela do vendedor sem exigir OEM verificado
    modo_pausado = precificacao.get('modo_pausado', False) or precificacao.get('decisao_publicacao') == 'PUBLICAR_PAUSADO'
    tabela_vendedor = origem in ('TABELA_VENDEDOR', 'ESTIMATIVA_POR_TIPO', 'AMOSTRA_REDUZIDA')

    if not modo_pausado:
        # Trava rigorosa só para ATIVO automático
        if origem != 'AMOSTRA_CONFIAVEL':
            motivos.append('Preço estimado, amostra reduzida ou origem não comprovada.')
        if isinstance(amostra, bool) or not isinstance(amostra, int) or amostra < 3:
            motivos.append('Menos de três preços comparáveis.')
        minimo = _numero(precificacao.get('preco_minimo'))
        maximo = _numero(precificacao.get('preco_maximo'))
        if minimo is None or maximo is None or maximo < minimo:
            motivos.append('Faixa de preços não verificável.')
        elif maximo / minimo > LIMITE_DISPERSAO:
            motivos.append('Dispersão muito alta entre os preços comparados.')

        oem = _codigo(identificacao.get('codigo_oem'))
        status = _texto(identificacao.get('codigo_oem_status')).upper()
        confianca = _texto(identificacao.get('confianca_leitura_oem')).upper()
        oem_bruto = _texto(identificacao.get('codigo_oem'))
        if (len(oem) < 6 or status != 'CONFIRMADO' or confianca != 'ALTA'
                or re.search(r'\bou\b|serie|séries|\bvarios\b|[,;]', oem_bruto)):
            motivos.append('Código OEM não confirmado de modo inequívoco na peça.')

        verificados: list[tuple[str, float]] = []
        ids: set[str] = set()
        total_precos = 0
        for anuncio in anuncios:
            if not isinstance(anuncio, dict):
                continue
            valor = _numero(anuncio.get('preco'))
            if valor is None:
                continue
            total_precos += 1
            fonte = str(anuncio.get('fonte') or '').strip()
            item_id = str(anuncio.get('id') or '').strip().upper()
            condicao = _texto(anuncio.get('condicao'))
            moeda = str(anuncio.get('moeda') or '').strip().upper()
            codigo_comparavel = _codigo(anuncio.get('codigo_oem'))
            titulo = _codigo(anuncio.get('titulo'))
            codigo_igual = bool(oem and (codigo_comparavel == oem or oem in titulo))
            if (fonte != 'mercado_livre_api_concorrente'
                    or anuncio.get('preco_verificado_api') is not True
                    or not re.fullmatch(r'MLB\d{6,}', item_id)
                    or item_id in ids or moeda != 'BRL'
                    or condicao not in {'usado', 'used'} or not codigo_igual):
                continue
            ids.add(item_id)
            verificados.append((item_id, valor))

        if len(verificados) < 3 or len(verificados) != total_precos or total_precos != amostra:
            motivos.append('Não existem três anúncios independentes, com mesmo OEM e preço conferido diretamente na API.')
        elif preco is not None:
            mediana_api = median(valor for _, valor in verificados)
            mediana_calculada = _numero(precificacao.get('preco_mediano'))
            if mediana_calculada is None or abs(mediana_calculada - mediana_api) / mediana_api > .01:
                motivos.append('Mediana registrada não confere com os preços comprovados.')
            elif preco < mediana_api * .85:
                motivos.append('Preço sugerido fica mais de 15% abaixo da mediana comprovada.')
    else:
        # PAUSADO: só valida se tem preço numérico positivo
        if tabela_vendedor and preco is not None and preco > 0:
            # Aceita - avisos apenas informativos
            if origem != 'AMOSTRA_CONFIAVEL':
                motivos.append('INFO: Preço de tabela do vendedor (sem auditoria de concorrentes).')
        else:
            motivos.append('Preço inválido para publicação pausada.')

    return {
        'autorizado_ativar_automaticamente': not motivos and not modo_pausado,
        'revisao_preco_obrigatoria': bool(motivos) and not modo_pausado,
        'motivos_revisao_preco': motivos,
        'comparaveis_verificados_api': len(verificados) if 'verificados' in locals() else 0,
        'politica_preco': 'TRAVA_PRECO_V1',
        'modo_pausado': modo_pausado,
    }


def exige_revisao(anuncio: dict) -> str | None:
    """Bloqueia criação em caso de dúvidas: não criar ativo para pausar depois."""
    if not isinstance(anuncio, dict):
        return 'Anúncio inválido.'
    preco = anuncio.get('precificacao')
    if not isinstance(preco, dict):
        return 'Anúncio sem auditoria de preço.'
    if preco.get('politica_preco') != 'TRAVA_PRECO_V1':
        return 'Anúncio antigo sem nova trava de preço.'
    if (preco.get('revisao_preco_obrigatoria') is not False
            or preco.get('autorizado_ativar_automaticamente') is not True):
        motivos = preco.get('motivos_revisao_preco') or []
        return '; '.join(str(x) for x in motivos) or 'Preço não verificado.'
    if anuncio.get('decisao_publicacao') != 'PUBLICAR_ATIVO':
        return 'Publicação não foi autorizada como ativa pela análise.'
    if preco.get('origem_preco') != 'AMOSTRA_CONFIAVEL' or preco.get('preco_aproximado') is not False:
        return 'Origem do preço não é uma amostra confiável auditada.'
    if (isinstance(preco.get('quantidade_amostra'), bool)
            or not isinstance(preco.get('quantidade_amostra'), int)
            or preco['quantidade_amostra'] < 3
            or not isinstance(preco.get('comparaveis_verificados_api'), int)
            or preco['comparaveis_verificados_api'] < 3):
        return 'Quantidade insuficiente de comparáveis conferidos.'
    valor_anuncio = _numero((anuncio.get('anuncio') or {}).get('preco'))
    valor_auditado = _numero(preco.get('preco_sugerido'))
    if valor_anuncio is None or valor_auditado is None or abs(valor_anuncio - valor_auditado) > .009:
        return 'Preço final diverge do preço auditado ou é inválido.'
    return None
