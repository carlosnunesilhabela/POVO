"""
P.O.V.O. — IMPLANTAÇÃO
========================
Assistente de implantação do P.O.V.O. para qualquer município.

Detecta automaticamente a estrutura do Diário Oficial,
gera config personalizada e testa o scraper.

Uso:
    python implantacao.py
    Abre http://localhost:5001 no navegador
"""
import json
import re
import time
import logging
import threading
import queue
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from flask import Flask, Response, jsonify, request, render_template_string

# ══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ══════════════════════════════════════════════════════════════════════════════
app = Flask(__name__)
status_queue = queue.Queue()
is_running = False
BASE_DIR = Path(__file__).parent

logger = logging.getLogger("implantacao")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9",
}
TIMEOUT = 20
DELAY = 1.5

# Estados brasileiros
ESTADOS_BR = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal",
    "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
    "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais",
    "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco",
    "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
    "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe",
    "TO": "Tocantins",
}


# ══════════════════════════════════════════════════════════════════════════════
# STATUS / SSE
# ══════════════════════════════════════════════════════════════════════════════
def emit(msg, level="info", **extra):
    data = {
        "msg": msg, "level": level,
        "time": datetime.now().strftime("%H:%M:%S"),
    }
    data.update(extra)
    status_queue.put(json.dumps(data, ensure_ascii=False))


def _get(url, session=None, **kw):
    """Request com retry e delay educado."""
    s = session or requests
    for tentativa in range(1, 4):
        try:
            r = s.get(url, headers=HEADERS, timeout=TIMEOUT,
                      allow_redirects=True, **kw)
            r.raise_for_status()
            time.sleep(DELAY)
            return r
        except requests.RequestException as e:
            if tentativa == 3:
                raise
            time.sleep(DELAY * tentativa)


