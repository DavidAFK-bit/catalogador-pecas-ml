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


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "drive_config.json"
STATE_PATH = BASE_DIR / "drive_processados.json"
DOWNLOADS_DIR = BASE_DIR / "_drive_downloads"

FOLDER_MIME = "application/vnd.google-apps.folder"

EXTENSOES_IMAGEM = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}


def agora_iso() -> str:
    return datetime.now().astimezone().isoformat(
        timespec="seconds"
    )


def carregar_json(
    caminho: Path,
    padrao: dict[str, Any],
) -> dict[str, Any]:
    if not caminho.exists():
        return padrao.copy()

    try:
        dados = json.loads(
            caminho.read_text(encoding="utf-8")
        )
    except Exception:
        return padrao.copy()

    if not isinstance(dados, dict):
        return padrao.copy()

    return dados


def salvar_json(
    caminho: Path,
    dados: dict[str, Any],
) -> None:
    caminho.write_text(
        json.dumps(
            dados,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def extrair_folder_id(valor: str) -> str:
    valor = str(valor or "").strip()

    if not valor:
        raise ValueError(
            "Informe o link ou o ID da pasta do Google Drive."
        )

    padroes = (
        r"/folders/([A-Za-z0-9_-]+)",
        r"[?&]id=([A-Za-z0-9_-]+)",
    )

    for padrao in padroes:
        achado = re.search(
            padrao,
            valor,
        )

        if achado:
            return achado.group(1)

    if re.fullmatch(
        r"[A-Za-z0-9_-]{10,}",
        valor,
    ):
        return valor

    raise ValueError(
        "Não consegui identificar o ID da pasta do Google Drive."
    )


def configurar(
    pasta_drive: str | None = None,
    auth_mode: str | None = None,
    oauth_client_file: str | None = None,
    service_account_file: str | None = None,
) -> None:
    config = carregar_json(
        CONFIG_PATH,
        {},
    )

    if pasta_drive:
        config["pasta_drive_id"] = extrair_folder_id(
            pasta_drive
        )

    if auth_mode:
        auth_mode = auth_mode.strip().lower()

        if auth_mode not in {
            "auto",
            "oauth",
            "service_account",
        }:
            raise ValueError(
                "auth_mode deve ser auto, oauth "
                "ou service_account."
            )

        config["auth_mode"] = auth_mode

    if oauth_client_file:
        config["oauth_client_file"] = str(
            Path(oauth_client_file)
            .expanduser()
            .resolve()
        )

    if service_account_file:
        config["service_account_file"] = str(
            Path(service_account_file)
            .expanduser()
            .resolve()
        )

    config["atualizado_em"] = agora_iso()

    salvar_json(
        CONFIG_PATH,
        config,
    )

    print("Configuração salva.")
    print(
        json.dumps(
            config,
            ensure_ascii=False,
            indent=2,
        )
    )


def obter_folder_id(
    argumento: str | None,
) -> str:
    if argumento:
        return extrair_folder_id(
            argumento
        )

    config = carregar_json(
        CONFIG_PATH,
        {},
    )

    folder_id = config.get(
        "pasta_drive_id"
    )

    if not folder_id:
        raise RuntimeError(
            "A pasta principal do Google Drive ainda não "
            "foi configurada."
        )

    return str(folder_id)


def criar_drive():
    config = carregar_json(
        CONFIG_PATH,
        {},
    )

    return criar_drive_service(
        config=config
    )


def escapar_query_drive(
    texto: str,
) -> str:
    return (
        texto
        .replace("\\", "\\\\")
        .replace("'", "\\'")
    )


def listar_tudo(
    drive,
    query: str,
    fields: str,
) -> list[dict[str, Any]]:
    itens: list[dict[str, Any]] = []
    page_token: str | None = None

    while True:
        resposta = (
            drive.files()
            .list(
                q=query,
                spaces="drive",
                fields=(
                    "nextPageToken,"
                    f"files({fields})"
                ),
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        arquivos = resposta.get(
            "files",
            [],
        )

        if isinstance(
            arquivos,
            list,
        ):
            itens.extend(
                arquivos
            )

        page_token = resposta.get(
            "nextPageToken"
        )

        if not page_token:
            break

    return itens


def listar_pastas_pecas(
    drive,
    pasta_pai_id: str,
) -> list[dict[str, Any]]:
    pai = escapar_query_drive(
        pasta_pai_id
    )

    query = (
        f"'{pai}' in parents "
        f"and mimeType = '{FOLDER_MIME}' "
        "and trashed = false"
    )

    pastas = listar_tudo(
        drive,
        query,
        "id,name,createdTime,modifiedTime",
    )

    pastas.sort(
        key=lambda item: (
            item.get(
                "createdTime",
                "",
            ),
            item.get(
                "name",
                "",
            ),
        )
    )

    return pastas


def listar_imagens_da_pasta(
    drive,
    pasta_id: str,
) -> list[dict[str, Any]]:
    pai = escapar_query_drive(
        pasta_id
    )

    query = (
        f"'{pai}' in parents "
        "and trashed = false "
        f"and mimeType != '{FOLDER_MIME}'"
    )

    arquivos = listar_tudo(
        drive,
        query,
        "id,name,mimeType,size,createdTime,modifiedTime",
    )

    imagens: list[dict[str, Any]] = []

    for arquivo in arquivos:
        nome = str(
            arquivo.get(
                "name",
                "",
            )
        )

        mime = str(
            arquivo.get(
                "mimeType",
                "",
            )
        ).lower()

        extensao = Path(
            nome
        ).suffix.lower()

        if (
            mime.startswith("image/")
            or extensao in EXTENSOES_IMAGEM
        ):
            imagens.append(
                arquivo
            )

    imagens.sort(
        key=lambda item: (
            item.get(
                "createdTime",
                "",
            ),
            item.get(
                "name",
                "",
            ),
        )
    )

    return imagens


def nome_seguro(
    nome: str,
) -> str:
    nome = re.sub(
        r'[<>:"/\\|?*\x00-\x1F]',
        "_",
        str(nome),
    ).strip()

    return nome or "imagem"


def baixar_arquivo(
    drive,
    arquivo_id: str,
    destino: Path,
) -> None:
    destino.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    requisicao = (
        drive.files()
        .get_media(
            fileId=arquivo_id,
            supportsAllDrives=True,
        )
    )

    with destino.open(
        "wb"
    ) as saida:
        downloader = MediaIoBaseDownload(
            saida,
            requisicao,
        )

        concluido = False

        while not concluido:
            _, concluido = (
                downloader.next_chunk()
            )


def baixar_pasta_peca(
    drive,
    pasta: dict[str, Any],
) -> tuple[Path, list[dict[str, Any]]]:
    pasta_id = str(
        pasta["id"]
    )

    imagens = listar_imagens_da_pasta(
        drive,
        pasta_id,
    )

    if not imagens:
        raise RuntimeError(
            "A pasta não possui imagens."
        )

    pasta_local = (
        DOWNLOADS_DIR
        / pasta_id
    )

    if pasta_local.exists():
        shutil.rmtree(
            pasta_local
        )

    pasta_local.mkdir(
        parents=True,
        exist_ok=True,
    )

    nomes_usados: set[str] = set()

    for indice, imagem in enumerate(
        imagens,
        start=1,
    ):
        nome_original = nome_seguro(
            str(
                imagem.get(
                    "name",
                    f"foto-{indice}.jpg",
                )
            )
        )

        destino = (
            pasta_local
            / nome_original
        )

        if destino.name.lower() in nomes_usados:
            stem = destino.stem
            suffix = (
                destino.suffix
                or ".jpg"
            )

            destino = (
                pasta_local
                / f"{stem}-{indice}{suffix}"
            )

        nomes_usados.add(
            destino.name.lower()
        )

        print(
            f"  Baixando {indice}/{len(imagens)}: "
            f"{destino.name}"
        )

        baixar_arquivo(
            drive,
            str(
                imagem["id"]
            ),
            destino,
        )

    return (
        pasta_local,
        imagens,
    )


def carregar_estado() -> dict[str, Any]:
    estado = carregar_json(
        STATE_PATH,
        {
            "versao": 1,
            "pastas": {},
        },
    )

    if not isinstance(
        estado.get("pastas"),
        dict,
    ):
        estado["pastas"] = {}

    return estado


def salvar_estado(
    estado: dict[str, Any],
) -> None:
    estado["atualizado_em"] = agora_iso()

    salvar_json(
        STATE_PATH,
        estado,
    )


def pasta_ja_encerrada(
    registro: dict[str, Any] | None,
) -> bool:
    if not registro:
        return False

    return registro.get(
        "status"
    ) in {
        "PUBLICADO",
        "PENDENTE_REVISAO",
        "SEM_IMAGENS",
    }


def registrar(
    estado: dict[str, Any],
    pasta: dict[str, Any],
    **campos: Any,
) -> None:
    pasta_id = str(
        pasta["id"]
    )

    atual = estado[
        "pastas"
    ].get(
        pasta_id,
        {},
    )

    atual.update(
        {
            "drive_folder_id": pasta_id,
            "nome": pasta.get(
                "name"
            ),
            "drive_created_time": pasta.get(
                "createdTime"
            ),
            "drive_modified_time": pasta.get(
                "modifiedTime"
            ),
            "atualizado_em": agora_iso(),
            **campos,
        }
    )

    estado[
        "pastas"
    ][pasta_id] = atual

    salvar_estado(
        estado
    )


def extrair_anuncio_path(
    resultado_pipeline: dict[str, Any],
) -> Path:
    arquivos = resultado_pipeline.get(
        "arquivos",
        {},
    )

    anuncio = arquivos.get(
        "anuncio"
    )

    if not anuncio:
        raise RuntimeError(
            "O pipeline não retornou o caminho de anuncio.json."
        )

    caminho = Path(
        anuncio
    )

    if not caminho.is_file():
        raise FileNotFoundError(
            f"anuncio.json não encontrado: {caminho}"
        )

    return caminho


def processar_pasta(
    drive,
    pasta: dict[str, Any],
    estado: dict[str, Any],
    manter_downloads: bool,
) -> None:
    pasta_id = str(
        pasta["id"]
    )

    nome = str(
        pasta.get(
            "name",
            pasta_id,
        )
    )

    print()
    print("=" * 70)
    print(
        f"PEÇA DO DRIVE: {nome}"
    )
    print(
        f"ID: {pasta_id}"
    )
    print("=" * 70)

    pasta_local: Path | None = None

    try:
        registrar(
            estado,
            pasta,
            status="BAIXANDO",
        )

        (
            pasta_local,
            imagens,
        ) = baixar_pasta_peca(
            drive,
            pasta,
        )

        registrar(
            estado,
            pasta,
            status="PROCESSANDO",
            quantidade_imagens=len(
                imagens
            ),
            pasta_local=str(
                pasta_local
            ),
        )

        print(
            "Executando análise da peça..."
        )

        resultado_pipeline = executar_para_hermes(
            caminho=pasta_local,
        )

        codigo_saida = resultado_pipeline.get(
            "codigo_saida",
            1,
        )

        if codigo_saida != 0:
            raise RuntimeError(
                "Pipeline retornou erro: "
                f"{resultado_pipeline.get('erro')}"
            )

        anuncio_path = extrair_anuncio_path(
            resultado_pipeline
        )

        pronto = bool(
            resultado_pipeline.get(
                "pronto_para_publicacao"
            )
        )

        decisao = resultado_pipeline.get(
            "decisao_publicacao"
        )

        if (
            not pronto
            or decisao == "AGUARDAR_DADOS"
        ):
            registrar(
                estado,
                pasta,
                status="PENDENTE_REVISAO",
                resultado_pipeline=resultado_pipeline,
                anuncio_json=str(
                    anuncio_path
                ),
            )

            print(
                "Resultado: PENDENTE_REVISAO. "
                "Nada foi publicado."
            )

            return

        print(
            "Análise concluída. "
            "Publicando no Mercado Livre..."
        )

        publicador = PublicadorMercadoLivre()

        resultado_ml = publicador.publicar(
            caminho_anuncio=anuncio_path,
            pasta_imagens=pasta_local,
            confirmar=True,
        )

        item_id = resultado_ml.get(
            "item_id"
        )

        if (
            not resultado_ml.get(
                "publicado"
            )
            or not item_id
        ):
            raise RuntimeError(
                "O publicador não confirmou a publicação."
            )

        registrar(
            estado,
            pasta,
            status="PUBLICADO",
            quantidade_imagens=len(
                imagens
            ),
            anuncio_json=str(
                anuncio_path
            ),
            pasta_resultado=resultado_pipeline.get(
                "pasta_resultado"
            ),
            item_id=item_id,
            permalink=resultado_ml.get(
                "permalink"
            ),
            status_mercado_livre=resultado_ml.get(
                "status"
            ),
            resultado_publicacao=resultado_ml,
        )

        print(
            f"PUBLICADO COM SUCESSO: {item_id}"
        )

    except RuntimeError as erro:
        mensagem = str(
            erro
        )

        status = (
            "SEM_IMAGENS"
            if "não possui imagens" in mensagem.lower()
            else "ERRO"
        )

        registrar(
            estado,
            pasta,
            status=status,
            erro=(
                f"{type(erro).__name__}: "
                f"{erro}"
            ),
        )

        print(
            f"{status}: {erro}"
        )

    except Exception as erro:
        registrar(
            estado,
            pasta,
            status="ERRO",
            erro=(
                f"{type(erro).__name__}: "
                f"{erro}"
            ),
        )

        print(
            "ERRO: "
            f"{type(erro).__name__}: "
            f"{erro}"
        )

    finally:
        if (
            pasta_local is not None
            and pasta_local.exists()
            and not manter_downloads
        ):
            shutil.rmtree(
                pasta_local,
                ignore_errors=True,
            )


def mostrar_deteccao(
    drive,
    pasta_pai_id: str,
) -> None:
    estado = carregar_estado()

    pastas = listar_pastas_pecas(
        drive,
        pasta_pai_id,
    )

    print()
    print("=" * 70)
    print(
        "TESTE SEGURO DO GOOGLE DRIVE"
    )
    print("=" * 70)
    print(
        f"Pastas encontradas: {len(pastas)}"
    )
    print()

    novas = 0

    for pasta in pastas:
        pasta_id = str(
            pasta["id"]
        )

        registro = estado[
            "pastas"
        ].get(
            pasta_id
        )

        encerrada = pasta_ja_encerrada(
            registro
        )

        status = (
            registro.get(
                "status"
            )
            if registro
            else "NOVA"
        )

        if not encerrada:
            novas += 1

        imagens = listar_imagens_da_pasta(
            drive,
            pasta_id,
        )

        print(
            f"- {pasta.get('name')} | "
            f"status={status} | "
            f"imagens={len(imagens)} | "
            f"id={pasta_id}"
        )

    print()
    print(
        "Pastas disponíveis para processamento: "
        f"{novas}"
    )
    print(
        "MODO SEGURO: nenhum anúncio foi criado."
    )


def executar_uma_vez(
    drive,
    pasta_pai_id: str,
    manter_downloads: bool,
) -> None:
    estado = carregar_estado()

    pastas = listar_pastas_pecas(
        drive,
        pasta_pai_id,
    )

    novas = [
        pasta
        for pasta in pastas
        if not pasta_ja_encerrada(
            estado[
                "pastas"
            ].get(
                str(
                    pasta["id"]
                )
            )
        )
    ]

    if not novas:
        print(
            f"[{agora_iso()}] "
            "Nenhuma peça nova para processar."
        )
        return

    print(
        f"[{agora_iso()}] "
        f"{len(novas)} peça(s) para processar."
    )

    for pasta in novas:
        processar_pasta(
            drive,
            pasta,
            estado,
            manter_downloads=manter_downloads,
        )


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Monitora uma pasta do Google Drive, baixa novas "
            "pastas de peças, executa o catalogador e publica "
            "no Mercado Livre sem duplicar pastas já encerradas."
        )
    )

    parser.add_argument(
        "--configurar",
        metavar="LINK_OU_ID",
        help=(
            "Salva o link/ID da pasta principal de peças."
        ),
    )

    parser.add_argument(
        "--auth-mode",
        choices=[
            "auto",
            "oauth",
            "service_account",
        ],
        help=(
            "Modo de autenticação do Google Drive."
        ),
    )

    parser.add_argument(
        "--oauth-client",
        metavar="ARQUIVO_JSON",
        help=(
            "Caminho do client_secret.json do OAuth Desktop."
        ),
    )

    parser.add_argument(
        "--service-account",
        metavar="ARQUIVO_JSON",
        help=(
            "Caminho do JSON da Service Account."
        ),
    )

    parser.add_argument(
        "--pasta-drive",
        metavar="LINK_OU_ID",
        help=(
            "Usa esta pasta apenas nesta execução."
        ),
    )

    parser.add_argument(
        "--testar",
        action="store_true",
        help=(
            "Modo seguro: lista pastas e imagens; "
            "não publica."
        ),
    )

    parser.add_argument(
        "--publicar",
        action="store_true",
        help=(
            "Autoriza processamento e publicação real."
        ),
    )

    parser.add_argument(
        "--monitorar",
        action="store_true",
        help=(
            "Mantém o programa procurando novas peças."
        ),
    )

    parser.add_argument(
        "--intervalo",
        type=int,
        default=300,
        help=(
            "Segundos entre verificações. Padrão: 300."
        ),
    )

    parser.add_argument(
        "--manter-downloads",
        action="store_true",
    )

    return parser


def main() -> None:
    argumentos = criar_parser().parse_args()

    alterou_config = any(
        [
            argumentos.configurar,
            argumentos.auth_mode,
            argumentos.oauth_client,
            argumentos.service_account,
        ]
    )

    if alterou_config:
        configurar(
            pasta_drive=argumentos.configurar,
            auth_mode=argumentos.auth_mode,
            oauth_client_file=argumentos.oauth_client,
            service_account_file=argumentos.service_account,
        )

        if not (
            argumentos.testar
            or argumentos.publicar
        ):
            return

    pasta_pai_id = obter_folder_id(
        argumentos.pasta_drive
    )

    print(
        "Conectando ao Google Drive..."
    )

    drive = criar_drive()

    if argumentos.testar:
        mostrar_deteccao(
            drive,
            pasta_pai_id,
        )
        return

    if not argumentos.publicar:
        raise RuntimeError(
            "Por segurança, a publicação automática está "
            "bloqueada. Use --testar ou --publicar."
        )

    if argumentos.intervalo < 60:
        raise ValueError(
            "Use intervalo de pelo menos 60 segundos."
        )

    if not argumentos.monitorar:
        executar_uma_vez(
            drive,
            pasta_pai_id,
            manter_downloads=argumentos.manter_downloads,
        )
        return

    print(
        "Monitoramento automático iniciado."
    )
    print(
        f"Intervalo: {argumentos.intervalo} segundos."
    )
    print(
        "Pressione Ctrl+C para encerrar."
    )

    while True:
        try:
            executar_uma_vez(
                drive,
                pasta_pai_id,
                manter_downloads=argumentos.manter_downloads,
            )
        except Exception as erro:
            print(
                f"[{agora_iso()}] "
                "ERRO DO CICLO: "
                f"{type(erro).__name__}: {erro}"
            )

        time.sleep(
            argumentos.intervalo
        )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(
            "\nMonitoramento encerrado."
        )
    except Exception as erro:
        print(
            f"ERRO: {type(erro).__name__}: {erro}",
            file=sys.stderr,
        )
        sys.exit(1)