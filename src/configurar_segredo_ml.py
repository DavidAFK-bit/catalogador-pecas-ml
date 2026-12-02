from __future__ import annotations

import ctypes
import getpass
from ctypes import wintypes
from pathlib import Path

SECRET_PATH = Path(r"C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\ml_client_secret.bin")

class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]

crypt32 = ctypes.windll.crypt32
kernel32 = ctypes.windll.kernel32

def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return DATA_BLOB(
        len(data),
        ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
    ), buffer

def proteger(data: bytes) -> bytes:
    entrada, _buffer = _blob(data)
    saida = DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(entrada),
        "Mercado Livre client secret",
        None, None, None, 0,
        ctypes.byref(saida),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        kernel32.LocalFree(saida.pbData)

def main():
    print("=" * 66)
    print("CONFIGURAR CHAVE SECRETA DO MERCADO LIVRE")
    print("=" * 66)
    segredo = getpass.getpass(
        "Cole a Chave Secreta ATUAL e pressione Enter: "
    ).strip()
    if not segredo:
        raise RuntimeError("Chave Secreta não informada.")
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRET_PATH.write_bytes(proteger(segredo.encode("utf-8")))
    print()
    print("CHAVE SECRETA CONFIGURADA COM SUCESSO.")
    print("Ela foi protegida pelo Windows para este usuário.")
    print(f"Arquivo protegido: {SECRET_PATH}")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERRO: {type(exc).__name__}: {exc}")
        raise SystemExit(1)