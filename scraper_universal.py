"""
P.O.V.O. — Scraper Universal de Diário Oficial
=================================================
Adaptável a qualquer município.

Lê a estrutura detectada pelo módulo IMPLANTAÇÃO
e aplica a estratégia correta de scraping.

Arquitetura:
  DiarioUniversal (orquestrador)
    ├── EstrategiaAPI           — município tem API JSON
    ├── EstrategiaListagemHTML  — município tem página de listagem
    ├── EstrategiaPlataforma    — município usa sistema terceirizado
    └── EstrategiaGenericaCrawl — fallback: varre a página procurando PDFs

Cada estratégia implementa:
  - listar_edicoes(ano) → [{edicao, data, url_pagina, url_pdf?}]
  - extrair_url_pdf(edicao_info) → url do PDF

O orquestrador cuida de:
  - HTTP com retry/delay
  - Extração genérica de PDF de qualquer página
  - Download e validação de PDF
  - Filtragem por data
  - Nomeação padronizada de arquivos
"""
import re
import json
import time
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs, urlencode

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURAÇÃO POR MUNICÍPIO — lida do deploy/{slug}/deteccao.json
# ou de um dict passado direto
# ══════════════════════════════════════════════════════════════════════════════
class ConfigMunicipio:
    """Carrega e normaliza a configuração de um município."""

    def __init__(self, cfg: dict = None, deteccao_path: str = None):
        if cfg:
            self.cfg = cfg
        elif deteccao_path:
            self.cfg = json.loads(Path(deteccao_path).read_text(encoding="utf-8"))
        else:
            raise ValueError("Passe cfg (dict) ou deteccao_path (str)")

        # Normaliza campos obrigatórios
        self.municipio = self.cfg.get("municipio", "desconhecido")
        self.uf = self.cfg.get("uf", "XX")
        self.slug = re.sub(r'[^a-z0-9]', '_', self.municipio.lower())
        self.base_url = self.cfg.get("base_url", "").rstrip("/")
        self.tipo = self.cfg.get("tipo_estrutura", "generico")
        self.url_api = self.cfg.get("url_api")
        self.url_listagem = self.cfg.get("url_listagem") or self.cfg.get("diario_oficial")
        self.paginacao = self.cfg.get("paginacao")           # query_param, path_param
        self.param_paginacao = self.cfg.get("param_paginacao")  # page, pagina, p, etc.
        self.viewer_tipo = self.cfg.get("viewer_tipo")        # pdfjs, iframe, embed
        self.plataforma = self.cfg.get("plataforma")
        self.api_campos = self.cfg.get("_api_campos", [])
        self.api_amostra = self.cfg.get("_api_amostra", {})

    def __repr__(self):
        return f"<ConfigMunicipio {self.municipio}/{self.uf} tipo={self.tipo}>"


# ══════════════════════════════════════════════════════════════════════════════
# BASE HTTP — compartilhada por todas as estratégias
# ══════════════════════════════════════════════════════════════════════════════
class HTTPBase:
    """Funcionalidade HTTP compartilhada."""

    def __init__(self, config: ConfigMunicipio, callback=None):
        self.config = config
        self.callback = callback  # função emit(msg, level) opcional
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "pt-BR,pt;q=0.9",
        })
        self.timeout = 30
        self.delay = 2
        self.max_retries = 3

    def emit(self, msg, level="info"):
        logger.log(
            {"info": logging.INFO, "ok": logging.INFO,
             "warn": logging.WARNING, "error": logging.ERROR}.get(level, logging.INFO),
            msg
        )
        if self.callback:
            self.callback(msg, level)

    def _request(self, url: str, method="get", **kwargs) -> requests.Response:
        """Request com retries e delay educado."""
        for attempt in range(1, self.max_retries + 1):
            try:
                fn = getattr(self.session, method)
                resp = fn(url, timeout=self.timeout,
                          allow_redirects=True, **kwargs)
                resp.raise_for_status()
                time.sleep(self.delay)
                return resp
            except requests.RequestException as e:
                logger.warning(f"Tentativa {attempt}/{self.max_retries} para {url}: {e}")
                if attempt == self.max_retries:
                    raise
                time.sleep(self.delay * attempt)

    def _url_absoluta(self, url: str) -> str:
        """Garante URL absoluta."""
        if not url:
            return ""
        if url.startswith("http"):
            return url
        return urljoin(self.config.base_url, url)


