from pathlib import Path
from datetime import datetime


class HermesLogger:

    def __init__(self, pasta_resultado: Path):
        self.pasta_resultado = pasta_resultado
        self.pasta_resultado.mkdir(parents=True, exist_ok=True)

        self.log_file = self.pasta_resultado / "log.txt"

    def escrever(self, mensagem: str):

        horario = datetime.now().strftime("%H:%M:%S")

        linha = f"[{horario}] {mensagem}"

        print(linha)

        with self.log_file.open(
            "a",
            encoding="utf-8"
        ) as arquivo:

            arquivo.write(linha + "\n")

    def etapa(self, nome: str):

        self.escrever("")

        self.escrever("=" * 60)

        self.escrever(nome.upper())

        self.escrever("=" * 60)