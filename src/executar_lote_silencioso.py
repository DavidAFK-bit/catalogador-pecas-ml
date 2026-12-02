from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import subprocess
import time
from contextlib import contextmanager
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from drive_auth import criar_drive_service
from execucao_autorizada import CHAVE_TOKEN


BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent

PUBLICADOR = BASE_DIR / "drive_publicador.py"
RENOMEADOR = BASE_DIR / "renomear_pastas_drive.py"

RESUMO = PROJECT_DIR / "resumo_lote.json"
RESUMO_FINAL = PROJECT_DIR / "resumo_final_lote.txt"
LOG_DIR = PROJECT_DIR / "logs_lotes"
STATUS_DIR = PROJECT_DIR / "estado_lotes"
CONFIG_PATH = BASE_DIR / "drive_config.json"

LOCK_PATH = STATUS_DIR / "lote_ativo.json"
ULTIMO_LOTE_PATH = STATUS_DIR / "ultimo_lote.json"

FOLDER_MIME = "application/vnd.google-apps.folder"


def agora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def carregar_json(caminho: Path, padrao: Any = None) -> Any:
    if not caminho.is_file():
        return padrao
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return padrao


def salvar_json(caminho: Path, dados: Any) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporario.replace(caminho)


def carregar_config() -> dict:
    dados = carregar_json(CONFIG_PATH, {})
    return dados if isinstance(dados, dict) else {}


def criar_drive():
    return criar_drive_service(config=carregar_config())


def processo_ativo(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False

    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            pid,
        )
        if not handle:
            return False

        try:
            exit_code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(
                handle,
                ctypes.byref(exit_code),
            )
            return bool(ok) and exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def obter_lock_ativo() -> dict | None:
    dados = carregar_json(LOCK_PATH, {})
    if not isinstance(dados, dict):
        return None

    try:
        pid = int(dados.get("pid") or 0)
    except Exception:
        pid = 0

    if processo_ativo(pid):
        return dados

    # Lock velho de processo que já terminou.
    try:
        LOCK_PATH.unlink(missing_ok=True)
    except Exception:
        pass

    return None


def parser_args():
    p = argparse.ArgumentParser(
        description=(
            "Inicia o lote em segundo plano para o Hermes funcionar "
            "somente como botão de start."
        )
    )

    p.add_argument(
        "pastas",
        nargs="*",
        help="Nomes ou IDs das pastas.",
    )
    p.add_argument(
        "--todas",
        action="store_true",
        help="Processa todas as pastas da raiz do Meu Drive.",
    )
    p.add_argument(
        "--listar",
        action="store_true",
        help="Lista a fila sem publicar.",
    )
    p.add_argument(
        "--excluir",
        action="append",
        default=[],
        help="Nome exato de pasta a excluir. Pode ser repetido.",
    )
    p.add_argument(
        "--por-id",
        action="store_true",
        help="Interpreta as pastas explícitas como IDs.",
    )
    p.add_argument(
        "--forcar",
        action="store_true",
        help="Reprocessa item já marcado como PUBLICADO.",
    )
    p.add_argument(
        "--sku",
        type=str,
        default=None,
        help="SKU exato informado pelo usuário para todos os anúncios novos do lote.",
    )
    p.add_argument(
        "--status",
        action="store_true",
        help="Mostra o estado do lote atual/último lote sem iniciar publicação.",
    )

    # Uso interno. O Hermes não deve chamar esta opção.
    p.add_argument(
        "--worker-job",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,
    )

    return p.parse_args()