# ══════════════════════════════════════════════════════════════════════════════
# EXTRATOR UNIVERSAL DE PDF — funciona em qualquer página
# ══════════════════════════════════════════════════════════════════════════════
class ExtratorPDF(HTTPBase):
    """
    Dado o HTML de uma página, encontra a URL do PDF embutido.
    Usa cadeia de 8 estratégias em ordem de confiabilidade.
    """

    def extrair_de_html(self, html: str, url_pagina: str = "") -> str | None:
        """Tenta todas as estratégias para achar PDF no HTML."""
        base = url_pagina or self.config.base_url

        estrategias = [
            ("viewer_pdfjs",    self._via_viewer_pdfjs),
            ("embed_iframe",    self._via_embed_iframe),
            ("uploads_path",    self._via_uploads_path),
            ("url_absoluta",    self._via_url_absoluta_pdf),
            ("path_relativo",   self._via_path_relativo_pdf),
            ("link_download",   self._via_link_download),
            ("data_attribute",  self._via_data_attribute),
            ("onclick_js",      self._via_onclick_js),
        ]

        for nome, fn in estrategias:
            try:
                resultado = fn(html, base)
                if resultado:
                    logger.info(f"PDF via [{nome}]: {resultado[:80]}")
                    return resultado
            except Exception as e:
                logger.debug(f"Estrategia [{nome}] falhou: {e}")

        return None

    def extrair_de_url(self, url: str) -> str | None:
        """Acessa uma URL e tenta encontrar o PDF."""
        try:
            resp = self._request(url)
            # Se a própria resposta é PDF
            ct = resp.headers.get("Content-Type", "")
            if "pdf" in ct.lower() or resp.content[:5] == b"%PDF-":
                return url
            return self.extrair_de_html(resp.text, url)
        except Exception as e:
            logger.error(f"Erro ao extrair PDF de {url}: {e}")
            return None

    # ---- Estratégias individuais ----

    def _via_viewer_pdfjs(self, html, base):
        """PDF.js: viewer.html?file=/uploads/xxx.pdf"""
        match = re.search(r'file=([^"\'&\s]+\.pdf)', html)
        if match:
            return self._url_absoluta(match.group(1))
        # Variante: defaultUrl ou url param
        match = re.search(r'(?:defaultUrl|pdfUrl|documentUrl)\s*[=:]\s*["\']([^"\']+\.pdf)', html)
        if match:
            return self._url_absoluta(match.group(1))
        return None

    def _via_embed_iframe(self, html, base):
        """Tags embed, iframe, object com src/data .pdf"""
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all(["embed", "iframe", "object"]):
            src = tag.get("src") or tag.get("data", "")
            if ".pdf" in src.lower():
                url = self._url_absoluta(src)
                # Se é um viewer do Google, extrai URL real
                match = re.search(r'url=([^&]+\.pdf)', src)
                if match:
                    from urllib.parse import unquote
                    return unquote(match.group(1))
                return url
        return None

    def _via_uploads_path(self, html, base):
        """/uploads/...pdf — padrão de muitas prefeituras"""
        match = re.search(r'(/uploads/[^"\'\s<>]+\.pdf)', html, re.I)
        if match:
            return self._url_absoluta(match.group(1))
        # Variantes: /arquivos/, /documentos/, /files/, /media/
        match = re.search(
            r'(/(uploads|arquivos|documentos|files|media|anexos|download)/[^"\'\s<>]+\.pdf)',
            html, re.I
        )
        if match:
            return self._url_absoluta(match.group(1))
        return None

    def _via_url_absoluta_pdf(self, html, base):
        """Qualquer URL absoluta .pdf no HTML."""
        matches = re.findall(r'(https?://[^"\'\s<>]+\.pdf)', html, re.I)
        if matches:
            # Prefere URLs do mesmo domínio
            dominio = urlparse(base).hostname
            for m in matches:
                if dominio and dominio in m:
                    return m
            return matches[0]
        return None

    def _via_path_relativo_pdf(self, html, base):
        """Paths relativos com .pdf em atributos href/src."""
        match = re.search(
            r'(?:href|src)\s*=\s*["\']([^"\'<>\s]+\.pdf)["\']',
            html, re.I
        )
        if match:
            return self._url_absoluta(match.group(1))
        return None

    def _via_link_download(self, html, base):
        """Links com texto 'download', 'baixar', 'pdf'."""
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a.get("href", "")
            texto = a.get_text(strip=True).lower()
            title = a.get("title", "").lower()
            classes = " ".join(a.get("class", []))

            # Prioriza link de download explícito
            eh_download = (
                "download" in href.lower() or
                "baixar" in texto or "download" in texto or
                "download" in classes or
                a.get("download") is not None
            )
            if eh_download:
                url = self._url_absoluta(href)
                if ".pdf" in url.lower() or "download" in url.lower():
                    return url

            # Link com ícone PDF (muitos sites usam)
            img = a.find("img")
            if img:
                img_src = img.get("src", "").lower()
                img_alt = img.get("alt", "").lower()
                if "pdf" in img_src or "pdf" in img_alt:
                    return self._url_absoluta(href)

        return None

    def _via_data_attribute(self, html, base):
        """data-url, data-pdf, data-file etc."""
        match = re.search(
            r'data-(?:url|pdf|file|src|href)\s*=\s*["\']([^"\']+\.pdf)',
            html, re.I
        )
        if match:
            return self._url_absoluta(match.group(1))
        return None

    def _via_onclick_js(self, html, base):
        """onclick="window.open('/path/to/file.pdf')"."""
        matches = re.findall(
            r'onclick\s*=\s*["\'].*?(?:open|href|location)\s*[\(=]\s*["\']([^"\']+\.pdf)',
            html, re.I
        )
        if matches:
            return self._url_absoluta(matches[0])
        return None


