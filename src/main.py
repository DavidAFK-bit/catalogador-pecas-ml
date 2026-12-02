from __future__ import annotations

from copy import deepcopy
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from critical_validator import CriticalValidator
from dossier import DossiePeca
from logger import HermesLogger
from mercadolivre import MercadoLivreAnalyzer
from pricing import PricingAnalyzer
from research import ResearchAnalyzer
from vision import VisionAnalyzer


PROJECT_ID = "vigilant-cider-504517-t0"
LOCATION = "global"
MODEL = "gemini-3.5-flash-lite"

PASTA_RESULTADOS = Path(
    r"C:\Users\ldavi\.hermes\skills"
    r"\catalogador-pecas-ml\resultados"
)


def normalizar_nome_pasta(nome: str) -> str:
    nome = nome.strip().lower()

    nome = re.sub(
        r"[^a-z0-9áàâãéêíóôõúç_-]+",
        "-",
        nome,
        flags=re.IGNORECASE,
    )

    nome = re.sub(r"-+", "-", nome)

    return nome.strip("-") or "peca"


def criar_nome_processo(pasta_imagens: Path, drive_folder_id: str | None = None) -> str:
    data_hora = datetime.now().strftime("%Y%m%d-%H%M%S")
    nome = normalizar_nome_pasta(pasta_imagens.name)

    # Extract drive folder ID from path if not provided
    if not drive_folder_id:
        try:
            parts = pasta_imagens.parts
            if "_drive_downloads" in parts:
                idx = parts.index("_drive_downloads")
                if idx + 1 < len(parts):
                    drive_folder_id = parts[idx + 1]
        except Exception:
            pass

    if drive_folder_id:
        return f"{drive_folder_id}-{nome}-{data_hora}"
    return f"{nome}-{data_hora}"


def adicionar_pendencia(
    pendencias: list[str],
    valor: Any,
) -> None:
    if valor is None:
        return

    if isinstance(valor, str):
        texto = valor.strip()

    elif isinstance(valor, dict):
        dado = valor.get(
            "dado",
            valor.get(
                "mensagem",
                "Pendência não identificada",
            ),
        )

        motivo = valor.get("motivo")

        texto = str(dado).strip()

        if motivo:
            texto = f"{texto}: {str(motivo).strip()}"

    else:
        texto = str(valor).strip()

    if texto and texto not in pendencias:
        pendencias.append(texto)


def gerar_pendencias(
    dossie: DossiePeca,
) -> list[str]:
    pendencias: list[str] = []

    preco_sugerido = dossie.obter(
        "preco.preco_sugerido"
    )

    categoria_validada = dossie.obter(
        "mercado_livre.categoria_validada",
        False,
    )

    category_id = dossie.obter(
        "mercado_livre.category_id"
    )

    liberado = dossie.obter(
        "validacao_critica.liberado_para_revisao",
        False,
    )

    if preco_sugerido is None:
        adicionar_pendencia(
            pendencias,
            "Preço sugerido ainda não calculado.",
        )

    if not categoria_validada:
        adicionar_pendencia(
            pendencias,
            "Categoria do Mercado Livre ainda não validada.",
        )

    if not category_id:
        adicionar_pendencia(
            pendencias,
            "Category ID do Mercado Livre ainda não definido.",
        )

    if not liberado:
        adicionar_pendencia(
            pendencias,
            "Identificação ainda não liberada para revisão.",
        )

    avisos = dossie.obter(
        "processamento.avisos",
        [],
    )

    for aviso in avisos:
        if isinstance(aviso, dict):
            adicionar_pendencia(
                pendencias,
                aviso.get("mensagem"),
            )
        else:
            adicionar_pendencia(
                pendencias,
                aviso,
            )

    return pendencias


def determinar_status_final(
    dossie: DossiePeca,
) -> str:
    erros = dossie.obter(
        "processamento.erros",
        [],
    )

    if erros:
        return "ERRO"

    if gerar_pendencias(dossie):
        return "CONCLUIDO_COM_PENDENCIAS"

    return "CONCLUIDO"


def gerar_compatibilidades(
    dossie: DossiePeca,
) -> list[dict[str, Any]]:
    resultado: list[dict[str, Any]] = []

    confirmadas = dossie.obter(
        "compatibilidades.confirmadas",
        [],
    )

    provaveis = dossie.obter(
        "compatibilidades.provaveis",
        [],
    )

    for compatibilidade in confirmadas:
        item = dict(compatibilidade)
        item["status"] = "CONFIRMADA"
        resultado.append(item)

    for compatibilidade in provaveis:
        item = dict(compatibilidade)
        item["status"] = "PROVAVEL"
        resultado.append(item)

    return resultado


