---
name: catalogador-pecas-ml
description: Analisa e publica peças automotivas do Google Drive no Mercado Livre usando o backend Python do projeto.
---

# REGRA MÁXIMA — HERMES É SOMENTE O BOTÃO DE START

Para PUBLICAÇÃO de lotes do Google Drive, use somente:

```cmd
python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py"
```

O executor agora inicia o lote em SEGUNDO PLANO e retorna imediatamente.

Quando ele responder:

```text
LOTE INICIADO EM SEGUNDO PLANO.
```

o Hermes deve:

- considerar o lote iniciado com sucesso;
- NÃO aguardar o processo;
- NÃO abrir o log;
- NÃO relançar o executor;
- NÃO executar `renomear_pastas_drive.py` naquele momento;
- NÃO acompanhar pasta por pasta;
- responder ao usuário apenas que o lote foi iniciado.

O próprio worker Python:
1. processa o lote;
2. publica;
3. executa `renomear_pastas_drive.py` no final;
4. grava `resumo_lote.json`;
5. grava `resumo_final_lote.txt`;
6. remove a trava de lote ativo.

---

# NUNCA USAR --publicar NO EXECUTOR

CORRETO:

```cmd
python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" "1" "2" "3" --sku "CX16"
```

ERRADO:

```cmd
python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" "1" "2" "3" --publicar --sku "CX16"
```

O executor adiciona `--publicar` internamente ao `drive_publicador.py`.

---

# PROTEÇÃO CONTRA DUPLICAÇÃO DE PROCESSO

O executor possui uma trava própria.

Se o Hermes chamar novamente enquanto existir lote ativo, o executor responderá:

```text
LOTE JÁ EM EXECUÇÃO. NÃO INICIEI OUTRO PROCESSO.
```

Nesse caso:

- NÃO tente de novo;
- NÃO use `--forcar`;
- NÃO abra outro processo;
- apenas informe ao usuário que o lote já está rodando.

---

# STATUS DO LOTE

Quando o usuário perguntar se terminou, pedir andamento, status ou resumo, execute:

```cmd
python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" --status
```

Se ainda estiver executando, informe que está em andamento.

Se já tiver terminado, o comando mostra o conteúdo de `resumo_final_lote.txt`.
Use esse conteúdo para dar um resumo curto ao usuário.

Não leia o log técnico salvo em `logs_lotes` salvo se o usuário pedir diagnóstico de um erro.

---

# SKU

O SKU é informado pelo usuário e não deve ser inventado.

Exemplo:

```cmd
--sku "Cx13"
```

Preserve exatamente o valor informado.

Se o usuário pedir publicação e não informar SKU, pergunte qual SKU deve ser usado.

---

# TODAS AS PASTAS DA RAIZ

Quando o usuário pedir todas as pastas, use:

```cmd
python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" --todas --excluir "Anunciadas" --excluir "?" --sku "Cx13"
```

`Cx13` é apenas exemplo; use o SKU real informado pelo usuário.

O modo `--todas` considera somente pastas diretamente na raiz do Meu Drive.

---

# REGRAS FIXAS DO NEGÓCIO

- Todas as peças são de carro/caminhonete, nunca moto.
- Condição: Usado.
- Garantia do vendedor: 3 meses.
- Premium / `gold_pro`.
- Frete grátis solicitado.
- Retirada local solicitada.
- Não inventar OEM, marca, modelo, ano, motor ou compatibilidade.
- Compatibilidade provável nunca vira confirmada.
- Características incompletas não impedem uma tentativa quando a API puder aceitar.
- Se o Mercado Livre rejeitar, registrar o erro real e seguir para a próxima pasta.
- O tratamento de fundo branco é responsabilidade do backend e usa arquivos temporários.
- As fotos originais do Drive não devem ser alteradas.

---

# DUPLICIDADE

A proteção por `drive_folder_id` continua valendo.

Se uma pasta já estiver marcada como publicada, não use `--forcar` sem pedido explícito.

Quando o backend de duplicidade histórica estiver implementado:
- indício baixo/médio: publicar ativo;
- indício forte: publicar pausado para revisão;
- não bloquear o lote inteiro.

O Hermes não deve inventar pontuação de duplicidade.

---

# RESPOSTA DO HERMES APÓS START

Depois de iniciar um lote e receber `LOTE INICIADO EM SEGUNDO PLANO`, responda de forma curta, por exemplo:

```text
Lote iniciado em segundo plano com o SKU CX16.
O Python continuará sozinho e fará a renomeação ao final.
```

Não fique esperando.

---

# RESUMO

O worker cria automaticamente:

```text
C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\resumo_final_lote.txt
```

Quando o usuário pedir o resumo, use `--status`.

O resumo inclui, quando disponível:
- processadas;
- publicadas ativas;
- publicadas pausadas;
- já publicadas/ignoradas;
- pendentes;
- erros;
- pastas renomeadas;
- SKU;
- itens pausados;
- erros que precisam de atenção.
