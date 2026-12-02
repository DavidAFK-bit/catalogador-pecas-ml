# catalogador-pecas-ml: execucao segura e revisao

ATENCAO: Hermes e somente botao de inicio. Usar exclusivamente:
`python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" "27" --sku "CX15"`.

Para acompanhar:
`python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\executar_lote_silencioso.py" --status`

Nunca chamar `drive_publicador.py` ou `publicar_mercadolivre.py` diretamente.
Nunca usar `--forcar`, nunca iniciar lotes simultaneos e nunca reiniciar apenas
porque o Hermes atingiu timeout. Nao inventar SKU: pedir o SKU ao usuario antes.

## Publicacao ativa x rascunho pausado no Mercado Livre

O sistema deve tentar deixar ATIVO somente quando:
- o pipeline considera a publicacao pronta;
- a decisao e `PUBLICAR_ATIVO`;
- a trava de preco libera ativacao automatica.

Se houver preco inseguro, dados pendentes, `AGUARDAR_DADOS` ou outra decisao que
nao seja `PUBLICAR_ATIVO`, o backend tenta criar um RASCUNHO NO MERCADO LIVRE
e confirma `status=paused` antes de continuar o lote.

Fluxo de pausa:
1. tenta enviar `status=paused` na criacao;
2. se a API rejeitar esse campo explicitamente, faz fallback controlado:
   cria com preco-guardiao e envia PUT `status=paused` imediatamente;
3. confirma por GET que o item esta realmente `paused`;
4. somente depois da pausa confirmada, restaura o preco sugerido/provisorio,
   quando ele existir, mantendo o item pausado;
5. se a pausa nao puder ser confirmada, gera `RISCO_ATIVO` e interrompe o lote.

O sistema NUNCA reativa anuncios automaticamente. A revisao e a ativacao de
qualquer item pausado sao manuais pelo usuario.

## Dados incompletos

Caracteristicas OPCIONAIS podem faltar e nao devem impedir a tentativa de criar
o rascunho pausado. O Mercado Livre e a autoridade final sobre o que e
obrigatorio para criar o item.

Atributo realmente obrigatorio so recebe valor verdadeiro confirmado. Nunca
copiar OEM, PART_NUMBER, marca ou identificador de outra peca. Se a API recusar
a criacao por falta de um atributo obrigatorio sem valor verdadeiro, usar
`REVISAO_MANUAL`; nesse caso o item nao foi criado no Mercado Livre.

Titulo pode ser simples e baseado somente na identificacao segura da peca.
Nunca inventar veiculo, ano, motor ou compatibilidade para completar o titulo.

## Regras fixas

Categorias devem ser semanticamente corretas: carro/caminhonete apenas; sem moto
e linha pesada; anuncio tradicional SEM catalogo; condicao usada; garantia do
vendedor por tres meses; Premium; frete gratis e retirada local solicitados.

A trava de preco continua obrigatoria para decidir se um item pode ficar ATIVO.
Preco estimado por familia, poucos comparaveis, precos sem verificacao
independente ou muito divergentes devem levar o item para PAUSADO, nao para ativo.

Status importantes:
- `PUBLICADO` + `status_mercado_livre=active`: anuncio ativo.
- `PUBLICADO` + `status_mercado_livre=paused`: rascunho real no Mercado Livre.
- `REVISAO_MANUAL`: a API nao permitiu criar o item; revisar dados obrigatorios.
- `STATUS_INCERTO`: pode existir item criado; NAO republicar sem conferir a conta.
- `RISCO_ATIVO`: nao foi possivel confirmar a pausa; lote interrompido e item
  deve ser conferido/pausado manualmente imediatamente.

Para listar pendencias:
`python "C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\src\triagem_revisao.py"`

O painel fica em:
`C:\Users\ldavi\.hermes\skills\catalogador-pecas-ml\revisao_pendencias`
