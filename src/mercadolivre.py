from __future__ import annotations

import json
import time
import unicodedata
from pathlib import Path
from typing import Any

import requests

from ml_token_manager import obter_token_valido

from dossier import DossiePeca
from logger import HermesLogger


TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")
API_BASE = "https://api.mercadolibre.com"


class MercadoLivreAnalyzer:
    def __init__(
        self,
        limite_resultados: int = 20,
        timeout: int = 30,
    ) -> None:
        self.limite_resultados = limite_resultados
        self.timeout = timeout
        self._dominios_catalogo_cache: dict[str, set[str]] = {}

    def _carregar_token(self) -> dict[str, Any]:
        if not TOKEN_PATH.exists():
            raise FileNotFoundError(
                f"Arquivo de token não encontrado: {TOKEN_PATH}"
            )

        dados = json.loads(
            TOKEN_PATH.read_text(encoding="utf-8")
        )

        access_token = dados.get("access_token")

        if not access_token:
            raise ValueError(
                "O arquivo ml_tokens.json não possui access_token."
            )

        return dados

    def _headers(
        self,
        token: str,
    ) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

    def _get(
        self,
        endpoint: str,
        token: str,
        params: dict[str, Any] | None = None,
    ) -> requests.Response:
        """GET idempotente com retry curto para falhas transitórias da API."""
        atrasos = (0, 2, 6)
        ultima_resposta: requests.Response | None = None
        ultimo_erro: Exception | None = None

        for indice, atraso in enumerate(atrasos, start=1):
            if atraso:
                time.sleep(atraso)
            try:
                resposta = requests.get(
                    f"{API_BASE}{endpoint}",
                    headers=self._headers(token),
                    params=params,
                    timeout=self.timeout,
                )
                ultima_resposta = resposta
                if resposta.status_code not in {429, 500, 502, 503, 504}:
                    return resposta
            except requests.RequestException as erro:
                ultimo_erro = erro

            if indice == len(atrasos):
                break

        if ultima_resposta is not None:
            return ultima_resposta
        if ultimo_erro is not None:
            raise ultimo_erro
        raise RuntimeError(f"Falha ao consultar {endpoint} sem resposta.")

    @staticmethod
    def _texto_indica_moto(valor: object) -> bool:
        texto = str(valor or "").strip().lower()

        termos = (
            "motocicleta",
            "motocicletas",
            "motos",
            "moto peças",
            "peças para motos",
            "peças de motos",
            "motorcycle",
            "motorcycles",
        )

        return any(termo in texto for termo in termos)

    @staticmethod
    def _texto_indica_veiculo_inteiro(valor: object) -> bool:
        texto = str(valor or "").strip().lower()
        return any(
            termo in texto
            for termo in (
                "cars_and_vans",
                "cars and vans",
                "carros e caminhonetes",
                "carros e camionetas",
            )
        )

    @staticmethod
    def _texto_indica_linha_pesada(valor: object) -> bool:
        texto = str(valor or "").strip().lower()
        return any(
            termo in texto
            for termo in (
                "linha pesada",
                "caminhão",
                "caminhao",
                "caminhões",
                "caminhoes",
                "ônibus",
                "onibus",
                "truck",
                "trucks",
                "heavy duty",
            )
        )

    @staticmethod
    def _normalizar_texto(valor: object) -> str:
        texto = str(valor or "").strip().lower()
        texto = unicodedata.normalize("NFKD", texto)
        texto = "".join(
            caractere
            for caractere in texto
            if not unicodedata.combining(caractere)
        )
        return " ".join(texto.split())

    @classmethod
    def _familias_semanticas(cls, texto: object) -> set[str]:
        """Extrai famílias fortes de peça para evitar categoria estruturalmente
        automotiva, porém semanticamente incompatível (ex.: módulo -> câmbio).

        A checagem é deliberadamente conservadora: se o texto não trouxer uma
        família forte, ela não bloqueia a categoria.
        """
        valor = cls._normalizar_texto(texto)
        familias: set[str] = set()

        grupos = {
            "modulo_eletronico": (
                "modulo eletronico",
                "modulo de controle",
                "central eletronica",
                "unidade de controle",
                " ecu ",
                " ecm ",
            ),
            "cambio_transmissao": (
                "caixa de cambio",
                "caixa de marcha",
                "caixa de marchas",
                "cambio",
                "transmissao",
                "gearbox",
            ),
            "ar_condicionado": (
                "ar condicionado",
                "climatizacao",
                "comando do ar",
                "comando de ar",
            ),
            "fechadura_trava": (
                "fechadura",
                "trava eletrica",
                "trava da tampa",
            ),
            "radio_multimidia": (
                "radio automotivo",
                "central multimidia",
                "multimidia",
            ),
            "painel_instrumentos": (
                "painel de instrumentos",
                "quadro de instrumentos",
                "velocimetro",
                "cluster",
            ),
        }

        cercado = f" {valor} "
        for familia, termos in grupos.items():
            if any(termo in cercado for termo in termos):
                familias.add(familia)

        return familias

    @classmethod
    def _categoria_semanticamente_compativel(
        cls,
        contexto_identificacao: object,
        categoria: dict[str, Any],
    ) -> bool:
        """Rejeita somente contradições semânticas fortes.

        Não usa `categoria_sugerida` do próprio pipeline como evidência, porque
        ela pode ser justamente a previsão errada que estamos validando.
        """
        familias_origem = cls._familias_semanticas(contexto_identificacao)
        if not familias_origem:
            return True

        texto_categoria = " ".join(
            str(categoria.get(chave) or "")
            for chave in ("category_name", "domain_name", "domain_id")
        )
        familias_destino = cls._familias_semanticas(texto_categoria)
        if not familias_destino:
            return True

        return bool(familias_origem & familias_destino)

    @classmethod
    def _caminho_eh_autopeca(cls, dados_categoria: dict[str, Any]) -> bool:
        """
        Aceita somente categorias cuja árvore do Mercado Livre esteja
        claramente dentro de autopeças/acessórios para veículos.

        Isso impede que nomes ambíguos (ex.: rack, painel, coluna, moldura)
        sejam classificados como móveis, eletrônicos ou outros produtos.
        """
        caminho = dados_categoria.get("path_from_root") or []
        nomes = [
            str(item.get("name") or "")
            for item in caminho
            if isinstance(item, dict)
        ]
        
        # If no path_from_root, check category_name and domain_name
        if not caminho:
            cat_name = str(dados_categoria.get("category_name") or "")
            domain_name = str(dados_categoria.get("domain_name") or "")
            domain_id = str(dados_categoria.get("domain_id") or "")
            if cat_name:
                nomes.append(cat_name)
            if domain_name:
                nomes.append(domain_name)
            if domain_id:
                nomes.append(domain_id)
        else:
            nomes.append(str(dados_categoria.get("name") or ""))
        
        texto = " | ".join(cls._normalizar_texto(nome) for nome in nomes)

        sinais_autopeca = (
            "acessorios para veiculos",
            "pecas de carros e caminhonetes",
            "pecas para carros e caminhonetes",
            "autopecas",
        )

        return any(sinal in texto for sinal in sinais_autopeca)

    def _buscar_dominios_catalogo(
        self,
        tipo: str,
        token: str,
    ) -> set[str]:
        """Consulta e guarda em cache os domínios de catálogo obrigatório."""
        tipo = str(tipo or "").strip().lower()
        if tipo not in {"catalog_required", "catalog_only"}:
            return set()

        if tipo in self._dominios_catalogo_cache:
            return self._dominios_catalogo_cache[tipo]

        resposta = self._get(
            f"/catalog/dumps/domains/MLB/{tipo}",
            token,
        )

        if resposta.status_code != 200:
            # Modo SEM CATÁLOGO é fail-safe: sem validação, não escolhe categoria.
            raise RuntimeError(
                "Não foi possível validar os domínios de catálogo do "
                f"Mercado Livre ({tipo}). HTTP {resposta.status_code}: "
                f"{resposta.text[:300]}"
            )

        dados = resposta.json()
        dominios_brutos = dados.get("domains", []) if isinstance(dados, dict) else []
        dominios = {
            str(item.get("id") or "").strip()
            for item in dominios_brutos
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        }
        self._dominios_catalogo_cache[tipo] = dominios
        return dominios

    def _categoria_exige_catalogo(
        self,
        token: str,
        dados_categoria: dict[str, Any],
    ) -> bool:
        settings = dados_categoria.get("settings") or {}
        if not isinstance(settings, dict):
            settings = {}

        catalog_domain = str(settings.get("catalog_domain") or "").strip()
        if not catalog_domain:
            return False

        required = self._buscar_dominios_catalogo("catalog_required", token)
        only = self._buscar_dominios_catalogo("catalog_only", token)
        return catalog_domain in required or catalog_domain in only

    def _categoria_eh_de_moto(
        self,
        token: str,
        categoria: dict[str, Any],
    ) -> bool:
        textos = [
            categoria.get("category_name"),
            categoria.get("domain_name"),
            categoria.get("domain_id"),
        ]

        if any(self._texto_indica_moto(texto) for texto in textos):
            return True

        # O sistema vende autopeças, não veículos completos.
        # Evita que uma consulta por marca/modelo caia no domínio de
        # anúncios de carros e caminhonetes.
        if any(
            self._texto_indica_veiculo_inteiro(texto)
            for texto in textos
        ):
            return True

        category_id = str(
            categoria.get("category_id") or ""
        ).strip()

        if not category_id:
            return False

        resposta = self._get(
            f"/categories/{category_id}",
            token,
        )

        if resposta.status_code != 200:
            # Se não foi possível validar, não classifica como moto apenas
            # por ausência de resposta. A proteção final também existe
            # no publicador.
            return False

        dados = resposta.json()
        caminho = dados.get("path_from_root") or []

        nomes = [
            str(item.get("name") or "")
            for item in caminho
            if isinstance(item, dict)
        ]

        nome_categoria = str(dados.get("name") or "")
        textos.extend(nomes)
        textos.append(nome_categoria)

        # Depois de consultar a árvore da categoria, NÃO podemos usar
        # "carros e caminhonetes" como sinal de veículo inteiro: essa frase
        # faz parte justamente da árvore correta de autopeças
        # ("Peças de Carros e Caminhonetes"). Aqui a árvore só é rejeitada
        # se indicar moto ou linha pesada. A checagem de veículo completo
        # já foi feita acima nos campos do candidato/domain_discovery.
        return any(
            self._texto_indica_moto(texto)
            or self._texto_indica_linha_pesada(texto)
            for texto in textos
        )

    @staticmethod
    def _nome_vehicle_type_eh_carro(valor: object) -> bool:
        nome = str(valor or "").strip().lower()
        return any(
            termo in nome
            for termo in (
                "carro",
                "caminhonete",
                "camioneta",
                "automóvel",
                "automovel",
            )
        ) and not any(
            termo in nome
            for termo in (
                "moto",
                "motocicleta",
                "linha pesada",
                "caminhão",
                "caminhao",
                "ônibus",
                "onibus",
            )
        )

    def _categoria_permitida_carro(
        self,
        token: str,
        categoria: dict[str, Any],
    ) -> bool:
        if self._categoria_eh_de_moto(token, categoria):
            return False

        category_id = str(
            categoria.get("category_id") or ""
        ).strip()

        if not category_id:
            return False

        # Validação estrutural obrigatória: a categoria precisa pertencer
        # realmente à árvore de autopeças. Não basta o nome sugerido pelo
        # domain_discovery, pois termos como "rack", "painel" e "coluna"
        # também existem fora do setor automotivo.
        resposta_categoria = self._get(
            f"/categories/{category_id}",
            token,
        )

        if resposta_categoria.status_code != 200:
            return False

        dados_categoria = resposta_categoria.json()
        if not isinstance(dados_categoria, dict):
            return False

        if not self._caminho_eh_autopeca(dados_categoria):
            return False

        # REGRA ABSOLUTA: o usuário não quer anúncios no Catálogo do ML.
        # Portanto, categorias em domínios catalog_required/catalog_only
        # são descartadas já na descoberta e o sistema tenta outro candidato.
        try:
            if self._categoria_exige_catalogo(token, dados_categoria):
                return False
        except RuntimeError:
            # Sem conseguir validar catálogo, falha de forma segura.
            return False

        # Validação de VEHICLE_TYPE: se o atributo for fixo/obrigatório,
        # precisa oferecer Carro/Caminhonete (ou equivalente).
        resposta = self._get(
            f"/categories/{category_id}/attributes",
            token,
        )

        if resposta.status_code != 200:
            return False

        atributos = resposta.json()
        if not isinstance(atributos, list):
            return False

        item_condition = next(
            (
                atributo
                for atributo in atributos
                if isinstance(atributo, dict)
                and str(atributo.get("id") or "").strip()
                == "ITEM_CONDITION"
            ),
            None,
        )

        if isinstance(item_condition, dict):
            tags_condicao = item_condition.get("tags") or {}
            valores_condicao = item_condition.get("values") or []
            nomes_condicao = [
                self._normalizar_texto(valor.get("name"))
                for valor in valores_condicao
                if isinstance(valor, dict)
            ]
            oferece_usado = any(
                nome in {"usado", "used"}
                for nome in nomes_condicao
            )
            if (
                (bool(tags_condicao.get("required")) or bool(tags_condicao.get("fixed")))
                and valores_condicao
                and not oferece_usado
            ):
                return False

        vehicle_type = next(
            (
                atributo
                for atributo in atributos
                if isinstance(atributo, dict)
                and str(atributo.get("id") or "").strip()
                == "VEHICLE_TYPE"
            ),
            None,
        )

        if not vehicle_type:
            return True

        tags = vehicle_type.get("tags") or {}
        valores = vehicle_type.get("values") or []
        nomes = [
            str(valor.get("name") or "").strip()
            for valor in valores
            if isinstance(valor, dict)
        ]

        if any(self._nome_vehicle_type_eh_carro(nome) for nome in nomes):
            return True

        if bool(tags.get("required")) or bool(tags.get("fixed")):
            return False

        return True

    def _validar_usuario(
        self,
        token: str,
    ) -> dict[str, Any]:
        resposta = self._get(
            "/users/me",
            token,
        )

        if resposta.status_code != 200:
            raise RuntimeError(
                "Falha ao validar usuário do Mercado Livre. "
                f"HTTP {resposta.status_code}: {resposta.text[:300]}"
            )

        return resposta.json()

    def _prever_categoria(
        self,
        token: str,
        consultas: list[str],
        contexto_identificacao: str = "",
    ) -> dict[str, Any] | None:
        """
        Consulta o preditor oficial do Mercado Livre com várias versões
        do título. O endpoint recomenda títulos naturais; acrescentar
        palavras genéricas como "carro automóvel caminhonete" em toda
        consulta pode desviar a previsão para categorias de veículos.
        """
        consultas_unicas: list[str] = []

        for consulta in consultas:
            texto = " ".join(str(consulta or "").split()).strip()
            if texto and texto.casefold() not in {
                item.casefold() for item in consultas_unicas
            }:
                consultas_unicas.append(texto)

        for consulta in consultas_unicas:
            resposta = self._get(
                "/sites/MLB/domain_discovery/search",
                token,
                params={
                    "q": consulta,
                    "limit": 8,
                },
            )

            if resposta.status_code != 200:
                continue

            dados = resposta.json()

            if not isinstance(dados, list) or not dados:
                continue

            permitidas = [
                categoria
                for categoria in dados
                if isinstance(categoria, dict)
                and self._categoria_permitida_carro(
                    token,
                    categoria,
                )
                and self._categoria_semanticamente_compativel(
                    contexto_identificacao,
                    categoria,
                )
            ]

            if permitidas:
                return permitidas[0]

        return None

    def _categoria_de_anuncios_proprios(
        self,
        token: str,
        anuncios: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Usa anúncios próprios semelhantes apenas como fallback seguro."""
        contagem: dict[str, int] = {}

        for anuncio in anuncios:
            category_id = str(
                anuncio.get("categoria_id")
                or anuncio.get("category_id")
                or ""
            ).strip()

            if not category_id:
                continue

            candidato = {"category_id": category_id}
            if not self._categoria_permitida_carro(token, candidato):
                continue

            contagem[category_id] = contagem.get(category_id, 0) + 1

        if not contagem:
            return None

        ordenadas = sorted(
            contagem.items(),
            key=lambda item: (-item[1], item[0]),
        )

        # Em empate não adivinha categoria.
        if len(ordenadas) > 1 and ordenadas[0][1] == ordenadas[1][1]:
            return None

        category_id = ordenadas[0][0]
        resposta = self._get(
            f"/categories/{category_id}",
            token,
        )

        nome = ""
        if resposta.status_code == 200:
            dados = resposta.json()
            nome = str(dados.get("name") or "")

        return {
            "category_id": category_id,
            "category_name": nome,
            "domain_id": None,
            "domain_name": None,
        }

    def _listar_ids_anuncios(
        self,
        token: str,
        user_id: int,
    ) -> list[str]:
        resposta = self._get(
            f"/users/{user_id}/items/search",
            token,
            params={
                "limit": 50,
                "offset": 0,
            },
        )

        if resposta.status_code != 200:
            return []

        dados = resposta.json()

        resultados = dados.get(
            "results",
            [],
        )

        if not isinstance(resultados, list):
            return []

        return resultados[: self.limite_resultados]

    def _buscar_detalhes_anuncios(
        self,
        token: str,
        ids: list[str],
    ) -> list[dict[str, Any]]:
        if not ids:
            return []

        resposta = self._get(
            "/items",
            token,
            params={
                "ids": ",".join(ids),
            },
        )

        if resposta.status_code != 200:
            return []

        dados = resposta.json()

        resultados: list[dict[str, Any]] = []

        for item in dados:
            if not isinstance(item, dict):
                continue

            body = item.get("body")

            if not isinstance(body, dict):
                continue

            resultados.append(body)

        return resultados

    def _filtrar_anuncios_relevantes(
        self,
        anuncios: list[dict[str, Any]],
        codigo_oem: str,
        nome_mercado: str,
    ) -> list[dict[str, Any]]:
        codigo_normalizado = self._normalizar_texto(
            codigo_oem
        )

        termos_nome = [
            termo
            for termo in self._normalizar_texto(
                nome_mercado
            ).split()
            if len(termo) >= 4
        ]

        relevantes: list[dict[str, Any]] = []

        for anuncio in anuncios:
            titulo = self._normalizar_texto(
                anuncio.get("title")
            )

            contem_codigo = (
                codigo_normalizado
                and codigo_normalizado in titulo
            )

            quantidade_termos = sum(
                1
                for termo in termos_nome
                if termo in titulo
            )

            contem_nome = (
                quantidade_termos >= 2
            )

            if contem_codigo or contem_nome:
                relevantes.append(
                    {
                        "id": anuncio.get("id"),
                        "titulo": anuncio.get("title"),
                        "preco": anuncio.get("price"),
                        "moeda": anuncio.get("currency_id"),
                        "condicao": anuncio.get("condition"),
                        "status": anuncio.get("status"),
                        "categoria_id": anuncio.get("category_id"),
                        "permalink": anuncio.get("permalink"),
                        "fonte": "mercado_livre_anuncios_proprios",
                    }
                )

        return relevantes

    def pesquisar(
        self,
        dossie: DossiePeca,
        logger: HermesLogger,
    ) -> list[dict[str, Any]]:
        logger.etapa(
            "Mercado Livre"
        )

        codigo_oem = dossie.obter(
            "identificacao.codigo_oem",
            "",
        )

        nome_mercado = dossie.obter(
            "identificacao.nome_mercado",
            "",
        )

        nome_tecnico = dossie.obter(
            "identificacao.nome_tecnico",
            "",
        )
        marca = dossie.obter(
            "identificacao.marca",
            "",
        )
        categoria_hint = dossie.obter(
            "mercado_livre.categoria_sugerida",
            "",
        )
        fabricante = dossie.obter(
            "identificacao.fabricante",
            "",
        )

        # A validação semântica usa apenas a identificação da peça.
        # Não usa categoria_sugerida, pois ela pode ser a própria previsão errada.
        contexto_identificacao = " ".join(
            str(parte or "")
            for parte in (nome_mercado, nome_tecnico)
            if str(parte or "").strip()
        )

        consultas_categoria = [
            " ".join(
                parte
                for parte in [nome_mercado, codigo_oem]
                if parte
            ),
            " ".join(
                parte
                for parte in [nome_mercado, marca]
                if parte
            ),
            str(nome_mercado or ""),
            str(nome_tecnico or ""),
            " ".join(
                parte
                for parte in [categoria_hint, nome_mercado]
                if parte
            ),
            " ".join(
                parte
                for parte in [nome_mercado, "peça automotiva"]
                if parte
            ),
            " ".join(
                parte
                for parte in [nome_mercado, marca, codigo_oem]
                if parte
            ),
            " ".join(
                parte
                for parte in [nome_tecnico, fabricante]
                if parte
            ),
            " ".join(
                parte
                for parte in [categoria_hint, marca]
                if parte
            ),
        ]

        consultas_categoria = [
            " ".join(item.split()).strip()
            for item in consultas_categoria
            if str(item or "").strip()
        ]

        logger.escrever(
            "Consultas para categoria Mercado Livre: "
            f"{consultas_categoria}"
        )

        try:
            token = obter_token_valido(
                renovar_se_necessario=True,
                timeout=self.timeout,
            )

            usuario = self._validar_usuario(
                token
            )

            user_id = usuario.get("id")

            dossie.definir(
                "mercado_livre.autenticado",
                True,
            )

            dossie.definir(
                "mercado_livre.user_id",
                user_id,
            )

            logger.escrever(
                f"Usuário autenticado: {user_id}"
            )

            categoria_existente = str(
                dossie.obter("mercado_livre.category_id", "") or ""
            ).strip()
            categoria_ja_validada = bool(
                dossie.obter("mercado_livre.categoria_validada", False)
            )

            if categoria_existente and categoria_ja_validada:
                nome_categoria_existente = dossie.obter(
                    "mercado_livre.categoria_sugerida",
                    "",
                )
                resposta_categoria_existente = self._get(
                    f"/categories/{categoria_existente}",
                    token,
                )
                if resposta_categoria_existente.status_code == 200:
                    nome_categoria_existente = (
                        resposta_categoria_existente.json().get("name")
                        or nome_categoria_existente
                    )

                candidato_existente = {
                    "category_id": categoria_existente,
                    "category_name": nome_categoria_existente,
                    "domain_id": dossie.obter(
                        "mercado_livre.domain_id",
                        None,
                    ),
                    "domain_name": dossie.obter(
                        "mercado_livre.domain_name",
                        None,
                    ),
                }

                # Categoria manual validada: para overrides manuais, sempre aceita a categoria escolhida
                # (confiamos na escolha do usuário e pulamos verificações estritas de catálogo/caminho)
                categoria = candidato_existente
                logger.escrever(
                    "Categoria manual validada; mantendo "
                    f"{categoria_existente}."
                )
            else:
                categoria = self._prever_categoria(
                    token=token,
                    consultas=consultas_categoria,
                    contexto_identificacao=contexto_identificacao,
                )

            if categoria:
                dossie.definir(
                    "mercado_livre.domain_id",
                    categoria.get("domain_id"),
                )

                dossie.definir(
                    "mercado_livre.domain_name",
                    categoria.get("domain_name"),
                )

                dossie.definir(
                    "mercado_livre.category_id",
                    categoria.get("category_id"),
                )

                dossie.definir(
                    "mercado_livre.categoria_sugerida",
                    categoria.get("category_name"),
                )

                dossie.definir(
                    "mercado_livre.categoria_validada",
                    bool(
                        categoria.get("category_id")
                    ),
                )

                logger.escrever(
                    "Categoria identificada: "
                    f"{categoria.get('category_name')} "
                    f"({categoria.get('category_id')})"
                )

            ids = self._listar_ids_anuncios(
                token=token,
                user_id=user_id,
            )

            detalhes = self._buscar_detalhes_anuncios(
                token=token,
                ids=ids,
            )

            relevantes = self._filtrar_anuncios_relevantes(
                anuncios=detalhes,
                codigo_oem=codigo_oem,
                nome_mercado=nome_mercado,
            )

            if not dossie.obter("mercado_livre.category_id") and relevantes:
                categoria_fallback = self._categoria_de_anuncios_proprios(
                    token=token,
                    anuncios=relevantes,
                )
                if (
                    categoria_fallback
                    and self._categoria_semanticamente_compativel(
                        contexto_identificacao,
                        categoria_fallback,
                    )
                ):
                    dossie.definir(
                        "mercado_livre.category_id",
                        categoria_fallback.get("category_id"),
                    )
                    dossie.definir(
                        "mercado_livre.categoria_sugerida",
                        categoria_fallback.get("category_name"),
                    )
                    dossie.definir(
                        "mercado_livre.categoria_validada",
                        True,
                    )
                    logger.escrever(
                        "Categoria recuperada de anúncio próprio semelhante: "
                        f"{categoria_fallback.get('category_name') or ''} "
                        f"({categoria_fallback.get('category_id')})."
                    )

            if not dossie.obter("mercado_livre.category_id"):
                dossie.adicionar_aviso(
                    mensagem=(
                        "Não foi possível determinar uma categoria "
                        "segura do Mercado Livre."
                    ),
                    etapa="mercado_livre",
                )

            dossie.definir(
                "mercado_livre.anuncios_proprios_consultados",
                len(detalhes),
            )

            dossie.definir(
                "mercado_livre.anuncios_encontrados",
                relevantes,
            )

            dossie.definir(
                "mercado_livre.anuncios_validos",
                relevantes,
            )

            dossie.definir(
                "mercado_livre.anuncios_descartados",
                [],
            )

            if relevantes:
                logger.escrever(
                    f"Anúncios próprios relevantes encontrados: "
                    f"{len(relevantes)}"
                )
            else:
                logger.escrever(
                    "Nenhum anúncio próprio semelhante foi encontrado."
                )

                dossie.adicionar_aviso(
                    mensagem=(
                        "A API autenticada permitiu consultar "
                        "os anúncios próprios, mas não foram encontrados "
                        "itens semelhantes suficientes para precificação."
                    ),
                    etapa="mercado_livre",
                )

            dossie.adicionar_aviso(
                mensagem=(
                    "O endpoint público de busca geral do Mercado Livre "
                    "retorna 403 para esta aplicação. A análise usa "
                    "categoria autenticada e anúncios próprios como apoio."
                ),
                etapa="mercado_livre",
            )

            return relevantes

        except Exception as erro:
            mensagem = (
                "Falha na integração autenticada do Mercado Livre: "
                f"{type(erro).__name__}: {erro}"
            )

            logger.escrever(
                mensagem
            )

            dossie.definir(
                "mercado_livre.autenticado",
                False,
            )

            dossie.adicionar_aviso(
                mensagem=mensagem,
                etapa="mercado_livre",
            )

            return []