# ══════════════════════════════════════════════════════════════════════════════
# ESTRATÉGIAS DE SCRAPING
# ══════════════════════════════════════════════════════════════════════════════
class EstrategiaBase(ABC):
    """Interface base para estratégias de scraping."""

    def __init__(self, http: HTTPBase, extrator: ExtratorPDF, config: ConfigMunicipio):
        self.http = http
        self.extrator = extrator
        self.config = config

    @abstractmethod
    def listar_edicoes(self, ano: int = None, max_paginas: int = 5) -> list[dict]:
        """
        Retorna lista de edições encontradas.
        Cada item: {
            "edicao": str,       # número ou ID
            "data": str,         # "2026-03-26" ou "2026-03-26 18:02:00"
            "url_pagina": str,   # URL da página da edição (pode ser None)
            "url_pdf": str,      # URL direta do PDF (se já conhecida, senão None)
            "titulo": str,       # texto/título da edição
        }
        """
        pass

    @abstractmethod
    def extrair_url_pdf(self, edicao: dict) -> str | None:
        """Dado um item de listar_edicoes, retorna URL do PDF."""
        pass


class EstrategiaAPI(EstrategiaBase):
    """
    Município com API de dados abertos (JSON).
    Ex: Ilhabela → /portal/dados-abertos/diario-oficial/2026
    """

    def listar_edicoes(self, ano: int = None, max_paginas: int = 5) -> list[dict]:
        if ano is None:
            ano = datetime.now().year

        url_api = self.config.url_api
        if not url_api:
            return []

        # Tenta com ano e sem ano
        urls_tentar = []
        # Se a URL já termina com /YYYY, substitui
        if re.search(r'/\d{4}$', url_api):
            base_api = re.sub(r'/\d{4}$', '', url_api)
            urls_tentar.append(f"{base_api}/{ano}")
        else:
            urls_tentar.append(f"{url_api}/{ano}")
            urls_tentar.append(url_api)

        for url in urls_tentar:
            try:
                self.http.emit(f">> API: {url}")
                resp = self.http._request(url)
                data = resp.json()
            except Exception as e:
                self.http.emit(f">> API falhou: {e}", "warn")
                continue

            # Normaliza: pode ser dict com "dados" ou lista direta
            if isinstance(data, dict):
                items = (data.get("dados") or data.get("data")
                         or data.get("items") or data.get("results")
                         or data.get("edicoes") or [])
            elif isinstance(data, list):
                items = data
            else:
                continue

            if not items:
                continue

            edicoes = []
            for item in items:
                edicao = self._normalizar_item_api(item)
                if edicao:
                    edicoes.append(edicao)

            if edicoes:
                self.http.emit(f">> API: {len(edicoes)} edicoes em {ano}", "ok")
                return edicoes

        return []

    def _normalizar_item_api(self, item: dict) -> dict | None:
        """Normaliza item de API para formato padrão."""
        if not isinstance(item, dict):
            return None

        # Tenta vários nomes de campo para cada dado
        edicao = (item.get("edicao") or item.get("numero") or
                  item.get("edition") or item.get("id") or
                  item.get("num") or "")

        data = (item.get("data") or item.get("date") or
                item.get("data_publicacao") or item.get("published_at") or
                item.get("created_at") or item.get("dt_publicacao") or "")

        url_pdf = (item.get("url_pdf") or item.get("pdf") or
                   item.get("arquivo") or item.get("file") or
                   item.get("link_pdf") or item.get("download") or None)

        url_pagina = (item.get("url") or item.get("link") or
                      item.get("url_pagina") or item.get("permalink") or None)

        titulo = (item.get("titulo") or item.get("title") or
                  item.get("descricao") or item.get("description") or
                  f"Edição {edicao}")

        if url_pdf:
            url_pdf = self.http._url_absoluta(url_pdf)
        if url_pagina:
            url_pagina = self.http._url_absoluta(url_pagina)

        return {
            "edicao": str(edicao),
            "data": str(data),
            "url_pagina": url_pagina,
            "url_pdf": url_pdf,
            "titulo": str(titulo),
        }

    def extrair_url_pdf(self, edicao: dict) -> str | None:
        # Se a API já deu o PDF direto
        if edicao.get("url_pdf"):
            return edicao["url_pdf"]

        # Se tem URL da página, tenta extrair PDF dela
        if edicao.get("url_pagina"):
            return self.extrator.extrair_de_url(edicao["url_pagina"])

        return None