# ══════════════════════════════════════════════════════════════════════════════
# DETECTOR DE DIÁRIO OFICIAL
# ══════════════════════════════════════════════════════════════════════════════
class DiarioDetector:
    """
    Detecta automaticamente a estrutura do Diário Oficial
    de um site de prefeitura.

    Estratégias de detecção:
    1. Links diretos para /diario-oficial, /diario_oficial, /dom, etc.
    2. API de dados abertos (/dados-abertos/diario-oficial)
    3. Subdomínios (diariooficial.municipio.gov.br)
    4. Iframes para sistemas terceirizados (e-diário, 1doc, etc.)
    5. Links para PDFs dentro de listagens paginadas
    """

    # Padrões de URL conhecidos para Diários Oficiais
    PADROES_URL_DO = [
        "/diario-oficial",
        "/diario_oficial",
        "/dom",
        "/diario-oficial-eletronico",
        "/diario-oficial-do-municipio",
        "/portal/diario-oficial",
        "/legislacao/diario-oficial",
        "/publicacoes/diario-oficial",
        "/transparencia/diario-oficial",
        "/imprensa-oficial",
        "/jornaloficial",
        "/jornal-oficial",
        "/jornal_oficial",
    ]

    # Padrões de API de dados abertos
    PADROES_API = [
        "/portal/dados-abertos/diario-oficial",
        "/api/diario-oficial",
        "/api/v1/diario",
        "/dados-abertos/diario",
    ]

    # Plataformas terceirizadas comuns
    PLATAFORMAS_TERCEIRIZADAS = [
        {"nome": "e-Diário",      "pattern": r"ediario\."},
        {"nome": "1DOC",          "pattern": r"1doc\.com"},
        {"nome": "Doem Online",   "pattern": r"doem\.org"},
        {"nome": "Diário Municial","pattern": r"diariomunicipal\.com"},
        {"nome": "Imprensa Oficial","pattern": r"imprensaoficial\."},
        {"nome": "AROM",          "pattern": r"arom\.com"},
        {"nome": "Diário AM",     "pattern": r"diariomunicipal\."},
        {"nome": "IOE-SP",        "pattern": r"imprensaoficial\.com\.br"},
        {"nome": "Portal Municipal","pattern": r"portalmunicipal\."},
        {"nome": "eCrie",          "pattern": r"ecrie\.com"},
    ]

    def __init__(self, base_url: str, municipio: str, uf: str):
        self.base_url = base_url.rstrip("/")
        self.municipio = municipio
        self.uf = uf
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.resultados = {
            "municipio": municipio,
            "uf": uf,
            "base_url": self.base_url,
            "diario_oficial": None,
            "tipo_estrutura": None,  # "api_dados_abertos", "listagem_html", "plataforma_externa", "pdf_direto"
            "url_listagem": None,
            "url_api": None,
            "url_pdf_exemplo": None,
            "plataforma": None,
            "paginacao": None,       # "query_param", "path_param", "js_scroll", "nenhuma"
            "param_paginacao": None,
            "padrao_pdf_url": None,
            "viewer_tipo": None,     # "pdfjs", "iframe", "link_direto", "embed"
            "links_encontrados": [],
            "pdfs_encontrados": [],
            "erros": [],
            "confianca": 0,          # 0-100
        }

    def detectar(self) -> dict:
        """Pipeline completo de detecção."""
        emit(f">> Acessando {self.base_url}...")

        # 1. Acessa a página principal
        try:
            resp = _get(self.base_url, self.session)
            html_principal = resp.text
            emit(f">> Pagina principal carregada ({len(html_principal)} chars)")
        except Exception as e:
            emit(f">> ERRO ao acessar site: {e}", "error")
            self.resultados["erros"].append(f"Acesso falhou: {e}")
            return self.resultados

        soup = BeautifulSoup(html_principal, "html.parser")

        # 2. Procura links para Diário Oficial na página principal
        emit(">> Buscando link do Diario Oficial na pagina principal...")
        url_do = self._encontrar_link_do(soup)

        if not url_do:
            # Tenta padrões conhecidos direto
            emit(">> Link nao encontrado na pagina. Testando URLs padrao...")
            url_do = self._testar_urls_padrao()

        if not url_do:
            emit(">> Tentando subdomínios conhecidos...")
            url_do = self._testar_subdominios()

        if not url_do:
            emit(">> AVISO: Diario Oficial nao encontrado automaticamente", "warn")
            self.resultados["erros"].append("DO não encontrado automaticamente")
            self.resultados["confianca"] = 5
            return self.resultados

        self.resultados["diario_oficial"] = url_do
        emit(f">> Diario Oficial encontrado: {url_do}", "ok")

        # 3. Analisa a página do DO
        emit(">> Analisando estrutura da pagina do DO...")
        self._analisar_pagina_do(url_do)

        # 4. Tenta API de dados abertos
        emit(">> Verificando API de dados abertos...")
        self._testar_api_dados_abertos()

        # 5. Detecta PDFs
        emit(">> Buscando PDFs de exemplo...")
        self._detectar_pdfs(url_do)

        # 6. Calcula confiança
        self._calcular_confianca()

        emit(f">> Deteccao concluida. Confianca: {self.resultados['confianca']}%", "ok")
        return self.resultados

    def _encontrar_link_do(self, soup: BeautifulSoup) -> str | None:
        """Procura link do DO na página principal."""
        termos_do = [
            "diário oficial", "diario oficial",
            "diário municipal", "diario municipal",
            "d.o.m", "dom", "imprensa oficial",
            "diário eletrônico", "diario eletronico",
            "jornal oficial",
        ]

        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            texto = link.get_text(strip=True).lower()
            title = link.get("title", "").lower()

            combinado = f"{texto} {title} {href.lower()}"

            for termo in termos_do:
                if termo in combinado:
                    url = href
                    if not url.startswith("http"):
                        url = urljoin(self.base_url, url)

                    # Verifica se não é âncora vazia ou javascript
                    if url.startswith("javascript:") or url == "#":
                        continue

                    self.resultados["links_encontrados"].append({
                        "url": url, "texto": texto[:80],
                        "match": termo,
                    })
                    return url

        return None

    def _testar_urls_padrao(self) -> str | None:
        """Testa URLs padrão conhecidas."""
        for padrao in self.PADROES_URL_DO:
            url = f"{self.base_url}{padrao}"
            try:
                resp = self.session.head(url, timeout=10, allow_redirects=True)
                if resp.status_code < 400:
                    emit(f"   >> Encontrado: {padrao}")
                    return url
            except Exception:
                pass
            time.sleep(0.5)
        return None

    def _testar_subdominios(self) -> str | None:
        """Testa subdomínios comuns para DO."""
        parsed = urlparse(self.base_url)
        dominio_base = parsed.hostname

        # Extrai o domínio sem www
        if dominio_base.startswith("www."):
            dominio_base = dominio_base[4:]

        subdominios = [
            f"diariooficial.{dominio_base}",
            f"dom.{dominio_base}",
            f"do.{dominio_base}",
            f"imprensaoficial.{dominio_base}",
        ]

        for sub in subdominios:
            url = f"https://{sub}"
            try:
                resp = self.session.head(url, timeout=8, allow_redirects=True)
                if resp.status_code < 400:
                    emit(f"   >> Subdominio encontrado: {sub}")
                    return url
            except Exception:
                pass
            time.sleep(0.3)

        return None

    def _analisar_pagina_do(self, url_do: str):
        """Analisa a estrutura da página do Diário Oficial."""
        try:
            resp = _get(url_do, self.session)
            html = resp.text
            soup = BeautifulSoup(html, "html.parser")
        except Exception as e:
            emit(f"   >> Erro ao analisar pagina DO: {e}", "warn")
            self.resultados["erros"].append(f"Erro ao analisar DO: {e}")
            return

        # Detecta plataforma terceirizada
        for plat in self.PLATAFORMAS_TERCEIRIZADAS:
            if re.search(plat["pattern"], html, re.I):
                self.resultados["plataforma"] = plat["nome"]
                self.resultados["tipo_estrutura"] = "plataforma_externa"
                emit(f"   >> Plataforma detectada: {plat['nome']}")
                break

        # Detecta iframe para plataforma externa
        for iframe in soup.find_all(["iframe", "embed", "object"]):
            src = iframe.get("src") or iframe.get("data", "")
            if src and any(re.search(p["pattern"], src, re.I) for p in self.PLATAFORMAS_TERCEIRIZADAS):
                self.resultados["plataforma"] = "iframe externo"
                self.resultados["tipo_estrutura"] = "plataforma_externa"
                self.resultados["url_listagem"] = src
                emit(f"   >> iframe externo: {src[:80]}")
                break

        # Detecta paginação
        pag_patterns = [
            (r'[?&]page=\d+', "query_param", "page"),
            (r'[?&]pagina=\d+', "query_param", "pagina"),
            (r'[?&]p=\d+', "query_param", "p"),
            (r'/pagina/\d+', "path_param", "/pagina/"),
            (r'/page/\d+', "path_param", "/page/"),
            (r'/\d+/\d+/\d+/\d+/\d+$', "path_param", "ilhabela_style"),
        ]

        for pattern, tipo, param in pag_patterns:
            # Procura em links da página
            for link in soup.find_all("a", href=True):
                href = link.get("href", "")
                if re.search(pattern, href):
                    self.resultados["paginacao"] = tipo
                    self.resultados["param_paginacao"] = param
                    emit(f"   >> Paginacao detectada: {tipo} ({param})")
                    break
            if self.resultados["paginacao"]:
                break

        # Detecta viewer de PDF
        if 'viewer.html' in html or 'pdfjs' in html.lower() or 'pdf.js' in html.lower():
            self.resultados["viewer_tipo"] = "pdfjs"
            emit("   >> Viewer: PDF.js")
        elif soup.find("iframe", src=re.compile(r'\.pdf', re.I)):
            self.resultados["viewer_tipo"] = "iframe"
            emit("   >> Viewer: iframe")
        elif soup.find("embed", src=re.compile(r'\.pdf', re.I)):
            self.resultados["viewer_tipo"] = "embed"
            emit("   >> Viewer: embed")

        # Detecta padrão de URL de edição/visualização
        ver_patterns = [
            r'/diario-oficial/ver/(\d+)',
            r'/diario-oficial/edicao/(\d+)',
            r'/dom/ver/(\d+)',
            r'/edicao/(\d+)',
            r'/visualizar/(\d+)',
        ]
        for vp in ver_patterns:
            matches = re.findall(vp, html)
            if matches:
                self.resultados["url_listagem"] = url_do
                emit(f"   >> Padrao de edicoes encontrado: {vp[:40]}")
                break

        # Se não detectou tipo ainda
        if not self.resultados["tipo_estrutura"]:
            self.resultados["tipo_estrutura"] = "listagem_html"
            self.resultados["url_listagem"] = url_do

    def _testar_api_dados_abertos(self):
        """Testa se existe API de dados abertos."""
        ano = datetime.now().year

        for padrao in self.PADROES_API:
            for sufixo in [f"/{ano}", "", "/lista"]:
                url = f"{self.base_url}{padrao}{sufixo}"
                try:
                    resp = self.session.get(url, timeout=10, allow_redirects=True)
                    if resp.status_code < 400:
                        try:
                            data = resp.json()
                            if isinstance(data, (dict, list)):
                                self.resultados["url_api"] = url
                                self.resultados["tipo_estrutura"] = "api_dados_abertos"
                                emit(f"   >> API encontrada: {url}", "ok")

                                # Tenta extrair amostra
                                if isinstance(data, dict):
                                    dados = data.get("dados", data.get("data", data.get("items", [])))
                                else:
                                    dados = data

                                if isinstance(dados, list) and len(dados) > 0:
                                    amostra = dados[0]
                                    emit(f"   >> Campos da API: {list(amostra.keys())[:8]}")
                                    self.resultados["_api_amostra"] = amostra
                                    self.resultados["_api_campos"] = list(amostra.keys())

                                return
                        except (json.JSONDecodeError, ValueError):
                            pass
                except Exception:
                    pass
                time.sleep(0.3)

    def _detectar_pdfs(self, url_do: str):
        """Encontra PDFs de exemplo na página do DO."""
        try:
            resp = _get(url_do, self.session)
            html = resp.text
        except Exception:
            return

        # Procura URLs de PDF
        pdf_urls = set()

        # Padrão 1: URLs absolutas de PDF
        for match in re.findall(r'(https?://[^"\'\s<>]+\.pdf)', html, re.I):
            pdf_urls.add(match)

        # Padrão 2: URLs relativas de PDF
        for match in re.findall(r'(["\'])(/[^"\'<>\s]+\.pdf)\1', html, re.I):
            pdf_urls.add(urljoin(self.base_url, match[1]))

        # Padrão 3: file= no viewer
        for match in re.findall(r'file=([^"\'&\s]+\.pdf)', html, re.I):
            url = match if match.startswith("http") else urljoin(self.base_url, match)
            pdf_urls.add(url)

        # Padrão 4: uploads com PDF
        for match in re.findall(r'(/uploads/[^"\'<>\s]+\.pdf)', html, re.I):
            pdf_urls.add(urljoin(self.base_url, match))

        # Padrão 5: Links com texto sugestivo
        soup = BeautifulSoup(html, "html.parser")
        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            texto = link.get_text(strip=True).lower()
            if any(p in texto for p in ["download", "baixar", "pdf", "edição", "edicao", "visualizar"]):
                url = href if href.startswith("http") else urljoin(self.base_url, href)
                if ".pdf" in url.lower() or "download" in url.lower():
                    pdf_urls.add(url)

        self.resultados["pdfs_encontrados"] = list(pdf_urls)[:10]

        if pdf_urls:
            # Tenta detectar padrão no nome dos PDFs
            for pdf_url in list(pdf_urls)[:3]:
                path = urlparse(pdf_url).path
                # Tenta detectar padrão: diario_NOME_edNNN.pdf
                match = re.search(r'(diario|dom|edicao|ed)[_\-]?(\w+)[_\-]?(\d+)', path, re.I)
                if match:
                    self.resultados["padrao_pdf_url"] = f"{match.group(0)}*.pdf"
                    break

            self.resultados["url_pdf_exemplo"] = list(pdf_urls)[0]
            emit(f"   >> {len(pdf_urls)} PDF(s) encontrado(s)")
        else:
            emit("   >> Nenhum PDF encontrado diretamente", "warn")

    def _calcular_confianca(self):
        """Calcula score de confiança da detecção."""
        score = 0
        r = self.resultados

        if r["diario_oficial"]:
            score += 25
        if r["tipo_estrutura"] == "api_dados_abertos":
            score += 30
        elif r["tipo_estrutura"] == "listagem_html":
            score += 15
        elif r["tipo_estrutura"] == "plataforma_externa":
            score += 20
        if r["pdfs_encontrados"]:
            score += 20
        if r["paginacao"]:
            score += 10
        if r["viewer_tipo"]:
            score += 10
        if r["url_api"]:
            score += 10
        if not r["erros"]:
            score += 5

        r["confianca"] = min(score, 100)


