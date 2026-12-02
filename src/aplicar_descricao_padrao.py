from __future__ import annotations

import shutil
from pathlib import Path


DESCRICAO = """EVITE ERROS: Confirme a Compatibilidade Antes de Comprar!

Está na dúvida se esta peça serve perfeitamente no seu carro? Nós te ajudamos!

Temos uma equipe de especialistas pronta para consultar o número do chassi do seu veículo. Assim, você faz uma compra segura e sem dores de cabeça com trocas ou devoluções. É só nos chamar no campo de perguntas!

Detalhes Importantes do Produto

Verificação Obrigatória: É indispensável que o código (numeração) da peça que você precisa seja exatamente igual ao do nosso anúncio. Se os códigos não baterem, a peça não servirá.

Estado da Peça: Produto original usado, em excelentes condições e funcionando perfeitamente.

Transparência: As fotos do anúncio são reais, mostrando o estado exato do produto.

Procedência: Peça legalizada, vinda de um amplo estoque de nacionais e importados, com emissão de Nota Fiscal.

Instalação e Recomendações

Atenção: Para garantir o bom funcionamento e não perder a garantia, a instalação deve ser realizada por um profissional especializado. Não nos responsabilizamos por mau uso ou instalação incorreta do produto.

Tem alguma dúvida? Deixe sua pergunta logo abaixo. Estamos à disposição para ajudar você a encontrar a peça certa!"""


def main() -> None:
    pasta_src = Path(__file__).resolve().parent
    main_py = pasta_src / "main.py"
    backup = pasta_src / "main_backup_antes_descricao.py"

    if not main_py.is_file():
        raise FileNotFoundError(f"main.py não encontrado em: {main_py}")

    texto = main_py.read_text(encoding="utf-8")

    antigo = '            "descricao": None,\n'
    if antigo not in texto:
        raise RuntimeError(
            'Não encontrei a linha exata: "descricao": None,'
        )

    novo = (
        '            "descricao": '
        + repr(DESCRICAO)
        + ',\n'
    )

    shutil.copy2(main_py, backup)
    texto = texto.replace(antigo, novo, 1)
    main_py.write_text(texto, encoding="utf-8")

    print("DESCRIÇÃO PADRÃO APLICADA COM SUCESSO")
    print(f"Arquivo alterado: {main_py}")
    print(f"Backup criado: {backup}")


if __name__ == "__main__":
    main()
