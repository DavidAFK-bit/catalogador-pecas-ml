import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any


class DossiePeca:
    """
    Centraliza todas as informações coletadas durante o processamento
    de uma peça automotiva.
    """

    def __init__(
        self,
        pasta_resultado: Path,
        nome_processo: str,
    ) -> None:
        self.pasta_resultado = Path(pasta_resultado)
        self.pasta_resultado.mkdir(parents=True, exist_ok=True)

        self.dados: dict[str, Any] = {
            "processamento": {
                "nome": nome_processo,
                "iniciado_em": datetime.now().isoformat(
                    timespec="seconds"
                ),
                "finalizado_em": None,
                "status": "EM_PROCESSAMENTO",
                "erros": [],
                "avisos": [],
            },
            "imagens": {
                "quantidade": 0,
                "arquivos": [],
                "observacoes": [],
            },
            "identificacao": {
                "nome_mercado": None,
                "nome_tecnico": None,
                "marca": None,
                "fabricante": None,

                # Código OEM principal escolhido durante a análise.
                "codigo_oem": None,

                # Todas as leituras possíveis quando algum caractere
                # do código OEM estiver duvidoso.
                "codigo_oem_candidatos": [],

                # Pode ser: ALTA, MEDIA, BAIXA ou PENDENTE.
                "confianca_leitura_oem": "PENDENTE",

                "codigos_visiveis": [],
                "codigos_equivalentes": [],
                "numero_serie": None,
                "inscricoes_visiveis": [],
                "caracteristicas_visuais": [],
                "condicao_aparente": None,
            },
            "compatibilidades": {
                "confirmadas": [],
                "provaveis": [],
                "descartadas": [],
                "nao_confirmadas": [],
            },
            "pesquisa": {
                "consultas_realizadas": [],
                "fontes": [],
                "conflitos": [],
                "informacoes_descartadas": [],
            },
            "mercado_livre": {
                "titulo_sugerido": None,
                "categoria_sugerida": None,
                "category_id": None,
                "categoria_validada": False,
                "caminho_categoria": [],
                "atributos_obrigatorios": [],
                "catalogo_correspondente": None,
                "anuncios_encontrados": [],
                "anuncios_validos": [],
                "anuncios_descartados": [],
            },
            "preco": {
                "condicao_comparada": None,
                "quantidade_amostra": 0,
                "preco_minimo": None,
                "preco_mediano": None,
                "preco_medio": None,
                "preco_maximo": None,
                "desconto_percentual": None,
                "preco_sugerido": None,
                "estrategia": None,
            },
            "validacao_critica": {
                "conclusao_principal": None,
                "evidencias_favoraveis": [],
                "evidencias_contrarias": [],
                "hipoteses_alternativas": [],
                "dados_faltantes": [],
                "classificacao": "PENDENTE",
                "pontuacao": 0,
                "liberado_para_revisao": False,
            },
            "saida_hermes": {
                "dados_prontos": False,
                "descricao_gerada": False,
                "template_utilizado": None,
                "arquivo_anuncio": None,
            },
        }

    def definir(
        self,
        caminho: str,
        valor: Any,
    ) -> None:
        """
        Define um valor usando um caminho separado por pontos.

        Exemplo:
        dossie.definir(
            "identificacao.codigo_oem",
            "ABC123",
        )
        """

        if not caminho or not caminho.strip():
            raise ValueError(
                "O caminho não pode estar vazio."
            )

        partes = caminho.split(".")
        atual = self.dados

        for parte in partes[:-1]:
            if (
                parte not in atual
                or not isinstance(atual[parte], dict)
            ):
                atual[parte] = {}

            atual = atual[parte]

        atual[partes[-1]] = valor

    def obter(
        self,
        caminho: str,
        padrao: Any = None,
    ) -> Any:
        """
        Obtém um valor usando um caminho separado por pontos.
        """

        if not caminho or not caminho.strip():
            return padrao

        partes = caminho.split(".")
        atual: Any = self.dados

        for parte in partes:
            if not isinstance(atual, dict):
                return padrao

            if parte not in atual:
                return padrao

            atual = atual[parte]

        return atual

    def adicionar(
        self,
        caminho: str,
        valor: Any,
    ) -> None:
        """
        Adiciona um item a uma lista existente no dossiê.
        """

        lista = self.obter(caminho)

        if lista is None:
            self.definir(caminho, [])
            lista = self.obter(caminho)

        if not isinstance(lista, list):
            raise TypeError(
                f"O caminho '{caminho}' não aponta para uma lista."
            )

        lista.append(valor)

    def adicionar_unico(
        self,
        caminho: str,
        valor: Any,
    ) -> None:
        """
        Adiciona um item apenas se ele ainda não existir na lista.
        """

        lista = self.obter(caminho)

        if lista is None:
            self.definir(caminho, [])
            lista = self.obter(caminho)

        if not isinstance(lista, list):
            raise TypeError(
                f"O caminho '{caminho}' não aponta para uma lista."
            )

        if valor not in lista:
            lista.append(valor)

    def adicionar_erro(
        self,
        mensagem: str,
        etapa: str | None = None,
    ) -> None:
        """
        Registra um erro ocorrido durante o processamento.
        """

        erro = {
            "mensagem": mensagem,
            "etapa": etapa,
            "registrado_em": datetime.now().isoformat(
                timespec="seconds"
            ),
        }

        self.adicionar(
            "processamento.erros",
            erro,
        )

    def adicionar_aviso(
        self,
        mensagem: str,
        etapa: str | None = None,
    ) -> None:
        """
        Registra um aviso que não impede o processamento.
        """

        aviso = {
            "mensagem": mensagem,
            "etapa": etapa,
            "registrado_em": datetime.now().isoformat(
                timespec="seconds"
            ),
        }

        self.adicionar(
            "processamento.avisos",
            aviso,
        )

    def finalizar(
        self,
        status: str = "CONCLUIDO",
    ) -> None:
        """
        Marca o processamento como finalizado.
        """

        self.definir(
            "processamento.finalizado_em",
            datetime.now().isoformat(
                timespec="seconds"
            ),
        )

        self.definir(
            "processamento.status",
            status,
        )

    def como_dict(self) -> dict[str, Any]:
        """
        Retorna uma cópia segura dos dados do dossiê.
        """

        return deepcopy(self.dados)

    def salvar_json(
        self,
        nome_arquivo: str = "dossie.json",
    ) -> Path:
        """
        Salva todos os dados do dossiê em JSON.
        """

        caminho = self.pasta_resultado / nome_arquivo

        caminho.write_text(
            json.dumps(
                self.dados,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return caminho

    def gerar_resumo(self) -> str:
        """
        Gera um resumo legível das principais informações.
        """

        identificacao = self.dados["identificacao"]
        validacao = self.dados["validacao_critica"]
        preco = self.dados["preco"]
        mercado_livre = self.dados["mercado_livre"]
        processamento = self.dados["processamento"]

        codigo_oem = (
            identificacao.get("codigo_oem")
            or "Não encontrado"
        )

        candidatos_oem = identificacao.get(
            "codigo_oem_candidatos",
            [],
        )

        confianca_oem = identificacao.get(
            "confianca_leitura_oem",
            "PENDENTE",
        )

        candidatos_formatados = (
            ", ".join(str(item) for item in candidatos_oem)
            if candidatos_oem
            else "Nenhum"
        )

        linhas = [
            "HERMES AUTOPARTS - RESUMO DA PEÇA",
            "=" * 60,
            "",
            "PROCESSAMENTO",
            "-" * 60,
            f"Processo: {processamento.get('nome')}",
            f"Status: {processamento.get('status')}",
            f"Iniciado em: {processamento.get('iniciado_em')}",
            f"Finalizado em: "
            f"{processamento.get('finalizado_em') or 'Pendente'}",
            "",
            "IDENTIFICAÇÃO",
            "-" * 60,
            (
                "Nome de mercado: "
                f"{identificacao.get('nome_mercado') or 'Não identificado'}"
            ),
            (
                "Nome técnico: "
                f"{identificacao.get('nome_tecnico') or 'Não identificado'}"
            ),
            (
                "Marca: "
                f"{identificacao.get('marca') or 'Não identificada'}"
            ),
            (
                "Fabricante: "
                f"{identificacao.get('fabricante') or 'Não identificado'}"
            ),
            f"Código OEM principal: {codigo_oem}",
            f"Candidatos de código OEM: {candidatos_formatados}",
            f"Confiança da leitura OEM: {confianca_oem}",
            (
                "Número de série: "
                f"{identificacao.get('numero_serie') or 'Não encontrado'}"
            ),
            (
                "Condição aparente: "
                f"{identificacao.get('condicao_aparente') or 'Não informada'}"
            ),
            "",
            "MERCADO LIVRE",
            "-" * 60,
            (
                "Título sugerido: "
                f"{mercado_livre.get('titulo_sugerido') or 'Não gerado'}"
            ),
            (
                "Categoria: "
                f"{mercado_livre.get('categoria_sugerida') or 'Não definida'}"
            ),
            (
                "Category ID: "
                f"{mercado_livre.get('category_id') or 'Não validado'}"
            ),
            (
                "Categoria validada: "
                f"{'Sim' if mercado_livre.get('categoria_validada') else 'Não'}"
            ),
            "",
            "PREÇO",
            "-" * 60,
            (
                "Preço mínimo: "
                f"{self._formatar_preco(preco.get('preco_minimo'))}"
            ),
            (
                "Preço mediano: "
                f"{self._formatar_preco(preco.get('preco_mediano'))}"
            ),
            (
                "Preço médio: "
                f"{self._formatar_preco(preco.get('preco_medio'))}"
            ),
            (
                "Preço máximo: "
                f"{self._formatar_preco(preco.get('preco_maximo'))}"
            ),
            (
                "Preço sugerido: "
                f"{self._formatar_preco(preco.get('preco_sugerido'))}"
            ),
            (
                "Desconto aplicado: "
                f"{preco.get('desconto_percentual') or 0}%"
            ),
            "",
            "VALIDAÇÃO",
            "-" * 60,
            (
                "Classificação: "
                f"{validacao.get('classificacao')}"
            ),
            (
                "Pontuação: "
                f"{validacao.get('pontuacao')}%"
            ),
            (
                "Liberado para revisão: "
                f"{'Sim' if validacao.get('liberado_para_revisao') else 'Não'}"
            ),
            "",
            (
                "Conclusão: "
                f"{validacao.get('conclusao_principal') or 'Pendente'}"
            ),
        ]

        avisos = processamento.get(
            "avisos",
            [],
        )

        erros = processamento.get(
            "erros",
            [],
        )

        if avisos:
            linhas.extend(
                [
                    "",
                    "AVISOS",
                    "-" * 60,
                ]
            )

            for aviso in avisos:
                mensagem = aviso.get(
                    "mensagem",
                    "Aviso sem mensagem",
                )

                etapa = aviso.get(
                    "etapa",
                )

                if etapa:
                    linhas.append(
                        f"- [{etapa}] {mensagem}"
                    )
                else:
                    linhas.append(
                        f"- {mensagem}"
                    )

        if erros:
            linhas.extend(
                [
                    "",
                    "ERROS",
                    "-" * 60,
                ]
            )

            for erro in erros:
                mensagem = erro.get(
                    "mensagem",
                    "Erro sem mensagem",
                )

                etapa = erro.get(
                    "etapa",
                )

                if etapa:
                    linhas.append(
                        f"- [{etapa}] {mensagem}"
                    )
                else:
                    linhas.append(
                        f"- {mensagem}"
                    )

        return "\n".join(linhas)

    def salvar_resumo(
        self,
        nome_arquivo: str = "resumo.txt",
    ) -> Path:
        """
        Salva o resumo legível em arquivo TXT.
        """

        caminho = self.pasta_resultado / nome_arquivo

        caminho.write_text(
            self.gerar_resumo(),
            encoding="utf-8",
        )

        return caminho

    @staticmethod
    def _formatar_preco(
        valor: Any,
    ) -> str:
        """
        Formata números como valores em reais.
        """

        if not isinstance(valor, (int, float)):
            return "Não calculado"

        texto = f"{valor:,.2f}"

        texto = texto.replace(",", "X")
        texto = texto.replace(".", ",")
        texto = texto.replace("X", ".")

        return f"R$ {texto}"