def listar_pastas_raiz(drive) -> list[dict]:
    query = (
        f"mimeType = '{FOLDER_MIME}' "
        "and 'root' in parents "
        "and trashed = false"
    )

    pastas: list[dict] = []
    page_token = None

    while True:
        resposta = (
            drive.files()
            .list(
                q=query,
                spaces="drive",
                fields=(
                    "nextPageToken,"
                    "files(id,name,parents,createdTime,modifiedTime)"
                ),
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )

        lote = resposta.get("files", [])
        if isinstance(lote, list):
            pastas.extend(lote)

        page_token = resposta.get("nextPageToken")
        if not page_token:
            break

    pastas.sort(
        key=lambda item: str(item.get("name", "")).casefold()
    )
    return pastas


def resolver_entradas(
    args,
) -> tuple[list[str], bool, list[str], list[dict], int]:
    if args.todas and args.pastas:
        raise RuntimeError(
            "Use --todas OU informe pastas específicas, não os dois."
        )

    exclusoes = {
        str(nome).strip().casefold()
        for nome in args.excluir
        if str(nome).strip()
    }

    if args.todas:
        drive = criar_drive()
        pastas = listar_pastas_raiz(drive)
        total_raiz = len(pastas)

        selecionadas = [
            pasta
            for pasta in pastas
            if str(pasta.get("name", "")).strip().casefold()
            not in exclusoes
        ]

        removidas = [
            str(pasta.get("name", ""))
            for pasta in pastas
            if str(pasta.get("name", "")).strip().casefold()
            in exclusoes
        ]

        ids = [
            str(pasta["id"])
            for pasta in selecionadas
            if pasta.get("id")
        ]

        nomes_selecionados = [
            {
                "id": str(pasta.get("id") or ""),
                "name": str(pasta.get("name") or ""),
            }
            for pasta in selecionadas
            if pasta.get("id")
        ]

        return (
            ids,
            True,
            removidas,
            nomes_selecionados,
            total_raiz,
        )

    if not args.pastas:
        raise RuntimeError(
            "Informe pelo menos uma pasta ou use --todas."
        )

    if args.por_id:
        entradas = list(args.pastas)
    else:
        entradas = [
            valor
            for valor in args.pastas
            if str(valor).strip().casefold() not in exclusoes
        ]

    nomes_selecionados = [
        {"id": valor if args.por_id else "", "name": valor}
        for valor in entradas
    ]

    return (
        entradas,
        args.por_id,
        [],
        nomes_selecionados,
        len(entradas),
    )


def imprimir_status() -> None:
    ativo = obter_lock_ativo()

    if ativo:
        print("LOTE EM EXECUÇÃO.")
        print(f"PID: {ativo.get('pid')}")
        print(f"SKU: {ativo.get('sku') or '[sem SKU]'}")
        print(f"Iniciado em: {ativo.get('iniciado_em')}")
        print(f"Pastas: {ativo.get('quantidade_pastas')}")
        print(f"Log: {ativo.get('log_path')}")
        return

    ultimo = carregar_json(ULTIMO_LOTE_PATH, {})
    if isinstance(ultimo, dict) and ultimo:
        print("NENHUM LOTE EM EXECUÇÃO.")
        print(
            f"Último lote: {ultimo.get('status', 'desconhecido')}"
        )
        print(f"SKU: {ultimo.get('sku') or '[sem SKU]'}")
        print(f"Finalizado em: {ultimo.get('finalizado_em')}")
        print(f"Log: {ultimo.get('log_path')}")

        if RESUMO_FINAL.is_file():
            print()
            print(RESUMO_FINAL.read_text(encoding="utf-8"))
        return

    print("NENHUM LOTE EM EXECUÇÃO E NENHUM HISTÓRICO LOCAL ENCONTRADO.")


def resultado_esta_pausado(item: dict) -> bool:
    valores = [
        item.get("status_mercado_livre"),
        item.get("status_ml"),
        item.get("ml_status"),
        item.get("decisao"),
        item.get("decisao_publicacao"),
    ]

    resultado_publicacao = item.get("resultado_publicacao")
    if isinstance(resultado_publicacao, dict):
        valores.extend(
            [
                resultado_publicacao.get("status"),
                resultado_publicacao.get("decisao"),
            ]
        )

    normalizados = {
        str(valor or "").strip().casefold()
        for valor in valores
    }

    return bool(
        {
            "paused",
            "publicar_pausado",
            "possível duplicada — publicada pausada".casefold(),
            "possivel duplicada - publicada pausada",
        }
        & normalizados
    )


def montar_resumo_final(
    job: dict,
    renomeadas: int,
    retorno_publicador: int,
    retorno_renomeador: int,
) -> str:
    dados = carregar_json(RESUMO, {})
    resultados = (
        dados.get("resultados", [])
        if isinstance(dados, dict)
        else []
    )
    if not isinstance(resultados, list):
        resultados = []

    publicados = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status") == "PUBLICADO"
    ]
    pausados = [
        x for x in publicados
        if resultado_esta_pausado(x)
    ]
    ativos = [
        x for x in publicados
        if x not in pausados
    ]
    revisao_manual = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status") == "REVISAO_MANUAL"
    ]
    status_incerto = [
        x for x in resultados
        if isinstance(x, dict) and x.get('status') == 'STATUS_INCERTO'
    ]
    risco_ativo = [
        x for x in resultados
        if isinstance(x, dict) and x.get('status') == 'RISCO_ATIVO'
    ]
    reprocessar_depois = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status") == "REPROCESSAR_DEPOIS"
    ]
    erros = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status") == "ERRO"
    ]
    ignorados = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status") == "JA_PUBLICADA"
    ]
    pendentes = [
        x for x in resultados
        if isinstance(x, dict)
        and x.get("status")
        in {
            "PENDENTE_REVISAO",
            "PRONTO_PARA_PUBLICAR",
            "PRONTO_COM_PENDENCIAS",
        }
    ]

    linhas = [
        f"Lote finalizado — SKU {job.get('sku') or '[sem SKU]'}",
        "",
        f"Processadas: {len(resultados)}",
        f"Publicadas ativas: {len(ativos)}",
        f"Publicadas pausadas para revisão: {len(pausados)}",
        f"Já publicadas/ignoradas: {len(ignorados)}",
        f'Revisao manual (API recusou criar; nao anunciado): {len(revisao_manual)}',
        f'Status incerto - NAO REPUBLICAR: {len(status_incerto)}',
        f'RISCO ATIVO - CONFERIR IMEDIATAMENTE: {len(risco_ativo)}',
        f"Reprocessar depois: {len(reprocessar_depois)}",
        f"Pendentes: {len(pendentes)}",
        f"Erros técnicos: {len(erros)}",
        f"Pastas renomeadas: {renomeadas}",
    ]

    if pausados:
        linhas.extend(["", "Pausadas para revisão:"])
        for item in pausados:
            nome = item.get("nome") or item.get("nome_peca") or "(sem nome)"
            item_id = item.get("item_id") or ""
            linhas.append(
                f"- {nome}" + (f" — {item_id}" if item_id else "")
            )


    if revisao_manual:
        linhas.extend(['', 'Revisao manual - rascunho LOCAL; nao esta no ML:'])
        for item in revisao_manual[:20]:
            nome = item.get("nome") or item.get("nome_peca") or "(sem nome)"
            erro = str(item.get("erro") or "pendência não detalhada")
            linhas.append(f"- {nome} — {erro[:300]}")

    if status_incerto:
        linhas.extend(['', 'STATUS INCERTO - CONFERIR NO ML ANTES DE QUALQUER RETENTATIVA:'])
        for item in status_incerto[:20]:
            linhas.append('- ' + str(item.get('nome') or '(sem nome)') + ' ' + str(item.get('item_id') or '')
                          + ': ' + str(item.get('erro') or '')[:220])

    if risco_ativo:
        linhas.extend([
            '',
            'RISCO ATIVO - O LOTE FOI INTERROMPIDO; PAUSE/CONFIRA ESTES ITENS AGORA:'
        ])
        for item in risco_ativo[:20]:
            linhas.append(
                '- ' + str(item.get('nome') or '(sem nome)') + ' '
                + str(item.get('item_id') or '') + ': '
                + str(item.get('erro') or '')[:240]
            )

    if reprocessar_depois:
        linhas.extend(["", "Reprocessar depois:"])
        for item in reprocessar_depois[:20]:
            nome = item.get("nome") or item.get("nome_peca") or "(sem nome)"
            erro = str(item.get("erro") or "falha transitória")
            linhas.append(f"- {nome} — {erro[:300]}")

    if erros:
        linhas.extend(["", "Erros:"])
        for item in erros[:20]:
            nome = item.get("nome") or "(sem nome)"
            erro = str(item.get("erro") or "erro não detalhado")
            linhas.append(f"- {nome} — {erro[:300]}")

    if retorno_publicador != 0:
        linhas.extend(
            [
                "",
                f"Atenção: drive_publicador.py terminou com código {retorno_publicador}.",
            ]
        )

    if retorno_renomeador != 0:
        linhas.extend(
            [
                "",
                f"Atenção: renomear_pastas_drive.py terminou com código {retorno_renomeador}.",
            ]
        )

    return "\n".join(linhas).strip() + "\n"