class EstrategiaListagemHTML(EstrategiaBase):
    """
    Município com página HTML de listagem.
    Suporta paginação por query param, path param, ou nenhuma.
    """

    def listar_edicoes(self, ano: int = None, max_paginas: int = 5) -> list[dict]:
        url_base = self.config.url_listagem
        if not url_base:
            return []

        edicoes = []
        urls_visitadas = set()

        for pagina in range(1, max_paginas + 1):
            url = self._montar_url_pagina(url_base, pagina)
            if url in urls_visitadas:
                break
            urls_visitadas.add(url)

            self.http.emit(f">> Pagina {pagina}: {url[:70]}...")

            try:
                resp = self.http._request(url)
                html = resp.text
                soup = BeautifulSoup(html, "html.parser")
            except Exception as e:
                self.http.emit(f">> Erro na pagina {pagina}: {e}", "warn")
                break

            novos = self._extrair_edicoes_da_pagina(soup, html, url)

            if not novos:
                self.http.emit(f">> Pagina {pagina}: nenhuma edicao nova, parando")
                break

            edicoes.extend(novos)
            self.http.emit(f">> Pagina {pagina}: +{len(novos)} edicoes")

            # Tenta achar link "próxima página" se não temos padrão de paginação
            if not self.config.paginacao:
                prox = self._achar_proxima_pagina(soup)
                if prox and prox not in urls_visitadas:
                    url_base = prox  # Usa como base na próxima iteração
                else:
                    break

        self.http.emit(f">> Total: {len(edicoes)} edicoes encontradas", "ok")
        return edicoes

    def _montar_url_pagina(self, url_base: str, pagina: int) -> str:
        """Monta URL da página N baseado no tipo de paginação."""
        if pagina == 1:
            return url_base

        tipo = self.config.paginacao
        param = self.config.param_paginacao

        if tipo == "query_param" and param:
            # ?page=2 ou ?pagina=2
            parsed = urlparse(url_base)
            qs = parse_qs(parsed.query)
            qs[param] = [str(pagina)]
            novo_qs = urlencode(qs, doseq=True)
            return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{novo_qs}"

        elif tipo == "path_param":
            if param == "ilhabela_style":
                # /diario-oficial/1/0/0/0/0  → /diario-oficial/2/0/0/0/0
                return re.sub(r'/\d+(/\d+/\d+/\d+/\d+)$',
                              f'/{pagina}\\1', url_base)
            else:
                # /pagina/2 ou /page/2
                if re.search(r'/\d+/?$', url_base):
                    return re.sub(r'/\d+/?$', f'/{pagina}', url_base)
                return f"{url_base.rstrip('/')}/{pagina}"

        # Sem paginação conhecida — tenta heurística
        if re.search(r'[?&]page=\d+', url_base):
            return re.sub(r'([?&])page=\d+', f'\\1page={pagina}', url_base)

        return url_base  # Não sabe paginar

    def _extrair_edicoes_da_pagina(self, soup: BeautifulSoup, html: str, url_pagina: str) -> list[dict]:
        """Extrai edições de uma página de listagem HTML."""
        edicoes = []
        vistos = set()

        # Procura links que parecem edições do DO
        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            texto = link.get_text(strip=True)
            url = self.http._url_absoluta(href)

            # Ignora links irrelevantes
            if not href or href in ("#", "javascript:void(0)"):
                continue

            # Detecta se é uma edição
            edicao_info = self._detectar_edicao_em_link(url, texto, link)
            if edicao_info and edicao_info["edicao"] not in vistos:
                vistos.add(edicao_info["edicao"])
                edicoes.append(edicao_info)

        # Se não achou por links, tenta por tabelas
        if not edicoes:
            edicoes = self._extrair_de_tabela(soup)

        # Se não achou por tabelas, tenta por cards/divs
        if not edicoes:
            edicoes = self._extrair_de_cards(soup)

        return edicoes

    def _detectar_edicao_em_link(self, url: str, texto: str, link_tag) -> dict | None:
        """Determina se um link é uma edição do DO."""
        combinado = f"{texto} {url}".lower()

        # Padrão 1: "Edição nº 1790" ou "Ed. 1790"
        match = re.search(r'(?:edi[çc][ãa]o|ed\.?)\s*n?[ºo°]?\s*(\d+)', combinado, re.I)
        if match:
            num = match.group(1)
            data = self._extrair_data_de_texto(texto)
            return {
                "edicao": num,
                "data": data or "",
                "url_pagina": url,
                "url_pdf": url if ".pdf" in url.lower() else None,
                "titulo": texto[:100],
            }

        # Padrão 2: URL contém /ver/NNN ou /edicao/NNN
        match = re.search(r'/(?:ver|edicao|view|edition)/(\d+)', url)
        if match:
            num = match.group(1)
            data = self._extrair_data_de_texto(texto)
            return {
                "edicao": num,
                "data": data or "",
                "url_pagina": url,
                "url_pdf": None,
                "titulo": texto[:100] or f"Edição {num}",
            }

        # Padrão 3: Link é PDF com "diario" no nome
        if ".pdf" in url.lower() and any(t in url.lower() for t in
                                          ["diario", "dom", "edicao", "oficial"]):
            # Tenta extrair número da edição do nome do arquivo
            match = re.search(r'(?:ed|edicao|n)?[_\-]?(\d{2,})', urlparse(url).path, re.I)
            num = match.group(1) if match else f"pdf_{hash(url) % 10000}"
            data = self._extrair_data_de_texto(texto)
            return {
                "edicao": num,
                "data": data or "",
                "url_pagina": url,
                "url_pdf": url,
                "titulo": texto[:100] or Path(urlparse(url).path).stem,
            }

        # Padrão 4: Texto contém "diário" e parece ser item de lista
        container = link_tag.find_parent(["li", "tr", "div", "article"])
        if container:
            container_text = container.get_text(strip=True).lower()
            if any(t in container_text for t in ["diário", "diario", "edição", "edicao"]):
                # Tenta extrair número
                match = re.search(r'n[ºo°]?\s*(\d+)', container_text)
                if match:
                    num = match.group(1)
                    data = self._extrair_data_de_texto(container_text)
                    return {
                        "edicao": num,
                        "data": data or "",
                        "url_pagina": url,
                        "url_pdf": url if ".pdf" in url.lower() else None,
                        "titulo": texto[:100],
                    }

        return None

    def _extrair_de_tabela(self, soup: BeautifulSoup) -> list[dict]:
        """Extrai edições de tabelas HTML."""
        edicoes = []
        for table in soup.find_all("table"):
            for row in table.find_all("tr"):
                cells = row.find_all(["td", "th"])
                if len(cells) < 2:
                    continue

                texto_row = row.get_text(strip=True).lower()
                if not any(t in texto_row for t in ["diário", "diario", "edição", "edicao", ".pdf"]):
                    continue

                # Procura link de PDF na row
                link = row.find("a", href=True)
                if link:
                    href = self.http._url_absoluta(link.get("href", ""))
                    texto = row.get_text(strip=True)
                    match = re.search(r'(\d+)', texto)
                    if match:
                        data = self._extrair_data_de_texto(texto)
                        edicoes.append({
                            "edicao": match.group(1),
                            "data": data or "",
                            "url_pagina": href,
                            "url_pdf": href if ".pdf" in href.lower() else None,
                            "titulo": texto[:100],
                        })
        return edicoes

    def _extrair_de_cards(self, soup: BeautifulSoup) -> list[dict]:
        """Extrai edições de layouts card/div."""
        edicoes = []
        # Procura divs que parecem cards de edição
        for container in soup.find_all(["div", "article", "li"], class_=True):
            classes = " ".join(container.get("class", []))
            if not any(c in classes.lower() for c in
                       ["item", "card", "post", "entry", "edicao", "diario", "result"]):
                continue

            texto = container.get_text(strip=True)
            if not any(t in texto.lower() for t in ["diário", "diario", "edição", "edicao"]):
                continue

            link = container.find("a", href=True)
            if link:
                href = self.http._url_absoluta(link.get("href", ""))
                match = re.search(r'(\d{2,})', texto)
                if match:
                    data = self._extrair_data_de_texto(texto)
                    edicoes.append({
                        "edicao": match.group(1),
                        "data": data or "",
                        "url_pagina": href,
                        "url_pdf": href if ".pdf" in href.lower() else None,
                        "titulo": texto[:100],
                    })
        return edicoes

    def _achar_proxima_pagina(self, soup: BeautifulSoup) -> str | None:
        """Procura link de 'próxima página' na página."""
        for a in soup.find_all("a", href=True):
            texto = a.get_text(strip=True).lower()
            title = a.get("title", "").lower()
            classes = " ".join(a.get("class", [])).lower()
            rel = a.get("rel", [])

            if ("next" in rel or "próx" in texto or "prox" in texto or
                    "next" in texto or ">" == texto or "»" == texto or
                    "next" in classes):
                return self.http._url_absoluta(a["href"])
        return None

    def _extrair_data_de_texto(self, texto: str) -> str:
        """Extrai data de um texto em vários formatos."""
        # DD/MM/YYYY
        match = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', texto)
        if match:
            d, m, a = match.groups()
            return f"{a}-{m.zfill(2)}-{d.zfill(2)}"
        # YYYY-MM-DD
        match = re.search(r'(\d{4})-(\d{2})-(\d{2})', texto)
        if match:
            return match.group(0)
        # DD de MMMMM de YYYY
        meses = {"janeiro": "01", "fevereiro": "02", "março": "03", "marco": "03",
                 "abril": "04", "maio": "05", "junho": "06", "julho": "07",
                 "agosto": "08", "setembro": "09", "outubro": "10",
                 "novembro": "11", "dezembro": "12"}
        match = re.search(r'(\d{1,2})\s*de\s*(\w+)\s*de\s*(\d{4})', texto.lower())
        if match:
            d, mes_nome, a = match.groups()
            m = meses.get(mes_nome, "01")
            return f"{a}-{m}-{d.zfill(2)}"
        return ""

    def extrair_url_pdf(self, edicao: dict) -> str | None:
        if edicao.get("url_pdf"):
            return edicao["url_pdf"]
        if edicao.get("url_pagina"):
            return self.extrator.extrair_de_url(edicao["url_pagina"])
        return None