def gerar_anuncio(
    dossie: DossiePeca,
    status: str,
) -> dict[str, Any]:
    titulo = dossie.obter(
        "mercado_livre.titulo_sugerido"
    )

    nome_mercado = dossie.obter(
        "identificacao.nome_mercado"
    )

    codigo_oem = dossie.obter(
        "identificacao.codigo_oem"
    )

    # A public-facing title must not assert unconfirmed vehicle applications.
    if not dossie.obter("compatibilidades.confirmadas", []) or dossie.obter("pesquisa.conflitos", []):
        titulo = " ".join(str(x).strip() for x in (nome_mercado, codigo_oem) if x)[:60]
        dossie.definir("mercado_livre.titulo_sugerido", titulo)

    preco = dossie.obter(
        "preco.preco_sugerido"
    )

    category_id = dossie.obter(
        "mercado_livre.category_id"
    )

    liberado = dossie.obter(
        "validacao_critica.liberado_para_revisao",
        False,
    )

    pontuacao = int(
        dossie.obter(
            "validacao_critica.pontuacao",
            0,
        )
        or 0
    )

    repesquisa = dossie.obter(
        "repesquisa",
        {
            "realizada": False,
            "pontuacao_inicial": pontuacao,
            "pontuacao_repesquisa": None,
            "pontuacao_final": pontuacao,
            "resultado_utilizado": "PRIMEIRA_PESQUISA",
        },
    )

    repesquisa_realizada = bool(
        repesquisa.get("realizada", False)
        if isinstance(repesquisa, dict)
        else False
    )

    publicar_pausado = bool(
        repesquisa_realizada
        and pontuacao < 50
    )

    # OEM e caracteristicas opcionais ausentes nao impedem preparar rascunho.
    # Publicacao ATIVA continua exigindo auditoria de preco independente.
    categoria_validada = dossie.obter('mercado_livre.categoria_validada', False) is True
    pronto_para_hermes = bool((nome_mercado or titulo) and category_id and categoria_validada and liberado and not dossie.obter("pesquisa.conflitos", []))
    possui_dados_minimos = bool(
        pronto_para_hermes
        and titulo
        and isinstance(preco, (int, float))
        and not isinstance(preco, bool)
        and preco > 0
    )

    # Preço inseguro é rascunho local. O ML atual cria ativo e só depois
    # envia PUT paused; esse intervalo não é aceitável para preços duvidosos.
    preco_liberado = bool(dossie.obter("preco.autorizado_ativar_automaticamente", False))
    pronto_para_publicacao = bool(possui_dados_minimos and preco_liberado and not publicar_pausado and liberado and not dossie.obter("pesquisa.conflitos", []))

    if possui_dados_minimos and (not preco_liberado or publicar_pausado):
        decisao_publicacao = "REVISAR_PRECO"
        status_inicial_mercado_livre = None
    elif pronto_para_publicacao:
        decisao_publicacao = "PUBLICAR_ATIVO"
        status_inicial_mercado_livre = "active"
    else:
        decisao_publicacao = "AGUARDAR_DADOS"
        status_inicial_mercado_livre = None

    generico = dossie.obter("preco.preco_generico", False) is True
    if generico:
        pronto_para_publicacao = False
        decisao_publicacao = "PUBLICAR_PAUSADO"
        status_inicial_mercado_livre = "paused"

    return {
        "schema_version": "1.0",
        "gerado_em": datetime.now().isoformat(
            timespec="seconds"
        ),
        "status_processamento": status,
        "pronto_para_hermes": pronto_para_hermes,
        "pronto_para_publicacao": pronto_para_publicacao,
        "decisao_publicacao": decisao_publicacao,
        "status_inicial_mercado_livre": status_inicial_mercado_livre,
        "repesquisa": repesquisa,
        "identificacao": {
            "nome_mercado": nome_mercado,
            "nome_tecnico": dossie.obter(
                "identificacao.nome_tecnico"
            ),
            "marca": dossie.obter(
                "identificacao.marca"
            ),
            "fabricante": dossie.obter(
                "identificacao.fabricante"
            ),
            "codigo_oem": codigo_oem,
            "codigo_oem_status": dossie.obter(
                "identificacao.codigo_oem_status"
            ),
            "codigo_oem_candidatos": dossie.obter(
                "identificacao.codigo_oem_candidatos",
                [],
            ),
            "confianca_leitura_oem": dossie.obter(
                "identificacao.confianca_leitura_oem"
            ),
            "codigos_visiveis": dossie.obter(
                "identificacao.codigos_visiveis",
                [],
            ),
            "inscricoes_visiveis": dossie.obter(
                "identificacao.inscricoes_visiveis",
                [],
            ),
            "numero_serie": dossie.obter(
                "identificacao.numero_serie"
            ),
            "condicao_aparente": dossie.obter(
                "identificacao.condicao_aparente"
            ),
        },
        "compatibilidades": gerar_compatibilidades(
            dossie
        ),
        "anuncio": {
            "titulo": titulo,
            "descricao": 'EVITE ERROS: Confirme a Compatibilidade Antes de Comprar!\n\nEstá na dúvida se esta peça serve perfeitamente no seu carro? Nós te ajudamos!\n\nTemos uma equipe de especialistas pronta para consultar o número do chassi do seu veículo. Assim, você faz uma compra segura e sem dores de cabeça com trocas ou devoluções. É só nos chamar no campo de perguntas!\n\nDetalhes Importantes do Produto\n\nVerificação Obrigatória: É indispensável que o código (numeração) da peça que você precisa seja exatamente igual ao do nosso anúncio. Se os códigos não baterem, a peça não servirá.\n\nEstado da Peça: Produto original usado, em excelentes condições e funcionando perfeitamente.\n\nTransparência: As fotos do anúncio são reais, mostrando o estado exato do produto.\n\nProcedência: Peça legalizada, vinda de um amplo estoque de nacionais e importados, com emissão de Nota Fiscal.\n\nInstalação e Recomendações\n\nAtenção: Para garantir o bom funcionamento e não perder a garantia, a instalação deve ser realizada por um profissional especializado. Não nos responsabilizamos por mau uso ou instalação incorreta do produto.\n\nTem alguma dúvida? Deixe sua pergunta logo abaixo. Estamos à disposição para ajudar você a encontrar a peça certa!',
            "condicao": (
                dossie.obter(
                    "identificacao.condicao_aparente"
                )
                or "Usado"
            ),
            "preco": preco,
            "moeda": "BRL",
            "categoria": dossie.obter(
                "mercado_livre.categoria_sugerida"
            ),
            "category_id": category_id,
            "quantidade": 1,
        },
        "precificacao": dossie.obter(
            "preco",
            {},
        ),
        "validacao": dossie.obter(
            "validacao_critica",
            {},
        ),
        "pendencias": gerar_pendencias(
            dossie
        ),
    }


