# Catalogador de Autopeças — Mercado Livre

Automação em Python integrada a agentes de IA para catalogação, precificação e publicação automatizada de autopeças no Mercado Livre a partir de imagens e pastas do Google Drive.

## Arquitetura e Fluxo

1. **Monitoramento (`drive_watcher.py` / `drive_publicador.py`):** Varre pastas no Google Drive em busca de novos lotes de fotos de autopeças.
2. **Visão Computacional e IA (`vision.py` / `gemini_gratuito.py`):** Extrai códigos OEM, lado/posição, aplicação veicular e estado da peça usando modelos Gemini.
3. **Pesquisa e Validação (`research.py` / `critical_validator.py` / `pricing.py`):** Consulta referências técnicas, valida dados obrigatórios de compatibilidade e calcula o preço de venda.
4. **Publicação (`mercadolivre.py` / `publicar_mercadolivre.py`):** Gerencia tokens OAuth2 e cria ou atualiza os anúncios via API do Mercado Livre.

## Requisitos e Configuração

- Python 3.10+
- Instale as dependências:
  ```bash
  pip install -r requirements.txt