"""Developer API only. Free Tier must be verified in AI Studio by the owner.
No API can infer the billing tier securely from the key alone.
"""
import os
import time
import threading

MARCADOR = 'GEMINI_BLOQUEADO:'

class GeminiBloqueado(RuntimeError):
    pass

def possui_bloqueio(erro):
    return MARCADOR.lower() in str(erro).lower()

def propagar_bloqueio(erro):
    if isinstance(erro, GeminiBloqueado) or possui_bloqueio(erro):
        raise erro

def _config(nome):
    # The configurator writes user variables. Read registry first so an old
    # Hermes process cannot silently keep using an old configured API key.
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as reg:
                value, _ = winreg.QueryValueEx(reg, nome)
                return str(value).strip()
        except FileNotFoundError:
            pass
    return os.environ.get(nome, '').strip()

def _classificar(erro):
    code = getattr(erro, 'code', None) or getattr(erro, 'status_code', None)
    try:
        code = int(code)
    except (ValueError, TypeError):
        code = None
    msg = str(erro).lower()
    if code == 429 or 'resource_exhausted' in msg or 'quota' in msg:
        return 'Limite do Gemini atingido. Lote interrompido; consulte os limites no AI Studio antes de retomar.'
    if code in (400,401,402,403,404) or 'api_key_invalid' in msg:
        return 'Chave, permissao, modelo ou configuracao recusada. Confira o projeto Free Tier e a configuracao.'
    return None

class _Modelos:
    def __init__(self, modelos):
        self._modelos = modelos
        self._lock = threading.Lock()
        self._ultima = None
        self._bloqueio = None

    def generate_content(self, **kwargs):
        # Avoid bursts. This interval is not a promise about the account quota.
        with self._lock:
            if self._bloqueio:
                raise GeminiBloqueado(MARCADOR + ' ' + self._bloqueio)
            if self._ultima is not None:
                time.sleep(max(0, 13.0 - (time.monotonic() - self._ultima)))
            self._ultima = time.monotonic()
            try:
                return self._modelos.generate_content(**kwargs)
            except Exception as erro:
                motivo = _classificar(erro)
                if motivo:
                    self._bloqueio = motivo
                    # Never log API keys or raw provider error bodies.
                    raise GeminiBloqueado(MARCADOR + ' ' + motivo) from None
                raise

class _Cliente:
    def __init__(self, cliente):
        self._cliente = cliente
        self.models = _Modelos(cliente.models)

_cliente = None

def criar_cliente():
    global _cliente
    if _cliente is not None:
        return _cliente
    chave = _config('CATALOGADOR_GEMINI_API_KEY')
    confirmado = _config('CATALOGADOR_GEMINI_FREE_TIER')
    if not chave or confirmado != 'CONFIRMADO':
        raise GeminiBloqueado(MARCADOR + ' Execute CONFIGURAR_GEMINI.cmd e confirme o projeto Free Tier.')
    from google import genai
    from google.genai import types
    # Explicit key and endpoint: do not inherit Vertex/ADC or a custom paid proxy.
    cliente = genai.Client(
        vertexai=False, api_key=chave,
        http_options=types.HttpOptions(
            base_url='https://generativelanguage.googleapis.com',
            api_version='v1beta', timeout=120000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    _cliente = _Cliente(cliente)
    return _cliente