# ══════════════════════════════════════════════════════════════════════════════
# GERADOR DE CONFIG
# ══════════════════════════════════════════════════════════════════════════════
class ConfigGenerator:
    """Gera config.py e scraper.py personalizados para o município."""

    @staticmethod
    def gerar_config(deteccao: dict) -> str:
        municipio = deteccao["municipio"].title()
        uf = deteccao["uf"].upper()
        base_url = deteccao["base_url"]
        slug = re.sub(r'[^a-z0-9]', '_', municipio.lower())

        url_api = deteccao.get("url_api", "")
        url_listagem = deteccao.get("url_listagem", "")

        config = f'''"""
Configurações do P.O.V.O. — {municipio}/{uf}
Gerado automaticamente em {datetime.now().strftime("%Y-%m-%d %H:%M")}
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# === Município ===
MUNICIPIO = "{municipio}"
UF = "{uf}"
SLUG = "{slug}"

# === Diretórios ===
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
PDF_DIR = DATA_DIR / "pdfs"
REPORTS_DIR = DATA_DIR / "reports"

PDF_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# === API Anthropic ===
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = "claude-sonnet-4-20250514"

# === URLs do site de {municipio} ===
BASE_URL = "{base_url}"
'''

        if url_api:
            config += f'DIARIO_API_URL = "{url_api}"\n'
        if url_listagem:
            config += f'DIARIO_LISTAGEM_URL = "{url_listagem}"\n'

        # Adiciona URLs derivadas se detectou padrões
        if deteccao.get("tipo_estrutura") == "api_dados_abertos" and url_api:
            # Tenta derivar padrão da API
            base_api = re.sub(r'/\d{4}$', '', url_api)
            config += f'DIARIO_DADOS_ABERTOS_URL = "{base_api}"\n'

        config += f'''
# === Scraping ===
REQUEST_TIMEOUT = 30
REQUEST_DELAY = 2
MAX_RETRIES = 3
USER_AGENT = (
    "Mozilla/5.0 (compatible; {slug}Monitor/1.0; "
    "+https://github.com/povo-{slug})"
)

# === Estrutura detectada ===
TIPO_ESTRUTURA_DO = "{deteccao.get('tipo_estrutura', 'desconhecido')}"
PAGINACAO_TIPO = "{deteccao.get('paginacao', 'desconhecido')}"
PAGINACAO_PARAM = "{deteccao.get('param_paginacao', '')}"
VIEWER_TIPO = "{deteccao.get('viewer_tipo', 'desconhecido')}"
'''

        if deteccao.get("plataforma"):
            config += f'PLATAFORMA_EXTERNA = "{deteccao["plataforma"]}"\n'

        config += '''
# === 10 Categorias de Monitoramento ===
# Categorias universais — mesmas para qualquer município.
# Importadas do config base do P.O.V.O. se disponível.
try:
    from config import CATEGORIAS
except ImportError:
    CATEGORIAS = {
        "inexigibilidade": {
            "nome": "Inexigibilidade e Dispensa de Licitacao",
            "prioridade": "critica",
            "keywords": ["inexigibilidade", "dispensa de licitacao", "contratacao direta",
                         "art. 74", "art. 75", "fornecedor exclusivo"],
            "alertas_regras": ["Inexigibilidade acima de R$ 50.000"],
        },
        "desapropriacao": {
            "nome": "Desapropriacoes",
            "prioridade": "critica",
            "keywords": ["desapropriacao", "utilidade publica", "decreto expropriatorio"],
            "alertas_regras": ["Qualquer decreto de desapropriacao"],
        },
        "obras": {
            "nome": "Obras e Servicos de Engenharia",
            "prioridade": "alta",
            "keywords": ["obra", "engenharia", "pavimentacao", "construcao", "reforma"],
            "alertas_regras": ["Pavimentacao acima de R$ 300.000"],
        },
        "licitacoes": {
            "nome": "Licitacoes e Contratos",
            "prioridade": "alta",
            "keywords": ["licitacao", "pregao", "contrato", "aditivo", "edital"],
            "alertas_regras": ["Aditivo acima de 25% do valor original"],
        },
        "decretos": {
            "nome": "Decretos do Prefeito",
            "prioridade": "alta",
            "keywords": ["decreto", "decreta", "regulamenta"],
            "alertas_regras": ["Decreto que altera estrutura de secretarias"],
        },
        "nomeacoes": {
            "nome": "Nomeacoes e Exoneracoes",
            "prioridade": "alta",
            "keywords": ["nomeacao", "exoneracao", "cargo em comissao"],
            "alertas_regras": ["Troca de secretarios ou diretores"],
        },
        "disciplinar": {
            "nome": "Processos Disciplinares",
            "prioridade": "alta",
            "keywords": ["sindicancia", "PAD", "processo administrativo disciplinar"],
            "alertas_regras": ["PAD contra ocupante de cargo de chefia"],
        },
        "meioambiente": {
            "nome": "Meio Ambiente e Urbanismo",
            "prioridade": "media",
            "keywords": ["licenca ambiental", "zoneamento", "plano diretor", "impacto ambiental"],
            "alertas_regras": ["Alteracao de zoneamento"],
        },
        "financas": {
            "nome": "Financas e Orcamento",
            "prioridade": "media",
            "keywords": ["credito suplementar", "empenho", "liquidacao", "LOA", "LDO", "PPA"],
            "alertas_regras": ["Credito suplementar acima de R$ 500.000"],
        },
        "ferias": {
            "nome": "Ferias e Licencas (resumo)",
            "prioridade": "baixa",
            "keywords": ["ferias", "licenca", "afastamento"],
            "alertas_regras": [],
        },
    }

# === Relatorio ===
RELATORIO_FORMATO = "markdown"
'''
        return config

    @staticmethod
    def gerar_resumo_deteccao(det: dict) -> dict:
        """Gera resumo legível da detecção."""
        return {
            "municipio": det["municipio"],
            "uf": det["uf"],
            "site": det["base_url"],
            "do_url": det.get("diario_oficial", "Não encontrado"),
            "estrutura": det.get("tipo_estrutura", "Desconhecida"),
            "plataforma": det.get("plataforma", "Site próprio"),
            "api": det.get("url_api", "Não detectada"),
            "paginacao": det.get("paginacao", "Não detectada"),
            "viewer": det.get("viewer_tipo", "Não detectado"),
            "pdfs": len(det.get("pdfs_encontrados", [])),
            "confianca": det.get("confianca", 0),
            "erros": det.get("erros", []),
        }


# ══════════════════════════════════════════════════════════════════════════════
# BUSCADOR DE URL DA PREFEITURA
# ══════════════════════════════════════════════════════════════════════════════
class PrefeituraBuscador:
    """Busca a URL oficial da prefeitura de um município."""

    PADROES_URL = [
        "https://www.{slug}.{uf}.gov.br",
        "https://{slug}.{uf}.gov.br",
        "https://www.prefeitura{slug}.{uf}.gov.br",
        "https://www.prefeitura.{slug}.{uf}.gov.br",
        "https://www.pm{slug}.{uf}.gov.br",
        "https://www.prefeitura{slug}.com.br",
    ]

    @staticmethod
    def buscar(municipio: str, uf: str) -> list[dict]:
        """Retorna URLs candidatas para a prefeitura."""
        slug = re.sub(r'[^a-z]', '', municipio.lower()
                       .replace("ã", "a").replace("á", "a").replace("â", "a")
                       .replace("é", "e").replace("ê", "e")
                       .replace("í", "i").replace("ó", "o").replace("ô", "o")
                       .replace("ú", "u").replace("ç", "c"))
        uf_lower = uf.lower()

        candidatas = []

        for padrao in PrefeituraBuscador.PADROES_URL:
            url = padrao.format(slug=slug, uf=uf_lower)
            try:
                resp = requests.head(url, headers=HEADERS, timeout=8,
                                     allow_redirects=True)
                if resp.status_code < 400:
                    final_url = resp.url
                    candidatas.append({
                        "url": final_url,
                        "pattern": padrao,
                        "status": resp.status_code,
                        "confianca": "alta",
                    })
                    emit(f"   >> Encontrado: {final_url}", "ok")
            except Exception:
                pass
            time.sleep(0.3)

        return candidatas


