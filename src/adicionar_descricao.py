from __future__ import annotations

import json
import shutil
import sys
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
    if len(sys.argv) != 2:
        print('Uso: python adicionar_descricao.py "caminho\\anuncio.json"')
        raise SystemExit(1)

    caminho = Path(sys.argv[1]).expanduser().resolve()

    if not caminho.is_file():
        print(f"Arquivo não encontrado: {caminho}")
        raise SystemExit(1)

    backup = caminho.with_name("anuncio_backup.json")
    shutil.copy2(caminho, backup)

    with caminho.open("r", encoding="utf-8") as arquivo:
        dados = json.load(arquivo)

    dados.setdefault("anuncio", {})
    dados["anuncio"]["descricao"] = DESCRICAO

    with caminho.open("w", encoding="utf-8") as arquivo:
        json.dump(
            dados,
            arquivo,
            ensure_ascii=False,
            indent=2,
        )

    print("DESCRIÇÃO ADICIONADA COM SUCESSO")
    print(f"Arquivo atualizado: {caminho}")
    print(f"Backup criado: {backup}")


if __name__ == "__main__":
    main()
