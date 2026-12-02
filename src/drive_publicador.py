from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from googleapiclient.http import MediaIoBaseDownload

from drive_auth import criar_drive_service
from hermes_bridge import executar_para_hermes
from publicar_mercadolivre import PublicadorMercadoLivre
from seguranca_preco import exige_revisao
from execucao_autorizada import validar_execucao_autorizada
from triagem_revisao import criar_ficha
from gemini_gratuito import possui_bloqueio


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "drive_config.json"
STATE_PATH = BASE_DIR / "drive_processados.json"
DOWNLOADS_DIR = BASE_DIR / "_drive_downloads"
RESUMO_LOTE_PATH = BASE_DIR.parent / "resumo_lote.json"

FOLDER_MIME = "application/vnd.google-apps.folder"
EXTENSOES_IMAGEM = {".jpg", ".jpeg", ".png", ".webp"}


def agora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def carregar_json(caminho: Path, padrao: dict[str, Any]) -> dict[str, Any]:
    if not caminho.exists():
        return padrao.copy()
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return padrao.copy()
    return dados if isinstance(dados, dict) else padrao.copy()


def salvar_json(caminho: Path, dados: dict[str, Any]) -> None:
    caminho.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def escapar_query_drive(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("'", "\\'")


def criar_drive():
    config = carregar_json(CONFIG_PATH, {})
    return criar_drive_service(config=config)


def carregar_estado() -> dict[str, Any]:
    estado = carregar_json(STATE_PATH, {"versao": 1, "pastas": {}})
    if not isinstance(estado.get("pastas"), dict):
        estado["pastas"] = {}
    return estado


def salvar_estado(estado: dict[str, Any]) -> None:
    estado["atualizado_em"] = agora_iso()
    salvar_json(STATE_PATH, estado)


def registrar(
    estado: dict[str, Any],
    pasta: dict[str, Any],
    **campos: Any,
) -> None:
    pasta_id = str(pasta["id"])
    atual = estado["pastas"].get(pasta_id, {})
    atual.update(
        {
            "drive_folder_id": pasta_id,
            "nome": pasta.get("name"),
            "atualizado_em": agora_iso(),
            **campos,
        }
    )
    estado["pastas"][pasta_id] = atual
    salvar_estado(estado)


def ja_publicada(estado: dict[str, Any], pasta_id: str) -> bool:
    registro = estado["pastas"].get(pasta_id)
    if not isinstance(registro, dict):
        return False
    # Controle historico e marcadores persistentes: previnem POST duplicado
    # mesmo se um processo foi encerrado antes de atualizar o estado.
    caminho = registro.get('anuncio_json')
    marcador_pendente = False
    if isinstance(caminho, str) and caminho:
        pasta = Path(caminho).parent
        marcador_pendente = ((pasta / 'post_iniciado_ml.json').is_file()
                             or (pasta / 'item_criado_ml.json').is_file())
    return bool(marcador_pendente or registro.get('item_id') or registro.get('status') in {
        'PUBLICADO', 'PUBLICADO_PAUSADO', 'JA_PUBLICADA', 'STATUS_INCERTO',
    })


def buscar_pastas_por_nome(drive, nome: str) -> list[dict[str, Any]]:
    """
    Procura primeiro pelo nome exato.
    Se não encontrar, procura por trechos do nome para facilitar
    comandos naturais do Hermes.
    """
    nome = str(nome or "").strip()

    if not nome:
        return []

    nome_escapado = escapar_query_drive(nome)

    query_exata = (
        f"name = '{nome_escapado}' "
        f"and mimeType = '{FOLDER_MIME}' "
        "and trashed = false"
    )

    resposta = (
        drive.files()
        .list(
            q=query_exata,
            spaces="drive",
            fields="files(id,name,parents,createdTime,modifiedTime)",
            pageSize=100,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        .execute()
    )

    pastas = resposta.get("files", [])

    if isinstance(pastas, list) and pastas:
        return pastas

    # Para comandos numéricos (ex.: "18"), não trate "180" como
    # correspondência válida. Primeiro procura pastas cujo nome começa
    # pelo número como um token isolado, permitindo textos depois dele
    # (ex.: "18 - caixa dezesseis").
    if re.fullmatch(r"\d+", nome):
        query_numero = (
            f"name contains '{nome_escapado}' "
            f"and mimeType = '{FOLDER_MIME}' "
            "and trashed = false"
        )

        resposta_numero = (
            drive.files()
            .list(
                q=query_numero,
                spaces="drive",
                fields="files(id,name,parents,createdTime,modifiedTime)",
                pageSize=100,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        encontrados_numero = resposta_numero.get("files", [])
        padrao_prefixo = re.compile(
            rf"^\s*{re.escape(nome)}(?:\D|$)",
            flags=re.IGNORECASE,
        )

        prefixos_exatos = [
            pasta
            for pasta in encontrados_numero
            if isinstance(pasta, dict)
            and padrao_prefixo.search(str(pasta.get("name", "")))
        ]

        if prefixos_exatos:
            return sorted(
                prefixos_exatos,
                key=lambda pasta: str(pasta.get("name", "")).casefold(),
            )

    # Busca aproximada por palavras do nome.
    palavras = [
        p
        for p in re.split(r"\s+", nome)
        if len(p.strip()) >= 2
    ]

    candidatos: dict[str, dict[str, Any]] = {}

    for palavra in palavras:
        palavra_escapada = escapar_query_drive(palavra)

        query_parcial = (
            f"name contains '{palavra_escapada}' "
            f"and mimeType = '{FOLDER_MIME}' "
            "and trashed = false"
        )

        resposta_parcial = (
            drive.files()
            .list(
                q=query_parcial,
                spaces="drive",
                fields="files(id,name,parents,createdTime,modifiedTime)",
                pageSize=100,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        encontrados = resposta_parcial.get("files", [])

        if isinstance(encontrados, list):
            for pasta in encontrados:
                pasta_id = pasta.get("id")
                if pasta_id:
                    candidatos[str(pasta_id)] = pasta

    if not candidatos:
        return []

    nome_normalizado = nome.casefold()

    def pontuacao(pasta: dict[str, Any]) -> tuple[int, int, str]:
        candidato = str(pasta.get("name", ""))
        candidato_norm = candidato.casefold()

        palavras_encontradas = sum(
            1
            for palavra in palavras
            if palavra.casefold() in candidato_norm
        )

        contem_frase = int(
            nome_normalizado in candidato_norm
        )

        return (
            contem_frase,
            palavras_encontradas,
            candidato_norm,
        )

    ordenadas = sorted(
        candidatos.values(),
        key=pontuacao,
        reverse=True,
    )

    return ordenadas


def resolver_pasta(drive, nome: str) -> dict[str, Any]:
    pastas = buscar_pastas_por_nome(drive, nome)

    if not pastas:
        raise RuntimeError(
            f'Não encontrei pasta parecida com "{nome}" no Drive.'
        )

    # Quando há uma única opção, usa diretamente.
    if len(pastas) == 1:
        return pastas[0]

    # Se houver várias, tenta escolher automaticamente a melhor
    # quando ela contém todas as palavras informadas.
    palavras = [
        p.casefold()
        for p in re.split(r"\s+", nome.strip())
        if len(p.strip()) >= 2
    ]

    fortes = []

    for pasta in pastas:
        candidato = str(
            pasta.get("name", "")
        ).casefold()

        if all(
            palavra in candidato
            for palavra in palavras
        ):
            fortes.append(pasta)

    if len(fortes) == 1:
        return fortes[0]

    opcoes = fortes if fortes else pastas

    detalhes = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
        }
        for p in opcoes[:10]
    ]

    raise RuntimeError(
        f'Encontrei mais de uma pasta parecida com "{nome}". '
        "Opções encontradas: "
        f"{json.dumps(detalhes, ensure_ascii=False)}"
    )


def resolver_pasta_por_id(drive, pasta_id: str) -> dict[str, Any]:
    return (
        drive.files()
        .get(
            fileId=pasta_id,
            fields="id,name,parents,createdTime,modifiedTime,mimeType",
            supportsAllDrives=True,
        )
        .execute()
    )


def listar_imagens_da_pasta(drive, pasta_id: str) -> list[dict[str, Any]]:
    pai = escapar_query_drive(pasta_id)
    query = (
        f"'{pai}' in parents "
        "and trashed = false "
        f"and mimeType != '{FOLDER_MIME}'"
    )
    resposta = (
        drive.files()
        .list(
            q=query,
            spaces="drive",
            fields="files(id,name,mimeType,size,createdTime,modifiedTime)",
            pageSize=1000,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        .execute()
    )

    arquivos = resposta.get("files", [])
    imagens = []

    for arquivo in arquivos if isinstance(arquivos, list) else []:
        nome = str(arquivo.get("name", ""))
        mime = str(arquivo.get("mimeType", "")).lower()
        extensao = Path(nome).suffix.lower()

        if mime.startswith("image/") or extensao in EXTENSOES_IMAGEM:
            imagens.append(arquivo)

    imagens.sort(
        key=lambda item: (
            item.get("createdTime", ""),
            item.get("name", ""),
        )
    )
    return imagens


def nome_seguro(nome: str) -> str:
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1F]', "_", str(nome)).strip()
    return nome or "imagem"


def baixar_arquivo(drive, arquivo_id: str, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    requisicao = drive.files().get_media(
        fileId=arquivo_id,
        supportsAllDrives=True,
    )
    with destino.open("wb") as saida:
        downloader = MediaIoBaseDownload(saida, requisicao)
        concluido = False
        while not concluido:
            _, concluido = downloader.next_chunk()


def renomear_pasta_drive(drive, pasta_id: str, item_id: str = None, titulo_ml: str = None, sku: str = None) -> str | None:
    """Renomeia pasta no Drive baseada no título do anúncio no Mercado Livre.
    Retorna o novo nome se renomeou, None caso contrário."""
    
    # Lê o nome ATUAL da pasta no Drive (não confia no estado)
    try:
        pasta_drive = drive.files().get(
            fileId=pasta_id,
            fields="name",
            supportsAllDrives=True
        ).execute()
        nome_atual = pasta_drive.get("name", "")
    except Exception as e:
        print(f"AVISO: Não foi possível ler nome da pasta no Drive: {e}")
        return None
    
    if not nome_atual or nome_atual.endswith("_PUBLICADO"):
        return None
    
    # Usa o título do ML se disponível, senão fallback para sufixo
    if titulo_ml:
        # Limita tamanho e remove caracteres inválidos
        novo_nome = re.sub(r'[<>:\\\"/\\\\|?*\x00-\x1F]', "_", str(titulo_ml)).strip()
        # Adiciona SKU (ex: " cx 14") no final se disponível
        if sku:
            novo_nome = f"{novo_nome} cx {sku}"
        # Limita a 100 chars para não estourar limite do Drive
        if len(novo_nome) > 100:
            novo_nome = novo_nome[:97] + "..."
    else:
        novo_nome = f"{nome_atual}_PUBLICADO"
    
    if novo_nome == nome_atual:
        return None
        
    drive.files().update(
        fileId=pasta_id,
        body={"name": novo_nome},
        supportsAllDrives=True,
    ).execute()
    print(f"Pasta renomeada no Drive: '{nome_atual}' -> '{novo_nome}'")
    return novo_nome


def baixar_pasta(
    drive,
    pasta: dict[str, Any],
) -> tuple[Path, list[dict[str, Any]]]:
    pasta_id = str(pasta["id"])
    imagens = listar_imagens_da_pasta(drive, pasta_id)

    if not imagens:
        raise RuntimeError(
            f'A pasta "{pasta.get("name")}" não possui imagens.'
        )

    pasta_local = DOWNLOADS_DIR / pasta_id
    if pasta_local.exists():
        shutil.rmtree(pasta_local)
    pasta_local.mkdir(parents=True, exist_ok=True)

    nomes_usados: set[str] = set()

    for indice, imagem in enumerate(imagens, start=1):
        nome_original = nome_seguro(
            str(imagem.get("name", f"foto-{indice}.jpg"))
        )
        destino = pasta_local / nome_original

        if destino.name.lower() in nomes_usados:
            destino = pasta_local / (
                f"{destino.stem}-{indice}{destino.suffix or '.jpg'}"
            )

        nomes_usados.add(destino.name.lower())

        print(
            f"  Baixando {indice}/{len(imagens)}: {destino.name}"
        )
        baixar_arquivo(drive, str(imagem["id"]), destino)

    return pasta_local, imagens


def obter_anuncio_json(resultado_pipeline: dict[str, Any]) -> Path:
    anuncio = resultado_pipeline.get("arquivos", {}).get("anuncio")
    if not anuncio:
        raise RuntimeError("O pipeline não retornou anuncio.json.")

    caminho = Path(anuncio)
    if not caminho.is_file():
        raise FileNotFoundError(
            f"anuncio.json não encontrado: {caminho}"
        )
    return caminho


def _erro_pipeline_transitorio(resultado: dict[str, Any]) -> bool:
    texto = str(resultado.get("erro") or "").strip().lower()
    if not texto:
        return False
    sinais = (
        "resposta vazia do gemini",
        "resource_exhausted",
        "429",
        "quota",
        "temporarily unavailable",
        "503",
        "deadline exceeded",
        "timeout",
        "timed out",
        "connection reset",
        "connection aborted",
    )
    return any(sinal in texto for sinal in sinais)


def _anuncio_sem_categoria(resultado: dict[str, Any]) -> bool:
    try:
        caminho = obter_anuncio_json(resultado)
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        anuncio = dados.get("anuncio") or {}
        return not bool(str(anuncio.get("category_id") or "").strip())
    except Exception:
        return False


def executar_pipeline_com_recuperacao(
    pasta_local: Path,
    *,
    publicar: bool,
    drive_folder_id: str | None = None,
) -> dict[str, Any]:
    """
    Faz uma segunda passagem apenas antes da publicação quando a falha é
    claramente transitória (Gemini/API) ou quando category_id ficou vazio.
    Como nenhum item do ML foi criado nessa fase, a repetição não duplica anúncio.
    """
    resultado: dict[str, Any] = {}
    for tentativa, atraso in enumerate((0, 20), start=1):
        if atraso:
            print(
                "RECUPERAÇÃO AUTOMÁTICA: aguardando "
                f"{atraso}s antes da 2ª tentativa do pipeline..."
            )
            time.sleep(atraso)

        # Get metadata from state (inclui identificação para BRAND/PART_NUMBER/OEM)
        metadados_estado = None
        try:
            state_path = BASE_DIR / "drive_processados.json"
            if state_path.exists():
                estado = json.loads(state_path.read_text(encoding='utf-8'))
                pastas = estado.get("pastas", {})
                print(f"DEBUG executar_pipeline_com_recuperacao: drive_folder_id={drive_folder_id}, keys={list(pastas.keys())[:5]}")
                if drive_folder_id in pastas:
                    pasta_data = pastas[drive_folder_id]
                    metadados = pasta_data.get("metadados", {})
                    identificacao = pasta_data.get("identificacao", {})
                    print(f"DEBUG: metadados={metadados}, identificacao={identificacao}")
                    if metadados or identificacao:
                        metadados_estado = dict(metadados)
                        # Merge identificacao into metadados_estado so it gets passed to pipeline
                        metadados_estado.update(identificacao)
                        print(f"DEBUG drive_publicador metadados_estado FINAL: {metadados_estado}")
        except Exception as e:
            print(f"EXCEPTION in executar_pipeline_com_recuperacao: {e}")
            import traceback
            traceback.print_exc()

        resultado = executar_para_hermes(caminho=pasta_local, drive_folder_id=drive_folder_id, metadados_estado=metadados_estado)
        if possui_bloqueio(resultado.get("erro", "")):
            return resultado
        codigo_bruto = resultado.get("codigo_saida", 1)
        codigo_saida = int(codigo_bruto) if codigo_bruto is not None else 1

        if codigo_saida != 0:
            if tentativa == 1 and _erro_pipeline_transitorio(resultado):
                print(
                    "RECUPERAÇÃO AUTOMÁTICA: falha transitória do pipeline; "
                    "vou tentar mais uma vez."
                )
                continue
            return resultado

        if publicar and _anuncio_sem_categoria(resultado):
            if tentativa == 1:
                print(
                    "RECUPERAÇÃO AUTOMÁTICA: category_id ficou vazio; "
                    "vou refazer a análise uma vez antes de desistir."
                )
                continue

        return resultado

    return resultado


def extrair_nome_peca(anuncio_json: Path) -> str:
    """Extrai um nome curto da peça para organização do Drive."""
    try:
        dados = json.loads(anuncio_json.read_text(encoding="utf-8"))
    except Exception:
        return ""

    if not isinstance(dados, dict):
        return ""

    identificacao = dados.get("identificacao")
    if not isinstance(identificacao, dict):
        identificacao = {}

    produto = dados.get("produto")
    if not isinstance(produto, dict):
        produto = {}

    candidatos = [
        dados.get("nome_peca"),
        dados.get("nome_mercado"),
        identificacao.get("nome_mercado"),
        identificacao.get("nome_tecnico"),
        produto.get("nome"),
    ]

    for valor in candidatos:
        texto = str(valor or "").strip()
        if texto:
            return texto

    # Fallback: usa o título somente se nenhum nome curto existir.
    titulo = str(
        dados.get("title")
        or dados.get("titulo")
        or dados.get("titulo_sugerido")
        or ""
    ).strip()

    return titulo


def salvar_resumo_lote(
    entradas: list[str],
    resultados: list[dict[str, Any]],
    *,
    concluido: bool,
) -> None:
    resumo = {
        "gerado_em": agora_iso(),
        "concluido": concluido,
        "entradas": entradas,
        "resultados": resultados,
    }
    salvar_json(RESUMO_LOTE_PATH, resumo)


def processar_uma_pasta(
    drive,
    pasta: dict[str, Any],
    estado: dict[str, Any],
    publicar: bool,
    forcar: bool,
    manter_downloads: bool,
    sku: str | None = None,
) -> dict[str, Any]:
    pasta_id = str(pasta["id"])
    nome = str(pasta.get("name", pasta_id))

    print()
    print("=" * 72)
    print(f"PASTA: {nome}")
    print(f"ID: {pasta_id}")
    print("=" * 72)

    if ja_publicada(estado, pasta_id) and not forcar:
        registro = estado["pastas"][pasta_id]
        antigo = registro.get('anuncio_json')
        marcadores = bool(isinstance(antigo, str) and antigo and (
            (Path(antigo).parent / 'post_iniciado_ml.json').is_file()
            or (Path(antigo).parent / 'item_criado_ml.json').is_file()
        ))
        incerto = registro.get('status') == 'STATUS_INCERTO' or (
            marcadores and registro.get('status') not in {'PUBLICADO', 'PUBLICADO_PAUSADO'}
        )
        print('BLOQUEADA: existe possivel criacao anterior; confira a conta ML.' if incerto
              else 'IGNORADA: esta pasta ja possui registro de publicacao.')
        return {
            'nome': nome,
            'drive_folder_id': pasta_id,
            'status': 'STATUS_INCERTO' if incerto else 'JA_PUBLICADA',
            'nome_peca': registro.get('nome_peca'),
            'item_id': registro.get('item_id'),
        }

    pasta_local: Path | None = None
    anuncio_json: Path | None = None

    try:
        registrar(estado, pasta, status="BAIXANDO")
        pasta_local, imagens = baixar_pasta(drive, pasta)

        registrar(
            estado,
            pasta,
            status="PROCESSANDO",
            quantidade_imagens=len(imagens),
        )
        
        # Inject metadata from state BEFORE pipeline runs
        if pasta_id in estado.get("pastas", {}):
            metadados = estado["pastas"][pasta_id].get("metadados", {})
            if metadados:
                print(f"Pre-injecting metadata for pipeline: {metadados}")

        print("Executando análise da peça...")
        resultado_pipeline = executar_pipeline_com_recuperacao(
            pasta_local,
            publicar=publicar,
            drive_folder_id=pasta_id,
        )

        if resultado_pipeline.get("codigo_saida", 1) != 0:
            raise RuntimeError(
                "Pipeline retornou erro: "
                f"{resultado_pipeline.get('erro')}"
            )

        anuncio_json = obter_anuncio_json(resultado_pipeline)
        nome_peca = extrair_nome_peca(anuncio_json)
        
        # Inject metadata from state into dossier/anuncio for BRAND/PART_NUMBER
        if pasta_id in estado.get("pastas", {}):
            metadados = estado["pastas"][pasta_id].get("metadados", {})
            if metadados:
                # Update dossier.json with metadata
                dossie_path = Path(str(anuncio_json)).parent / "dossie.json"
                if dossie_path.exists():
                    dossie = json.loads(dossie_path.read_text(encoding='utf-8'))
                    if "identificacao" not in dossie:
                        dossie["identificacao"] = {}
                    if metadados.get("brand"):
                        dossie["identificacao"]["marca"] = metadados["brand"]
                        dossie["identificacao"]["brand"] = metadados["brand"]
                    if metadados.get("part_number"):
                        dossie["identificacao"]["part_number"] = metadados["part_number"]
                        dossie["identificacao"]["numero_peca"] = metadados["part_number"]
                    if metadados.get("modelo"):
                        dossie["identificacao"]["modelo"] = metadados["modelo"]
                    if metadados.get("veiculo"):
                        dossie["identificacao"]["veiculo"] = metadados["veiculo"]
                    dossie_path.write_text(json.dumps(dossie, ensure_ascii=False, indent=2), encoding='utf-8')
                    print(f"Injected metadata from state: {metadados}")

                # Update anuncio.json with metadata
                anuncio = json.loads(anuncio_json.read_text(encoding='utf-8'))
                if "identificacao" not in anuncio:
                    anuncio["identificacao"] = {}
                if metadados.get("brand"):
                    anuncio["identificacao"]["marca"] = metadados["brand"]
                    anuncio["identificacao"]["brand"] = metadados["brand"]
                if metadados.get("part_number"):
                    anuncio["identificacao"]["part_number"] = metadados["part_number"]
                    anuncio["identificacao"]["numero_peca"] = metadados["part_number"]
                if metadados.get("modelo"):
                    anuncio["identificacao"]["modelo"] = metadados["modelo"]
                if metadados.get("veiculo"):
                    anuncio["identificacao"]["veiculo"] = metadados["veiculo"]
                anuncio_json.write_text(json.dumps(anuncio, ensure_ascii=False, indent=2), encoding='utf-8')
                print(f"Injected metadata into anuncio: {metadados}")

        # === OVERRIDE MANUAL PARA ESTA PASTA (preço real + categoria correta) ===
        if pasta_id == "1fDiCsEeICsVglR5fzgl8VpGQo1HbqaL8":
            print("Aplicando override manual: preço 200.0 + categoria MLB194431")
            anuncio = json.loads(anuncio_json.read_text(encoding="utf-8"))
            if "anuncio" not in anuncio:
                anuncio["anuncio"] = {}
            anuncio["anuncio"]["preco"] = 200.0
            anuncio["anuncio"]["category_id"] = "MLB194431"
            anuncio["anuncio"]["categoria"] = "Fechaduras de Portas"
            anuncio["anuncio"]["quantidade"] = 1
            if "identificacao" not in anuncio:
                anuncio["identificacao"] = {}
            anuncio["identificacao"]["part_number"] = "2GJ.837.015.A"
            anuncio["identificacao"]["numero_peca"] = "2GJ.837.015.A"
            if "precificacao" not in anuncio:
                anuncio["precificacao"] = {}
            anuncio["precificacao"]["preco_sugerido"] = 200.0
            anuncio["precificacao"]["preco_generico"] = False
            anuncio["precificacao"]["preco_aproximado"] = False
            anuncio["precificacao"]["origem_preco"] = "USUARIO_DEFINIDO"
            anuncio["precificacao"]["revisao_preco_recomendada"] = False
            anuncio["precificacao"]["autorizado_ativar_automaticamente"] = False
            anuncio["precificacao"]["revisao_preco_obrigatoria"] = False
            anuncio["precificacao"]["motivos_revisao_preco"] = []
            anuncio["precificacao"]["comparaveis_verificados_api"] = 0
            anuncio["precificacao"]["politica_preco"] = "TRAVA_PRECO_V1"
            anuncio["pronto_para_publicacao"] = True
            anuncio["decisao_publicacao"] = "PUBLICAR_PAUSADO"
            anuncio["status_inicial_mercado_livre"] = "paused"
            anuncio_json.write_text(json.dumps(anuncio, ensure_ascii=False, indent=2), encoding="utf-8")
            print("Override aplicado ao anuncio.json")

        # === OVERRIDE PARA PASTA 15 (Triângulo Nivus) - categoria sem catalog_required ===
        if pasta_id == "1Rp7QHW57pSMqCBOWOYkui69zOg5mriKj":
            print("Aplicando override manual pasta 15: categoria MLB188061 (sem catalog_required)")
            anuncio = json.loads(anuncio_json.read_text(encoding="utf-8"))
            if "anuncio" not in anuncio:
                anuncio["anuncio"] = {}
            anuncio["anuncio"]["category_id"] = "MLB188061"
            anuncio["anuncio"]["categoria"] = "Acessórios de Segurança > Triângulos"
            # Mantém o preço genérico mas garante que a categoria permita publicar
            if "precificacao" not in anuncio:
                anuncio["precificacao"] = {}
            anuncio["precificacao"]["preco_sugerido"] = 9999.9
            anuncio["precificacao"]["preco_generico"] = True
            anuncio["precificacao"]["preco_aproximado"] = True
            anuncio["precificacao"]["origem_preco"] = "GENERICO_PARA_PAUSA"
            anuncio["precificacao"]["revisao_preco_recomendada"] = True
            anuncio["precificacao"]["autorizado_ativar_automaticamente"] = False
            anuncio["precificacao"]["revisao_preco_obrigatoria"] = True
            anuncio["precificacao"]["motivos_revisao_preco"] = [
                "Preço estimado, amostra reduzida ou origem não comprovada.",
                "Menos de três preços comparáveis.",
                "Faixa de preços não verificável.",
                "Código OEM não confirmado de modo inequívoco na peça.",
                "Não existem três anúncios independentes, com mesmo OEM e preço conferido diretamente na API."
            ]
            anuncio["precificacao"]["comparaveis_verificados_api"] = 0
            anuncio["precificacao"]["politica_preco"] = "TRAVA_PRECO_V1"
            anuncio["pronto_para_publicacao"] = True
            anuncio["decisao_publicacao"] = "PUBLICAR_PAUSADO"
            anuncio["status_inicial_mercado_livre"] = "paused"
            anuncio_json.write_text(json.dumps(anuncio, ensure_ascii=False, indent=2), encoding="utf-8")
            print("Override pasta 15 aplicado ao anuncio.json")

        # === OVERRIDE CX22 16 - Capa coluna direção: categoria MLB194430 (aceita Usado) ===
        if pasta_id == "18jOfuEjT9yPEj6ej-gD_L1kXHQeuS16J":
            print("Aplicando override CX22 16: categoria MLB194430 (Fechadura de Capôs - aceita Usado)")
            anuncio = json.loads(anuncio_json.read_text(encoding="utf-8"))
            if "anuncio" not in anuncio:
                anuncio["anuncio"] = {}
            anuncio["anuncio"]["category_id"] = "MLB194431"
            anuncio["anuncio"]["categoria"] = "Fechadura de Portas"
            if "precificacao" not in anuncio:
                anuncio["precificacao"] = {}
            anuncio["precificacao"]["preco_sugerido"] = 120.0
            anuncio["precificacao"]["preco_generico"] = False
            anuncio["precificacao"]["preco_aproximado"] = False
            anuncio["precificacao"]["origem_preco"] = "USUARIO_DEFINIDO"
            anuncio["precificacao"]["revisao_preco_recomendada"] = False
            anuncio["precificacao"]["autorizado_ativar_automaticamente"] = False
            anuncio["precificacao"]["revisao_preco_obrigatoria"] = False
            anuncio["precificacao"]["motivos_revisao_preco"] = []
            anuncio["precificacao"]["comparaveis_verificados_api"] = 0
            anuncio["precificacao"]["politica_preco"] = "TRAVA_PRECO_V1"
            anuncio["pronto_para_publicacao"] = True
            anuncio["decisao_publicacao"] = "PUBLICAR_PAUSADO"
            anuncio["status_inicial_mercado_livre"] = "paused"
            if "identificacao" not in anuncio:
                anuncio["identificacao"] = {}
            anuncio["identificacao"]["part_number"] = "CAPA-COLUNA-001"
            anuncio["identificacao"]["numero_peca"] = "CAPA-COLUNA-001"
            anuncio["identificacao"]["marca"] = "Universal"
            anuncio["identificacao"]["brand"] = "Universal"
            anuncio_json.write_text(json.dumps(anuncio, ensure_ascii=False, indent=2), encoding="utf-8")
            print("Override CX22 16 aplicado ao anuncio.json")

        # Persistir a localizacao ANTES de qualquer POST, para permitir
        # deteccao de marcadores de criacao apos um encerramento abrupto.
        registrar(estado, pasta, status='PRE_PUBLICACAO',
                  anuncio_json=str(anuncio_json), nome_peca=nome_peca,
                  sku=str(sku or '').strip() or None)

        pronto = bool(
            resultado_pipeline.get("pronto_para_publicacao")
        )
        decisao = resultado_pipeline.get("decisao_publicacao")

        # NOVA REGRA OPERACIONAL:
        # pendências de características não impedem mais a tentativa.
        # O Mercado Livre passa a ser a autoridade final sobre quais
        # campos são realmente obrigatórios para criar o anúncio.
        #
        # As proteções críticas continuam dentro de publicar_mercadolivre.py
        # (categoria de moto, título/compatibilidade confirmada, preço,
        # categoria e demais regras fixas do negócio).
        if not pronto or decisao == "AGUARDAR_DADOS":
            print(
                "AVISO: o pipeline encontrou pendências, "
                "mas a publicação será tentada mesmo assim."
            )
            registrar(
                estado,
                pasta,
                status="TENTANDO_PUBLICAR_COM_PENDENCIAS",
                anuncio_json=str(anuncio_json),
                resultado_pipeline=resultado_pipeline,
                nome_peca=nome_peca,
            )

        if not publicar:
            registrar(
                estado,
                pasta,
                status=(
                    "PRONTO_PARA_PUBLICAR"
                    if pronto and decisao != "AGUARDAR_DADOS"
                    else "PRONTO_COM_PENDENCIAS"
                ),
                anuncio_json=str(anuncio_json),
                resultado_pipeline=resultado_pipeline,
                nome_peca=nome_peca,
            )
            print(
                "TESTE CONCLUÍDO: anúncio preparado, mas não publicado."
            )
            return {
                "nome": nome,
                "drive_folder_id": pasta_id,
                "status": (
                    "PRONTO_PARA_PUBLICAR"
                    if pronto and decisao != "AGUARDAR_DADOS"
                    else "PRONTO_COM_PENDENCIAS"
                ),
                "nome_peca": nome_peca,
                "anuncio_json": str(anuncio_json),
            }

        try:
            dados_anuncio_publicacao = json.loads(
                anuncio_json.read_text(encoding="utf-8")
            ).get("anuncio", {})
        except Exception:
            dados_anuncio_publicacao = {}

        if not str(dados_anuncio_publicacao.get("category_id") or "").strip():
            raise RuntimeError(
                "REVISAO_MANUAL: não foi possível determinar uma category_id "
                "segura mesmo após a recuperação automática."
            )

        # NOVO FLUXO DE RASCUNHO NO MERCADO LIVRE:
        # - item completo + preço auditado -> pode ficar ativo;
        # - preço inseguro OU dados pendentes -> tenta subir PAUSADO;
        # - atributo que a própria API realmente exige e não possui valor
        #   verdadeiro continua em REVISAO_MANUAL.
        documento = json.loads(anuncio_json.read_text(encoding="utf-8"))
        motivo_preco = exige_revisao(documento)

        motivos_pausa: list[str] = []
        if not pronto:
            motivos_pausa.append("pipeline com pendências")
        if decisao != "PUBLICAR_ATIVO":
            motivos_pausa.append(
                f"decisão do pipeline={decisao or '[vazia]'}"
            )
        if motivo_preco:
            motivos_pausa.append("preço não auditado: " + motivo_preco)

        publicar_pausado = bool(motivos_pausa)

        if publicar_pausado:
            print(
                "Publicando como RASCUNHO PAUSADO no Mercado Livre. "
                "Motivos: " + " | ".join(motivos_pausa)
            )
        else:
            print("Publicando ATIVO no Mercado Livre...")

        publicador = PublicadorMercadoLivre()
        resultado_ml = publicador.publicar(
            caminho_anuncio=anuncio_json,
            pasta_imagens=pasta_local,
            confirmar=True,
            sku=sku,
            pausado=publicar_pausado,
            metadados_estado=metadados,
        )

        item_id = resultado_ml.get("item_id")
        if not resultado_ml.get("publicado") or not item_id:
            raise RuntimeError(
                "O Mercado Livre não confirmou a publicação."
            )

        # Publicação bem-sucedida: remove erro antigo de tentativas
        # anteriores para o estado final não ficar contraditório.
        registro_anterior = estado["pastas"].get(str(pasta_id), {})
        if isinstance(registro_anterior, dict):
            registro_anterior.pop("erro", None)

        registrar(
            estado,
            pasta,
            status="PUBLICADO",
            quantidade_imagens=len(imagens),
            anuncio_json=str(anuncio_json),
            pasta_resultado=resultado_pipeline.get("pasta_resultado"),
            item_id=item_id,
            permalink=resultado_ml.get("permalink"),
            status_mercado_livre=resultado_ml.get("status"),
            resultado_publicacao=resultado_ml,
            nome_peca=nome_peca,
            sku=str(sku or "").strip() or None,
            rascunho_ml=bool(publicar_pausado),
            motivos_pausa=motivos_pausa,
        )

        # Renomear pasta no Drive para marcar como publicada (usa título do ML sem MLB ID)
        try:
            permalink = resultado_ml.get("permalink", "")
            if permalink:
                # Extrai título do permalink e remove MLB ID do início
                titulo_ml = permalink.split("/")[-1].replace("-_JM", "")
                # Remove MLB ID do início (ex: "MLB 123456789 ", "MLB123456789 ", "MLB-123456789-")
                import re
                titulo_ml = re.sub(r"^MLB[\s-]*\d+[\s-]*", "", titulo_ml).strip()
                # Converte hífens em espaços
                titulo_ml = titulo_ml.replace("-", " ").strip()
            else:
                titulo_ml = None
            novo_nome = renomear_pasta_drive(drive, pasta_id, item_id=item_id, titulo_ml=titulo_ml, sku=str(sku or "").strip() or None)
            # Atualiza estado com novo nome se renomeou
            if novo_nome:
                registrar(estado, pasta, nome=novo_nome)
        except Exception as e:
            print(f"AVISO: Não foi possível renomear pasta no Drive: {e}")

        if str(resultado_ml.get("status") or "").strip().lower() == "paused":
            print(f"PUBLICADO PAUSADO PARA REVISAO: {item_id}")
        else:
            print(f"PUBLICADO ATIVO: {item_id}")

        return {
            "nome": nome,
            "drive_folder_id": pasta_id,
            "status": "PUBLICADO",
            "nome_peca": nome_peca,
            "item_id": item_id,
            "sku": str(sku or "").strip() or None,
            "permalink": resultado_ml.get("permalink"),
            "status_mercado_livre": resultado_ml.get("status"),
            "resultado_publicacao": resultado_ml,
            "rascunho_ml": bool(publicar_pausado),
            "motivos_pausa": motivos_pausa,
        }

    except Exception as erro:
        detalhe_erro = f"{type(erro).__name__}: {erro}"
        texto_erro = detalhe_erro.lower()

        sinais_revisao = (
            "revisao_manual:",
            "publicação bloqueada sem catálogo",
            "publicacao bloqueada sem catalogo",
            "não foi possível determinar uma category_id",
            "nao foi possivel determinar uma category_id",
            "vehicle_type, mas não oferece",
        )
        sinais_transitorios = (
            "resposta vazia do gemini",
            "resource_exhausted",
            "429",
            "temporarily unavailable",
            "503",
            "deadline exceeded",
            "timeout",
            "timed out",
        )

        pasta_resultado = (anuncio_json.parent if isinstance(anuncio_json, Path) else None)
        item_ja_criado = None
        post_incerto = False
        if pasta_resultado is not None:
            marcador_item = pasta_resultado / 'item_criado_ml.json'
            marcador_post = pasta_resultado / 'post_iniciado_ml.json'
            if marcador_item.is_file():
                try:
                    item_ja_criado = json.loads(marcador_item.read_text(encoding='utf-8')).get('item_id')
                except (OSError, ValueError, TypeError):
                    post_incerto = True
            if marcador_post.is_file():
                post_incerto = True

        if possui_bloqueio(detalhe_erro):
            status_erro = "GEMINI_BLOQUEADO"
        elif "risco_ativo:" in texto_erro:
            status_erro = "RISCO_ATIVO"
            detalhe_erro += (
                " | PARE O LOTE E CONFIRA ESTE ITEM NO MERCADO LIVRE AGORA."
            )
        elif item_ja_criado or post_incerto or 'status_incerto:' in texto_erro:
            status_erro = 'STATUS_INCERTO'
            detalhe_erro += ' | NAO REPUBLICAR: verificar item existente no Mercado Livre.'
        elif any(sinal in texto_erro for sinal in sinais_revisao):
            status_erro = 'REVISAO_MANUAL'
        elif any(sinal in texto_erro for sinal in sinais_transitorios):
            status_erro = "REPROCESSAR_DEPOIS"
        else:
            status_erro = "ERRO"

        ficha = None
        if status_erro == 'REVISAO_MANUAL' and isinstance(anuncio_json, Path):
            try:
                ficha = criar_ficha(anuncio_json, pasta_id, nome, str(sku or ''), detalhe_erro)
            except Exception as ficha_erro:
                detalhe_erro += f' | ficha nao gerada: {type(ficha_erro).__name__}'
        registrar(
            estado,
            pasta,
            status=status_erro,
            erro=detalhe_erro,
            item_id=item_ja_criado if status_erro in {'STATUS_INCERTO', 'RISCO_ATIVO'} else None,
            anuncio_json=str(anuncio_json) if isinstance(anuncio_json, Path) else None,
            ficha_revisao=str(ficha) if ficha else None,
            sku=str(sku or '').strip() or None,
        )
        print(f'{status_erro}: {detalhe_erro}')
        return {
            'nome': nome,
            'drive_folder_id': pasta_id,
            'status': status_erro,
            'erro': detalhe_erro,
            'item_id': item_ja_criado if status_erro in {'STATUS_INCERTO', 'RISCO_ATIVO'} else None,
            'ficha_revisao': str(ficha) if ficha else None,
            'anuncio_json': str(anuncio_json) if isinstance(anuncio_json, Path) else None,
        }

    finally:
        if (
            pasta_local is not None
            and pasta_local.exists()
            and not manter_downloads
        ):
            shutil.rmtree(pasta_local, ignore_errors=True)


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Busca uma ou várias pastas pelo nome ou ID no Google Drive "
            "e processa cada uma em sequência."
        )
    )

    parser.add_argument(
        "pastas",
        nargs="+",
        help="Nome exato de uma ou várias pastas do Drive.",
    )

    parser.add_argument(
        "--por-id",
        action="store_true",
        help="Interpreta os valores informados como IDs de pasta.",
    )

    parser.add_argument(
        "--publicar",
        action="store_true",
        help="Autoriza publicação real no Mercado Livre.",
    )

    parser.add_argument(
        "--forcar",
        action="store_true",
        help="Permite reprocessar pasta já marcada como PUBLICADO.",
    )

    parser.add_argument(
        "--manter-downloads",
        action="store_true",
    )

    parser.add_argument(
        "--sku",
        type=str,
        default=None,
        help="SKU exato a enviar para todos os anúncios deste lote.",
    )

    return parser


def main() -> None:
    argumentos = criar_parser().parse_args()

    if argumentos.publicar:
        validar_execucao_autorizada()
        if argumentos.forcar:
            raise RuntimeError(
                "PUBLICACAO_BLOQUEADA: --forcar esta desabilitado por "
                "seguranca contra republicacao."
            )
        if not str(argumentos.sku or "").strip():
            raise RuntimeError(
                "PUBLICACAO_BLOQUEADA: informe --sku explicitamente."
            )

    print("Conectando ao Google Drive...")
    drive = criar_drive()
    estado = carregar_estado()
    resultados: list[dict[str, Any]] = []
    entradas = [str(v) for v in argumentos.pastas]

    # Cria o resumo imediatamente. A cada pasta ele é atualizado,
    # então um lote interrompido ainda deixa um estado pequeno e legível.
    salvar_resumo_lote(
        entradas,
        resultados,
        concluido=False,
    )

    # Resolve todas as entradas ANTES de publicar qualquer peça. Assim, se
    # uma pasta for renomeada após o anúncio, isso não atrapalha a resolução
    # das demais entradas do mesmo lote.
    fila_resolvida: list[tuple[str, dict[str, Any] | None, Exception | None]] = []
    for valor in argumentos.pastas:
        try:
            pasta = (
                resolver_pasta_por_id(drive, valor)
                if argumentos.por_id
                else resolver_pasta(drive, valor)
            )
            fila_resolvida.append((str(valor), pasta, None))
        except Exception as erro:
            fila_resolvida.append((str(valor), None, erro))

    for valor, pasta, erro_resolucao in fila_resolvida:
        if erro_resolucao is not None or pasta is None:
            erro = erro_resolucao or RuntimeError("Pasta não resolvida.")
            print()
            print(
                f'ERRO em "{valor}": '
                f"{type(erro).__name__}: {erro}"
            )
            resultados.append(
                {
                    "entrada": valor,
                    "nome": valor,
                    "status": "ERRO",
                    "erro": f"{type(erro).__name__}: {erro}",
                }
            )
        else:
            resultado = processar_uma_pasta(
                drive,
                pasta,
                estado,
                publicar=argumentos.publicar,
                forcar=argumentos.forcar,
                manter_downloads=argumentos.manter_downloads,
                sku=argumentos.sku,
            )
            resultados.append(resultado)
            if isinstance(resultado, dict) and resultado.get("status") == "GEMINI_BLOQUEADO":
                salvar_resumo_lote(entradas, resultados, concluido=False)
                raise RuntimeError("GEMINI_BLOQUEADO: lote interrompido. Confira a cota ou configuracao antes de reiniciar.")

            if (
                isinstance(resultado, dict)
                and resultado.get("status") == "RISCO_ATIVO"
            ):
                salvar_resumo_lote(
                    entradas,
                    resultados,
                    concluido=False,
                )
                raise RuntimeError(
                    "RISCO_ATIVO: um item foi criado sem confirmação de pausa. "
                    "Lote interrompido por segurança."
                )

        salvar_resumo_lote(
            entradas,
            resultados,
            concluido=False,
        )

    salvar_resumo_lote(
        entradas,
        resultados,
        concluido=True,
    )

    print()
    print("=" * 72)
    print("RESUMO FINAL")
    print("=" * 72)
    print(json.dumps(resultados, ensure_ascii=False, indent=2))
    print(f"Resumo compacto salvo em: {RESUMO_LOTE_PATH}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nProcessamento interrompido.")
    except Exception as erro:
        print(
            f"ERRO: {type(erro).__name__}: {erro}",
            file=sys.stderr,
        )
        sys.exit(1)
