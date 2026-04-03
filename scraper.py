"""
Scraper do Diário Oficial de Ilhabela.

Navega pelo site da prefeitura, identifica edições novas
e baixa os PDFs correspondentes.
"""
import re
import time
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from config import (
    BASE_URL,
    DIARIO_LISTAGEM_URL,
    DIARIO_DADOS_ABERTOS_URL,
    PDF_DIR,
    REQUEST_TIMEOUT,
    REQUEST_DELAY,
    MAX_RETRIES,
    USER_AGENT,
)

logger = logging.getLogger(__name__)


class DiarioScraper:
    """Faz scraping do Diário Oficial de Ilhabela."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "pt-BR,pt;q=0.9",
        })

    def _request(self, url: str, **kwargs) -> requests.Response:
        """Faz uma request com retries e delay educado."""
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = self.session.get(
                    url, timeout=REQUEST_TIMEOUT, allow_redirects=True, **kwargs
                )
                resp.raise_for_status()
                time.sleep(REQUEST_DELAY)
                return resp
            except requests.RequestException as e:
                logger.warning(
                    f"Tentativa {attempt}/{MAX_RETRIES} falhou para {url}: {e}"
                )
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(REQUEST_DELAY * attempt)

    # ------------------------------------------------------------------
    # 1. Listar edições via API de Dados Abertos
    # ------------------------------------------------------------------
    def listar_edicoes(self, ano: int = None) -> list[dict]:
        """
        Consulta a API de dados abertos e retorna lista de edições.
        Cada item: {"edicao": "1790", "data": "2026-03-26 18:02:00", ...}
        """
        if ano is None:
            ano = datetime.now().year

        url = f"{DIARIO_DADOS_ABERTOS_URL}/{ano}"
        logger.info(f"Consultando dados abertos: {url}")

        resp = self._request(url)
        data = resp.json()
        edicoes = data.get("dados", [])
        logger.info(f"Encontradas {len(edicoes)} edições em {ano}")
        return edicoes

    def filtrar_edicoes_recentes(
        self, edicoes: list[dict], dias: int = 7
    ) -> list[dict]:
        """Filtra edições publicadas nos últimos N dias."""
        limite = datetime.now() - timedelta(days=dias)
        recentes = []
        for ed in edicoes:
            data_pub = datetime.strptime(ed["data"], "%Y-%m-%d %H:%M:%S")
            if data_pub >= limite:
                recentes.append(ed)
        logger.info(
            f"{len(recentes)} edições nos últimos {dias} dias"
        )
        return recentes

    # ------------------------------------------------------------------
    # 2. Mapear edições para IDs de visualização (ver_id)
    # ------------------------------------------------------------------
    def mapear_edicoes_para_ver_ids(self, max_paginas: int = 3) -> dict:
        """
        Faz scraping das páginas de listagem e retorna mapa:
        {numero_edicao: ver_id}

        Exemplo: {"1790": "3533", "1789": "3532", ...}
        """
        mapa = {}

        for pagina in range(1, max_paginas + 1):
            url = f"{DIARIO_LISTAGEM_URL}/{pagina}/0/0/0/0"
            logger.info(f"Scraping listagem página {pagina}: {url}")

            try:
                resp = self._request(url)
                soup = BeautifulSoup(resp.text, "html.parser")

                for link in soup.find_all("a", href=True):
                    href = link.get("href", "")
                    match_ver = re.search(r"/diario-oficial/ver/(\d+)", href)
                    if not match_ver:
                        continue

                    ver_id = match_ver.group(1)
                    texto = link.get_text(strip=True)
                    match_ed = re.search(r"Edi[çc][ãa]o\s*n[ºo°]\s*(\d+)", texto)

                    if not match_ed:
                        container = link.find_parent(["div", "li", "article", "a"])
                        if container:
                            texto = container.get_text()
                            match_ed = re.search(
                                r"Edi[çc][ãa]o\s*n[ºo°]\s*(\d+)", texto
                            )

                    if match_ed:
                        num_edicao = match_ed.group(1)
                        if num_edicao not in mapa:
                            mapa[num_edicao] = ver_id

            except Exception as e:
                logger.error(f"Erro na página {pagina}: {e}")
                break

        logger.info(f"Mapeadas {len(mapa)} edições para ver_ids")
        return mapa

    # ------------------------------------------------------------------
    # 3. Extrair URL real do PDF da página de visualização
    # ------------------------------------------------------------------
    def extrair_url_pdf(self, ver_id: str) -> str | None:
        """
        Acessa a página /diario-oficial/ver/{ver_id} e extrai
        a URL real do PDF embutido no viewer PDF.js.
        """
        url = f"{BASE_URL}/portal/diario-oficial/ver/{ver_id}"
        logger.info(f"Buscando URL do PDF na página: {url}")

        try:
            resp = self._request(url)
            html = resp.text

            # Estratégia 1: Procura 'file=' no viewer PDF.js
            # Padrão: viewer.html?file=/uploads/diario_xxx.pdf
            match = re.search(r'file=([^"\'&\s]+\.pdf)', html)
            if match:
                pdf_url = match.group(1)
                if not pdf_url.startswith("http"):
                    pdf_url = f"{BASE_URL}{pdf_url}"
                logger.info(f"PDF encontrado via 'file=': {pdf_url}")
                return pdf_url

            # Estratégia 2: Procura em tags embed/iframe/object
            soup = BeautifulSoup(html, "html.parser")
            for tag in soup.find_all(["embed", "iframe", "object"]):
                src = tag.get("src") or tag.get("data", "")
                if ".pdf" in src.lower():
                    if not src.startswith("http"):
                        src = f"{BASE_URL}{src}"
                    logger.info(f"PDF encontrado via tag {tag.name}: {src}")
                    return src

            # Estratégia 3: Procura /uploads/...pdf no HTML
            match = re.search(r'(/uploads/[^"\'\s<>]+\.pdf)', html)
            if match:
                pdf_url = f"{BASE_URL}{match.group(1)}"
                logger.info(f"PDF encontrado via /uploads/: {pdf_url}")
                return pdf_url

            # Estratégia 4: Procura qualquer URL .pdf no HTML
            matches = re.findall(r'(https?://[^"\'\s<>]+\.pdf)', html)
            if matches:
                pdf_url = matches[0]
                logger.info(f"PDF encontrado via regex genérico: {pdf_url}")
                return pdf_url

            # Estratégia 5: Procura padrão diario*.pdf (path relativo)
            match = re.search(
                r'(["\'])(/[^"\'<>\s]*?diario[^"\'<>\s]*?\.pdf)\1',
                html, re.IGNORECASE
            )
            if match:
                pdf_url = f"{BASE_URL}{match.group(2)}"
                logger.info(f"PDF encontrado via padrão diario*.pdf: {pdf_url}")
                return pdf_url

            # Estratégia 6: Procura link de download na página
            for a in soup.find_all("a", href=True):
                href = a.get("href", "")
                text = a.get_text(strip=True).lower()
                if "download" in href or "baixar" in text:
                    if not href.startswith("http"):
                        href = f"{BASE_URL}{href}"
                    logger.info(f"Link de download encontrado: {href}")
                    return href

            logger.warning(f"Nenhuma URL de PDF encontrada na página ver/{ver_id}")
            return None

        except Exception as e:
            logger.error(f"Erro ao extrair PDF de ver/{ver_id}: {e}")
            return None

    # ------------------------------------------------------------------
    # 4. Baixar PDF
    # ------------------------------------------------------------------
    def baixar_pdf(self, url: str, edicao: str) -> Path | None:
        """Baixa um PDF e salva localmente. Retorna o caminho."""
        filename = f"diario_ilhabela_ed{edicao}.pdf"
        filepath = PDF_DIR / filename

        if filepath.exists() and filepath.stat().st_size > 500:
            logger.info(f"PDF já existe e parece válido: {filepath}")
            return filepath

        logger.info(f"Baixando edição {edicao}: {url}")

        try:
            resp = self._request(url)
        except Exception as e:
            logger.error(f"Erro ao baixar: {e}")
            return None

        content = resp.content
        content_type = resp.headers.get("Content-Type", "")

        # Verifica se é realmente um PDF
        is_pdf = (
            "pdf" in content_type.lower()
            or content[:5] == b"%PDF-"
        )

        if not is_pdf:
            logger.warning(
                f"Conteúdo não é PDF (Content-Type: {content_type}, "
                f"tamanho: {len(content)} bytes). "
                f"Tentando seguir redirecionamento..."
            )

            html_text = content.decode("utf-8", errors="ignore")

            # Procura meta-refresh
            match = re.search(
                r'<meta[^>]*http-equiv=["\']refresh["\'][^>]*'
                r'content=["\'][^"\']*url=([^"\'>\s]+)',
                html_text, re.IGNORECASE
            )
            if match:
                redirect_url = match.group(1)
                if not redirect_url.startswith("http"):
                    redirect_url = f"{BASE_URL}{redirect_url}"
                logger.info(f"Seguindo meta-refresh: {redirect_url}")
                try:
                    resp2 = self._request(redirect_url)
                    if resp2.content[:5] == b"%PDF-":
                        content = resp2.content
                        is_pdf = True
                except Exception:
                    pass

            # Procura link direto para PDF no HTML
            if not is_pdf:
                match = re.search(
                    r'(https?://[^"\'<>\s]+\.pdf)', html_text
                )
                if match:
                    pdf_url = match.group(1)
                    logger.info(f"Seguindo link PDF no HTML: {pdf_url}")
                    try:
                        resp2 = self._request(pdf_url)
                        if resp2.content[:5] == b"%PDF-":
                            content = resp2.content
                            is_pdf = True
                    except Exception:
                        pass

            if not is_pdf:
                logger.error(
                    f"Não foi possível obter PDF válido para edição {edicao}"
                )
                return None

        filepath.write_bytes(content)
        logger.info(f"Salvo: {filepath} ({len(content):,} bytes)")

        try:
            from sync import registrar_pdf
            registrar_pdf(filepath, content)
        except ImportError:
            pass

        return filepath

    # ------------------------------------------------------------------
    # 5. Pipeline completo
    # ------------------------------------------------------------------
    def coletar(
        self,
        dias: int = 7,
        edicao_especifica: str = None,
        force: bool = False,
    ) -> list[dict]:
        """
        Pipeline principal de coleta.
        """
        resultados = []

        # 1) Lista edições recentes via API
        ano_atual = datetime.now().year
        edicoes = self.listar_edicoes(ano_atual)

        if dias > 30:
            try:
                edicoes += self.listar_edicoes(ano_atual - 1)
            except Exception:
                pass

        # 2) Filtra por período ou edição específica
        if edicao_especifica:
            edicoes = [e for e in edicoes if e["edicao"] == str(edicao_especifica)]
            if not edicoes:
                logger.warning(f"Edição {edicao_especifica} não encontrada na API")
                return []
        else:
            edicoes = self.filtrar_edicoes_recentes(edicoes, dias)

        if not edicoes:
            logger.info("Nenhuma edição para processar.")
            return []

        # 3) Mapeia edições para ver_ids
        logger.info("Mapeando edições para páginas de visualização...")
        mapa_ver = self.mapear_edicoes_para_ver_ids(max_paginas=3)

        # 4) Para cada edição: encontra o PDF e baixa
        for ed in edicoes:
            num = ed["edicao"]
            ver_id = mapa_ver.get(num)

            if not ver_id:
                logger.warning(f"Edição {num}: ver_id não encontrado. Pulando...")
                continue

            # Extrai URL real do PDF
            pdf_url = self.extrair_url_pdf(ver_id)

            if not pdf_url:
                logger.error(f"Edição {num}: URL do PDF não encontrada")
                continue

            # Apaga arquivo inválido anterior (se houver)
            filepath_anterior = PDF_DIR / f"diario_ilhabela_ed{num}.pdf"
            if force and filepath_anterior.exists():
                filepath_anterior.unlink()
            elif (
                filepath_anterior.exists()
                and filepath_anterior.stat().st_size < 500
            ):
                logger.info(f"Removendo PDF inválido anterior: {filepath_anterior}")
                filepath_anterior.unlink()

            # Baixa o PDF
            pdf_path = self.baixar_pdf(pdf_url, num)

            if pdf_path:
                ver_url = f"{BASE_URL}/portal/diario-oficial/ver/{ver_id}"
                resultados.append({
                    "edicao": num,
                    "data": ed["data"],
                    "pdf_path": pdf_path,
                    "url_original": ver_url,
                    "download_url": pdf_url,
                })

        logger.info(f"Coleta finalizada: {len(resultados)} edições baixadas")
        return resultados


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    scraper = DiarioScraper()

    # Teste: lista edições
    edicoes = scraper.listar_edicoes()
    print(f"\nÚltimas 5 edições:")
    for ed in edicoes[:5]:
        print(f"  Edição {ed['edicao']} - {ed['data']}")

    # Teste: mapeia para ver_ids
    mapa = scraper.mapear_edicoes_para_ver_ids(max_paginas=1)
    print(f"\nMapa (primeiras 5):")
    for num, vid in list(mapa.items())[:5]:
        print(f"  Ed. {num} → ver/{vid}")

    # Teste: extrai URL do PDF
    if mapa:
        primeiro_num, primeiro_vid = next(iter(mapa.items()))
        print(f"\nTestando extração de PDF para edição {primeiro_num}...")
        pdf_url = scraper.extrair_url_pdf(primeiro_vid)
        print(f"  URL do PDF: {pdf_url}")
