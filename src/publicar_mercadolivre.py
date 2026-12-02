from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

import requests

from ml_token_manager import obter_token_valido
from seguranca_preco import exige_revisao
from preco_generico import preparar_documento, configurar_payload_pausado
from execucao_autorizada import validar_execucao_autorizada


TOKEN_PATH = Path(r"C:\Users\ldavi\ml_tokens.json")
API_BASE = "https://api.mercadolibre.com"

# Preço de proteção usado SOMENTE durante a janela de criação de um rascunho
# que precisa terminar pausado. Depois que o status paused é confirmado, o
# preço original (se existir) é restaurado enquanto o item continua pausado.
PRECO_GUARDIA_PAUSA = 9999.90


class PublicadorMercadoLivre:
    def __init__(self, timeout: int = 60) -> None:
        self.timeout = timeout
        self._dominios_catalogo_cache: dict[str, set[str]] = {}

    def carregar_token(self) -> str:
        if not TOKEN_PATH.exists():
            raise FileNotFoundError(
                f"Arquivo de token não encontrado: {TOKEN_PATH}"
            )

        dados = json.loads(
            TOKEN_PATH.read_text(encoding="utf-8")
        )

        token = dados.get("access_token")

        if not token:
            raise ValueError(
                "O arquivo ml_tokens.json não possui access_token."
            )

        return token

    @staticmethod
    def headers(token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

    def upload_imagem(
        self,
        caminho_imagem: Path,
        token: str,
    ) -> str:
        if not caminho_imagem.is_file():
            raise FileNotFoundError(
                f"Imagem não encontrada: {caminho_imagem}"
            )

        with caminho_imagem.open("rb") as arquivo:
            resposta = requests.post(
                f"{API_BASE}/pictures/items/upload",
                headers=self.headers(token),
                files={
                    "file": (
                        caminho_imagem.name,
                        arquivo,
                    )
                },
                timeout=self.timeout,
            )

        if resposta.status_code not in (200, 201):
            raise RuntimeError(
                "Falha ao enviar imagem. "
                f"HTTP {resposta.status_code}: "
                f"{resposta.text[:500]}"
            )

        dados = resposta.json()
        picture_id = dados.get("id")

        if not picture_id:
            raise RuntimeError(
                "O Mercado Livre não retornou o ID da imagem."
            )

        return picture_id

    def preparar_imagem_fundo_branco(
        self,
        caminho_origem: Path,
        pasta_temporaria: Path,
        indice: int,
    ) -> Path:
        """
        Remove o fundo da foto real da peça e cria uma cópia temporária
        em JPG com fundo branco. A imagem original nunca é alterada.
        """
        try:
            from PIL import Image, ImageOps
            from rembg import remove
        except ImportError as exc:
            raise RuntimeError(
                "As bibliotecas de tratamento de imagem não estão instaladas. "
                "Execute: python -m pip install rembg pillow onnxruntime"
            ) from exc

        if not caminho_origem.is_file():
            raise FileNotFoundError(
                f"Imagem original não encontrada: {caminho_origem}"
            )

        try:
            with Image.open(caminho_origem) as imagem_aberta:
                imagem = ImageOps.exif_transpose(imagem_aberta).convert("RGBA")
                recortada = remove(imagem)

                if not isinstance(recortada, Image.Image):
                    raise RuntimeError(
                        "O removedor de fundo não retornou uma imagem válida."
                    )

                recortada = recortada.convert("RGBA")

                fundo = Image.new(
                    "RGBA",
                    recortada.size,
                    (255, 255, 255, 255),
                )
                fundo.alpha_composite(recortada)

                resultado = fundo.convert("RGB")

                destino = (
                    pasta_temporaria
                    / f"ml_fundo_branco_{indice:02d}.jpg"
                )

                resultado.save(
                    destino,
                    format="JPEG",
                    quality=95,
                    optimize=True,
                )

                return destino

        except Exception as exc:
            raise RuntimeError(
                "Falha ao preparar imagem com fundo branco "
                f"({caminho_origem.name}): {type(exc).__name__}: {exc}"
            ) from exc

    def buscar_atributos_categoria(
        self,
        category_id: str,
        token: str,
    ) -> list[dict[str, Any]]:
        resposta = requests.get(
            f"{API_BASE}/categories/{category_id}/attributes",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        if resposta.status_code != 200:
            raise RuntimeError(
                "Falha ao consultar atributos da categoria. "
                f"HTTP {resposta.status_code}: "
                f"{resposta.text[:500]}"
            )

        dados = resposta.json()

        if not isinstance(dados, list):
            return []

        return dados

    def _buscar_dominios_catalogo(
        self,
        tipo: str,
        token: str,
    ) -> set[str]:
        """
        Carrega a lista oficial de domínios em que o Mercado Livre exige
        catálogo. Em modo SEM CATÁLOGO, falhamos de forma segura se não for
        possível validar essa lista.
        """
        tipo = str(tipo or "").strip().lower()

        if tipo not in {"catalog_required", "catalog_only"}:
            raise ValueError(f"Tipo de domínio de catálogo inválido: {tipo}")

        if tipo in self._dominios_catalogo_cache:
            return self._dominios_catalogo_cache[tipo]

        resposta = requests.get(
            f"{API_BASE}/catalog/dumps/domains/MLB/{tipo}",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        if resposta.status_code != 200:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: não foi possível "
                f"consultar a lista oficial {tipo}. "
                f"HTTP {resposta.status_code}: {resposta.text[:500]}"
            )

        dados = resposta.json()
        dominios_brutos = (
            dados.get("domains", [])
            if isinstance(dados, dict)
            else []
        )

        if not isinstance(dominios_brutos, list):
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: a resposta da lista "
                f"{tipo} veio em formato inesperado."
            )

        dominios = {
            str(item.get("id") or "").strip()
            for item in dominios_brutos
            if isinstance(item, dict)
            and str(item.get("id") or "").strip()
        }

        self._dominios_catalogo_cache[tipo] = dominios
        return dominios

    def validar_categoria_sem_catalogo(
        self,
        category_id: str,
        token: str,
    ) -> dict[str, Any]:
        """
        REGRA ABSOLUTA DO NEGÓCIO: não publicar no Catálogo do Mercado Livre.

        Antes de tratar/enviar imagens, consulta a categoria e bloqueia
        domínios catalog_required ou catalog_only.
        """
        category_id = str(category_id or "").strip()

        if not category_id:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: category_id ausente."
            )

        resposta = requests.get(
            f"{API_BASE}/categories/{category_id}",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        if resposta.status_code != 200:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: não foi possível "
                f"validar a categoria {category_id}. "
                f"HTTP {resposta.status_code}: {resposta.text[:500]}"
            )

        categoria = resposta.json()
        settings = (
            categoria.get("settings") or {}
            if isinstance(categoria, dict)
            else {}
        )

        catalog_domain = str(
            settings.get("catalog_domain") or ""
        ).strip()

        resultado = {
            "category_id": category_id,
            "catalog_domain": catalog_domain or None,
            "catalog_required": False,
            "catalog_only": False,
            "sem_catalogo_aprovado": True,
        }

        if not catalog_domain:
            return resultado

        dominios_required = self._buscar_dominios_catalogo(
            "catalog_required",
            token,
        )
        dominios_only = self._buscar_dominios_catalogo(
            "catalog_only",
            token,
        )

        em_required = catalog_domain in dominios_required
        em_only = catalog_domain in dominios_only

        resultado["catalog_required"] = em_required
        resultado["catalog_only"] = em_only
        resultado["sem_catalogo_aprovado"] = not (
            em_required or em_only
        )

        if em_only:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: a categoria "
                f"{category_id} pertence ao domínio {catalog_domain}, "
                "que o Mercado Livre marca como catalog_only. "
                "Este sistema não publica anúncios de catálogo."
            )

        if em_required:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA SEM CATÁLOGO: a categoria "
                f"{category_id} pertence ao domínio {catalog_domain}, "
                "que o Mercado Livre marca como catalog_required. "
                "Este sistema não publica anúncios que possam ser "
                "obrigados a entrar no catálogo."
            )

        return resultado

    @staticmethod
    def encontrar_valor_atributo(
        atributos_categoria: list[dict[str, Any]],
        attribute_id: str,
        texto_procurado: str,
    ) -> dict[str, str] | None:
        texto_procurado = texto_procurado.strip().lower()

        for atributo in atributos_categoria:
            if atributo.get("id") != attribute_id:
                continue

            valores = atributo.get("values", [])

            for valor in valores:
                nome = str(valor.get("name", "")).strip()

                if nome.lower() == texto_procurado:
                    return {
                        "id": valor.get("id"),
                        "name": nome,
                    }

        return None

    @staticmethod
    def _normalizar_texto_seguro(valor: Any) -> str:
        texto = str(valor or "").strip().lower()
        texto = unicodedata.normalize("NFKD", texto)
        texto = "".join(
            caractere
            for caractere in texto
            if not unicodedata.combining(caractere)
        )
        return " ".join(texto.split())

    @classmethod
    def _valor_confirmado(cls, valor: Any) -> str | None:
        """Aceita somente texto útil; rejeita placeholders usados pela IA."""
        texto = str(valor or "").strip()
        if not texto:
            return None

        normalizado = cls._normalizar_texto_seguro(texto)
        placeholders_exatos = {
            "n/a",
            "na",
            "nd",
            "n.d.",
            "desconhecido",
            "desconhecida",
            "unknown",
            "generico",
            "generica",
            "generic",
        }
        sinais_placeholder = (
            "nao identific",
            "nao fornec",
            "nao informado",
            "nao informada",
            "sem informacao",
            "sem marca",
            "inconclusiv",
            "not identified",
            "not provided",
        )

        if normalizado in placeholders_exatos:
            return None
        if any(sinal in normalizado for sinal in sinais_placeholder):
            return None

        return texto

    @classmethod
    def _extrair_marca_segura(cls, anuncio: dict[str, Any]) -> str | None:
        identificacao = anuncio.get("identificacao", {})
        dados_anuncio = anuncio.get("anuncio", {})
        produto = anuncio.get("produto", {})

        for fonte in (identificacao, dados_anuncio, produto, anuncio):
            if not isinstance(fonte, dict):
                continue
            for chave in (
                "marca",
                "brand",
            ):
                candidato = cls._valor_confirmado(fonte.get(chave))
                if candidato:
                    return candidato
        return None

    @classmethod
    def _extrair_codigo_oem_seguro(cls, anuncio: dict[str, Any]) -> str | None:
        identificacao = anuncio.get("identificacao", {})
        dados_anuncio = anuncio.get("anuncio", {})
        produto = anuncio.get("produto", {})

        status_oem = ""
        confianca_visual = ""
        if isinstance(identificacao, dict):
            status_oem = cls._normalizar_texto_seguro(
                identificacao.get("codigo_oem_status")
            )
            confianca_visual = cls._normalizar_texto_seguro(
                identificacao.get("confianca_leitura_oem")
            )

        for fonte in (identificacao, dados_anuncio, produto, anuncio):
            if not isinstance(fonte, dict):
                continue
            for chave in ("codigo_oem", "oem"):
                candidato = cls._valor_confirmado(fonte.get(chave))
                if not candidato:
                    continue

                # Se o pipeline registrou explicitamente que o código é
                # apenas PROVÁVEL, ele não é usado para preencher um campo
                # obrigatório. Uma leitura visual ALTA ou status CONFIRMADO
                # é considerada evidência suficiente. Em arquivos antigos,
                # sem status, preservamos o comportamento já validado.
                if status_oem in {"provavel", "probable"} and confianca_visual not in {
                    "alta",
                    "high",
                }:
                    continue
                if status_oem and status_oem not in {
                    "confirmado",
                    "confirmed",
                    "provavel",
                    "probable",
                } and confianca_visual not in {"alta", "high"}:
                    continue
                return candidato

        # Só usa candidato visual quando existe exatamente um e a leitura
        # foi explicitamente marcada como alta/confirmada.
        if isinstance(identificacao, dict):
            confianca = cls._normalizar_texto_seguro(
                identificacao.get("confianca_leitura_oem")
                or identificacao.get("codigo_oem_status")
            )
            candidatos = identificacao.get("codigo_oem_candidatos") or []
            if isinstance(candidatos, list) and confianca in {
                "alta",
                "high",
                "confirmado",
                "confirmed",
            }:
                validos = []
                for valor in candidatos:
                    candidato = cls._valor_confirmado(valor)
                    if candidato and candidato not in validos:
                        validos.append(candidato)
                if len(validos) == 1:
                    return validos[0]

        return None

    @classmethod
    def _extrair_part_number_seguro(cls, anuncio: dict[str, Any]) -> str | None:
        identificacao = anuncio.get("identificacao", {})
        dados_anuncio = anuncio.get("anuncio", {})
        produto = anuncio.get("produto", {})

        for fonte in (identificacao, dados_anuncio, produto, anuncio):
            if not isinstance(fonte, dict):
                continue
            for chave in (
                "part_number",
                "numero_peca",
                "numero_da_peca",
                "codigo_peca",
            ):
                candidato = cls._valor_confirmado(fonte.get(chave))
                if candidato:
                    return candidato

        # No fluxo atual, OEM confirmado é também o melhor número de peça
        # disponível. Nunca sintetiza um valor a partir do nome da peça.
        return cls._extrair_codigo_oem_seguro(anuncio)

    def montar_atributos(
        self,
        anuncio: dict[str, Any],
        atributos_categoria: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        identificacao = anuncio.get("identificacao", {})
        dados_anuncio = anuncio.get("anuncio", {})

        # Usa somente dados reais do pipeline. Placeholders como
        # "Não identificada" e valores genéricos são descartados.
        marca = self._extrair_marca_segura(anuncio)
        codigo_oem = self._extrair_codigo_oem_seguro(anuncio)
        part_number = self._extrair_part_number_seguro(anuncio)

        ids_categoria = {
            str(atributo.get("id") or "").strip()
            for atributo in atributos_categoria
            if isinstance(atributo, dict)
        }

        # Inicializa o modelo antes de procurar compatibilidades confirmadas.
        # Evita UnboundLocalError quando nenhuma compatibilidade fornece modelo.
        modelo = ""

        compatibilidades = anuncio.get("compatibilidades", [])
        if isinstance(compatibilidades, list):
            for compatibilidade in compatibilidades:
                if not isinstance(compatibilidade, dict):
                    continue

                status = str(
                    compatibilidade.get("status") or ""
                ).strip().upper()

                candidato = str(
                    compatibilidade.get("modelo") or ""
                ).strip()

                if status == "CONFIRMADA" and candidato:
                    modelo = candidato
                    break

        # Sem compatibilidade CONFIRMADA, MODEL é omitido.
        # Não promove inferência/probabilidade para dado de veículo.

        atributos: list[dict[str, Any]] = []

        if marca and "BRAND" in ids_categoria:
            atributos.append(
                {
                    "id": "BRAND",
                    "value_name": marca,
                }
            )

        if codigo_oem and "OEM" in ids_categoria:
            atributos.append(
                {
                    "id": "OEM",
                    "value_name": codigo_oem,
                }
            )

        if part_number and "PART_NUMBER" in ids_categoria:
            atributos.append(
                {
                    "id": "PART_NUMBER",
                    "value_name": part_number,
                }
            )

        # Só envia MODEL se a categoria realmente tiver esse atributo.

        if modelo and "MODEL" in ids_categoria:
            atributos.append(
                {
                    "id": "MODEL",
                    "value_name": str(modelo),
                }
            )

        # REGRA FIXA: todas as peças do sistema são de CARRO.
        # Se a categoria oferece VEHICLE_TYPE, preenche sempre com um
        # valor da própria API correspondente a carro/caminhonete.
        if "VEHICLE_TYPE" in ids_categoria:
            valor_vehicle_type = None
            atributo_vehicle_type = None

            for atributo_categoria in atributos_categoria:
                if (
                    str(atributo_categoria.get("id") or "").strip()
                    == "VEHICLE_TYPE"
                ):
                    atributo_vehicle_type = atributo_categoria
                    break

            if atributo_vehicle_type:
                valores = atributo_vehicle_type.get("values") or []

                preferencias = (
                    "carro/caminhonete",
                    "carro e caminhonete",
                    "carros e caminhonetes",
                    "carro",
                    "automóvel",
                    "automovel",
                )

                for preferencia in preferencias:
                    for valor in valores:
                        nome = str(
                            valor.get("name") or ""
                        ).strip()

                        if nome.lower() == preferencia:
                            valor_vehicle_type = {
                                "id": valor.get("id"),
                                "name": nome,
                            }
                            break

                    if valor_vehicle_type:
                        break

                if not valor_vehicle_type:
                    for valor in valores:
                        nome = str(
                            valor.get("name") or ""
                        ).strip()
                        normalizado = nome.lower()

                        if (
                            "carro" in normalizado
                            or "caminhonete" in normalizado
                            or "automóvel" in normalizado
                            or "automovel" in normalizado
                        ):
                            valor_vehicle_type = {
                                "id": valor.get("id"),
                                "name": nome,
                            }
                            break

            if valor_vehicle_type:
                atributos.append(
                    {
                        "id": "VEHICLE_TYPE",
                        "value_id": valor_vehicle_type["id"],
                        "value_name": valor_vehicle_type["name"],
                    }
                )
            else:
                tags_vehicle_type = (
                    atributo_vehicle_type.get("tags") or {}
                    if isinstance(atributo_vehicle_type, dict)
                    else {}
                )

                if bool(tags_vehicle_type.get("required")):
                    raise RuntimeError(
                        "PUBLICAÇÃO BLOQUEADA: a categoria exige "
                        "VEHICLE_TYPE, mas não oferece um valor válido "
                        "para carro/caminhonete. A peça não será publicada "
                        "em categoria de moto."
                    )

        # Adiciona dimensões da embalagem
        dimensoes = self._extrair_dimensoes_embalagem(anuncio)
        for attr_id, valor_struct in dimensoes.items():
            # ML exige seller_package_* mesmo que não apareçam nos atributos da categoria
            # Não filtrar por ids_categoria para esses campos obrigatórios
            # O ML exige value_name (string) no formato: "10 cm" (inteiros) e "500 g" (peso em gramas)
            if attr_id in ("SELLER_PACKAGE_HEIGHT", "SELLER_PACKAGE_WIDTH", "SELLER_PACKAGE_LENGTH", "SELLER_PACKAGE_WEIGHT"):
                numero = valor_struct.get("number")
                unidade = valor_struct.get("unit")
                if numero is not None and unidade:
                    # Converter para inteiro
                    valor_int = int(numero)
                    # Peso deve ser em gramas
                    if attr_id == "SELLER_PACKAGE_WEIGHT":
                        # Converter kg para g
                        if unidade.lower() in ("kg", "kilograma", "kilogramas"):
                            valor_int = int(numero * 1000)
                            unidade = "g"
                        elif unidade.lower() in ("g", "grama", "gramas"):
                            # já em gramas
                            pass
                        else:
                            # assumir kg se não especificado
                            valor_int = int(numero * 1000)
                            unidade = "g"
                    else:
                        # Dimensões em cm
                        if unidade.lower() not in ("cm", "centimetro", "centimetros"):
                            unidade = "cm"
                    value_name = f"{valor_int} {unidade}"
                    atributos.append({
                        "id": attr_id,
                        "value_name": value_name,
                        "value_struct": {"number": valor_int, "unit": unidade},
                    })
            elif attr_id not in ids_categoria:
                continue
            else:
                atributos.append({
                    "id": attr_id,
                    "value_struct": valor_struct,
                })

        # REGRA ABSOLUTA: todas as peças são usadas.
        # Se uma categoria não aceitar Usado, ela não deve ser forçada.
        valor_condicao = "Usado"

        item_condition = self.encontrar_valor_atributo(
            atributos_categoria,
            "ITEM_CONDITION",
            valor_condicao,
        )

        if item_condition:
            atributos.append({
                "id": "ITEM_CONDITION",
                "value_id": item_condition["id"],
                "value_name": item_condition["name"],
            })
        elif "ITEM_CONDITION" in ids_categoria:
            atributo_condicao = next(
                (
                    atributo
                    for atributo in atributos_categoria
                    if isinstance(atributo, dict)
                    and str(atributo.get("id") or "").strip() == "ITEM_CONDITION"
                ),
                {},
            )
            tags_condicao = atributo_condicao.get("tags") or {}
            valores_condicao = atributo_condicao.get("values") or []
            if (
                bool(tags_condicao.get("required"))
                or bool(tags_condicao.get("fixed"))
                or bool(valores_condicao)
            ):
                raise RuntimeError(
                    "REVISAO_MANUAL: a categoria selecionada não oferece "
                    "a condição Usado. O sistema não mudará a peça para Novo."
                )

        # Atributos opcionais desconhecidos são simplesmente omitidos.
        # Não envia value_id=-1/value_name=null, pois isso pode gerar
        # validações desnecessárias e não acrescenta informação real.

        # Mesclar atributos customizados já definidos no anúncio (ex.: IS_ORIGINAL, IS_SPORTING, VEHICLE_PEDAL_TYPE)
        atributos_custom = dados_anuncio.get("attributes", [])
        if isinstance(atributos_custom, list):
            ids_existentes = {str(a.get("id", "")).strip().upper() for a in atributos if isinstance(a, dict)}
            for attr in atributos_custom:
                if not isinstance(attr, dict):
                    continue
                attr_id = str(attr.get("id", "")).strip().upper()
                if attr_id and attr_id in ids_categoria and attr_id not in ids_existentes:
                    # Validar se tem value_id ou value_name
                    if attr.get("value_id") or attr.get("value_name") not in (None, ""):
                        atributos.append(attr)
                        ids_existentes.add(attr_id)

        return atributos


    def _extrair_dimensoes_embalagem(self, anuncio: dict[str, Any]) -> dict[str, dict]:
        """Extrai dimensões da embalagem do anúncio."""
        dados_anuncio = anuncio.get("anuncio", {})
        dimensoes = {}
        
        # Mapeia campos do anúncio para atributos ML
        mapeamento = {
            "altura_embalagem": "SELLER_PACKAGE_HEIGHT",
            "comprimento_embalagem": "SELLER_PACKAGE_LENGTH",
            "largura_embalagem": "SELLER_PACKAGE_WIDTH",
            "peso_embalagem": "SELLER_PACKAGE_WEIGHT",
        }
        
        for campo, attr_id in mapeamento.items():
            valor = str(dados_anuncio.get(campo, "")).strip()
            if valor:
                # Converte para formato number_unit
                partes = valor.split()
                if len(partes) >= 2:
                    try:
                        numero = float(partes[0].replace(",", "."))
                        unidade = partes[1]
                        dimensoes[attr_id] = {"number": numero, "unit": unidade}
                    except ValueError:
                        pass
        
        return dimensoes

    @staticmethod
    def _ano_inteiro(valor: Any) -> int | None:
        try:
            ano = int(str(valor or "").strip())
        except (TypeError, ValueError):
            return None

        if 1900 <= ano <= 2100:
            return ano

        return None

    @staticmethod
    def _remover_termo(texto: str, termo: str) -> str:
        texto = str(texto or "").strip()
        termo = str(termo or "").strip()

        if not texto or not termo:
            return texto

        texto = re.sub(
            rf"\b{re.escape(termo)}\b",
            " ",
            texto,
            flags=re.IGNORECASE,
        )

        return re.sub(r"\s+", " ", texto).strip(" -–—/")

    def montar_titulo_padrao(
        self,
        anuncio: dict[str, Any],
    ) -> str:
        """
        MODO DE PUBLICAÇÃO FACILITADA.

        Nunca inventa compatibilidade. Usa somente o que estiver confirmado.
        Compatibilidade completa deixa o título mais específico, mas NÃO é
        mais obrigatória para tentar publicar.
        """
        identificacao = anuncio.get("identificacao", {})
        dados_anuncio = anuncio.get("anuncio", {})
        compatibilidades = anuncio.get("compatibilidades", [])

        if not isinstance(identificacao, dict):
            identificacao = {}

        if not isinstance(dados_anuncio, dict):
            dados_anuncio = {}

        if not isinstance(compatibilidades, list):
            compatibilidades = []

        nome_peca = str(
            identificacao.get("nome_mercado")
            or identificacao.get("nome_da_peca")
            or identificacao.get("nome_tecnico")
            or dados_anuncio.get("nome_mercado")
            or ""
        ).strip()

        nome_peca = self.limpar_titulo_usado(nome_peca)

        if not nome_peca:
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA: não foi possível identificar "
                "minimamente o nome da peça. Não vou inventar o produto."
            )

        confirmadas: list[dict[str, Any]] = []

        for compatibilidade in compatibilidades:
            if not isinstance(compatibilidade, dict):
                continue

            status = str(
                compatibilidade.get("status") or ""
            ).strip().upper()

            if status != "CONFIRMADA":
                continue

            montadora = str(
                compatibilidade.get("montadora") or ""
            ).strip()
            modelo = str(
                compatibilidade.get("modelo") or ""
            ).strip()
            versao = str(
                compatibilidade.get("versao")
                or compatibilidade.get("versão")
                or compatibilidade.get("version")
                or ""
            ).strip()

            ano_inicial = self._ano_inteiro(
                compatibilidade.get("ano_inicial")
            )
            ano_final = self._ano_inteiro(
                compatibilidade.get("ano_final")
            )

            if (
                ano_inicial is not None
                and ano_final is not None
                and ano_final < ano_inicial
            ):
                ano_final = None

            pontuacao = sum(
                (
                    bool(montadora),
                    bool(modelo),
                    bool(versao),
                    ano_inicial is not None,
                    ano_final is not None,
                )
            )

            confirmadas.append(
                {
                    "montadora": montadora,
                    "modelo": modelo,
                    "versao": versao,
                    "ano_inicial": ano_inicial,
                    "ano_final": ano_final,
                    "_pontuacao": pontuacao,
                }
            )

        # Usa a compatibilidade CONFIRMADA mais completa disponível.
        # Se nenhuma existir, o anúncio ainda pode ser tentado apenas
        # com o nome real da peça.
        principal = (
            max(
                confirmadas,
                key=lambda item: int(item.get("_pontuacao") or 0),
            )
            if confirmadas
            else {}
        )

        montadora = str(principal.get("montadora") or "").strip()
        modelo = str(principal.get("modelo") or "").strip()
        versao = str(principal.get("versao") or "").strip()
        ano_inicial = principal.get("ano_inicial")
        ano_final = principal.get("ano_final")

        # Evita repetir no título dados que já façam parte do nome da peça.
        for termo in (montadora, modelo, versao):
            if termo:
                nome_peca = self._remover_termo(nome_peca, termo)

        nome_peca = re.sub(r"[\|/]+", " ", nome_peca)
        nome_peca = re.sub(r"\s+", " ", nome_peca).strip(" -–—,;/")

        partes = [nome_peca]

        if montadora:
            partes.append(montadora)

        if modelo:
            partes.append(modelo)

        if versao:
            partes.append(versao)

        if ano_inicial is not None and ano_final is not None:
            if ano_inicial == ano_final:
                partes.append(str(ano_inicial))
            else:
                partes.extend(
                    [
                        str(ano_inicial),
                        "A",
                        str(ano_final),
                    ]
                )
        elif ano_inicial is not None:
            partes.append(str(ano_inicial))
        elif ano_final is not None:
            partes.append(str(ano_final))

        titulo = " ".join(
            str(parte).strip()
            for parte in partes
            if str(parte or "").strip()
        )

        titulo = re.sub(r"\s+", " ", titulo).strip()
        titulo = self.limpar_titulo_usado(titulo)

        if not confirmadas:
            print(
                "AVISO: nenhuma compatibilidade CONFIRMADA foi encontrada. "
                "O anúncio será tentado com um título seguro baseado apenas "
                "na identificação da peça."
            )
        elif not (
            montadora
            and modelo
            and ano_inicial is not None
            and ano_final is not None
        ):
            print(
                "AVISO: compatibilidade CONFIRMADA incompleta. "
                "O título usará somente os dados confirmados disponíveis."
            )

        return titulo

    @staticmethod
    def limpar_titulo_usado(titulo: str) -> str:
        """
        Regra fixa do negócio:
        toda peça é usada, então o título nunca pode indicar
        novo, nova, seminovo ou seminova.
        """
        titulo_limpo = str(titulo or "").strip()

        padroes = (
            r"\bnovo\b",
            r"\bnova\b",
            r"\bseminovo\b",
            r"\bseminova\b",
        )

        for padrao in padroes:
            titulo_limpo = re.sub(
                padrao,
                "",
                titulo_limpo,
                flags=re.IGNORECASE,
            )

        titulo_limpo = re.sub(
            r"\s+",
            " ",
            titulo_limpo,
        ).strip(" -–—")

        return titulo_limpo

    @staticmethod
    def _ids_preenchidos(atributos: list[dict[str, Any]]) -> set[str]:
        resultado: set[str] = set()
        for atributo in atributos:
            if not isinstance(atributo, dict):
                continue
            atributo_id = str(atributo.get("id") or "").strip()
            if not atributo_id:
                continue
            if (
                atributo.get("value_id")
                or atributo.get("value_name") not in (None, "")
                or atributo.get("value_struct") is not None
            ):
                resultado.add(atributo_id)
        return resultado

    def _atributos_faltando_resposta(
        self,
        resposta: requests.Response,
        atributos_categoria: list[dict[str, Any]],
        atributos_payload: list[dict[str, Any]],
    ) -> list[str]:
        faltando: set[str] = set()
        houve_missing_required = False

        try:
            dados = resposta.json()
        except Exception:
            dados = {}

        causas = dados.get("cause", []) if isinstance(dados, dict) else []
        if isinstance(causas, list):
            for causa in causas:
                if not isinstance(causa, dict):
                    continue
                codigo = str(causa.get("code") or "").strip().lower()
                mensagem = str(causa.get("message") or "")
                if "missing_required" not in codigo:
                    continue
                houve_missing_required = True
                correspondencias = re.findall(
                    r"attributes\s*\[([^\]]+)\]",
                    mensagem,
                    flags=re.IGNORECASE,
                )
                for grupo in correspondencias:
                    for item in grupo.split(","):
                        atributo_id = item.strip().strip("'\"")
                        if atributo_id:
                            faltando.add(atributo_id)

        if houve_missing_required and not faltando:
            preenchidos = self._ids_preenchidos(atributos_payload)
            for atributo in atributos_categoria:
                if not isinstance(atributo, dict):
                    continue
                atributo_id = str(atributo.get("id") or "").strip()
                tags = atributo.get("tags") or {}
                if (
                    atributo_id
                    and bool(tags.get("required"))
                    and atributo_id not in preenchidos
                ):
                    faltando.add(atributo_id)

        return sorted(faltando)

    def _recuperar_atributos_obrigatorios(
        self,
        anuncio: dict[str, Any],
        atributos_categoria: list[dict[str, Any]],
        atributos_payload: list[dict[str, Any]],
        faltando: list[str],
    ) -> list[str]:
        """Preenche apenas valores que já existem de forma segura no dossiê."""
        ids = self._ids_preenchidos(atributos_payload)
        adicionados: list[str] = []

        for atributo_id in faltando:
            if atributo_id in ids:
                continue

            valor: str | None = None
            if atributo_id == "PART_NUMBER":
                valor = self._extrair_part_number_seguro(anuncio)
            elif atributo_id == "OEM":
                valor = self._extrair_codigo_oem_seguro(anuncio)
            elif atributo_id == "BRAND":
                valor = self._extrair_marca_segura(anuncio)

            if valor:
                atributos_payload.append(
                    {
                        "id": atributo_id,
                        "value_name": valor,
                    }
                )
                ids.add(atributo_id)
                adicionados.append(atributo_id)

        return adicionados

    @staticmethod
    def _preco_positivo(valor: Any) -> float | None:
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            return None
        numero = float(valor)
        return numero if numero > 0 else None

    @staticmethod
    def _resposta_rejeita_status_na_criacao(resposta: requests.Response) -> bool:
        """Detecta explicitamente quando `status` não é aceito no POST /items."""
        try:
            corpo = resposta.json()
        except Exception:
            corpo = {}

        partes = [str(getattr(resposta, "text", "") or "")]
        if isinstance(corpo, dict):
            partes.extend(
                [
                    str(corpo.get("message") or ""),
                    str(corpo.get("error") or ""),
                ]
            )
            causas = corpo.get("cause") or []
            if isinstance(causas, list):
                for causa in causas:
                    if isinstance(causa, dict):
                        partes.extend(
                            [
                                str(causa.get("code") or ""),
                                str(causa.get("message") or ""),
                                " ".join(map(str, causa.get("references") or [])),
                            ]
                        )

        texto = " ".join(partes).casefold()
        return (
            "status" in texto
            and any(
                sinal in texto
                for sinal in (
                    "invalid",
                    "invalid_fields",
                    "not allowed",
                    "not supported",
                    "unsupported",
                    "campo inválido",
                    "campo invalido",
                )
            )
        )

    def _validar_status_pausado_na_criacao(
        self,
        payload: dict[str, Any],
        token: str,
    ) -> bool | None:
        """
        Usa /items/validate apenas para descobrir se `status=paused` é aceito
        no payload de criação. True=aceito pelo validador, False=rejeitado
        explicitamente, None=inconclusivo (a criação real decidirá).
        """
        try:
            resposta = requests.post(
                f"{API_BASE}/items/validate",
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException:
            return None

        if resposta.status_code in (200, 201, 204):
            return True

        if (
            resposta.status_code == 400
            and self._resposta_rejeita_status_na_criacao(resposta)
        ):
            return False

        return None

    def _atualizar_preco_enquanto_pausado(
        self,
        item_id: str,
        token: str,
        preco: float | None,
    ) -> bool:
        """Restaura o preço provisório somente depois de confirmar `paused`."""
        if preco is None:
            return False

        try:
            resposta = requests.put(
                f"{API_BASE}/items/{item_id}",
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json={"price": float(preco)},
                timeout=self.timeout,
            )
        except requests.RequestException:
            return False

        return resposta.status_code == 200

    def criar_item(
        self,
        anuncio: dict[str, Any],
        picture_ids: list[str],
        token: str,
        sku: str | None = None,
        erro_dir: Path | None = None,
        pausado: bool = False,
    ) -> dict[str, Any]:
        validar_execucao_autorizada()

        preparar_documento(anuncio)
        motivo_preco = exige_revisao(anuncio)
        # Preco nao auditado seleciona PAUSA; nunca bloqueia essa modalidade.
        pausado = bool(pausado or motivo_preco or anuncio.get('decisao_publicacao') == 'PUBLICAR_PAUSADO')
        if motivo_preco and not pausado:
            raise RuntimeError(
                "REVISAO_MANUAL: anuncio NAO criado no ML: " + motivo_preco
            )

        dados_anuncio = anuncio["anuncio"]
        category_id = dados_anuncio.get("category_id")

        # O título usa primeiro a identificação segura já existente. Em modo
        # pausado, se nem isso estiver disponível, a própria categoria validada
        # poderá fornecer um título mínimo (ex.: "Reservatórios de Água").
        titulo = ""
        erro_titulo: Exception | None = None
        try:
            titulo = self.montar_titulo_padrao(anuncio)
        except Exception as exc:
            erro_titulo = exc

        preco_original = self._preco_positivo(dados_anuncio.get("preco"))
        quantidade = dados_anuncio.get("quantidade", 1)

        if not category_id:
            raise ValueError("O anúncio não possui category_id.")
        if not titulo and not pausado:
            if erro_titulo is not None:
                raise erro_titulo
            raise ValueError("O anúncio não possui título.")

        # Para anúncio ativo, preço inválido continua bloqueado.
        # Para rascunho pausado, a API exige preço: usamos um preço-guardião
        # apenas durante a criação para reduzir o risco caso a API ignore
        # `status=paused`. Após confirmar a pausa, o preço original é restaurado.
        if pausado:
            preco_criacao = max(
                preco_original or 0.0,
                float(PRECO_GUARDIA_PAUSA),
            )
        else:
            if preco_original is None:
                raise ValueError("O anúncio não possui preço válido.")
            preco_criacao = preco_original

        # REGRA FIXA DO NEGÓCIO: todas as peças são de carro/caminhonete.
        resposta_categoria = requests.get(
            f"{API_BASE}/categories/{category_id}",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        if resposta_categoria.status_code == 200:
            categoria_detalhes = resposta_categoria.json()
            caminho_categoria = categoria_detalhes.get("path_from_root", [])
            textos_categoria = [
                str(categoria_detalhes.get("name") or ""),
                *[
                    str(item.get("name") or "")
                    for item in caminho_categoria
                    if isinstance(item, dict)
                ],
            ]
            termos_moto = (
                "motocicleta",
                "motocicletas",
                "motos",
                "peças de motos",
                "peças para motos",
                "motorcycle",
                "motorcycles",
            )
            caminho_normalizado = " | ".join(textos_categoria).lower()
            if any(termo in caminho_normalizado for termo in termos_moto):
                raise RuntimeError(
                    "PUBLICAÇÃO BLOQUEADA: a categoria "
                    f"{category_id} pertence a motos/motocicletas. "
                    "Todas as peças deste sistema são de carro."
                )

            if not titulo and pausado:
                titulo = self.limpar_titulo_usado(
                    str(categoria_detalhes.get("name") or "")
                )
                if titulo:
                    print(
                        "AVISO: título mínimo do rascunho veio do nome da "
                        "categoria validada; revise antes de ativar."
                    )

        if not titulo:
            raise RuntimeError(
                "REVISAO_MANUAL: não há identificação mínima nem nome de "
                "categoria suficiente para criar um título seguro."
            )

        atributos_categoria = self.buscar_atributos_categoria(
            category_id,
            token,
        )
        atributos = self.montar_atributos(
            anuncio,
            atributos_categoria,
        )

        sku_limpo = str(sku or "").strip()
        if sku_limpo:
            atributos = [
                atributo
                for atributo in atributos
                if str(atributo.get("id") or "").upper() != "SELLER_SKU"
            ]
            atributos.append(
                {
                    "id": "SELLER_SKU",
                    "value_name": sku_limpo,
                }
            )

        ids_preenchidos = self._ids_preenchidos(atributos)
        obrigatorios_faltando: list[str] = []
        for atributo_categoria in atributos_categoria:
            if not isinstance(atributo_categoria, dict):
                continue
            atributo_id = str(atributo_categoria.get("id") or "").strip()
            tags = atributo_categoria.get("tags") or {}
            if (
                atributo_id
                and bool(tags.get("required"))
                and atributo_id not in ids_preenchidos
            ):
                obrigatorios_faltando.append(atributo_id)

        if obrigatorios_faltando:
            print(
                "AVISO: há atributos marcados como obrigatórios ainda sem "
                "valor confirmado: "
                + ", ".join(obrigatorios_faltando)
                + ". A API decidirá se permite criar o rascunho."
            )

        payload: dict[str, Any] = {
            "family_name": titulo,
            "category_id": category_id,
            "price": float(preco_criacao),
            "currency_id": "BRL",
            "available_quantity": int(quantidade),
            "buying_mode": "buy_it_now",
            "listing_type_id": "gold_pro",
            "catalog_listing": False,
            "shipping": {
                "mode": "me2",
                "free_shipping": True,
                "local_pick_up": True,
            },
            "sale_terms": [
                {
                    "id": "WARRANTY_TYPE",
                    "value_id": "2230280",
                    "value_name": "Garantia do vendedor",
                },
                {
                    "id": "WARRANTY_TIME",
                    "value_name": "3 meses",
                    "value_struct": {
                        "number": 3,
                        "unit": "meses",
                    },
                },
            ],
            "pictures": [{"id": picture_id} for picture_id in picture_ids],
            "attributes": atributos,
        }

        modo_pausa = None
        if pausado:
            modo_pausa = configurar_payload_pausado(
                payload, lambda dados: self._validar_status_pausado_na_criacao(dados, token))
            if modo_pausa == 'FALLBACK_CRIAR_E_PAUSAR_IMEDIATAMENTE':
                print('API recusou status na criacao: criando com preco de protecao e pausando imediatamente. Pode haver intervalo ativo.')

        resposta = None
        pasta_jornal = erro_dir if erro_dir is not None else Path.cwd()
        pasta_jornal.mkdir(parents=True, exist_ok=True)
        post_marcador = pasta_jornal / "post_iniciado_ml.json"
        item_marcador = pasta_jornal / "item_criado_ml.json"
        historico_recuperacao: list[dict[str, Any]] = []
        faltando_final: list[str] = []

        # POST de criação não é repetido por timeout/erro de rede. Nova
        # tentativa só ocorre após HTTP 400 explícito (nenhum item criado).
        for tentativa in range(1, 5):
            post_marcador.write_text(
                json.dumps(
                    {
                        "status": "POST_EM_ANDAMENTO_OU_RESPOSTA_DESCONHECIDA",
                        "category_id": category_id,
                        "sku": sku_limpo,
                        "tentativa": tentativa,
                        "pausado_solicitado": bool(pausado),
                        "modo_pausa": modo_pausa,
                        "observacao": (
                            "NUNCA repetir sem reconciliar na conta do vendedor."
                        ),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            try:
                resposta = requests.post(
                    f"{API_BASE}/items",
                    headers={
                        **self.headers(token),
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise RuntimeError(
                    "STATUS_INCERTO: erro de rede apos iniciar POST /items. "
                    "Pode existir anuncio criado. Confira a conta antes de repetir."
                ) from exc

            if resposta.status_code in (200, 201):
                try:
                    item_criado = resposta.json()
                    item_id_criado = str(item_criado.get("id") or "").strip()
                    if not item_id_criado:
                        raise ValueError("API nao retornou item_id")

                    item_marcador.write_text(
                        json.dumps(
                            {
                                "item_id": item_id_criado,
                                "status_resposta": item_criado.get("status"),
                                "sku": sku_limpo,
                                "category_id": category_id,
                                "pausado_solicitado": bool(pausado),
                                "modo_pausa": modo_pausa,
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    post_marcador.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError) as exc:
                    raise RuntimeError(
                        "STATUS_INCERTO: criacao pode ter ocorrido, "
                        "mas o ID nao foi registrado. Nao repetir automaticamente."
                    ) from exc

                if pausado:
                    # Mesmo que o POST diga paused, fazemos PUT paused e
                    # conferimos por GET. Assim o item só segue após confirmação.
                    self.pausar_item(
                        item_id_criado,
                        token,
                    )

                    preco_restaurado = False
                    if (
                        preco_original is not None
                        and abs(preco_original - preco_criacao) > 0.009
                    ):
                        preco_restaurado = self._atualizar_preco_enquanto_pausado(
                            item_id_criado,
                            token,
                            preco_original,
                        )
                        # Reconfirma que alteração de preço não reativou o item.
                        self.pausar_item(
                            item_id_criado,
                            token,
                        )

                    item_criado["status"] = "paused"
                    item_criado["_rascunho_ml"] = True
                    item_criado["_modo_pausa"] = modo_pausa
                    item_criado["_preco_guardia_criacao"] = float(preco_criacao)
                    item_criado["_preco_original"] = preco_original
                    item_criado["_preco_original_restaurado"] = preco_restaurado

                if historico_recuperacao:
                    print(
                        "Mercado Livre: publicação recuperada automaticamente "
                        "após preencher somente atributos confirmados."
                    )
                return item_criado

            if resposta.status_code == 400:
                # HTTP 400 explícito = nenhum item criado. É seguro ajustar e
                # tentar novamente.
                post_marcador.unlink(missing_ok=True)

                if (
                    pausado
                    and "status" in payload
                    and self._resposta_rejeita_status_na_criacao(resposta)
                ):
                    # Apenas HTTP 400 explicito permite outra tentativa.
                    payload.pop('status', None)
                    modo_pausa = 'FALLBACK_CRIAR_E_PAUSAR_IMEDIATAMENTE'
                    historico_recuperacao.append({'tentativa': tentativa, 'acao': 'status recusado; criar e pausar imediatamente'})
                    print('API recusou status=paused. Tentando criacao com preco de protecao e pausa imediata.')
                    continue

            if resposta.status_code != 400:
                break

            faltando = self._atributos_faltando_resposta(
                resposta,
                atributos_categoria,
                payload["attributes"],
            )
            faltando_final = faltando
            if not faltando:
                break

            adicionados = self._recuperar_atributos_obrigatorios(
                anuncio,
                atributos_categoria,
                payload["attributes"],
                faltando,
            )
            historico_recuperacao.append(
                {
                    "tentativa": tentativa,
                    "faltando": faltando,
                    "preenchidos_com_dado_confirmado": adicionados,
                }
            )

            if not adicionados:
                break

            print(
                "Mercado Livre pediu atributo obrigatório. "
                "Recuperação segura: " + ", ".join(adicionados)
            )

        assert resposta is not None

        pasta_erro = erro_dir if erro_dir is not None else Path.cwd()
        pasta_erro.mkdir(parents=True, exist_ok=True)
        erro_path = pasta_erro / "erro_publicacao_ml.json"

        try:
            resposta_json = resposta.json()
        except Exception:
            resposta_json = None

        erro_path.write_text(
            json.dumps(
                {
                    "payload": payload,
                    "status_code": resposta.status_code,
                    "resposta": resposta.text,
                    "resposta_json": resposta_json,
                    "atributos_obrigatorios_faltando": faltando_final,
                    "recuperacao_automatica": historico_recuperacao,
                    "pausado_solicitado": bool(pausado),
                    "modo_pausa": modo_pausa,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        if resposta.status_code == 400 and faltando_final:
            nao_resolvidos = [
                atributo_id
                for atributo_id in faltando_final
                if atributo_id not in self._ids_preenchidos(payload["attributes"])
            ]
            if nao_resolvidos:
                raise RuntimeError(
                    "REVISAO_MANUAL: o Mercado Livre exige atributo(s) "
                    "sem valor confirmado: "
                    + ", ".join(nao_resolvidos)
                    + f". Detalhes: {erro_path}"
                )

        if resposta.status_code == 400:
            raise RuntimeError(
                "REVISAO_MANUAL: o Mercado Livre rejeitou o anúncio com "
                "HTTP 400 e não houve correção automática segura. "
                f"Detalhes: {erro_path}"
            )

        raise RuntimeError(
            "Falha ao criar anúncio. "
            f"HTTP {resposta.status_code}. "
            f"Detalhes salvos em {erro_path}."
        )

    def enviar_descricao(
        self,
        item_id: str,
        descricao: str,
        token: str,
    ) -> None:
        consulta = requests.get(
            f"{API_BASE}/items/{item_id}/description",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        existe_descricao = False

        if consulta.status_code == 200:
            dados = consulta.json()
            existe_descricao = bool(
                str(dados.get("plain_text") or "").strip()
            )

        if existe_descricao:
            resposta = requests.put(
                f"{API_BASE}/items/{item_id}/description?api_version=2",
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json={"plain_text": descricao},
                timeout=self.timeout,
            )
        else:
            resposta = requests.post(
                f"{API_BASE}/items/{item_id}/description",
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json={"plain_text": descricao},
                timeout=self.timeout,
            )

        if resposta.status_code not in (200, 201):
            raise RuntimeError(
                "O anúncio foi criado, mas a descrição falhou. "
                f"HTTP {resposta.status_code}: "
                f"{resposta.text[:500]}"
            )

    def verificar_regras_fixadas(
        self,
        item_id: str,
        token: str,
        ) -> dict[str, Any]:
        resposta = requests.get(
            f"{API_BASE}/items/{item_id}",
            headers=self.headers(token),
            params={
                "include_internal_attributes": "true",
            },
            timeout=self.timeout,
        )

        if resposta.status_code != 200:
            raise RuntimeError(
                "Não foi possível verificar o anúncio publicado. "
                f"HTTP {resposta.status_code}: "
                f"{resposta.text[:500]}"
            )

        item = resposta.json()
        shipping = item.get("shipping") or {}
        atributos = item.get("attributes") or []
        sale_terms = item.get("sale_terms") or []
        tags_item = {
            str(tag or "").strip().lower()
            for tag in (item.get("tags") or [])
            if str(tag or "").strip()
        }

        catalog_listing = item.get("catalog_listing") is True
        catalog_product_id = item.get("catalog_product_id")

        tags_catalogo_proibidas = {
            "catalog_boost",
            "catalog_forewarning",
            "catalog_only_restricted",
            "opt_obey",
        }
        tags_catalogo_encontradas = sorted(
            tags_item.intersection(tags_catalogo_proibidas)
        )

        sem_catalogo_ok = (
            not catalog_listing
            and not catalog_product_id
            and not tags_catalogo_encontradas
        )
        
        # REGRA ABSOLUTA: toda peça deste fluxo deve permanecer Usada.
        condicao_esperada = "usado"

        premium_ok = (
            item.get("listing_type_id") == "gold_pro"
        )

        frete_gratis_ok = bool(
            shipping.get("free_shipping")
        )

        me2_ok = (
            shipping.get("mode") == "me2"
        )

        retirada_pessoal_ok = bool(
            shipping.get("local_pick_up")
        )

        condicao_ok = any(
            str(atributo.get("id")) == "ITEM_CONDITION"
            and str(atributo.get("value_name") or "").strip().lower()
            == condicao_esperada
            for atributo in atributos
        )

        garantia_vendedor_ok = any(
        str(termo.get("id")) == "WARRANTY_TYPE"
        and (
            str(termo.get("value_id") or "") == "2230280"
            or str(termo.get("value_name") or "").strip().lower()
            == "garantia do vendedor"
        )
        for termo in sale_terms
        )

        garantia_tres_meses_ok = any(
        str(termo.get("id")) == "WARRANTY_TIME"
        and (
            str(termo.get("value_name") or "").strip().lower()
            == "3 meses"
            or (
                isinstance(termo.get("value_struct"), dict)
                and termo["value_struct"].get("number") == 3
                and str(
                    termo["value_struct"].get("unit") or ""
                ).strip().lower()
                in {"mes", "mês", "meses"}
            )
        )
        for termo in sale_terms
        )

        return {
            "premium_ok": premium_ok,
            "frete_gratis_ok": frete_gratis_ok,
            "me2_ok": me2_ok,
            "retirada_pessoal_ok": retirada_pessoal_ok,
            "condicao_usada_ok": condicao_ok,
            "garantia_vendedor_ok": garantia_vendedor_ok,
            "garantia_tres_meses_ok": garantia_tres_meses_ok,
            "sem_catalogo_ok": sem_catalogo_ok,
            "catalog_listing": bool(catalog_listing),
            "catalog_product_id": catalog_product_id,
            "tags_catalogo_encontradas": tags_catalogo_encontradas,
            "listing_type_id": item.get("listing_type_id"),
            "shipping": shipping,
            "sale_terms": sale_terms,
        }
    @staticmethod
    def _motor_especifico(valor: Any) -> bool:
        texto = str(valor or "").strip()

        if not texto:
            return False

        texto_normalizado = texto.lower()

        termos_genericos = (
            "não especificado",
            "nao especificado",
            "não informado",
            "nao informado",
            "não se aplica",
            "nao se aplica",
            "n/a",
            "desconhecido",
        )

        return not any(
            termo in texto_normalizado
            for termo in termos_genericos
        )

    @staticmethod
    def _gerar_anos(
        ano_inicial: Any,
        ano_final: Any,
    ) -> list[int]:
        try:
            inicio = int(str(ano_inicial).strip())
        except (TypeError, ValueError):
            return []

        try:
            fim = int(str(ano_final).strip())
        except (TypeError, ValueError):
            fim = inicio

        if fim < inicio:
            inicio, fim = fim, inicio

        # Proteção contra faixas inválidas ou exageradas.
        if inicio < 1950 or fim > 2100:
            return []

        if (fim - inicio) > 40:
            return []

        return list(
            range(inicio, fim + 1)
        )

    def montar_familias_compatibilidade(
        self,
        anuncio: dict[str, Any],
    ) -> list[dict[str, Any]]:
        compatibilidades = anuncio.get(
            "compatibilidades",
            [],
        )

        if not isinstance(compatibilidades, list):
            return []

        familias: list[dict[str, Any]] = []
        chaves: set[tuple[str, str, int, str]] = set()

        for compatibilidade in compatibilidades:
            if not isinstance(compatibilidade, dict):
                continue

            status = str(
                compatibilidade.get("status") or ""
            ).strip().upper()

            # Regra de segurança: somente compatibilidades confirmadas.
            if status != "CONFIRMADA":
                continue

            montadora = str(
                compatibilidade.get("montadora") or ""
            ).strip()

            modelo = str(
                compatibilidade.get("modelo") or ""
            ).strip()

            motor = str(
                compatibilidade.get("motor") or ""
            ).strip()

            if not montadora or not modelo:
                continue

            anos = self._gerar_anos(
                compatibilidade.get("ano_inicial"),
                compatibilidade.get("ano_final"),
            )

            if not anos:
                continue

            for ano in anos:
                motor_chave = (
                    motor.lower()
                    if self._motor_especifico(motor)
                    else ""
                )

                chave = (
                    montadora.lower(),
                    modelo.lower(),
                    ano,
                    motor_chave,
                )

                if chave in chaves:
                    continue

                chaves.add(chave)

                atributos = [
                    {
                        "id": "BRAND",
                        "value_name": montadora,
                    },
                    {
                        "id": "MODEL",
                        "value_name": modelo,
                    },
                    {
                        "id": "VEHICLE_YEAR",
                        "value_name": str(ano),
                    },
                ]

                if self._motor_especifico(motor):
                    atributos.append(
                        {
                            "id": "ENGINE",
                            "value_name": motor,
                        }
                    )

                familias.append(
                    {
                        "domain_id": "MLB-CARS_AND_VANS",
                        "creation_source": "DEFAULT",
                        "attributes": atributos,
                    }
                )

        return familias

    def contar_produtos_familia(
        self,
        familia: dict[str, Any],
        token: str,
    ) -> int | None:
        resposta = requests.post(
            f"{API_BASE}/catalog_compatibilities/"
            "products_search/count_family_products",
            headers={
                **self.headers(token),
                "Content-Type": "application/json",
            },
            json={
                "domain_id": familia["domain_id"],
                "attributes": familia["attributes"],
            },
            timeout=self.timeout,
        )

        if resposta.status_code != 200:
            return None

        dados = resposta.json()

        try:
            return int(dados.get("count", 0))
        except (TypeError, ValueError):
            return None

    def adicionar_compatibilidades(
        self,
        item_id: str,
        anuncio: dict[str, Any],
        token: str,
    ) -> dict[str, Any]:
        familias = self.montar_familias_compatibilidade(
            anuncio
        )

        resultado: dict[str, Any] = {
            "tentadas": len(familias),
            "familias_enviadas": 0,
            "compatibilidades_criadas": 0,
            "ignoradas_sem_produtos": 0,
            "ignoradas_acima_limite": 0,
            "falhas": [],
            "diagnostico": [],
            "item_id": item_id,
            "user_product_id": None,
        }

        if not familias:
            resultado["motivo"] = (
                "Nenhuma compatibilidade CONFIRMADA utilizável "
                "foi encontrada no anuncio.json."
            )
            return resultado

        # Descobre automaticamente se o anúncio usa User Product.
        resposta_item = requests.get(
            f"{API_BASE}/items/{item_id}",
            headers=self.headers(token),
            timeout=self.timeout,
        )

        if resposta_item.status_code != 200:
            raise RuntimeError(
                "Não foi possível consultar o item antes de adicionar "
                "compatibilidades. "
                f"HTTP {resposta_item.status_code}: "
                f"{resposta_item.text[:500]}"
            )

        dados_item = resposta_item.json()

        user_product_id = dados_item.get(
            "user_product_id"
        )

        category_id = (
            dados_item.get("category_id")
            or anuncio.get("anuncio", {}).get("category_id")
        )

        resultado["user_product_id"] = user_product_id
        resultado["category_id"] = category_id
        resultado["modo_compatibilidade"] = (
            "USER_PRODUCT"
            if user_product_id
            else "ITEM_LEGADO"
        )
        resultado["compatibilidade_suportada"] = True
        resultado["motivo_nao_suportada"] = None

        for familia in familias:
            resposta_contagem = requests.post(
                f"{API_BASE}/catalog_compatibilities/"
                "products_search/count_family_products",
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json={
                    "domain_id": familia["domain_id"],
                    "attributes": familia["attributes"],
                },
                timeout=self.timeout,
            )

            diagnostico_item: dict[str, Any] = {
                "familia": familia,
                "count_status": resposta_contagem.status_code,
            }

            if resposta_contagem.status_code != 200:
                diagnostico_item["count_resposta"] = (
                    resposta_contagem.text[:1000]
                )
                resultado["falhas"].append(
                    {
                        "etapa": "count_family_products",
                        "familia": familia,
                        "status_code": resposta_contagem.status_code,
                        "resposta": resposta_contagem.text[:1000],
                    }
                )
                resultado["diagnostico"].append(
                    diagnostico_item
                )
                continue

            dados_contagem = resposta_contagem.json()

            try:
                quantidade = int(
                    dados_contagem.get("count", 0)
                )
            except (TypeError, ValueError):
                quantidade = 0

            diagnostico_item["quantidade_catalogo"] = quantidade

            if quantidade == 0:
                resultado["ignoradas_sem_produtos"] += 1
                resultado["diagnostico"].append(
                    diagnostico_item
                )
                continue

            if quantidade > 200:
                resultado["ignoradas_acima_limite"] += 1
                diagnostico_item["motivo"] = (
                    "Família acima do limite de 200 veículos."
                )
                resultado["falhas"].append(
                    {
                        "etapa": "limite",
                        "familia": familia,
                        "quantidade": quantidade,
                        "motivo": (
                            "A família corresponde a mais de "
                            "200 veículos no catálogo."
                        ),
                    }
                )
                resultado["diagnostico"].append(
                    diagnostico_item
                )
                continue

            if user_product_id:
                endpoint = (
                    f"{API_BASE}/user-products/"
                    f"{user_product_id}/compatibilities"
                )

                payload_compatibilidade = {
                    "domain_id": familia["domain_id"],
                    "category_id": category_id,
                    "products_families": [
                        familia
                    ],
                }
            else:
                endpoint = (
                    f"{API_BASE}/items/"
                    f"{item_id}/compatibilities"
                )

                payload_compatibilidade = {
                    "products_families": [
                        familia
                    ]
                }

            resposta = requests.post(
                endpoint,
                headers={
                    **self.headers(token),
                    "Content-Type": "application/json",
                },
                json=payload_compatibilidade,
                timeout=self.timeout,
            )

            diagnostico_item["create_status"] = (
                resposta.status_code
            )
            diagnostico_item["endpoint"] = endpoint

            if resposta.status_code not in (200, 201):
                resposta_texto = resposta.text[:1000]
                diagnostico_item["create_resposta"] = resposta_texto

                # Alguns domínios de User Product simplesmente não oferecem
                # compatibilidades automotivas. Nesse caso isso não é falha
                # do anúncio: registra a limitação e interrompe novas tentativas.
                mensagem_normalizada = resposta_texto.lower()

                if (
                    user_product_id
                    and "does not have active compatibilities"
                    in mensagem_normalizada
                ):
                    resultado["compatibilidade_suportada"] = False
                    resultado["motivo_nao_suportada"] = (
                        "O domínio do produto no Mercado Livre não possui "
                        "compatibilidades ativas."
                    )
                    diagnostico_item["ignorada"] = True
                    diagnostico_item["motivo"] = (
                        "DOMINIO_SEM_COMPATIBILIDADES_ATIVAS"
                    )
                    resultado["diagnostico"].append(
                        diagnostico_item
                    )
                    break

                resultado["falhas"].append(
                    {
                        "etapa": "criar_compatibilidade",
                        "familia": familia,
                        "status_code": resposta.status_code,
                        "resposta": resposta_texto,
                        "endpoint": endpoint,
                    }
                )
                resultado["diagnostico"].append(
                    diagnostico_item
                )
                continue

            resultado["familias_enviadas"] += 1

            dados = resposta.json()

            try:
                criadas = int(
                    dados.get(
                        "created_compatibilities_count",
                        0,
                    )
                )
            except (TypeError, ValueError):
                criadas = 0

            diagnostico_item[
                "created_compatibilities_count"
            ] = criadas

            resultado[
                "compatibilidades_criadas"
            ] += criadas

            resultado["diagnostico"].append(
                diagnostico_item
            )

        # Se o próprio domínio informou que não suporta compatibilidades,
        # não faz uma consulta final desnecessária.
        if resultado.get("compatibilidade_suportada") is False:
            resultado["consulta_final_ok"] = True
            resultado["produtos_listados"] = 0
            resultado["catalog_compatibilities_count"] = None
            return resultado

        # Consulta final no recurso correto.
        if user_product_id:
            consulta = requests.get(
                f"{API_BASE}/user-products/"
                f"{user_product_id}/compatibilities",
                headers=self.headers(token),
                params={
                    "main_domain_id": "MLB-CARS_AND_VANS",
                    "extended": "true",
                },
                timeout=self.timeout,
            )
        else:
            consulta = requests.get(
                f"{API_BASE}/items/{item_id}/compatibilities",
                headers=self.headers(token),
                params={
                    "extended": "true",
                },
                timeout=self.timeout,
            )

        if consulta.status_code == 200:
            dados_consulta = consulta.json()

            produtos = dados_consulta.get(
                "products",
                [],
            )

            resultado["consulta_final_ok"] = True
            resultado["produtos_listados"] = (
                len(produtos)
                if isinstance(produtos, list)
                else 0
            )
            resultado["catalog_compatibilities_count"] = (
                dados_consulta.get(
                    "catalog_compatibilities_count"
                )
            )
        else:
            resultado["consulta_final_ok"] = False
            resultado["consulta_final_status"] = (
                consulta.status_code
            )
            resultado["consulta_final_resposta"] = (
                consulta.text[:1000]
            )

        return resultado

    def pausar_item(
        self,
        item_id: str,
        token: str,
    ) -> None:
        """
        Pausa e CONFIRMA pela API. Se não for possível confirmar `paused`,
        dispara RISCO_ATIVO para o lote parar imediatamente.
        """
        ultimo_detalhe = ""
        for atraso in (0.0, 0.5, 1.5, 3.0):
            if atraso:
                time.sleep(atraso)

            try:
                resposta = requests.put(
                    f"{API_BASE}/items/{item_id}",
                    headers={
                        **self.headers(token),
                        "Content-Type": "application/json",
                    },
                    json={"status": "paused"},
                    timeout=self.timeout,
                )
                ultimo_detalhe = (
                    f"PUT HTTP {resposta.status_code}: {resposta.text[:300]}"
                )
            except requests.RequestException as exc:
                ultimo_detalhe = f"PUT sem resposta: {type(exc).__name__}: {exc}"
                continue

            if resposta.status_code != 200:
                continue

            try:
                consulta = requests.get(
                    f"{API_BASE}/items/{item_id}",
                    headers=self.headers(token),
                    timeout=self.timeout,
                )
                if consulta.status_code == 200:
                    status = str(
                        (consulta.json() or {}).get("status") or ""
                    ).strip().lower()
                    ultimo_detalhe = f"GET confirmou status={status or '[vazio]'}"
                    if status == "paused":
                        return
                else:
                    ultimo_detalhe = (
                        f"GET HTTP {consulta.status_code}: {consulta.text[:300]}"
                    )
            except requests.RequestException as exc:
                ultimo_detalhe = f"GET sem resposta: {type(exc).__name__}: {exc}"

        raise RuntimeError(
            "RISCO_ATIVO: o anúncio "
            f"{item_id} foi criado, mas não foi possível confirmar status=paused. "
            "O lote foi interrompido; confira e pause este item manualmente. "
            f"Último retorno: {ultimo_detalhe}"
        )

    def publicar(
        self,
        caminho_anuncio: Path,
        pasta_imagens: Path,
        confirmar: bool = False,
        sku: str | None = None,
        pausado: bool = False,
        metadados_estado: dict | None = None,
    ) -> dict[str, Any]:
        if not confirmar:
            raise RuntimeError(
                "Publicação bloqueada. Use --confirmar-publicacao "
                "para criar o anúncio de verdade."
            )

        validar_execucao_autorizada()
        anuncio = json.loads(
            caminho_anuncio.read_text(encoding="utf-8")
        )

        preparar_documento(anuncio)
        if anuncio.get("precificacao", {}).get("preco_generico"):
            pausado = True

        motivo_preco = exige_revisao(anuncio)
        pausado = bool(pausado or motivo_preco or anuncio.get('decisao_publicacao') == 'PUBLICAR_PAUSADO')
        if motivo_preco and not pausado:
            raise RuntimeError(
                "REVISAO_MANUAL: anuncio NAO criado no ML: "
                + motivo_preco + ". Rascunho local: " + str(caminho_anuncio)
            )
        if pausado:
            print(
                "MODO RASCUNHO ML: tenta criar pausado; se recusado, "
                "cria com preco de protecao e confirma pausa imediatamente."
            )

        decisao = anuncio.get("decisao_publicacao")

        if decisao == "AGUARDAR_DADOS":
            print(
                "AVISO: anúncio marcado como AGUARDAR_DADOS. "
                "A publicação será tentada mesmo assim; "
                "as proteções críticas continuam ativas."
            )

        nomes_imagens = anuncio.get(
            "imagens",
            [],
        )

        if not nomes_imagens:
            nomes_imagens = [
                caminho.name
                for caminho in sorted(pasta_imagens.iterdir())
                if caminho.suffix.lower()
                in {".jpg", ".jpeg", ".png"}
            ]

        caminhos_imagens = [
            pasta_imagens / nome
            for nome in nomes_imagens
        ]

        if not caminhos_imagens:
            raise RuntimeError(
                "Nenhuma imagem foi encontrada para publicação."
            )

        # Validação rápida ANTES do tratamento/upload das imagens.
        # Assim não gastamos tempo removendo fundo se o anúncio nem possui
        # os dados mínimos necessários para uma tentativa.
        dados_pre_publicacao = anuncio.get("anuncio", {})
        if not isinstance(dados_pre_publicacao, dict):
            dados_pre_publicacao = {}

        if not dados_pre_publicacao.get("category_id"):
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA: o anúncio não possui category_id."
            )

        preco_pre_publicacao = dados_pre_publicacao.get("preco")
        if (
            not pausado
            and (
                not isinstance(preco_pre_publicacao, (int, float))
                or isinstance(preco_pre_publicacao, bool)
                or preco_pre_publicacao <= 0
            )
        ):
            raise RuntimeError(
                "PUBLICAÇÃO BLOQUEADA: o anúncio ativo não possui preço válido."
            )

        titulo_pre_publicacao = self.montar_titulo_padrao(anuncio)
        print(f"Título preparado: {titulo_pre_publicacao}")

        token = obter_token_valido(
            renovar_se_necessario=True,
            timeout=self.timeout,
        )

        print("Validando proteção SEM CATÁLOGO...")
        protecao_catalogo = self.validar_categoria_sem_catalogo(
            str(dados_pre_publicacao.get("category_id") or ""),
            token,
        )
        print(
            "Proteção SEM CATÁLOGO aprovada. "
            f"Domínio: {protecao_catalogo.get('catalog_domain') or 'sem domínio de catálogo'}"
        )

        print("Preparando imagens com fundo branco...")

        picture_ids = []

        # As imagens tratadas existem somente durante esta etapa.
        # TemporaryDirectory remove tudo automaticamente ao sair do bloco,
        # inclusive quando ocorre uma exceção.
        with tempfile.TemporaryDirectory(
            prefix="ml_fundo_branco_"
        ) as pasta_temp_str:
            pasta_temp = Path(pasta_temp_str)

            imagens_tratadas: list[Path] = []

            for indice, caminho in enumerate(
                caminhos_imagens[:6],
                start=1,
            ):
                print(
                    f"Tratando fundo: {caminho.name}"
                )

                imagem_tratada = self.preparar_imagem_fundo_branco(
                    caminho_origem=caminho,
                    pasta_temporaria=pasta_temp,
                    indice=indice,
                )
                imagens_tratadas.append(imagem_tratada)

            if not imagens_tratadas:
                raise RuntimeError(
                    "Nenhuma imagem pôde ser preparada com fundo branco."
                )

            print("Enviando imagens tratadas...")

            for caminho in imagens_tratadas:
                print(f"Enviando: {caminho.name}")

                picture_ids.append(
                    self.upload_imagem(
                        caminho,
                        token,
                    )
                )

        print(
            "Imagens temporárias com fundo branco apagadas do computador."
        )
        print("Criando anúncio...")

        # Inject package dimensions from state into anuncio before creating item
        if metadados_estado:
            if "anuncio" not in anuncio:
                anuncio["anuncio"] = {}
            dimensoes = {
                "altura_embalagem": metadados_estado.get("altura_embalagem"),
                "comprimento_embalagem": metadados_estado.get("comprimento_embalagem"),
                "largura_embalagem": metadados_estado.get("largura_embalagem"),
                "peso_embalagem": metadados_estado.get("peso_embalagem"),
            }
            for k, v in dimensoes.items():
                if v:
                    anuncio["anuncio"][k] = v

        item = self.criar_item(
            anuncio,
            picture_ids,
            token,
            sku=sku,
            erro_dir=caminho_anuncio.parent,
            pausado=pausado,
        )

        item_id = item.get("id")

        if not item_id:
            raise RuntimeError(
                "O anúncio foi criado, mas não retornou item_id."
            )

        descricao = anuncio.get(
            "anuncio",
            {},
        ).get(
            "descricao",
            "",
        )

        avisos_rascunho: list[str] = []

        if descricao:
            print("Enviando descrição...")
            try:
                self.enviar_descricao(
                    item_id,
                    descricao,
                    token,
                )
            except Exception as exc:
                if not pausado:
                    raise
                avisos_rascunho.append(
                    "Descrição não enviada: "
                    f"{type(exc).__name__}: {exc}"
                )

        print("Verificando regras fixas do anúncio...")

        try:
            verificacao = self.verificar_regras_fixadas(
                item_id,
                token,
            )
        except Exception as exc:
            if not pausado:
                raise
            verificacao = {
                "premium_ok": False,
                "retirada_pessoal_ok": False,
                "condicao_usada_ok": False,
                "garantia_vendedor_ok": False,
                "garantia_tres_meses_ok": False,
                "sem_catalogo_ok": False,
                "erro_verificacao": f"{type(exc).__name__}: {exc}",
            }
            avisos_rascunho.append(
                "Não foi possível concluir a verificação pós-criação: "
                f"{type(exc).__name__}: {exc}"
            )

        regras_ok = all(
            verificacao[chave]
            for chave in (
                "premium_ok",
                "retirada_pessoal_ok",
                "condicao_usada_ok",
                "garantia_vendedor_ok",
                "garantia_tres_meses_ok",
                "sem_catalogo_ok",
            )
        )
        # frete_gratis_ok e me2_ok são opcionais - dependem da categoria suportar ME2
        frete_gratis_ok = verificacao.get("frete_gratis_ok", False)
        me2_ok = verificacao.get("me2_ok", False)
        
        if not regras_ok:
            self.pausar_item(
                item_id,
                token,
            )

            erro_regras = (
                caminho_anuncio.parent
                / "erro_regras_fixadas_ml.json"
            )

            erro_regras.write_text(
                json.dumps(
                    {
                        "item_id": item_id,
                        "verificacao": verificacao,
                        "acao": "ANUNCIO_PAUSADO_AUTOMATICAMENTE",
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            if pausado:
                avisos_rascunho.append(
                    "Uma ou mais regras fixas ainda precisam de revisão; "
                    "o item permaneceu pausado."
                )
                if not verificacao.get("sem_catalogo_ok", False):
                    avisos_rascunho.append(
                        "ATENÇÃO: a checagem pós-criação não confirmou "
                        "que o item ficou totalmente fora do catálogo. "
                        "Não ativar antes de revisar."
                    )
            else:
                if not verificacao.get("sem_catalogo_ok", False):
                    raise RuntimeError(
                        "PUBLICAÇÃO PAUSADA SEM CATÁLOGO: o Mercado Livre "
                        "associou ou sinalizou o item para catálogo "
                        f"(catalog_listing={verificacao.get('catalog_listing')}, "
                        f"catalog_product_id={verificacao.get('catalog_product_id')}, "
                        f"tags={verificacao.get('tags_catalogo_encontradas')}). "
                        "O item foi pausado automaticamente."
                    )

                raise RuntimeError(
                    "O anúncio foi criado, mas alguma regra fixa não foi "
                    "confirmada pelo Mercado Livre. Ele foi pausado "
                    "automaticamente. Veja erro_regras_fixadas_ml.json."
                )

        print("Adicionando compatibilidades confirmadas...")

        try:
            compatibilidades_resultado = self.adicionar_compatibilidades(
                item_id=item_id,
                anuncio=anuncio,
                token=token,
            )
        except Exception as exc:
            if not pausado:
                raise
            compatibilidades_resultado = {
                "compatibilidades_criadas": 0,
                "erro": f"{type(exc).__name__}: {exc}",
            }
            avisos_rascunho.append(
                "Compatibilidades não adicionadas: "
                f"{type(exc).__name__}: {exc}"
            )

        compatibilidades_path = (
            caminho_anuncio.parent
            / "resultado_compatibilidades_ml.json"
        )

        compatibilidades_path.write_text(
            json.dumps(
                compatibilidades_resultado,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        print(
            "Compatibilidades criadas: "
            f"{compatibilidades_resultado.get('compatibilidades_criadas', 0)}"
        )

        if decisao == "PUBLICAR_PAUSADO" and not pausado:
            print("Pausando anúncio...")
            self.pausar_item(
                item_id,
                token,
            )

        resultado = {
            "publicado": True,
            "item_id": item_id,
            "permalink": item.get("permalink"),
            "sku": str(sku or "").strip() or None,
            "decisao": decisao,
            "regras_fixadas": verificacao,
            "protecao_sem_catalogo": protecao_catalogo,
            "compatibilidades": compatibilidades_resultado,
            "status": (
                "paused"
                if pausado or decisao == "PUBLICAR_PAUSADO"
                else item.get("status")
            ),
            "rascunho_ml": bool(pausado),
            "modo_pausa": item.get("_modo_pausa"),
            "preco_guardia_criacao": item.get("_preco_guardia_criacao"),
            "preco_original": item.get("_preco_original"),
            "preco_original_restaurado": item.get(
                "_preco_original_restaurado"
            ),
            "avisos_rascunho": avisos_rascunho,
        }

        resultado_path = (
            caminho_anuncio.parent
            / "resultado_publicacao_ml.json"
        )

        resultado_path.write_text(
            json.dumps(
                resultado,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return resultado


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "anuncio_json",
        type=Path,
    )

    parser.add_argument(
        "pasta_imagens",
        type=Path,
    )

    parser.add_argument(
        "--confirmar-publicacao",
        action="store_true",
    )

    parser.add_argument(
        "--sku",
        type=str,
        default=None,
        help="SKU exato informado pelo usuário para o anúncio.",
    )

    argumentos = parser.parse_args()

    publicador = PublicadorMercadoLivre()

    resultado = publicador.publicar(
        caminho_anuncio=argumentos.anuncio_json.resolve(),
        pasta_imagens=argumentos.pasta_imagens.resolve(),
        confirmar=argumentos.confirmar_publicacao,
        sku=argumentos.sku,
    )

    print(
        json.dumps(
            resultado,
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()