def salvar_anuncio(
    dossie: DossiePeca,
    status: str,
) -> tuple[Path, dict[str, Any]]:
    anuncio = gerar_anuncio(
        dossie=dossie,
        status=status,
    )

    caminho = (
        dossie.pasta_resultado
        / "anuncio.json"
    )

    caminho.write_text(
        json.dumps(
            anuncio,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    dossie.definir(
        "saida_hermes.dados_prontos",
        anuncio["pronto_para_hermes"],
    )

    dossie.definir(
        "saida_hermes.arquivo_anuncio",
        str(caminho),
    )

    return caminho, anuncio


def executar_pipeline(
    pasta_imagens: Path,
    desconto: float = 14.0,
    minimo_amostra: int = 3,
    consultar_mercado_livre: bool = True,
    drive_folder_id: str | None = None,
    metadados_estado: dict | None = None,
) -> dict[str, Any]:
    pasta_imagens = Path(
        pasta_imagens
    ).resolve()

    if not pasta_imagens.exists():
        raise FileNotFoundError(
            f"A pasta não existe: {pasta_imagens}"
        )

    if not pasta_imagens.is_dir():
        raise NotADirectoryError(
            f"O caminho não é uma pasta: {pasta_imagens}"
        )

    nome_processo = criar_nome_processo(
        pasta_imagens,
        drive_folder_id=drive_folder_id,
    )

    pasta_resultado = (
        PASTA_RESULTADOS
        / nome_processo
    )

    dossie = DossiePeca(
        pasta_resultado=pasta_resultado,
        nome_processo=nome_processo,
    )
    
    # Store drive_folder_id in dossie for later use in override
    if drive_folder_id:
        dossie.definir("processamento.drive_folder_id", drive_folder_id)
    
    # Inject metadata from state into dossie
        if metadados_estado:
            print(f"DEBUG main.py metadados_estado: {metadados_estado}")
            if "identificacao" not in dossie.dados:
                dossie.dados["identificacao"] = {}
            # Suporta tanto chaves em inglês (brand) quanto em português (marca)
            marca = metadados_estado.get("brand") or metadados_estado.get("marca")
            if marca:
                dossie.definir("identificacao.marca", marca)
                dossie.definir("identificacao.brand", marca)
            part_number = metadados_estado.get("part_number")
            if part_number:
                dossie.definir("identificacao.part_number", part_number)
                dossie.definir("identificacao.numero_peca", part_number)
            if metadados_estado.get("modelo"):
                dossie.definir("identificacao.modelo", metadados_estado["modelo"])
            if metadados_estado.get("veiculo"):
                dossie.definir("identificacao.veiculo", metadados_estado["veiculo"])
            codigo_oem = metadados_estado.get("codigo_oem")
            if codigo_oem:
                dossie.definir("identificacao.codigo_oem", codigo_oem)
            # Também injeta status e confiança do OEM se existirem
            if metadados_estado.get("codigo_oem_status"):
                dossie.definir("identificacao.codigo_oem_status", metadados_estado["codigo_oem_status"])
            if metadados_estado.get("confianca_leitura_oem"):
                dossie.definir("identificacao.confianca_leitura_oem", metadados_estado["confianca_leitura_oem"])
            if metadados_estado.get("codigo_oem_candidatos"):
                dossie.definir("identificacao.codigo_oem_candidatos", metadados_estado["codigo_oem_candidatos"])
            # Inject package dimensions from state into anuncio
            if "anuncio" not in dossie.dados:
                dossie.dados["anuncio"] = {}
            dimensoes = {
                "altura_embalagem": metadados_estado.get("altura_embalagem"),
                "comprimento_embalagem": metadados_estado.get("comprimento_embalagem"),
                "largura_embalagem": metadados_estado.get("largura_embalagem"),
                "peso_embalagem": metadados_estado.get("peso_embalagem"),
            }
            for k, v in dimensoes.items():
                if v:
                    dossie.definir(f"anuncio.{k}", v)
            print(f"Pre-injected metadata from state: {metadados_estado}")

    logger = HermesLogger(
        pasta_resultado=pasta_resultado
    )

    vision = VisionAnalyzer(
        project_id=PROJECT_ID,
        location=LOCATION,
        model=MODEL,
    )

    research = ResearchAnalyzer(
        project_id=PROJECT_ID,
        location=LOCATION,
        model=MODEL,
    )

    validator = CriticalValidator()

    mercado_livre = MercadoLivreAnalyzer(
        limite_resultados=20
    )

    pricing = PricingAnalyzer(
        desconto_percentual=desconto,
        minimo_amostra=minimo_amostra,
    )

    status = "EM_PROCESSAMENTO"
    codigo_saida = 0
    erro_principal = None

    logger.etapa("Início do processamento")
    logger.escrever(
        f"Pasta de imagens: {pasta_imagens}"
    )
    logger.escrever(
        f"Pasta de resultado: {pasta_resultado}"
    )

    try:
        vision.analisar(
            pasta_imagens=pasta_imagens,
            dossie=dossie,
            logger=logger,
        )

        dossie.salvar_json()

        estado_apos_visao = deepcopy(dossie.dados)


        # === RE-INJECT IDENTIFICAÇÃO APÓS VISION (antes do Validator) ===
        # O Vision pode sobrescrever identificação; restauramos o que sabemos ser confirmado
        if metadados_estado:
            print(f"Re-injectando identificação após Vision: {metadados_estado}")
            if "identificacao" not in dossie.dados:
                dossie.dados["identificacao"] = {}
            marca = metadados_estado.get("brand") or metadados_estado.get("marca")
            if marca:
                dossie.definir("identificacao.marca", marca)
                dossie.definir("identificacao.brand", marca)
            part_number = metadados_estado.get("part_number")
            if part_number:
                dossie.definir("identificacao.part_number", part_number)
                dossie.definir("identificacao.numero_peca", part_number)
            codigo_oem = metadados_estado.get("codigo_oem")
            if codigo_oem:
                dossie.definir("identificacao.codigo_oem", codigo_oem)
            if metadados_estado.get("codigo_oem_status"):
                dossie.definir("identificacao.codigo_oem_status", metadados_estado["codigo_oem_status"])
            if metadados_estado.get("confianca_leitura_oem"):
                dossie.definir("identificacao.confianca_leitura_oem", metadados_estado["confianca_leitura_oem"])
            if metadados_estado.get("codigo_oem_candidatos"):
                dossie.definir("identificacao.codigo_oem_candidatos", metadados_estado["codigo_oem_candidatos"])

        # Categorias não são mais forçadas por ID de pasta.
        # O Mercado Livre Analyzer deve escolher dinamicamente uma categoria
        # segura de autopeças para carro/caminhonete e sem catálogo obrigatório.
        cat_id = None

        research.pesquisar(
            dossie=dossie,
            logger=logger,
        )

        # === RE-APLY OVERRIDE APOS PESQUISA (caso research sobrescreva) ===
        # Use the drive_folder_id passed to the function (stored in dossie)
        drive_folder_id = dossie.obter("processamento.drive_folder_id", "")
        if not drive_folder_id:
            # Fallback: try to parse from process name (new format: {drive_folder_id}-{nome}-{data_hora})
            process_name = dossie.obter("processamento.nome", "")
            if process_name:
                # Since drive_folder_id may contain dashes, we need a different approach
                # Look up in override_cats keys
                override_cats_keys = [
                    "1ULr7fZ5JGPQfE1Zyyqis70nXAahRGzKs",
                    "1XQlO0jWOot-o1ieDPl_bCQIDcf94WJex",
                    "1SyVOHx_71_Z0U8UDjPIPZOKAod92pAqv",
                    "1LX4Oystn9Z6K9IOnFsMex9B01hC0MhN7",
                    "1dOJBuEYQiHE4o9hPhLhRM04BAeQo7HWW",
                    "1cZefSHDg8xDO8Y4pKSCBkxIdUvimNUlT",
                    "1wu_yF663r7SdtvmDpOjyVrM-9GWuydGT",
                    "1jHhZ2cJailJ6Bn9w-SoSyGSOH7lLjz62",
                    "1c1NOZbFoS0yLVED-rqHzs-Nr-4U9YMgh",
                    "1D5w5Uww0P3udEG1po13QRcKLZwL5sULj",
                    "1KqTBbH_U9zYvgznE3mk58imuBuxufeuS",
                    "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u",
                ]
                for key in override_cats_keys:
                    if process_name.startswith(key + "-"):
                        drive_folder_id = key
                        break

        override_cats = {
            "1ULr7fZ5JGPQfE1Zyyqis70nXAahRGzKs": "MLB194430",
            "1XQlO0jWOot-o1ieDPl_bCQIDcf94WJex": "MLB193933",
            "1SyVOHx_71_Z0U8UDjPIPZOKAod92pAqv": "MLB433652",
            "1LX4Oystn9Z6K9IOnFsMex9B01hC0MhN7": "MLB115601",
            "1dOJBuEYQiHE4o9hPhLhRM04BAeQo7HWW": "MLB433652",
            "1cZefSHDg8xDO8Y4pKSCBkxIdUvimNUlT": "MLB194772",
            "1wu_yF663r7SdtvmDpOjyVrM-9GWuydGT": "MLB194431",
            "1jHhZ2cJailJ6Bn9w-SoSyGSOH7lLjz62": "MLB431318",
            "1c1NOZbFoS0yLVED-rqHzs-Nr-4U9YMgh": "MLB428983",
            "1D5w5Uww0P3udEG1po13QRcKLZwL5sULj": "MLB456284",
            "1KqTBbH_U9zYvgznE3mk58imuBuxufeuS": "MLB194430",
            "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u": "MLB63687",
            "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX": "MLB191714",
            "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH": "MLB194431",
            "1Rp7QHW57pSMqCBOWOYkui69zOg5mriKj": "MLB270295",
            "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v": "MLB63687",
            "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3": "MLB192572",
            "1fDiCsEeICsVglR5fzgl8VpGQo1HbqaL8": "MLB194431",
        }

        cat_id = override_cats.get(drive_folder_id)

        if cat_id:
            dossie.definir("mercado_livre.category_id", cat_id)
            dossie.definir("mercado_livre.categoria_sugerida", "Colunas e Copos" if drive_folder_id == "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u" else "Elétrico" if drive_folder_id == "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX" else "Fechaduras de Portas" if drive_folder_id == "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH" else "Triângulos de Segurança" if drive_folder_id == "1Rp7QHW57pSMqCBOWOYkui69zOg5mriKj" else "Colunas e Copos" if drive_folder_id == "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v" else "Módulo de Injeção" if drive_folder_id == "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3" else "Molduras" if drive_folder_id == "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u" else "Fechadura de Capos" if drive_folder_id == "1ULr7fZ5JGPQfE1Zyyqis70nXAahRGzKs" else "Tubos de Entrada de Ar" if drive_folder_id == "1XQlO0jWOot-o1ieDPl_bCQIDcf94WJex" else "Outros - Sistema Eletrico" if drive_folder_id in ("1SyVOHx_71_Z0U8UDjPIPZOKAod92pAqv", "1dOJBuEYQiHE4o9hPhLhRM04BAeQo7HWW") else "De Espelhos Laterais" if drive_folder_id == "1LX4Oystn9Z6K9IOnFsMex9B01hC0MhN7" else "Abertura Tanque de Combustivel" if drive_folder_id == "1cZefSHDg8xDO8Y4pKSCBkxIdUvimNUlT" else "Fechaduras de Portas" if drive_folder_id == "1wu_yF663r7SdtvmDpOjyVrM-9GWuydGT" else "Modulos de Fusiveis" if drive_folder_id == "1jHhZ2cJailJ6Bn9w-SoSyGSOH7lLjz62" else "Maconetas para Portas" if drive_folder_id == "1c1NOZbFoS0yLVED-rqHzs-Nr-4U9YMgh" else "Bombas de Combustivel" if drive_folder_id == "1D5w5Uww0P3udEG1po13QRcKLZwL5sULj" else "Fechaduras de Portas" if drive_folder_id == "1fDiCsEeICsVglR5fzgl8VpGQo1HbqaL8" else "Fechadura de Capos" if drive_folder_id == "1KqTBbH_U9zYvgznE3mk58imuBuxufeuS" else "Fechadura de Capos")
            dossie.definir("mercado_livre.categoria_validada", True)
            # Set VEHICLE_TYPE for categories that require it
            if drive_folder_id in ("15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u", "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX", "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH", "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v", "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3"):
                dossie.definir("mercado_livre.atributos.VEHICLE_TYPE", "11377043")
            logger.escrever(f"OVERRIDE (pos-pesquisa): Categoria forcada para {cat_id} na pasta {drive_folder_id}")

        dossie.salvar_json()

        validator.validar(
            dossie=dossie,
            logger=logger,
        )

        pontuacao_inicial = int(
            dossie.obter(
                "validacao_critica.pontuacao",
                0,
            )
            or 0
        )

        estado_primeira_pesquisa = deepcopy(dossie.dados)

        dossie.definir("repesquisa.realizada", False)
        dossie.definir(
            "repesquisa.pontuacao_inicial",
            pontuacao_inicial,
        )
        dossie.definir(
            "repesquisa.pontuacao_repesquisa",
            None,
        )
        dossie.definir(
            "repesquisa.pontuacao_final",
            pontuacao_inicial,
        )
        dossie.definir(
            "repesquisa.resultado_utilizado",
            "PRIMEIRA_PESQUISA",
        )

        if pontuacao_inicial < 50 and not getattr(research, "_evidencia_web", None):
            logger.etapa("Repesquisa automática")
            logger.escrever(
                "Pontuação inicial abaixo de 50%. "
                "Executando uma única repesquisa."
            )

            dossie.dados = deepcopy(estado_apos_visao)

            research.pesquisar(
                dossie=dossie,
                logger=logger,
            )

            # Reaplica o override manual, se existir, porque a repesquisa
            # parte novamente do estado logo após a visão.
            if cat_id:
                dossie.definir("mercado_livre.category_id", cat_id)
                dossie.definir("mercado_livre.categoria_validada", True)
                # Set VEHICLE_TYPE for categories that require it
                if drive_folder_id in ("15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u", "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX", "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH", "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v", "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3"):
                    dossie.definir("mercado_livre.atributos.VEHICLE_TYPE", "11377043")

            validator.validar(
                dossie=dossie,
                logger=logger,
            )

            pontuacao_repesquisa = int(
                dossie.obter(
                    "validacao_critica.pontuacao",
                    0,
                )
                or 0
            )

            estado_repesquisa = deepcopy(dossie.dados)

            if pontuacao_repesquisa >= pontuacao_inicial:
                dossie.dados = estado_repesquisa
                pontuacao_final = pontuacao_repesquisa
                resultado_utilizado = "REPESQUISA"
            else:
                dossie.dados = estado_primeira_pesquisa
                pontuacao_final = pontuacao_inicial
                resultado_utilizado = "PRIMEIRA_PESQUISA"

            dossie.definir("repesquisa.realizada", True)
            dossie.definir(
                "repesquisa.pontuacao_inicial",
                pontuacao_inicial,
            )
            dossie.definir(
                "repesquisa.pontuacao_repesquisa",
                pontuacao_repesquisa,
            )
            dossie.definir(
                "repesquisa.pontuacao_final",
                pontuacao_final,
            )
            dossie.definir(
                "repesquisa.resultado_utilizado",
                resultado_utilizado,
            )

            logger.escrever(
                "Repesquisa concluída. "
                f"Inicial: {pontuacao_inicial}%. "
                f"Repesquisa: {pontuacao_repesquisa}%. "
                f"Resultado mantido: {resultado_utilizado} "
                f"({pontuacao_final}%)."
            )

        dossie.salvar_json()

        # Override manual continua tendo prioridade sobre o preditor.
        # Aplica ANTES da pesquisa para que a categoria manual seja respeitada
        if cat_id:
            dossie.definir("mercado_livre.category_id", cat_id)
            dossie.definir("mercado_livre.categoria_validada", True)

        if consultar_mercado_livre:
            mercado_livre.pesquisar(
                dossie=dossie,
                logger=logger,
            )

        # Re-aplica override APÓS pesquisa (caso pesquisa sobrescreva)
        if cat_id:
            dossie.definir("mercado_livre.category_id", cat_id)
            dossie.definir("mercado_livre.categoria_validada", True)
            dossie.definir("mercado_livre.categoria_sugerida", "Colunas e Copos" if drive_folder_id == "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u" else "Elétrico" if drive_folder_id == "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX" else "Fechaduras de Portas" if drive_folder_id == "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH" else "Triângulos de Segurança" if drive_folder_id == "1Rp7QHW57pSMqCBOWOYkui69zOg5mriKj" else "Colunas e Copos" if drive_folder_id == "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v" else "Módulo de Injeção" if drive_folder_id == "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3" else "Molduras" if drive_folder_id == "15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u" else "Fechadura de Capos" if drive_folder_id == "1ULr7fZ5JGPQfE1Zyyqis70nXAahRGzKs" else "Tubos de Entrada de Ar" if drive_folder_id == "1XQlO0jWOot-o1ieDPl_bCQIDcf94WJex" else "Outros - Sistema Eletrico" if drive_folder_id in ("1SyVOHx_71_Z0U8UDjPIPZOKAod92pAqv", "1dOJBuEYQiHE4o9hPhLhRM04BAeQo7HWW") else "De Espelhos Laterais" if drive_folder_id == "1LX4Oystn9Z6K9IOnFsMex9B01hC0MhN7" else "Abertura Tanque de Combustivel" if drive_folder_id == "1cZefSHDg8xDO8Y4pKSCBkxIdUvimNUlT" else "Fechaduras de Portas" if drive_folder_id == "1wu_yF663r7SdtvmDpOjyVrM-9GWuydGT" else "Modulos de Fusiveis" if drive_folder_id == "1jHhZ2cJailJ6Bn9w-SoSyGSOH7lLjz62" else "Maconetas para Portas" if drive_folder_id == "1c1NOZbFoS0yLVED-rqHzs-Nr-4U9YMgh" else "Bombas de Combustivel" if drive_folder_id == "1D5w5Uww0P3udEG1po13QRcKLZwL5sULj" else "Fechaduras de Portas" if drive_folder_id == "1fDiCsEeICsVglR5fzgl8VpGQo1HbqaL8" else "Fechadura de Capos" if drive_folder_id == "1KqTBbH_U9zYvgznE3mk58imuBuxufeuS" else "Fechadura de Capos")
            # Set VEHICLE_TYPE for categories that require it
            if drive_folder_id in ("15OeOKRXFTXq81MjEV-YI6ogJIu6n7B3u", "1j6S3ZrXrh31O0EENpdICzENv8RcSRZnX", "127sjfh8h1ennNjrb8gcxg1YzI-KUXQEH", "1iXkzDLw9StCFEeTaGKX106XUOyFTsv5v", "1-se2d1uFOu2D6I34fBQAHf6Bj3-4Vmk3"):
                dossie.definir("mercado_livre.atributos.VEHICLE_TYPE", "11377043")
            logger.escrever(f"OVERRIDE (pos-pesquisa-mercado-livre): Categoria forcada para {cat_id}")

        pricing.calcular(
            dossie=dossie,
            logger=logger,
        )

        validator.validar(
            dossie=dossie,
            logger=logger,
        )

    except KeyboardInterrupt:
        status = "CANCELADO"
        codigo_saida = 130
        erro_principal = (
            "Processamento interrompido pelo usuário."
        )

        dossie.adicionar_erro(
            mensagem=erro_principal,
            etapa="main",
        )

    except Exception as erro:
        status = "ERRO"
        codigo_saida = 1
        erro_principal = (
            f"{type(erro).__name__}: {erro}"
        )

        logger.etapa("Erro no processamento")
        logger.escrever(erro_principal)

        dossie.adicionar_erro(
            mensagem=erro_principal,
            etapa="main",
        )

    if status == "EM_PROCESSAMENTO":
        previa = gerar_anuncio(dossie, status)
        status = "PRONTO_PARA_PUBLICAR" if previa["pronto_para_publicacao"] else "PRONTO_COM_PENDENCIAS"

    anuncio_path, anuncio = salvar_anuncio(
        dossie=dossie,
        status=status,
    )

    dossie.finalizar(status=status)

    caminho_dossie = dossie.salvar_json()
    caminho_resumo = dossie.salvar_resumo()

    resultado = {
        "codigo_saida": codigo_saida,
        "status": status,
        "erro": erro_principal,
        "pasta_resultado": str(
            pasta_resultado
        ),
        "arquivos": {
            "dossie": str(caminho_dossie),
            "resumo": str(caminho_resumo),
            "anuncio": str(anuncio_path),
            "log": str(
                pasta_resultado / "log.txt"
            ),
        },
        "codigo_oem": dossie.obter(
            "identificacao.codigo_oem"
        ),
        "nome_mercado": dossie.obter(
            "identificacao.nome_mercado"
        ),
        "pontuacao": dossie.obter(
            "validacao_critica.pontuacao"
        ),
        "classificacao": dossie.obter(
            "validacao_critica.classificacao"
        ),
        "preco_sugerido": dossie.obter(
            "preco.preco_sugerido"
        ),
        "pronto_para_hermes": anuncio[
            "pronto_para_hermes"
        ],
        "pronto_para_publicacao": anuncio[
            "pronto_para_publicacao"
        ],
        "decisao_publicacao": anuncio.get(
            "decisao_publicacao"
        ),
        "status_inicial_mercado_livre": anuncio.get(
            "status_inicial_mercado_livre"
        ),
        "repesquisa": anuncio.get("repesquisa", {}),
        "pendencias": anuncio["pendencias"],
    }

    caminho_resultado = (
        pasta_resultado
        / "resultado_execucao.json"
    )

    resultado["arquivos"][
        "resultado_execucao"
    ] = str(caminho_resultado)

    caminho_resultado.write_text(
        json.dumps(
            resultado,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    logger.etapa("Processamento finalizado")
    logger.escrever(f"Status final: {status}")
    logger.escrever(
        f"Dossiê: {caminho_dossie}"
    )
    logger.escrever(
        f"Resumo: {caminho_resumo}"
    )
    logger.escrever(
        f"Anúncio: {anuncio_path}"
    )

    return resultado


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Backend de catalogação de peças automotivas."
        )
    )

    parser.add_argument(
        "pasta_imagens",
        type=Path,
    )

    parser.add_argument(
        "--desconto",
        type=float,
        default=14.0,
    )

    parser.add_argument(
        "--minimo-amostra",
        type=int,
        default=3,
    )

    parser.add_argument(
        "--sem-mercado-livre",
        action="store_true",
    )

    parser.add_argument(
        "--modo-hermes",
        action="store_true",
    )

    return parser


def main() -> None:
    argumentos = criar_parser().parse_args()

    try:
        resultado = executar_pipeline(
            pasta_imagens=argumentos.pasta_imagens,
            desconto=argumentos.desconto,
            minimo_amostra=argumentos.minimo_amostra,
            consultar_mercado_livre=(
                not argumentos.sem_mercado_livre
            ),
        )

    except Exception as erro:
        print(
            json.dumps(
                {
                    "codigo_saida": 1,
                    "status": "ERRO",
                    "erro": (
                        f"{type(erro).__name__}: {erro}"
                    ),
                },
                ensure_ascii=False,
                indent=None
                if argumentos.modo_hermes
                else 2,
            )
        )

        sys.exit(1)

    print(
        json.dumps(
            resultado,
            ensure_ascii=False,
            indent=None
            if argumentos.modo_hermes
            else 2,
        )
    )

    sys.exit(
        resultado["codigo_saida"]
    )


if __name__ == "__main__":
    main()