class EstrategiaPlataforma(EstrategiaBase):
    """
    Município usa plataforma terceirizada (1DOC, e-Diário, DOEM, etc.).
    Implementação base — delega para sub-handlers conforme plataforma.
    """

    def listar_edicoes(self, ano: int = None, max_paginas: int = 5) -> list[dict]:
        plataforma = (self.config.plataforma or "").lower()
        url = self.config.url_listagem or self.config.base_url

        self.http.emit(f">> Plataforma: {self.config.plataforma}")

        # Para plataformas desconhecidas, usa estratégia genérica de HTML
        fallback = EstrategiaListagemHTML(self.http, self.extrator, self.config)
        return fallback.listar_edicoes(ano, max_paginas)

    def extrair_url_pdf(self, edicao: dict) -> str | None:
        if edicao.get("url_pdf"):
            return edicao["url_pdf"]
        if edicao.get("url_pagina"):
            return self.extrator.extrair_de_url(edicao["url_pagina"])
        return None


class EstrategiaGenericaCrawl(EstrategiaBase):
    """
    Fallback: varre a página do DO procurando qualquer PDF
    que pareça ser edição do Diário Oficial.
    """

    def listar_edicoes(self, ano: int = None, max_paginas: int = 3) -> list[dict]:
        url = self.config.url_listagem or self.config.base_url
        if not url:
            return []

        self.http.emit(">> Modo generico: varrendo pagina por PDFs...")

        edicoes = []
        try:
            resp = self.http._request(url)
            html = resp.text
            soup = BeautifulSoup(html, "html.parser")
        except Exception as e:
            self.http.emit(f">> Erro: {e}", "error")
            return []

        # Coleta TODOS os links da página
        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            full_url = self.http._url_absoluta(href)
            texto = link.get_text(strip=True)

            # PDF direto
            if ".pdf" in full_url.lower():
                match = re.search(r'(\d{2,})', texto + " " + href)
                num = match.group(1) if match else f"doc_{len(edicoes)+1}"
                edicoes.append({
                    "edicao": num,
                    "data": "",
                    "url_pagina": full_url,
                    "url_pdf": full_url,
                    "titulo": texto[:100] or Path(urlparse(full_url).path).stem,
                })
                continue

            # Página que pode conter PDF
            texto_lower = texto.lower()
            if any(t in texto_lower for t in
                   ["diário", "diario", "edição", "edicao", "download",
                    "visualizar", "ver", "abrir"]):
                match = re.search(r'(\d{2,})', texto)
                if match:
                    edicoes.append({
                        "edicao": match.group(1),
                        "data": "",
                        "url_pagina": full_url,
                        "url_pdf": None,
                        "titulo": texto[:100],
                    })

        self.http.emit(f">> Generico: {len(edicoes)} candidatos encontrados")
        return edicoes[:30]  # Limita

    def extrair_url_pdf(self, edicao: dict) -> str | None:
        if edicao.get("url_pdf"):
            return edicao["url_pdf"]
        if edicao.get("url_pagina"):
            return self.extrator.extrair_de_url(edicao["url_pagina"])
        return None


