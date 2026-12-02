"""One-folder analysis only; detailed output stays in a file."""
from pathlib import Path
import argparse, contextlib, json, os, subprocess, sys
from datetime import datetime
BASE=Path(__file__).resolve().parent.parent
@contextlib.contextmanager
def exclusive(target):
    state = target / 'estado_lotes'
    state.mkdir(exist_ok=True)
    with (state / 'inicio_exclusivo.lock').open('a+b') as handle:
        handle.seek(0)
        handle.write(b'0')
        handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

def check_idle(target):
    if os.name == 'nt':
        script = "$p = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $_.Name -match '^(python|pythonw|py)([0-9.]*)?\\.exe$' -and $_.CommandLine -match 'catalogador-pecas-ml|executar_lote_silencioso|drive_publicador|run_worker|publicar_direto|publicar_subprocess|hermes_bridge|vision\\.py|research\\.py' }); if ($p.Count -gt 0) { exit 3 }"
        script = script.replace('$_.Name -match', f'$_.ProcessId -ne {os.getpid()} -and $_.Name -match')
        result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', script], capture_output=True)
        if result.returncode != 0:
            raise RuntimeError('Feche os processos do catalogador e tente novamente. Nenhum arquivo foi alterado.')
    lock = target / 'estado_lotes/lote_ativo.json'
    if lock.exists():
        data = json.loads(lock.read_text(encoding='utf-8'))
        pid = int(data.get('pid') or 0)
        if pid:
            if os.name == 'nt':
                result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', f'if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{ exit 3 }}'], capture_output=True)
                alive = result.returncode != 0
            else:
                try:
                    os.kill(pid, 0)
                    alive = True
                except ProcessLookupError:
                    alive = False
            if alive:
                raise RuntimeError('Existe lote ativo. Aguarde o termino antes de instalar.')

def analisar(pasta):
    with exclusive(BASE):
        check_idle(BASE)
        logdir=BASE/'logs_analise';logdir.mkdir(exist_ok=True)
        log=logdir/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.log')
        resumo=BASE/'resumo_lote.json'
        # Prevent stale results from being reported if the subprocess fails.
        if resumo.exists(): resumo.replace(log.with_suffix('.resumo_anterior.json'))
        with log.open('w',encoding='utf-8') as out:
            proc=subprocess.run([sys.executable,str(BASE/'src/drive_publicador.py'),pasta],cwd=BASE/'src',stdout=out,stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            print(json.dumps({'status':'ERRO','processadas':0,'erro':'Analise interrompida; detalhes no arquivo de log.','log':str(log)},ensure_ascii=False));return 1
        return mostrar_resumo(resumo, log)

def mostrar_resumo(resumo, log=None):
    dados=json.loads(Path(resumo).read_text(encoding='utf-8-sig'))
    items=dados.get('resultados') or []
    if len(items)!=1: raise RuntimeError('Resumo inesperado.')
    item=items[0];status=item.get('status','ERRO')
    erro=None if status.startswith('PRONTO_') else 'Analise com impedimento; consulte os arquivos locais.'
    raw=str(item.get('erro') or '')
    if '503' in raw and 'UNAVAILABLE' in raw:
        erro='Gemini temporariamente indisponivel (503). Aguardar antes de tentar novamente.'
    elif 'GEMINI_BLOQUEADO' in raw:
        erro='Gemini bloqueado por cota ou configuracao. Confira antes de tentar novamente.'
    print(json.dumps({'status':status,'processadas':1,'resultado':item.get('anuncio_json'),'erro':erro,'log':str(log) if log else None},ensure_ascii=True))
    return 0 if status.startswith('PRONTO_') else 1

def relatar_erro(exc):
    import traceback
    pasta=BASE/'logs_analise';pasta.mkdir(exist_ok=True)
    arquivo=pasta/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.erro.log')
    arquivo.write_text(traceback.format_exc(),encoding='utf-8')
    print(json.dumps({'status':'ERRO_LOCAL','tipo':type(exc).__name__,'erro':'Falha local; detalhes no arquivo indicado.','log':str(arquivo)},ensure_ascii=True))

if __name__=='__main__':
    p=argparse.ArgumentParser(description='Analisa exatamente uma pasta, sem publicar nem exibir logs.')
    p.add_argument('pasta',nargs='?');p.add_argument('--resumo-existente',action='store_true');a=p.parse_args()
    if not a.resumo_existente and not a.pasta:p.error('Informe uma pasta ou --resumo-existente.')
    try: sys.exit(mostrar_resumo(BASE/'resumo_lote.json') if a.resumo_existente else analisar(a.pasta))
    except Exception as exc:
        relatar_erro(exc);sys.exit(1)