# ══════════════════════════════════════════════════════════════════════════════
# IMPLANTADOR — gera deploy/{slug}/ (config + detecção, sem cópia de .py)
# ══════════════════════════════════════════════════════════════════════════════
class Implantador:
    """
    Configura um novo município no P.O.V.O.

    Gera deploy/{slug}/ com:
      - config.py (configuração municipal)
      - deteccao.json (estrutura do diário)

    O código é único — não copia .py. Para rodar outro município,
    basta clonar o repo e setar POVO_MUNICIPIO={slug} no .env.
    """

    def __init__(self, deteccao: dict, config_py: str, origem: Path = None):
        self.deteccao = deteccao
        self.config_py = config_py
        self.municipio = deteccao.get("municipio", "Novo")
        self.uf = deteccao.get("uf", "XX")
        self.slug = re.sub(r'[^a-zA-Z0-9]', '_',
                           self.municipio.replace(" ", "_")).lower()
        self.origem = origem or BASE_DIR

    def implantar(self) -> dict:
        """
        Gera deploy/{slug}/ com config e detecção.
        Retorna dict com info do deploy.
        """
        deploy_dir = self.origem / "deploy" / self.slug
        resultado = {
            "pasta": str(deploy_dir),
            "slug": self.slug,
            "municipio": self.municipio,
            "uf": self.uf,
            "arquivos_criados": [],
            "sucesso": False,
        }

        try:
            emit(f">> Criando deploy/{self.slug}/...")
            deploy_dir.mkdir(parents=True, exist_ok=True)

            # 1. config.py municipal
            emit(">> Gerando config.py...")
            (deploy_dir / "config.py").write_text(
                self.config_py, encoding="utf-8"
            )
            resultado["arquivos_criados"].append("config.py")

            # 2. deteccao.json
            emit(">> Gerando deteccao.json...")
            (deploy_dir / "deteccao.json").write_text(
                json.dumps(self.deteccao, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
            resultado["arquivos_criados"].append("deteccao.json")

            resultado["sucesso"] = True
            emit(f">> deploy/{self.slug}/ criado com sucesso!", "ok")

        except Exception as e:
            emit(f">> Erro na implantacao: {e}", "error")
            resultado["erro"] = str(e)

        return resultado



# ══════════════════════════════════════════════════════════════════════════════
# ROTAS DA API
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/status")
def status_stream():
    def gen():
        while True:
            try:
                msg = status_queue.get(timeout=15)
                yield f"data: {msg}\n\n"
            except queue.Empty:
                yield f"data: {json.dumps({'msg':'','level':'ping'})}\n\n"
    return Response(gen(), mimetype="text/event-stream")


@app.route("/api/buscar-prefeitura", methods=["POST"])
def buscar_prefeitura():
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409

    data = request.get_json()
    municipio = data.get("municipio", "").strip()
    uf = data.get("uf", "").strip().upper()
    url_manual = data.get("url", "").strip()
    url_do_manual = data.get("url_do_manual", "").strip()

    if not municipio or not uf:
        return jsonify({"error": "Municipio e UF obrigatorios"}), 400

    def _run():
        global is_running
        is_running = True
        try:
            emit(f"=== IMPLANTACAO: {municipio}/{uf} ===", "start")

            if url_manual:
                url = url_manual.rstrip("/")
                if not url.startswith("http"):
                    url = "https://" + url
                emit(f">> Usando URL fornecida: {url}")
                candidatas = [{"url": url, "pattern": "manual", "confianca": "manual"}]
            else:
                emit(f">> Buscando site da prefeitura de {municipio}/{uf}...")
                buscador = PrefeituraBuscador()
                candidatas = buscador.buscar(municipio, uf)

                if not candidatas:
                    emit(">> Prefeitura nao encontrada automaticamente", "warn")
                    emit(">> Informe a URL manualmente e tente novamente", "warn")
                    emit("", "done", resultado={"error": "URL nao encontrada",
                         "candidatas": []})
                    return

            # Usa a primeira candidata
            url_prefeitura = candidatas[0]["url"]
            emit(f">> Site: {url_prefeitura}", "ok")

            # Detecta Diário Oficial
            detector = DiarioDetector(url_prefeitura, municipio, uf)

            # Se o usuário informou URL do DO manualmente, injeta direto
            if url_do_manual:
                emit(f">> URL do DO informada manualmente: {url_do_manual}")
                detector.resultados["diario_oficial"] = url_do_manual
                detector.resultados["links_encontrados"].append({
                    "url": url_do_manual, "texto": "manual", "match": "manual",
                })
                # Pula detecção de link, vai direto pra análise
                emit(">> Analisando estrutura da pagina do DO...")
                detector._analisar_pagina_do(url_do_manual)
                emit(">> Verificando API de dados abertos...")
                detector._testar_api_dados_abertos()
                emit(">> Buscando PDFs de exemplo...")
                detector._detectar_pdfs(url_do_manual)
                detector._calcular_confianca()
                emit(f">> Deteccao concluida. Confianca: {detector.resultados['confianca']}%", "ok")
                resultado = detector.resultados
            else:
                resultado = detector.detectar()

            # Gera config
            resumo = ConfigGenerator.gerar_resumo_deteccao(resultado)
            config_py = ConfigGenerator.gerar_config(resultado)

            emit(">> Configuracao gerada com sucesso", "ok")
            emit("", "done", resultado=resumo, config=config_py,
                 deteccao_completa=resultado, candidatas=candidatas)

        except Exception as e:
            emit(f">> Erro fatal: {e}", "error")
            emit("", "done", resultado={"error": str(e)})
        finally:
            is_running = False

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/salvar-config", methods=["POST"])
def salvar_config():
    """Salva o config.py gerado no diretório do projeto."""
    data = request.get_json()
    config_text = data.get("config", "")
    municipio = data.get("municipio", "novo")
    slug = re.sub(r'[^a-z0-9]', '_', municipio.lower())

    if not config_text:
        return jsonify({"error": "Config vazio"}), 400

    # Salva em deploy/{slug}/config.py
    deploy_dir = BASE_DIR / "deploy" / slug
    deploy_dir.mkdir(parents=True, exist_ok=True)

    config_path = deploy_dir / "config.py"
    config_path.write_text(config_text, encoding="utf-8")

    # Salva também o resultado da detecção
    det_path = deploy_dir / "deteccao.json"
    det = data.get("deteccao", {})
    det_path.write_text(json.dumps(det, indent=2, ensure_ascii=False),
                        encoding="utf-8")

    return jsonify({
        "ok": True,
        "path": str(config_path),
        "deploy_dir": str(deploy_dir),
    })


@app.route("/api/estados")
def estados():
    return jsonify(ESTADOS_BR)


@app.route("/api/testar-scraper", methods=["POST"])
def testar_scraper():
    """Testa o scraper universal com os dados de detecção."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409

    data = request.get_json()
    deteccao = data.get("deteccao", {})

    if not deteccao:
        return jsonify({"error": "Dados de deteccao necessarios"}), 400

    def _run():
        global is_running
        is_running = True
        try:
            from scraper_universal import ConfigMunicipio, DiarioUniversal

            cfg = ConfigMunicipio(cfg=deteccao)
            scraper = DiarioUniversal(cfg, callback=emit)
            resultado = scraper.teste_rapido(max_edicoes=2)

            emit("", "done", teste_resultado=resultado)
        except ImportError:
            emit(">> scraper_universal.py nao encontrado no diretorio", "error")
            emit("", "done", teste_resultado={
                "sucesso": False,
                "erros": ["scraper_universal.py não encontrado — coloque no mesmo diretório"]
            })
        except Exception as e:
            emit(f">> Erro no teste: {e}", "error")
            emit("", "done", teste_resultado={
                "sucesso": False, "erros": [str(e)]
            })
        finally:
            is_running = False

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/implantar", methods=["POST"])
def implantar():
    """Gera deploy/{slug}/ com config + detecção."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409

    data = request.get_json()
    deteccao = data.get("deteccao", {})
    config_py = data.get("config", "")

    if not deteccao or not config_py:
        return jsonify({"error": "Dados insuficientes"}), 400

    def _run():
        global is_running
        is_running = True
        try:
            emit(f"=== IMPLANTANDO P.O.V.O. {deteccao.get('municipio', '?')} ===", "start")

            impl = Implantador(deteccao, config_py, origem=BASE_DIR)
            resultado = impl.implantar()

            emit("", "done", implantacao=resultado)
        except Exception as e:
            emit(f">> Erro fatal: {e}", "error")
            emit("", "done", implantacao={
                "sucesso": False, "erro": str(e), "pasta": ""
            })
        finally:
            is_running = False

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/pipeline-inicial", methods=["POST"])
def pipeline_inicial():
    """Roda pipeline inicial: baixa 1 edição, analisa e gera report."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409

    data = request.get_json()
    slug = data.get("slug", "")
    if not slug:
        return jsonify({"error": "Slug obrigatorio"}), 400

    def _run():
        global is_running
        is_running = True
        try:
            emit(f"=== PIPELINE INICIAL: {slug} ===", "start")

            # Importa componentes do pipeline
            from scraper_factory import criar_scraper_do
            from extractor import PDFExtractor
            from analyzer import DiarioAnalyzer
            from reporter import ReportGenerator

            # 1. Coleta
            emit(">> Coletando 1 edicao do Diario Oficial...")
            scraper = criar_scraper_do(slug)
            edicoes = scraper.coletar(dias=7)

            if not edicoes:
                emit(">> Nenhuma edicao encontrada nos ultimos 7 dias", "warn")
                emit("", "done", pipeline_resultado={"sucesso": False, "erro": "Nenhuma edicao encontrada"})
                return

            edicao = edicoes[0]
            emit(f">> Edicao {edicao.get('edicao', '?')}: {edicao.get('data', '?')}", "ok")

            # 2. Extração
            emit(">> Extraindo texto do PDF...")
            extractor = PDFExtractor()
            resultado = extractor.extrair_texto(edicao["pdf_path"])
            texto = resultado["texto_completo"]

            if len(texto.strip()) < 50:
                emit(">> Texto extraido muito curto — PDF pode ser imagem", "warn")
                emit("", "done", pipeline_resultado={"sucesso": False, "erro": "Texto muito curto"})
                return

            emit(f">> {resultado['num_paginas']} paginas, {len(texto)} caracteres", "ok")

            # 3. Análise
            emit(">> Analisando com IA (Claude)...")
            analyzer = DiarioAnalyzer(slug)
            analise = analyzer.analisar(
                texto=texto,
                edicao=edicao.get("edicao", "?"),
                data=edicao.get("data", ""),
            )
            n_alertas = len(analise.get("alertas", []))
            emit(f">> Analise concluida: {n_alertas} alertas", "ok")

            # 4. Relatório
            emit(">> Gerando relatorio...")
            reporter = ReportGenerator(slug)
            nome = f"pipeline_inicial_{slug}_{datetime.now().strftime('%Y-%m-%d')}"
            filepath = reporter.salvar_relatorio([analise], nome=nome)

            # Salva JSON
            from config import REPORTS_DIR
            json_path = REPORTS_DIR / f"{nome}_dados.json"
            a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
            a_copy["fonte"] = "diario_oficial"
            a_copy["cidade"] = slug
            json_path.write_text(
                json.dumps([a_copy], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            emit(f">> Relatorio salvo: {filepath}", "ok")
            emit("", "done", pipeline_resultado={
                "sucesso": True,
                "edicao": edicao.get("edicao", "?"),
                "alertas": n_alertas,
                "report": str(filepath),
            })

        except Exception as e:
            emit(f">> Erro no pipeline: {e}", "error")
            emit("", "done", pipeline_resultado={"sucesso": False, "erro": str(e)})
        finally:
            is_running = False

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


# ══════════════════════════════════════════════════════════════════════════════
# HTML TEMPLATE
# ══════════════════════════════════════════════════════════════════════════════
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"><title>P.O.V.O. — IMPLANTAÇÃO</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#080c12;font-family:'JetBrains Mono',monospace;color:#c2c8d0;font-size:14px;line-height:1.7;padding:20px;max-width:900px;margin:0 auto}
.bar{background:#131920;padding:10px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730;border-radius:8px 8px 0 0}
.main{background:#0a0e14;padding:20px;border-radius:0 0 8px 8px;border:1px solid #1e2730;border-top:0}
.sec{border:1px solid #1e2730;margin:0 0 16px;padding:14px 16px}
.sec-h{color:#e2b340;margin-bottom:10px;font-size:13px;letter-spacing:1px}
.dim{color:#4a5568}.grn{color:#3d9a6e}.red{color:#e24b4a}.amb{color:#e2b340}.blu{color:#5b9bd5}.pur{color:#9b8ce8}
.ctrl{margin:0 0 16px;padding:16px 18px;border:2px solid #9b8ce8;box-shadow:3px 3px 0 #3a2d6a;position:relative}
.ctrl::before{content:'';position:absolute;top:-1px;left:-1px;right:-1px;bottom:-1px;border:1px solid #6a5daa;pointer-events:none}
.btn-grid{display:flex;gap:10px;flex-wrap:wrap}
.btn{background:#131920;padding:12px 20px;border:1px solid #4a3d8f;color:#9b8ce8;font-family:inherit;font-size:14px;cursor:pointer;border-radius:0;transition:all .15s}
.btn:hover{background:#1a1630;box-shadow:1px 1px 0 #4a3d8f}
.btn:active{transform:translate(1px,1px);box-shadow:none}
.btn:disabled{opacity:.4;cursor:not-allowed}
.btn-grn{border-color:#2d5a3e;color:#3d9a6e}.btn-grn:hover{background:#1a2620}
.btn-amb{border-color:#5a4a1e;color:#e2b340}.btn-amb:hover{background:#1f1e14}
.btn-danger{border-color:#5a1e1e;color:#e24b4a}.btn-danger:hover{background:#1f1414}
.input-row{display:flex;gap:10px;margin-bottom:12px;align-items:flex-end;flex-wrap:wrap}
.input-group{display:flex;flex-direction:column;gap:4px;flex:1;min-width:180px}
.input-group label{color:#4a5568;font-size:11px;letter-spacing:.5px}
.input-group input,.input-group select{background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:14px;padding:10px 12px;outline:none;transition:border-color .2s}
.input-group input:focus,.input-group select:focus{border-color:#9b8ce8}
.input-group select{cursor:pointer}
.input-group select option{background:#0a0e14;color:#c2c8d0}
.status-line{font-size:13px;color:#4a5568;min-height:24px;padding:8px 0;border-top:1px solid #1e2730;margin-top:12px}
.status-line.running{color:#e2b340}.status-line.ok{color:#3d9a6e}.status-line.error{color:#e24b4a}
.progress-bar{height:4px;background:#1e2730;margin:8px 0;border-radius:2px;overflow:hidden}
.progress-fill{height:100%;background:#9b8ce8;transition:width .5s;width:0}
.result-card{border:1px solid #1e2730;padding:12px;margin:8px 0}
.result-row{display:flex;justify-content:space-between;padding:4px 0;font-size:13px;border-bottom:1px solid #131920}
.result-label{color:#4a5568}.result-value{color:#c2c8d0}
.conf-bar{height:8px;background:#1e2730;border-radius:4px;margin:8px 0;overflow:hidden}
.conf-fill{height:100%;transition:width .5s;border-radius:4px}
.code-block{background:#080c12;border:1px solid #1e2730;padding:12px;font-size:12px;line-height:1.6;max-height:400px;overflow-y:auto;white-space:pre-wrap;color:#9aa0a8;margin:8px 0}
.step{display:none}.step.active{display:block}
.step-indicator{display:flex;gap:0;margin-bottom:16px}
.step-dot{flex:1;height:3px;background:#1e2730;transition:background .3s}
.step-dot.done{background:#3d9a6e}.step-dot.current{background:#9b8ce8}
.tag{display:inline-block;padding:2px 8px;font-size:11px;border:1px solid;margin:2px}
.tag-grn{color:#3d9a6e;border-color:#2d5a3e}.tag-amb{color:#e2b340;border-color:#5a4a1e}
.tag-red{color:#e24b4a;border-color:#5a1e1e}.tag-pur{color:#9b8ce8;border-color:#4a3d8f}
.disc{color:#4a5568;font-size:12px;line-height:1.6;padding:12px 0;margin-top:8px}
</style>
</head><body>

<div class="bar">
<span style="color:#9b8ce8;font-size:15px;font-weight:500;letter-spacing:1px">P.O.V.O. — IMPLANTAÇÃO</span>
<span style="color:#4a5568;font-size:12px">assistente de deploy v0.1</span>
</div>

<div class="main">
<pre style="margin:0 0 6px;color:#4a3d8f;font-size:12px;line-height:1.25">
    ____      ____     _    __      ____
   / __ \    / __ \   | |  / /    / __ \
  / /_/ /   / / / /   | | / /    / / / /
 / ____/   / /_/ /    | |/ /    / /_/ /
/_/    ▪   \____/  ▪  |___/  ▪  \____/  IMPLANTAÇÃO
</pre>
<div style="color:#4a3d8f;margin-bottom:2px;font-size:12px">Assistente de Implantacao Municipal</div>
<div style="color:#4a5568;margin-bottom:16px;font-size:12px">Configure o P.O.V.O. para qualquer municipio do Brasil</div>

<!-- STEP INDICATOR -->
<div class="step-indicator" id="step-indicator">
<div class="step-dot current" id="sd-1"></div>
<div class="step-dot" id="sd-2"></div>
<div class="step-dot" id="sd-3"></div>
</div>

<!-- STEP 1: MUNICÍPIO -->
<div class="step active" id="step-1">
<div class="ctrl">
<div class="sec-h" style="color:#9b8ce8">[ PASSO 1 — IDENTIFICAR MUNICÍPIO ]</div>

<div class="input-row">
<div class="input-group" style="flex:2">
<label>NOME DO MUNICÍPIO</label>
<input type="text" id="inp-municipio" placeholder="ex: Ubatuba" autocomplete="off">
</div>
<div class="input-group" style="flex:0.7;min-width:100px">
<label>UF</label>
<select id="inp-uf">
<option value="">--</option>
</select>
</div>
</div>

<div class="input-row">
<div class="input-group">
<label>URL DA PREFEITURA <span class="dim">(opcional — se souber)</span></label>
<input type="text" id="inp-url" placeholder="https://www.prefeitura.sp.gov.br">
</div>
</div>

<div class="btn-grid" style="margin-top:8px">
<button class="btn" id="btn-detectar" onclick="iniciarDeteccao()">Detectar Diário Oficial</button>
</div>

<div class="progress-bar"><div class="progress-fill" id="progress-fill"></div></div>
<div class="status-line" id="status-line">
<span class="dim">$</span> <span class="pur">implantacao</span> --aguardando<span style="animation:blink 1s infinite;color:#9b8ce8">_</span>
</div>
</div>

<div style="color:#4a5568;font-size:12px;line-height:1.8">
<span class="pur">Como funciona:</span><br>
1. Informe o municipio (e opcionalmente a URL da prefeitura)<br>
2. O sistema tenta localizar o site e detectar o Diário Oficial<br>
3. Analisa a estrutura: tipo de listagem, API, paginação, PDFs<br>
4. Gera automaticamente o <span style="color:#c2c8d0">config.py</span> personalizado
</div>
</div>

<!-- STEP 2: RESULTADO -->
<div class="step" id="step-2">
<div class="sec">
<div class="sec-h">[ RESULTADO DA DETECÇÃO ]</div>
<div id="resultado-content"></div>
</div>

<div class="sec" id="sec-config" style="display:none">
<div class="sec-h">[ CONFIG.PY GERADO ]</div>
<div class="code-block" id="config-code"></div>
<div class="btn-grid" style="margin-top:8px">
<button class="btn" onclick="copiarConfig()">Copiar para Clipboard</button>
<button class="btn btn-amb" onclick="voltarStep1()">Nova Detecção</button>
</div>
</div>

<div class="sec" id="sec-pdfs" style="display:none">
<div class="sec-h">[ PDFs ENCONTRADOS ]</div>
<div id="pdfs-list"></div>
</div>

<div class="sec" id="sec-teste" style="display:none">
<div class="sec-h" style="color:#9b8ce8">[ TESTE DO SCRAPER ]</div>
<div style="color:#4a5568;font-size:12px;margin-bottom:10px">Testa se o scraper universal consegue listar edições e baixar PDFs deste município.</div>
<div class="btn-grid" style="margin-bottom:10px">
<button class="btn" id="btn-testar" onclick="testarScraper()">Executar Teste Rápido</button>
</div>
<div id="teste-resultado" style="display:none"></div>
</div>

<div class="sec" id="sec-erros" style="display:none">
<div class="sec-h" style="color:#e24b4a">[ PROBLEMAS DETECTADOS ]</div>
<div id="erros-list"></div>
</div>

<!-- ENTRADA MANUAL — aparece quando detecção falha ou parcial -->
<div class="sec" id="sec-manual" style="display:none">
<div class="sec-h" style="color:#e2b340">[ AJUDA MANUAL — informe o que a deteccao nao encontrou ]</div>
<div style="color:#9aa0a8;font-size:12px;margin-bottom:12px;line-height:1.6">
Se a deteccao automatica nao encontrou algum recurso, insira a URL diretamente. Deixe em branco o que nao souber.
</div>
<div class="input-row">
<div class="input-group" style="flex:2">
<label>URL DO DIARIO OFICIAL</label>
<input type="text" id="inp-manual-do" placeholder="https://municipio.sp.gov.br/diario-oficial">
</div>
</div>
<div class="input-row">
<div class="input-group" style="flex:2">
<label>URL DA CÂMARA MUNICIPAL</label>
<input type="text" id="inp-manual-camara" placeholder="https://camara.municipio.sp.gov.br (opcional)">
</div>
</div>
<div class="input-row">
<div class="input-group" style="flex:2">
<label>URL DO PORTAL DE ARQUIVOS / CONSELHOS</label>
<input type="text" id="inp-manual-arquivos" placeholder="https://municipio.sp.gov.br/portal/arquivos (opcional)">
</div>
</div>
<div class="btn-grid" style="margin-top:8px">
<button class="btn btn-amb" onclick="redetectarComManuais()">Tentar novamente com estes dados</button>
</div>
</div>

<!-- BOTÃO PRINCIPAL DE IMPLANTAÇÃO -->
<div class="ctrl" id="sec-implantar" style="display:none">
<div class="sec-h" style="color:#3d9a6e;font-size:14px">[ IMPLANTAR ]</div>
<div style="color:#9aa0a8;font-size:12px;margin-bottom:12px;line-height:1.8">
Gera a configuracao municipal para este municipio.<br>
Sera criada <span id="nome-pasta-preview" style="color:#3d9a6e">deploy/cidade/</span> com config.py e deteccao.json.<br>
<span class="dim">O codigo e unico — nao copia .py. Para rodar: POVO_MUNICIPIO=slug no .env.</span>
</div>
<div class="btn-grid">
<button class="btn btn-grn" id="btn-implantar" onclick="executarImplantacao()" style="font-size:16px;padding:14px 30px;letter-spacing:1px">IMPLANTAR</button>
</div>
</div>
</div>

<!-- STEP 3: RESULTADO DA IMPLANTAÇÃO -->
<div class="step" id="step-3">
<div class="sec">
<div class="sec-h" style="color:#3d9a6e;font-size:14px">[ IMPLANTAÇÃO CONCLUÍDA ]</div>
<div id="implantacao-resultado"></div>
</div>

<div class="sec">
<div class="sec-h">[ COMO USAR ]</div>
<div id="como-usar" style="font-size:13px;line-height:2;color:#9aa0a8"></div>
</div>

<div class="btn-grid" style="margin-top:12px">
<button class="btn btn-amb" onclick="voltarStep1()">Implantar outro município</button>
</div>
</div>

<div style="color:#1e3a28;font-size:12px;margin-top:12px"><span class="dim">$</span> <span class="pur">implantacao</span> --pronto<span style="animation:blink 1s infinite;color:#9b8ce8">_</span></div>
</div>

<div class="disc">
P.O.V.O. — Painel de Observacao e Visibilidade Oficial<br>
Ferramenta de implantacao para expansão a qualquer municipio.<br>
<span class="dim">AGPL-3.0</span>
</div>

<script>
// ═══════════════════════════════════════════════════════════════════
// STATE
// ═══════════════════════════════════════════════════════════════════
let currentStep = 1;
let lastResultado = null;
let lastConfig = null;
let lastDeteccao = null;
let evtSource = null;

// ═══════════════════════════════════════════════════════════════════
// INIT
// ═══════════════════════════════════════════════════════════════════
(function init(){
  // Popula select de UF
  fetch('/api/estados').then(r=>r.json()).then(estados=>{
    const sel = document.getElementById('inp-uf');
    const ordered = Object.entries(estados).sort((a,b)=>a[0].localeCompare(b[0]));
    ordered.forEach(([sigla, nome])=>{
      const opt = document.createElement('option');
      opt.value = sigla;
      opt.textContent = sigla;
      opt.title = nome;
      sel.appendChild(opt);
    });
    // Default SP
    sel.value = 'SP';
  });

  // SSE
  connectSSE();

  // Enter no input
  document.getElementById('inp-municipio').addEventListener('keydown', e=>{
    if(e.key==='Enter') iniciarDeteccao();
  });
})();

function connectSSE(){
  if(evtSource) evtSource.close();
  evtSource = new EventSource('/api/status');
  evtSource.onmessage = function(e){
    const d = JSON.parse(e.data);
    if(d.level==='ping') return;

    const statusEl = document.getElementById('status-line');
    const cls = {start:'running',info:'running',ok:'ok',warn:'',error:'error',done:'ok'}[d.level]||'';
    statusEl.className = 'status-line '+(cls||'');

    if(d.level !== 'done'){
      const pre = ({ok:'[ok]',error:'[!!]',warn:'[--]',start:'[>>]'})[d.level]||'[..]';
      statusEl.innerHTML = '<span class="dim">['+d.time+']</span> '+pre+' '+d.msg;
    }

    // Animação de progresso
    if(d.level==='start') animProgress(0);
    if(d.level==='info' || d.level==='ok') animProgress(null);

    if(d.level==='done'){
      animProgress(100);
      document.getElementById('btn-detectar').disabled = false;

      // Resultado do teste de scraper
      if(d.teste_resultado){
        const btn = document.getElementById('btn-testar');
        if(btn) btn.disabled = false;
        renderTesteResultado(d.teste_resultado);
      }

      // Resultado do pipeline inicial
      if(d.pipeline_resultado){
        const pr = d.pipeline_resultado;
        if(pr.sucesso){
          statusEl.innerHTML = '<span class="grn">[ok] Pipeline inicial: Ed. '+pr.edicao+' — '+pr.alertas+' alertas</span>';
        } else {
          statusEl.innerHTML = '<span class="red">[!!] Pipeline: '+(pr.erro||'erro')+'</span>';
        }
      }

      // Resultado da implantação
      if(d.implantacao){
        const btn = document.getElementById('btn-implantar');
        if(btn) btn.disabled = false;
        renderImplantacao(d.implantacao);
        if(d.implantacao.sucesso) goToStep(3);
      }

      if(d.resultado){
        lastResultado = d.resultado;
        lastConfig = d.config || null;
        lastDeteccao = d.deteccao_completa || null;

        if(d.resultado.error && !d.resultado.do_url){
          statusEl.innerHTML = '<span class="red">[!!] '+d.resultado.error+'</span>';
          // Mostra entrada manual no Step 1
          document.getElementById('sec-manual').style.display = 'block';
          document.getElementById('step-1').appendChild(document.getElementById('sec-manual'));
        } else {
          renderResultado(d.resultado, d.config, d.deteccao_completa, d.candidatas);
          goToStep(2);
        }
      }
    }
  };
}

let progInterval = null;
let progValue = 0;
function animProgress(target){
  const fill = document.getElementById('progress-fill');
  if(target === 100){
    clearInterval(progInterval);
    fill.style.width = '100%';
    return;
  }
  if(target === 0){
    progValue = 0;
    fill.style.width = '0';
    fill.style.background = '#9b8ce8';
    progInterval = setInterval(()=>{
      progValue = Math.min(progValue + Math.random()*8, 92);
      fill.style.width = progValue+'%';
    }, 600);
    return;
  }
  // null = nudge
  if(progValue < 90) progValue += Math.random()*5;
}

// ═══════════════════════════════════════════════════════════════════
// STEPS
// ═══════════════════════════════════════════════════════════════════
function goToStep(n){
  document.querySelectorAll('.step').forEach(s=>s.classList.remove('active'));
  document.getElementById('step-'+n).classList.add('active');
  for(let i=1;i<=3;i++){
    const dot = document.getElementById('sd-'+i);
    dot.className = 'step-dot';
    if(i<n) dot.classList.add('done');
    if(i===n) dot.classList.add('current');
  }
  currentStep = n;
}

function redetectarComManuais(){
  const municipio = document.getElementById('inp-municipio').value.trim();
  const uf = document.getElementById('inp-uf').value;
  const urlDo = document.getElementById('inp-manual-do').value.trim();

  if(!urlDo){
    document.getElementById('inp-manual-do').style.borderColor = '#e24b4a';
    setTimeout(()=> document.getElementById('inp-manual-do').style.borderColor = '#1e2730', 2000);
    return;
  }

  document.getElementById('sec-manual').style.display = 'none';
  document.getElementById('sec-erros').style.display = 'none';
  document.getElementById('btn-detectar').disabled = true;

  // Extrai base URL do DO informado (ex: https://www.ubatuba.sp.gov.br/diario-oficial → base = https://www.ubatuba.sp.gov.br)
  let urlBase = urlDo;
  try {
    const u = new URL(urlDo);
    urlBase = u.origin;
  } catch(e){}

  // Re-roda detecção usando a URL do DO como ponto de partida
  fetch('/api/buscar-prefeitura', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({municipio, uf, url: urlBase, url_do_manual: urlDo})
  });
}

function voltarStep1(){
  goToStep(1);
  document.getElementById('progress-fill').style.width = '0';
  document.getElementById('status-line').innerHTML =
    '<span class="dim">$</span> <span class="pur">implantacao</span> --aguardando<span style="animation:blink 1s infinite;color:#9b8ce8">_</span>';
}

// ═══════════════════════════════════════════════════════════════════
// AÇÕES
// ═══════════════════════════════════════════════════════════════════
function iniciarDeteccao(){
  const municipio = document.getElementById('inp-municipio').value.trim();
  const uf = document.getElementById('inp-uf').value;
  const url = document.getElementById('inp-url').value.trim();

  if(!municipio){
    document.getElementById('inp-municipio').style.borderColor = '#e24b4a';
    setTimeout(()=> document.getElementById('inp-municipio').style.borderColor = '#1e2730', 2000);
    return;
  }
  if(!uf){
    document.getElementById('inp-uf').style.borderColor = '#e24b4a';
    setTimeout(()=> document.getElementById('inp-uf').style.borderColor = '#1e2730', 2000);
    return;
  }

  document.getElementById('btn-detectar').disabled = true;

  fetch('/api/buscar-prefeitura', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({municipio, uf, url})
  }).then(r=>r.json()).then(d=>{
    if(d.error){
      document.getElementById('status-line').innerHTML = '<span class="red">[!!] '+d.error+'</span>';
      document.getElementById('btn-detectar').disabled = false;
    }
  }).catch(e=>{
    document.getElementById('status-line').innerHTML = '<span class="red">[!!] Erro: '+e+'</span>';
    document.getElementById('btn-detectar').disabled = false;
  });
}

function renderResultado(res, config, det, candidatas){
  const el = document.getElementById('resultado-content');

  // Confiança: cor
  const conf = res.confianca || 0;
  let confColor = '#e24b4a';
  if(conf >= 70) confColor = '#3d9a6e';
  else if(conf >= 40) confColor = '#e2b340';

  let h = '';

  // Header
  h += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">';
  h += '<div><span style="color:#c2c8d0;font-size:16px">'+res.municipio+'</span> <span class="dim">/'+res.uf+'</span></div>';
  h += '<div style="text-align:right"><span style="color:'+confColor+';font-size:20px">'+conf+'%</span><br><span class="dim" style="font-size:11px">confiança</span></div>';
  h += '</div>';

  // Barra de confiança
  h += '<div class="conf-bar"><div class="conf-fill" style="width:'+conf+'%;background:'+confColor+'"></div></div>';

  // Dados
  const rows = [
    ['Site', res.site],
    ['Diário Oficial', res.do_url],
    ['Estrutura', res.estrutura],
    ['Plataforma', res.plataforma || 'Site próprio'],
    ['API', res.api || 'Não detectada'],
    ['Paginação', res.paginacao || 'Não detectada'],
    ['Viewer', res.viewer || 'Não detectado'],
    ['PDFs encontrados', res.pdfs || 0],
  ];

  rows.forEach(([label, value])=>{
    const isUrl = typeof value === 'string' && value.startsWith('http');
    const valHtml = isUrl
      ? '<a href="'+value+'" target="_blank" style="color:#3d9a6e;text-decoration:none;word-break:break-all">'+value+'</a>'
      : '<span class="result-value">'+(value||'<span class="dim">—</span>')+'</span>';
    h += '<div class="result-row"><span class="result-label">'+label+'</span>'+valHtml+'</div>';
  });

  // Tags de features
  h += '<div style="margin-top:12px">';
  if(res.api && res.api !== 'Não detectada') h += '<span class="tag tag-grn">API</span>';
  if(res.paginacao && res.paginacao !== 'Não detectada') h += '<span class="tag tag-grn">PAGINAÇÃO</span>';
  if(res.pdfs > 0) h += '<span class="tag tag-grn">PDFs</span>';
  if(res.plataforma && res.plataforma !== 'Site próprio') h += '<span class="tag tag-amb">EXTERNO</span>';
  if(res.erros && res.erros.length > 0) h += '<span class="tag tag-red">ERROS: '+res.erros.length+'</span>';
  h += '</div>';

  el.innerHTML = h;

  // Config
  if(config){
    document.getElementById('sec-config').style.display = 'block';
    document.getElementById('config-code').textContent = config;
  }

  // PDFs
  if(det && det.pdfs_encontrados && det.pdfs_encontrados.length > 0){
    document.getElementById('sec-pdfs').style.display = 'block';
    let ph = '';
    det.pdfs_encontrados.forEach((url, i)=>{
      ph += '<div style="padding:4px 0;border-bottom:1px solid #131920;font-size:12px;word-break:break-all">';
      ph += '<span class="dim">['+(i+1)+']</span> <a href="'+url+'" target="_blank" style="color:#3d9a6e;text-decoration:none">'+url+'</a>';
      ph += '</div>';
    });
    document.getElementById('pdfs-list').innerHTML = ph;
  }

  // Erros
  if(res.erros && res.erros.length > 0){
    document.getElementById('sec-erros').style.display = 'block';
    let eh = '';
    res.erros.forEach(err=>{
      eh += '<div style="padding:4px 0;color:#e24b4a;font-size:13px">• '+err+'</div>';
    });
    document.getElementById('erros-list').innerHTML = eh;
  }

  // Mostra entrada manual se confiança baixa ou DO não encontrado
  if(conf < 70 || !res.do_url || res.do_url === 'Nao encontrado'){
    document.getElementById('sec-manual').style.display = 'block';
    // Pré-preenche com o que já achou
    if(res.do_url && res.do_url !== 'Nao encontrado'){
      document.getElementById('inp-manual-do').value = res.do_url;
    }
  }

  // Mostra seção de teste se detecção teve confiança razoável
  if(res.confianca >= 15){
    document.getElementById('sec-teste').style.display = 'block';
  }

  // Mostra botão IMPLANTAR
  if(res.confianca >= 15 && config){
    document.getElementById('sec-implantar').style.display = 'block';
    const slug = res.municipio.replace(/\s+/g, '_').replace(/[^a-zA-Z0-9_]/g, '');
    document.getElementById('nome-pasta-preview').textContent = 'deploy/'+slug.toLowerCase()+'/';
  }
}

function copiarConfig(){
  const code = document.getElementById('config-code').textContent;
  navigator.clipboard.writeText(code).then(()=>{
    const btn = event.target;
    btn.textContent = 'Copiado!';
    btn.style.color = '#3d9a6e';
    btn.style.borderColor = '#3d9a6e';
    setTimeout(()=>{
      btn.textContent = 'Copiar para Clipboard';
      btn.style.color = '';
      btn.style.borderColor = '';
    }, 2000);
  });
}

function executarImplantacao(){
  if(!lastDeteccao || !lastConfig) return;

  const btn = document.getElementById('btn-implantar');
  btn.disabled = true;
  btn.textContent = 'IMPLANTANDO...';
  animProgress(0);

  fetch('/api/implantar', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({
      deteccao: lastDeteccao,
      config: lastConfig,
    })
  }).then(r=>r.json()).then(d=>{
    if(d.error){
      btn.disabled = false;
      btn.textContent = 'IMPLANTAR';
      document.getElementById('status-line').innerHTML = '<span class="red">[!!] '+d.error+'</span>';
    }
  }).catch(e=>{
    btn.disabled = false;
    btn.textContent = 'IMPLANTAR';
  });
}

function renderImplantacao(res){
  const btn = document.getElementById('btn-implantar');
  if(btn){
    btn.textContent = 'IMPLANTAR';
    btn.disabled = false;
  }

  if(!res.sucesso){
    const statusEl = document.getElementById('status-line');
    statusEl.className = 'status-line error';
    statusEl.innerHTML = '<span class="red">[!!] Falha: '+(res.erro||'erro desconhecido')+'</span>';
    return;
  }

  // Step 3 — resultado
  const el = document.getElementById('implantacao-resultado');
  const slug = res.slug || res.municipio.replace(/\s+/g,'_').toLowerCase();
  let h = '';

  h += '<div style="border:1px solid #2d5a3e;padding:14px;background:#0a1410;margin-bottom:12px">';
  h += '<span style="color:#3d9a6e;font-size:16px">✓ deploy/'+slug+'/ criado com sucesso</span>';
  h += '</div>';

  h += '<div class="result-row"><span class="result-label">Pasta</span><span style="color:#3d9a6e;word-break:break-all">'+res.pasta+'</span></div>';

  if(res.arquivos_criados && res.arquivos_criados.length>0){
    h += '<div style="margin-top:10px"><span class="dim" style="font-size:11px">ARQUIVOS GERADOS</span></div>';
    res.arquivos_criados.forEach(a=>{
      h += '<div style="padding:2px 0;font-size:12px"><span class="grn">+</span> '+a+'</div>';
    });
  }

  el.innerHTML = h;

  // Como usar
  const como = document.getElementById('como-usar');
  como.innerHTML =
    '<div style="background:#080c12;border:1px solid #1e2730;padding:14px;font-size:13px;line-height:2">' +
    '<span class="dim">1.</span> Clone o repositorio P.O.V.O. (codigo unico)<br>' +
    '<span class="dim">2.</span> Adicione no <span style="color:#c2c8d0">.env</span>:<br>' +
    '<span style="color:#e2b340;margin-left:20px">POVO_MUNICIPIO='+slug+'</span><br>' +
    '<span style="color:#e2b340;margin-left:20px">ANTHROPIC_API_KEY=sua-chave</span><br>' +
    '<span class="dim">3.</span> <span class="grn">pip install</span> -r requirements.txt<br>' +
    '<span class="dim">4.</span> <span class="grn">python povo.py</span><br>' +
    '<span class="dim">5.</span> Acesse <a href="http://localhost:5000" style="color:#3d9a6e">http://localhost:5000</a>' +
    '</div>' +
    '<div style="margin-top:10px;color:#4a5568;font-size:12px">' +
    'O painel vai mostrar <span style="color:#e2b340">P.O.V.O. — '+res.municipio+'</span> automaticamente.' +
    '</div>';
}

function testarScraper(){
  if(!lastDeteccao) return;
  const btn = document.getElementById('btn-testar');
  btn.disabled = true;
  btn.textContent = 'Testando...';

  document.getElementById('teste-resultado').style.display = 'none';
  animProgress(0);

  fetch('/api/testar-scraper', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({deteccao: lastDeteccao})
  }).then(r=>r.json()).then(d=>{
    if(d.error){
      btn.disabled = false;
      btn.textContent = 'Executar Teste Rápido';
      document.getElementById('status-line').innerHTML = '<span class="red">[!!] '+d.error+'</span>';
    }
  }).catch(e=>{
    btn.disabled = false;
    btn.textContent = 'Executar Teste Rápido';
  });
}

function renderTesteResultado(res){
  const btn = document.getElementById('btn-testar');
  btn.textContent = 'Executar Teste Rápido';
  btn.disabled = false;

  const el = document.getElementById('teste-resultado');
  el.style.display = 'block';

  const ok = res.sucesso;
  let h = '';

  // Status geral
  h += '<div style="padding:10px;margin-bottom:10px;border:1px solid '+(ok?'#2d5a3e':'#5a1e1e')+';background:'+(ok?'#0a1410':'#140a0a')+'">';
  h += '<span style="font-size:14px;color:'+(ok?'#3d9a6e':'#e24b4a')+'">'+(ok?'✓ SCRAPER FUNCIONANDO':'✗ SCRAPER COM PROBLEMAS')+'</span>';
  h += '</div>';

  // Stats
  h += '<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px">';
  const stats = [
    ['Edições encontradas', res.edicoes_encontradas||0, res.edicoes_encontradas>0?'grn':'red'],
    ['PDFs baixados', res.pdfs_baixados||0, res.pdfs_baixados>0?'grn':'red'],
    ['PDFs válidos', res.pdfs_validos||0, res.pdfs_validos>0?'grn':'red'],
  ];
  stats.forEach(([label,val,c])=>{
    h += '<div style="background:#131920;padding:6px 12px;border:1px solid #1e2730;text-align:center">';
    h += '<div class="dim" style="font-size:11px">'+label+'</div>';
    h += '<div class="'+c+'" style="font-size:16px">'+val+'</div></div>';
  });
  h += '</div>';

  // Amostra de edições
  if(res.edicoes_amostra && res.edicoes_amostra.length>0){
    h += '<div class="dim" style="font-size:11px;margin-bottom:4px">EDIÇÕES ENCONTRADAS (amostra)</div>';
    res.edicoes_amostra.forEach(ed=>{
      h += '<div style="padding:3px 0;border-bottom:1px solid #131920;font-size:12px">';
      h += '<span class="grn">Ed. '+ed.edicao+'</span>';
      if(ed.data) h += ' <span class="dim">'+ed.data+'</span>';
      if(ed.titulo) h += ' — '+ed.titulo;
      h += '</div>';
    });
  }

  // Erros
  if(res.erros && res.erros.length>0){
    h += '<div style="margin-top:10px;color:#e24b4a;font-size:12px">';
    res.erros.forEach(err=>{ h += '<div>• '+err+'</div>'; });
    h += '</div>';
  }

  el.innerHTML = h;
}

function executarPipelineInicial(){
  if(!lastDeteccao) return;
  const slug = lastDeteccao.municipio.replace(/\s+/g, '_').replace(/[^a-zA-Z0-9_]/g, '').toLowerCase();
  animProgress(0);

  fetch('/api/pipeline-inicial', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({slug})
  }).then(r=>r.json()).then(d=>{
    if(d.error){
      document.getElementById('status-line').innerHTML = '<span class="red">[!!] '+d.error+'</span>';
    }
  }).catch(e=>{
    document.getElementById('status-line').innerHTML = '<span class="red">[!!] Erro: '+e+'</span>';
  });
}

// Blink animation
const style = document.createElement('style');
style.textContent = '@keyframes blink{0%,50%{opacity:1}51%,100%{opacity:0}}';
document.head.appendChild(style);
</script>
</body></html>
"""


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import webbrowser
    port = 5001
    print(f"\n{'='*60}")
    print(f"  P.O.V.O. — IMPLANTAÇÃO")
    print(f"  http://localhost:{port}")
    print(f"{'='*60}\n")
    webbrowser.open(f"http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