# ══════════════════════════════════════════════════════════════════════════════
# ORQUESTRADOR PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════
class DiarioUniversal:
    """
    Scraper universal de Diário Oficial.

    Uso:
        config = ConfigMunicipio(cfg=deteccao_json)
        scraper = DiarioUniversal(config)
        resultados = scraper.coletar(dias=7)
    """

    def __init__(self, config: ConfigMunicipio, callback=None,
                 pdf_dir: Path = None):
        self.config = config
        self.http = HTTPBase(config, callback)
        self.extrator = ExtratorPDF(config, callback)
        self.callback = callback

        # Diretório de PDFs
        if pdf_dir:
            self.pdf_dir = pdf_dir
        else:
            base = Path(__file__).parent
            self.pdf_dir = base / "data" / "pdfs"
        self.pdf_dir.mkdir(parents=True, exist_ok=True)

        # Seleciona estratégia
        self.estrategia = self._selecionar_estrategia()

    def _selecionar_estrategia(self) -> EstrategiaBase:
        """Escolhe a melhor estratégia baseado na detecção."""
        tipo = self.config.tipo

        mapa = {
            "api_dados_abertos": EstrategiaAPI,
            "listagem_html":     EstrategiaListagemHTML,
            "plataforma_externa": EstrategiaPlataforma,
            "pdf_direto":        EstrategiaGenericaCrawl,
            "generico":          EstrategiaGenericaCrawl,
        }

        classe = mapa.get(tipo, EstrategiaGenericaCrawl)
        nome = classe.__name__
        self.http.emit(f">> Estrategia: {nome} (tipo={tipo})")
        return classe(self.http, self.extrator, self.config)

    def emit(self, msg, level="info"):
        self.http.emit(msg, level)

    # ------------------------------------------------------------------
    # Filtragem por data
    # ------------------------------------------------------------------
    def _filtrar_por_data(self, edicoes: list[dict], dias: int) -> list[dict]:
        """Filtra edições dos últimos N dias."""
        if dias <= 0:
            return edicoes

        limite = datetime.now() - timedelta(days=dias)
        recentes = []

        for ed in edicoes:
            data_str = ed.get("data", "")
            if not data_str:
                # Sem data = inclui (não podemos saber)
                recentes.append(ed)
                continue

            try:
                # Tenta vários formatos
                for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"]:
                    try:
                        data = datetime.strptime(data_str[:19], fmt)
                        if data >= limite:
                            recentes.append(ed)
                        break
                    except ValueError:
                        continue
                else:
                    # Não conseguiu parsear — inclui
                    recentes.append(ed)
            except Exception:
                recentes.append(ed)

        return recentes

    # ------------------------------------------------------------------
    # Download de PDF
    # ------------------------------------------------------------------
    def _baixar_pdf(self, url: str, edicao: str, force: bool = False) -> Path | None:
        """Baixa PDF e salva com nome padronizado."""
        slug = self.config.slug
        filename = f"do_{slug}_ed{edicao}.pdf"
        filepath = self.pdf_dir / filename

        if filepath.exists() and filepath.stat().st_size > 500 and not force:
            self.emit(f">> Ed. {edicao}: PDF ja existe ({filepath.stat().st_size:,} bytes)")
            return filepath

        if filepath.exists() and filepath.stat().st_size < 500:
            filepath.unlink()

        self.emit(f">> Baixando ed. {edicao}: {url[:70]}...")

        try:
            resp = self.http._request(url)
        except Exception as e:
            self.emit(f">> Erro ao baixar: {e}", "error")
            return None

        content = resp.content
        content_type = resp.headers.get("Content-Type", "")

        # Valida se é PDF
        is_pdf = ("pdf" in content_type.lower() or content[:5] == b"%PDF-")

        if not is_pdf:
            # Tenta seguir redirecionamentos no HTML
            html_text = content.decode("utf-8", errors="ignore")

            # Meta-refresh
            match = re.search(
                r'<meta[^>]*http-equiv=["\']refresh["\'][^>]*'
                r'content=["\'][^"\']*url=([^"\'>\s]+)',
                html_text, re.IGNORECASE
            )
            if match:
                redirect_url = self.http._url_absoluta(match.group(1))
                try:
                    resp2 = self.http._request(redirect_url)
                    if resp2.content[:5] == b"%PDF-":
                        content = resp2.content
                        is_pdf = True
                except Exception:
                    pass

            # PDF no HTML
            if not is_pdf:
                pdf_url_extraido = self.extrator.extrair_de_html(html_text, url)
                if pdf_url_extraido:
                    try:
                        resp2 = self.http._request(pdf_url_extraido)
                        if resp2.content[:5] == b"%PDF-":
                            content = resp2.content
                            is_pdf = True
                    except Exception:
                        pass

            if not is_pdf:
                self.emit(f">> Ed. {edicao}: conteudo nao e PDF", "warn")
                return None

        filepath.write_bytes(content)
        self.emit(f">> Ed. {edicao}: salvo ({len(content):,} bytes)", "ok")

        try:
            from sync import registrar_pdf
            registrar_pdf(filepath, content)
        except ImportError:
            pass

        return filepath

    # ------------------------------------------------------------------
    # Pipeline principal
    # ------------------------------------------------------------------
    def coletar(
        self,
        dias: int = 7,
        edicao_especifica: str = None,
        force: bool = False,
        max_paginas: int = 5,
    ) -> list[dict]:
        """
        Pipeline principal de coleta.

        Retorna lista de dicts compatível com o pipeline do P.O.V.O.:
        [{
            "edicao": str,
            "data": str,
            "pdf_path": Path,
            "url_original": str,
            "download_url": str,
        }]
        """
        resultados = []

        self.emit(f"=== Coleta: {self.config.municipio}/{self.config.uf} ===")
        self.emit(f">> Estrutura: {self.config.tipo}")

        # 1. Lista edições
        ano = datetime.now().year
        edicoes = self.estrategia.listar_edicoes(ano, max_paginas)

        if not edicoes and ano > 2020:
            self.emit(">> Tentando ano anterior...")
            edicoes = self.estrategia.listar_edicoes(ano - 1, 2)

        if not edicoes:
            self.emit(">> Nenhuma edicao encontrada", "warn")
            return []

        # 2. Filtra
        if edicao_especifica:
            edicoes = [e for e in edicoes if str(e["edicao"]) == str(edicao_especifica)]
        else:
            edicoes = self._filtrar_por_data(edicoes, dias)

        if not edicoes:
            self.emit(">> Nenhuma edicao no periodo", "warn")
            return []

        self.emit(f">> {len(edicoes)} edicao(oes) para processar")

        # 3. Para cada edição: PDF URL → download
        for ed in edicoes:
            num = ed["edicao"]

            # Extrai URL do PDF
            pdf_url = self.estrategia.extrair_url_pdf(ed)

            if not pdf_url:
                self.emit(f">> Ed. {num}: PDF nao encontrado", "warn")
                continue

            # Baixa
            pdf_path = self._baixar_pdf(pdf_url, num, force)

            if pdf_path:
                resultados.append({
                    "edicao": num,
                    "data": ed.get("data", ""),
                    "pdf_path": pdf_path,
                    "url_original": ed.get("url_pagina", pdf_url),
                    "download_url": pdf_url,
                })

        self.emit(f">> Coleta finalizada: {len(resultados)} edicoes baixadas", "ok")
        return resultados

    # ------------------------------------------------------------------
    # Teste rápido — usado pela GUI de implantação
    # ------------------------------------------------------------------
    def teste_rapido(self, max_edicoes: int = 2) -> dict:
        """
        Teste rápido: lista edições e tenta baixar 1-2 PDFs.
        Retorna dict com resultado do teste.
        """
        self.emit("=== TESTE RÁPIDO ===")

        resultado = {
            "municipio": self.config.municipio,
            "tipo_estrutura": self.config.tipo,
            "edicoes_encontradas": 0,
            "pdfs_baixados": 0,
            "pdfs_validos": 0,
            "edicoes_amostra": [],
            "erros": [],
            "sucesso": False,
        }

        # Lista edições
        try:
            edicoes = self.estrategia.listar_edicoes(max_paginas=2)
            resultado["edicoes_encontradas"] = len(edicoes)
            resultado["edicoes_amostra"] = [
                {"edicao": e["edicao"], "data": e["data"], "titulo": e["titulo"][:50]}
                for e in edicoes[:5]
            ]
        except Exception as e:
            resultado["erros"].append(f"Listar edições: {e}")
            self.emit(f">> Erro ao listar: {e}", "error")
            return resultado

        if not edicoes:
            resultado["erros"].append("Nenhuma edição encontrada")
            return resultado

        # Tenta baixar PDFs
        for ed in edicoes[:max_edicoes]:
            try:
                pdf_url = self.estrategia.extrair_url_pdf(ed)
                if pdf_url:
                    resultado["pdfs_baixados"] += 1
                    pdf_path = self._baixar_pdf(pdf_url, ed["edicao"])
                    if pdf_path and pdf_path.stat().st_size > 500:
                        resultado["pdfs_validos"] += 1
                else:
                    resultado["erros"].append(f"Ed. {ed['edicao']}: PDF não encontrado")
            except Exception as e:
                resultado["erros"].append(f"Ed. {ed['edicao']}: {e}")

        resultado["sucesso"] = resultado["pdfs_validos"] > 0
        nivel = "ok" if resultado["sucesso"] else "warn"
        self.emit(
            f">> Teste: {resultado['edicoes_encontradas']} edições, "
            f"{resultado['pdfs_validos']} PDFs válidos",
            nivel
        )
        return resultado


# ══════════════════════════════════════════════════════════════════════════════
# CLI STANDALONE
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(
        description="P.O.V.O. — Scraper Universal de Diário Oficial"
    )
    parser.add_argument("--deteccao", type=str, required=True,
                        help="Caminho do deteccao.json gerado pelo implantacao.py")
    parser.add_argument("--dias", type=int, default=7,
                        help="Processar edições dos últimos N dias")
    parser.add_argument("--edicao", type=str, default=None,
                        help="Processar edição específica")
    parser.add_argument("--teste", action="store_true",
                        help="Modo teste rápido (baixa só 2 edições)")
    parser.add_argument("--force", action="store_true",
                        help="Forçar re-download")

    args = parser.parse_args()

    config = ConfigMunicipio(deteccao_path=args.deteccao)
    scraper = DiarioUniversal(config)

    if args.teste:
        result = scraper.teste_rapido()
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    else:
        resultados = scraper.coletar(
            dias=args.dias,
            edicao_especifica=args.edicao,
            force=args.force,
        )
        print(f"\n{'='*50}")
        print(f"Resultados: {len(resultados)} edições baixadas")
        for r in resultados:
            print(f"  Ed. {r['edicao']} — {r['data']} — {r['pdf_path']}")