def escrever_log_cabecalho(log, job: dict) -> None:
    log.write("=" * 78 + "\n")
    log.write("LOTE EM SEGUNDO PLANO\n")
    log.write("=" * 78 + "\n")
    log.write(f"Job: {job.get('job_id')}\n")
    log.write(f"Iniciado em: {agora_iso()}\n")
    log.write(f"SKU: {job.get('sku') or '[sem SKU]'}\n")
    log.write(f"Pastas: {len(job.get('entradas') or [])}\n")
    log.write("=" * 78 + "\n\n")
    log.flush()


def executar_worker(job_path: Path) -> int:
    job = carregar_json(job_path, {})
    if not isinstance(job, dict) or not job:
        return 2
    if job.get("forcar") or not str(job.get("sku") or "").strip():
        print("WORKER BLOQUEADO: lote sem SKU ou com --forcar.")
        return 3
    # O pai deve concluir o handoff de PID ANTES do worker escrever o token.
    # Sem isso os dois podem sobrescrever lote_ativo.json ao mesmo tempo.
    reserva = {}
    for _ in range(150):
        reserva = carregar_json(LOCK_PATH, {})
        if (isinstance(reserva, dict)
                and reserva.get("job_id") == job.get("job_id")
                and reserva.get("status") == "INICIANDO"
                and reserva.get("pid") == os.getpid()):
            break
        if isinstance(reserva, dict) and reserva.get("job_id") != job.get("job_id"):
            print("WORKER BLOQUEADO: outro lote reservou o lock.")
            return 3
        time.sleep(.1)
    else:
        print("WORKER BLOQUEADO: pai nao concluiu reserva de PID em 15s.")
        return 3

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    STATUS_DIR.mkdir(parents=True, exist_ok=True)

    pid = os.getpid()
    log_path = Path(job["log_path"])

    token_worker = secrets.token_urlsafe(32)
    lock = {
        "job_id": job.get("job_id"),
        "pid": pid,
        "worker_token": token_worker,
        "status": "EM_EXECUCAO",
        "iniciado_em": job.get("criado_em") or agora_iso(),
        "sku": job.get("sku"),
        "quantidade_pastas": len(job.get("entradas") or []),
        "log_path": str(log_path),
        "job_path": str(job_path),
    }
    salvar_json(LOCK_PATH, lock)

    retorno_publicador = 1
    retorno_renomeador = 1
    renomeadas = 0
    status_final = "ERRO"

    try:
        entradas = [str(x) for x in (job.get("entradas") or [])]
        comando = [
            sys.executable,
            str(PUBLICADOR),
            *entradas,
            "--publicar",
        ]

        if job.get("usar_ids"):
            comando.append("--por-id")

        # --forcar esta proibido durante a contencao de duplicidades.

        sku = str(job.get("sku") or "").strip()
        if sku:
            comando.extend(["--sku", sku])

        with log_path.open(
            "a",
            encoding="utf-8",
            errors="replace",
        ) as log:
            escrever_log_cabecalho(log, job)

            log.write("INICIANDO drive_publicador.py\n")
            log.flush()

            ambiente_publicador = os.environ.copy()
            ambiente_publicador[CHAVE_TOKEN] = token_worker
            processo = subprocess.run(
                comando,
                cwd=str(BASE_DIR),
                env=ambiente_publicador,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            retorno_publicador = processo.returncode

            log.write(
                f"\ndrive_publicador.py FINALIZOU COM CÓDIGO "
                f"{retorno_publicador}\n"
            )
            log.flush()

            # A renomeação faz parte do worker. Assim o Hermes não precisa
            # acompanhar o lote nem chamar outro comando depois.
            if RENOMEADOR.is_file():
                log.write("\nINICIANDO renomear_pastas_drive.py\n")
                log.flush()

                renomeacao = subprocess.run(
                    [sys.executable, str(RENOMEADOR)],
                    cwd=str(BASE_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                retorno_renomeador = renomeacao.returncode
                saida_renomeador = renomeacao.stdout or ""
                log.write(saida_renomeador)
                log.write(
                    f"\nrenomear_pastas_drive.py FINALIZOU COM CÓDIGO "
                    f"{retorno_renomeador}\n"
                )
                log.flush()

                renomeadas = sum(
                    1
                    for linha in saida_renomeador.splitlines()
                    if "[RENOMEADA]" in linha.upper()
                    or "RENOMEADA]" in linha.upper()
                )
            else:
                retorno_renomeador = 2
                log.write(
                    "\nERRO: renomear_pastas_drive.py não encontrado.\n"
                )

        texto_resumo = montar_resumo_final(
            job=job,
            renomeadas=renomeadas,
            retorno_publicador=retorno_publicador,
            retorno_renomeador=retorno_renomeador,
        )
        RESUMO_FINAL.write_text(
            texto_resumo,
            encoding="utf-8",
        )

        status_final = (
            "FINALIZADO"
            if retorno_publicador == 0
            else "FINALIZADO_COM_ERRO_DO_PUBLICADOR"
        )

        ultimo = {
            "job_id": job.get("job_id"),
            "pid": pid,
            "status": status_final,
            "sku": job.get("sku"),
            "quantidade_pastas": len(job.get("entradas") or []),
            "iniciado_em": job.get("criado_em"),
            "finalizado_em": agora_iso(),
            "log_path": str(log_path),
            "resumo_lote": str(RESUMO),
            "resumo_final": str(RESUMO_FINAL),
            "retorno_publicador": retorno_publicador,
            "retorno_renomeador": retorno_renomeador,
            "pastas_renomeadas": renomeadas,
        }
        salvar_json(ULTIMO_LOTE_PATH, ultimo)

        return 0 if retorno_publicador == 0 else 1

    except Exception as exc:
        try:
            with log_path.open(
                "a",
                encoding="utf-8",
                errors="replace",
            ) as log:
                log.write(
                    f"\nERRO DO WORKER: {type(exc).__name__}: {exc}\n"
                )
        except Exception:
            pass

        salvar_json(
            ULTIMO_LOTE_PATH,
            {
                "job_id": job.get("job_id"),
                "pid": pid,
                "status": "ERRO_DO_WORKER",
                "sku": job.get("sku"),
                "iniciado_em": job.get("criado_em"),
                "finalizado_em": agora_iso(),
                "log_path": str(log_path),
                "erro": f"{type(exc).__name__}: {exc}",
            },
        )
        return 1

    finally:
        lock_atual = carregar_json(LOCK_PATH, {})
        if (
            isinstance(lock_atual, dict)
            and lock_atual.get("job_id") == job.get("job_id")
        ):
            try:
                LOCK_PATH.unlink(missing_ok=True)
            except Exception:
                pass


@contextmanager
def trava_de_inicio():
    """Exclusao mutua do momento de iniciar o worker, inclusive no Windows."""
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    caminho = STATUS_DIR / "inicio_exclusivo.lock"
    with caminho.open("a+b") as arquivo:
        arquivo.seek(0, 2)
        if arquivo.tell() == 0:
            arquivo.write(b"1")
            arquivo.flush()
        arquivo.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(arquivo.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as erro:
                raise RuntimeError(
                    "Outro inicio de lote esta acontecendo. Nenhum lote novo foi criado."
                ) from erro
        else:
            import fcntl
            try:
                fcntl.flock(arquivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as erro:
                raise RuntimeError(
                    "Outro inicio de lote esta acontecendo. Nenhum lote novo foi criado."
                ) from erro
        try:
            yield
        finally:
            arquivo.seek(0)
            if os.name == "nt":
                msvcrt.locking(arquivo.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(arquivo.fileno(), fcntl.LOCK_UN)


def iniciar_em_segundo_plano(
    entradas: list[str],
    usar_ids: bool,
    args,
    excluidas_encontradas: list[str],
    total_raiz: int,
) -> None:
    with trava_de_inicio():
        return _iniciar_com_trava(
            entradas, usar_ids, args, excluidas_encontradas, total_raiz
        )


def _iniciar_com_trava(
    entradas: list[str],
    usar_ids: bool,
    args,
    excluidas_encontradas: list[str],
    total_raiz: int,
) -> None:
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    ativo = obter_lock_ativo()
    if ativo:
        print("LOTE JÁ EM EXECUÇÃO. NÃO INICIEI OUTRO PROCESSO.")
        print(f"PID: {ativo.get('pid')}")
        print(f"SKU: {ativo.get('sku') or '[sem SKU]'}")
        print(f"Pastas: {ativo.get('quantidade_pastas')}")
        print(f"Log: {ativo.get('log_path')}")
        return

    job_id = uuid.uuid4().hex[:12]
    carimbo = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = LOG_DIR / f"lote-{carimbo}-{job_id}.log"
    job_path = STATUS_DIR / f"job-{job_id}.json"

    job = {
        "job_id": job_id,
        "criado_em": agora_iso(),
        "entradas": entradas,
        "usar_ids": usar_ids,
        "forcar": bool(args.forcar),
        "sku": str(args.sku).strip() if args.sku else None,
        "todas": bool(args.todas),
        "excluidas_encontradas": excluidas_encontradas,
        "total_raiz": total_raiz,
        "log_path": str(log_path),
    }
    salvar_json(job_path, job)
    reserva = {
        "job_id": job_id,
        "pid": os.getpid(),
        "status": "INICIANDO",
        "iniciado_em": job["criado_em"],
        "sku": job["sku"],
        "quantidade_pastas": len(entradas),
        "log_path": str(log_path),
        "job_path": str(job_path),
    }
    salvar_json(LOCK_PATH, reserva)

    comando_worker = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker-job",
        str(job_path),
    ]

    creationflags = 0
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )

    try:
        processo = subprocess.Popen(
            comando_worker,
            cwd=str(BASE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
    except Exception:
        # Um erro de spawn nao deve deixar uma reserva apontando para o pai.
        atual = carregar_json(LOCK_PATH, {})
        if isinstance(atual, dict) and atual.get("job_id") == job_id:
            LOCK_PATH.unlink(missing_ok=True)
        raise

    # Se o worker ja escreveu o token, nunca sobrescreva esse lock.
    atual = carregar_json(LOCK_PATH, {})
    if (isinstance(atual, dict) and atual.get("job_id") == job_id
            and atual.get("status") == "INICIANDO"):
        atual["pid"] = processo.pid
        salvar_json(LOCK_PATH, atual)

    print("LOTE INICIADO EM SEGUNDO PLANO.")
    print(f"PID: {processo.pid}")
    print(f"PASTAS: {len(entradas)}")
    print(f"SKU: {job['sku'] or '[sem SKU]'}")
    print(f"LOG: {log_path}")
    print("O HERMES NÃO PRECISA AGUARDAR ESTE PROCESSO.")
    print("O WORKER FARÁ A RENOMEAÇÃO AUTOMATICAMENTE AO FINAL.")
    print(
        'Para consultar depois: '
        'python "C:\\Users\\ldavi\\.hermes\\skills\\catalogador-pecas-ml\\src\\'
        'executar_lote_silencioso.py" --status'
    )


def main() -> None:
    args = parser_args()

    if args.worker_job is not None:
        raise SystemExit(
            executar_worker(args.worker_job.resolve())
        )

    if args.status:
        imprimir_status()
        return

    if args.forcar:
        raise RuntimeError(
            "PUBLICACAO_BLOQUEADA: --forcar desabilitado durante "
            "a contencao de republicacoes."
        )
    if not str(args.sku or "").strip() and not args.listar:
        raise RuntimeError(
            "PUBLICACAO_BLOQUEADA: informe um SKU explicito antes do lote."
        )

    (
        entradas,
        usar_ids,
        excluidas_encontradas,
        nomes_selecionados,
        total_raiz,
    ) = resolver_entradas(args)

    if args.todas:
        print(f"PASTAS NA RAIZ: {total_raiz}")
        print(
            f"EXCLUÍDAS ENCONTRADAS: "
            f"{len(excluidas_encontradas)}"
        )
        print(f"ENTRARAM NA FILA: {len(entradas)}")

    if not entradas:
        print("Nenhuma pasta entrou na fila.")
        if excluidas_encontradas:
            print(
                "Excluídas: "
                + ", ".join(excluidas_encontradas)
            )
        return

    if args.listar:
        print(
            f"PASTAS QUE ENTRARIAM NA FILA: "
            f"{len(nomes_selecionados)}"
        )
        for pasta in nomes_selecionados:
            nome = pasta.get("name") or "(sem nome)"
            pasta_id = pasta.get("id") or ""
            if pasta_id:
                print(f"- {nome} | ID={pasta_id}")
            else:
                print(f"- {nome}")

        if excluidas_encontradas:
            print(
                "EXCLUÍDAS: "
                + ", ".join(excluidas_encontradas)
            )
        elif args.excluir:
            print(
                "AVISO: nenhuma das exclusões informadas "
                "foi encontrada na raiz do Drive."
            )

        print("MODO LISTAGEM: nenhuma publicação foi iniciada.")
        return

    iniciar_em_segundo_plano(
        entradas=entradas,
        usar_ids=usar_ids,
        args=args,
        excluidas_encontradas=excluidas_encontradas,
        total_raiz=total_raiz,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            f"ERRO NO EXECUTOR: {type(exc).__name__}: {exc}"
        )
        sys.exit(1)
        raise SystemExit(1)
