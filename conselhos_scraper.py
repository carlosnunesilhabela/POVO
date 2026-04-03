"""
Scraper da Casa dos Conselhos — Ilhabela.

Coleta documentos (atas, editais, decretos, resultados de eleição)
da página de Conselhos Municipais da Prefeitura de Ilhabela.

Fonte: https://www.ilhabela.sp.gov.br/conselhos-municipais-de-ilhabela

Arquitetura:
1. requests + BeautifulSoup extrai a listagem de documentos
2. Categoriza por conselho e tipo de documento
3. Baixa PDFs recentes (configurável por data)
4. Salva metadados em JSON para o painel consumir
"""
import re
import json
import time
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from config import BASE_URL, PDF_DIR, DATA_DIR, REQUEST_TIMEOUT, REQUEST_DELAY, USER_AGENT

logger = logging.getLogger(__name__)

# === URLs ===
CONSELHOS_URL = f"{BASE_URL}/conselhos-municipais-de-ilhabela"

# === Diretórios ===
CONSELHOS_PDF_DIR = PDF_DIR / "conselhos"
CONSELHOS_PDF_DIR.mkdir(parents=True, exist_ok=True)
CONSELHOS_DATA_PATH = DATA_DIR / "conselhos_docs.json"

# === Mapa de siglas → nome amigável ===
# Conselhos prioritários para monitoramento
CONSELHOS_PRIORITARIOS = {
    "CMMA", "CONFIRO", "CMPDSAI", "COMTUR", "CMH", "COMPCI", "COMUS",
    "CC",  # CC sempre entra — seus docs são reclassificados ao conselho-alvo
}

CONSELHOS_MAP = {
    "casa dos conselhos":       {"sigla": "CC",       "nome": "Casa dos Conselhos (Comissão)"},
    "cae":                      {"sigla": "CAE",      "nome": "Alimentação Escolar"},
    "alimentação escolar":      {"sigla": "CAE",      "nome": "Alimentação Escolar"},
    "aplicação dos royalties":  {"sigla": "CONFIRO",  "nome": "Royalties (CONFIRO)"},
    "confiro":                  {"sigla": "CONFIRO",  "nome": "Royalties (CONFIRO)"},
    "assistência social":       {"sigla": "CMAS",     "nome": "Assistência Social"},
    "saúde":                    {"sigla": "COMUS",    "nome": "Saúde (COMUS)"},
    "saude":                    {"sigla": "COMUS",    "nome": "Saúde (COMUS)"},
    "meio ambiente":            {"sigla": "CMMA",     "nome": "Meio Ambiente"},
    "educação":                 {"sigla": "CME",      "nome": "Educação"},
    "educacao":                 {"sigla": "CME",      "nome": "Educação"},
    "turismo":                  {"sigla": "COMTUR",   "nome": "Turismo"},
    "criança":                  {"sigla": "CMDCA",    "nome": "Criança e Adolescente"},
    "mulher":                   {"sigla": "CMDM",     "nome": "Direitos da Mulher"},
    "pessoa com deficiência":   {"sigla": "CMDPD",    "nome": "Pessoa com Deficiência"},
    "pessoa com deficiencia":   {"sigla": "CMDPD",    "nome": "Pessoa com Deficiência"},
    "comunidades tradicionais": {"sigla": "CMCT",     "nome": "Comunidades Tradicionais"},
    "esporte":                  {"sigla": "CONESPORTE","nome": "Esportes"},
    "habitação":                {"sigla": "CMH",      "nome": "Habitação"},
    "habitacao":                {"sigla": "CMH",      "nome": "Habitação"},
    "plano diretor":            {"sigla": "CMPDSAI",  "nome": "Plano Diretor"},
    "cmpdsai":                  {"sigla": "CMPDSAI",  "nome": "Plano Diretor"},
    "drogas":                   {"sigla": "COMSOD",   "nome": "Drogas (COMSOD)"},
    "segurança alimentar":      {"sigla": "CONSEA",   "nome": "Segurança Alimentar e Pesca"},
    "idoso":                    {"sigla": "CMI",      "nome": "Idoso"},
    "culturais":                {"sigla": "COMPCI",   "nome": "Políticas Culturais"},
    "cultural":                 {"sigla": "COMPCI",   "nome": "Políticas Culturais"},
    "seguranca":                {"sigla": "CONSEG",   "nome": "Segurança"},
}

# Tipos de documento reconhecidos
TIPOS_DOC = ["ata", "edital", "eleição", "eleicao", "decreto", "resolução",
             "resolucao", "comunicado", "relatório", "relatorio", "lei",
             "retificação", "retificacao", "resultado", "circular", "memorando",
             "impugnação", "impugnacao", "recurso", "deferimento", "indeferimento"]

# Siglas que aparecem em títulos (para reclassificar docs da CC)
_SIGLAS_BUSCA = [
    "CMMA", "CONFIRO", "CMPDSAI", "COMTUR", "CMH", "COMPCI", "COMUS",
    "CMAS", "CAE", "CME", "CMDCA", "CMDM", "CMDPD", "CMCT",
    "CONESPORTE", "COMSOD", "CONSEA", "CMI", "CONSEG",
]

# === Portal de Arquivos: categorias por ID ===
# URL: /portal/arquivos/{pagina}/{cat_id}/0/0/0/0/0/0
PORTAL_ARQUIVOS_URL = f"{BASE_URL}/portal/arquivos"
PORTAL_CATEGORIAS = {
    "CMMA":    {"cat_id": 65, "nome": "Meio Ambiente"},
    "CONFIRO": {"cat_id": 67, "nome": "Royalties (CONFIRO)"},
    "CMPDSAI": {"cat_id": 61, "nome": "Plano Diretor"},
    "COMTUR":  {"cat_id": 78, "nome": "Turismo"},
    "COMPCI":  {"cat_id": 64, "nome": "Políticas Culturais"},
    "COMUS":   {"cat_id": 62, "nome": "Saúde (COMUS)"},
    "CC":      {"cat_id": 71, "nome": "Casa dos Conselhos (Comissão)"},
    # CMH (Habitação) não tem categoria própria no portal
}


class ConselhosScraper:
    """Scraper da página de Conselhos Municipais de Ilhabela."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        self.docs = []

    def _get(self, url: str) -> requests.Response | None:
        """GET com retry e delay educado."""
        for attempt in range(3):
            try:
                r = self.session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
                r.raise_for_status()
                time.sleep(REQUEST_DELAY)
                return r
            except Exception as e:
                logger.warning(f"Tentativa {attempt+1}/3 falhou: {url} — {e}")
                time.sleep(3)
        return None

    def _identificar_conselho(self, categoria: str) -> dict:
        """Identifica o conselho a partir do texto da categoria."""
        cat_lower = categoria.lower().strip()
        for chave, info in CONSELHOS_MAP.items():
            if chave in cat_lower:
                return info
        return {"sigla": "OUTRO", "nome": categoria or "Não classificado"}

    def _identificar_tipo(self, titulo: str) -> str:
        """Identifica o tipo do documento pelo título."""
        titulo_lower = titulo.lower()
        for tipo in TIPOS_DOC:
            if tipo in titulo_lower:
                return tipo.replace("ã", "a").replace("ç", "c").upper()
        if "ata" in titulo_lower.split():
            return "ATA"
        return "DOCUMENTO"

    def _reclassificar_cc(self, doc: dict) -> dict:
        """Se o documento é da CC mas menciona um conselho específico no título,
        reclassifica para esse conselho. Ex: 'Ata de Deferimento CMDPD' → CMDPD.
        Preserva o campo 'origem_cc' para rastreio."""
        if doc["conselho_sigla"] != "CC":
            return doc
        titulo_upper = doc["titulo"].upper()
        for sigla in _SIGLAS_BUSCA:
            if sigla in titulo_upper:
                doc["origem_cc"] = True
                doc["conselho_sigla"] = sigla
                # Busca nome amigável
                for chave, info in CONSELHOS_MAP.items():
                    if info["sigla"] == sigla:
                        doc["conselho_nome"] = info["nome"]
                        break
                logger.info(
                    f"  CC → {sigla}: reclassificado '{doc['titulo'][:50]}'"
                )
                return doc
        return doc

    def _parse_data(self, data_str: str) -> str:
        """Converte 'DD/MM/YYYY' → 'YYYY-MM-DD'."""
        data_str = data_str.strip()
        if not data_str:
            return ""
        try:
            return datetime.strptime(data_str, "%d/%m/%Y").strftime("%Y-%m-%d")
        except Exception:
            return data_str

    def _extrair_data_extenso(self, texto: str) -> str:
        """Tenta extrair data escrita por extenso: '24 de março de 2026' → '2026-03-24'."""
        meses = {
            "janeiro": "01", "fevereiro": "02", "março": "03", "marco": "03",
            "abril": "04", "maio": "05", "junho": "06", "julho": "07",
            "agosto": "08", "setembro": "09", "outubro": "10",
            "novembro": "11", "dezembro": "12",
        }
        m = re.search(r"(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})", texto.lower())
        if m:
            dia, mes_txt, ano = m.group(1), m.group(2), m.group(3)
            mes = meses.get(mes_txt, "")
            if mes:
                return f"{ano}-{mes}-{dia.zfill(2)}"
        # Tenta DD/MM/YYYY dentro do título
        m2 = re.search(r"(\d{2})/(\d{2})/(\d{4})", texto)
        if m2:
            return f"{m2.group(3)}-{m2.group(2)}-{m2.group(1)}"
        # Tenta DD/MM/YY
        m3 = re.search(r"(\d{2})/(\d{2})/(\d{2})\b", texto)
        if m3:
            ano = int(m3.group(3))
            ano_full = 2000 + ano if ano < 50 else 1900 + ano
            return f"{ano_full}-{m3.group(2)}-{m3.group(1)}"
        return ""

    # ------------------------------------------------------------------
    # COLETA VIA PORTAL DE ARQUIVOS (fonte principal)
    # ------------------------------------------------------------------
    def coletar_portal(self, desde: str = "2025-06-01", max_paginas: int = 3) -> list[dict]:
        """
        Coleta documentos dos conselhos via portal de arquivos da prefeitura.
        Fonte: /portal/arquivos/{pag}/{cat_id}/0/0/0/0/0/0

        Muito mais completo que a página de conselhos — contém ATAs,
        editais, impugnações, resoluções de todos os conselhos.

        Args:
            desde: data mínima YYYY-MM-DD
            max_paginas: máximo de páginas por categoria
        """
        logger.info(f"Coletando via portal de arquivos (desde {desde})...")
        todos = []

        for sigla, cfg in PORTAL_CATEGORIAS.items():
            cat_id = cfg["cat_id"]
            nome = cfg["nome"]
            logger.info(f"  Buscando {sigla} ({nome}) — cat_id={cat_id}...")

            for pag in range(1, max_paginas + 1):
                url = f"{PORTAL_ARQUIVOS_URL}/{pag}/{cat_id}/0/0/0/0/0/0"
                r = self._get(url)
                if not r:
                    break

                soup = BeautifulSoup(r.text, "lxml")
                links = [a for a in soup.find_all("a", href=True)
                         if "/portal/download/" in a["href"]]

                if not links:
                    break

                novos_nesta_pag = 0
                for link in links:
                    href = link["href"]
                    url_download = urljoin(BASE_URL, href)

                    # Extrai texto completo do bloco
                    # No portal, cada item tem estrutura: título + "Publicado em: DD/MM/YYYY"
                    bloco = link.find_parent("div") or link
                    texto_bloco = bloco.get_text(" ", strip=True)
                    titulo = link.get_text(" ", strip=True)
                    titulo = re.sub(r"^\*+\s*", "", titulo).strip()
                    # Remove "Publicado em: DD/MM/YYYY..." e "Arquivo: PDF | X KB" do título
                    titulo = re.sub(r"\s*Publicado em:.*$", "", titulo).strip()
                    titulo = re.sub(r"\s*Arquivo:.*$", "", titulo).strip()

                    # Extrai data
                    m_data = re.search(r"(\d{2}/\d{2}/\d{4})", texto_bloco)
                    data_display = m_data.group(1) if m_data else ""
                    data_iso = self._parse_data(data_display)

                    if not data_iso:
                        data_iso = self._extrair_data_extenso(titulo)

                    # Filtra por data
                    if data_iso and data_iso < desde:
                        continue

                    # Identifica tipo
                    tipo_doc = self._identificar_tipo(titulo)

                    doc = {
                        "titulo": titulo,
                        "data": data_iso or "",
                        "data_display": data_display,
                        "conselho_sigla": sigla,
                        "conselho_nome": nome,
                        "categoria_raw": nome,
                        "tipo": tipo_doc,
                        "url": url_download,
                        "is_pdf": True,
                        "is_txt": False,
                        "ext": "pdf",
                        "origem_portal": True,
                    }

                    # Reclassifica docs da CC
                    self._reclassificar_cc(doc)

                    todos.append(doc)
                    novos_nesta_pag += 1

                logger.info(f"    pag {pag}: {novos_nesta_pag} docs")

                # Se todos os docs desta página são anteriores ao filtro, para
                if novos_nesta_pag == 0:
                    break

        # Deduplica por URL
        seen = set()
        docs_uniq = []
        for d in todos:
            if d["url"] not in seen:
                seen.add(d["url"])
                docs_uniq.append(d)

        # Filtra apenas prioritários (CC já foi reclassificado)
        docs_prio = [
            d for d in docs_uniq
            if d["conselho_sigla"] in CONSELHOS_PRIORITARIOS
        ]

        docs_prio.sort(key=lambda x: x.get("data", ""), reverse=True)
        self.docs = docs_prio

        logger.info(f"Portal: {len(docs_prio)} documentos prioritários (de {len(docs_uniq)} total)")
        por_conselho = {}
        for d in docs_prio:
            s = d["conselho_sigla"]
            por_conselho[s] = por_conselho.get(s, 0) + 1
        for s, n in sorted(por_conselho.items(), key=lambda x: -x[1]):
            logger.info(f"  {s}: {n} documentos")

        return docs_prio

    # ------------------------------------------------------------------
    # COLETA VIA PÁGINA DE CONSELHOS (fallback, menos completa)
    # ------------------------------------------------------------------
    def coletar(self, desde: str = "2026-03-01") -> list[dict]:
        """
        Coleta via página de conselhos (método original, menos completo).
        Prefira coletar_portal() que acessa o portal de arquivos.

        Args:
            desde: data mínima no formato YYYY-MM-DD (default: março 2026)

        Returns:
            Lista de dicts com metadados dos documentos.
        """
        logger.info(f"Coletando documentos dos Conselhos Municipais (desde {desde})...")
        r = self._get(CONSELHOS_URL)
        if not r:
            logger.error("Falha ao acessar página dos Conselhos")
            return []

        soup = BeautifulSoup(r.text, "lxml")
        docs = []

        # Procura todos os links para download de arquivos
        for link in soup.find_all("a", href=True):
            href = link["href"]
            if "/portal/download/arquivos/" not in href:
                continue

            url_download = urljoin(BASE_URL, href)

            # Extrai texto completo do bloco do link
            texto = link.get_text(" ", strip=True)
            if not texto or len(texto) < 5:
                continue

            # Separa categoria/tipo e título
            # Formato comum: "** Categoria | Título" ou "Categoria | Título"
            texto = re.sub(r"^\*+\s*", "", texto)  # remove asteriscos

            # Data: procura no texto ou em elementos irmãos
            data_str = ""
            # Tenta encontrar data no formato DD/MM/YYYY no texto
            m_data = re.search(r"(\d{2}/\d{2}/\d{4})", texto)
            if m_data:
                data_str = m_data.group(1)
                texto = texto.replace(data_str, "").strip()

            # Se não achou no texto, procura em elemento anterior
            if not data_str:
                prev = link.find_previous_sibling(string=re.compile(r"\d{2}/\d{2}/\d{4}"))
                if prev:
                    m_data = re.search(r"(\d{2}/\d{2}/\d{4})", prev)
                    if m_data:
                        data_str = m_data.group(1)

            data_iso = self._parse_data(data_str)

            # Se não achou data no formato DD/MM/YYYY, tenta pelo texto completo
            if not data_iso:
                data_iso = self._extrair_data_extenso(texto)

            # Sem data = documento antigo, pula
            if not data_iso:
                continue

            # Filtro de data
            if data_iso < desde:
                continue

            # Separa categoria e título pelo pipe
            if "|" in texto:
                parts = texto.split("|", 1)
                categoria_raw = parts[0].strip()
                titulo = parts[1].strip()
            else:
                categoria_raw = ""
                titulo = texto.strip()

            # Identifica conselho e tipo
            conselho = self._identificar_conselho(categoria_raw)
            tipo_doc = self._identificar_tipo(titulo)

            # Determina extensão pelo ícone
            is_pdf = "arq_pdf" in str(link)
            is_txt = "arq_txt" in str(link)

            doc = {
                "titulo": titulo,
                "data": data_iso,
                "data_display": data_str,
                "conselho_sigla": conselho["sigla"],
                "conselho_nome": conselho["nome"],
                "categoria_raw": categoria_raw,
                "tipo": tipo_doc,
                "url": url_download,
                "is_pdf": is_pdf,
                "is_txt": is_txt,
                "ext": "pdf" if is_pdf else ("txt" if is_txt else "bin"),
            }
            docs.append(doc)

        # Deduplica por URL
        seen = set()
        docs_uniq = []
        for d in docs:
            if d["url"] not in seen:
                seen.add(d["url"])
                docs_uniq.append(d)

        # Reclassifica docs da CC que mencionam conselho específico
        for d in docs_uniq:
            self._reclassificar_cc(d)

        # Filtra apenas conselhos prioritários
        docs_prio = [
            d for d in docs_uniq
            if d["conselho_sigla"] in CONSELHOS_PRIORITARIOS
        ]
        n_filtrado = len(docs_uniq) - len(docs_prio)
        if n_filtrado:
            logger.info(f"Filtro de prioridade: {n_filtrado} docs de conselhos não-prioritários removidos")

        # Ordena: mais recentes primeiro
        docs_prio.sort(key=lambda x: x.get("data", ""), reverse=True)

        self.docs = docs_prio
        logger.info(f"Encontrados {len(docs_prio)} documentos prioritários de conselhos (desde {desde})")

        # Log por conselho
        por_conselho = {}
        for d in docs_prio:
            s = d["conselho_sigla"]
            por_conselho[s] = por_conselho.get(s, 0) + 1
        for sigla, n in sorted(por_conselho.items(), key=lambda x: -x[1]):
            logger.info(f"  {sigla}: {n} documentos")

        return docs_prio

    # ------------------------------------------------------------------
    # DOWNLOAD
    # ------------------------------------------------------------------
    def baixar_pdfs(self, docs: list[dict] = None, limite: int = 0) -> list[dict]:
        """
        Baixa os documentos (PDF e TXT) da lista.

        Args:
            docs: lista de documentos (default: self.docs)
            limite: max documentos a baixar (0 = todos)

        Returns:
            Lista dos docs baixados com pdf_path preenchido.
        """
        if docs is None:
            docs = self.docs

        # Tenta baixar todos (txt são redirects para PDF)
        para_baixar = list(docs)
        if limite:
            para_baixar = para_baixar[:limite]

        logger.info(f"Baixando {len(para_baixar)} documentos de conselhos...")
        baixados = []

        for i, doc in enumerate(para_baixar):
            sigla = doc["conselho_sigla"]
            data = doc.get("data", "sem-data")
            ext = "pdf"  # sempre salva como PDF (seguimos redirects)
            titulo_slug = re.sub(r"[^\w\s-]", "", doc["titulo"][:50]).strip().replace(" ", "_")
            nome_arq = f"{sigla}_{data}_{titulo_slug}.pdf"
            dest = CONSELHOS_PDF_DIR / nome_arq

            if dest.exists() and dest.stat().st_size > 100:
                logger.info(f"  [{i+1}/{len(para_baixar)}] Já existe: {nome_arq}")
                doc["pdf_path"] = str(dest)
                baixados.append(doc)
                continue

            r = self._get(doc["url"])
            if not r:
                logger.error(f"  [{i+1}/{len(para_baixar)}] Falha: {doc['titulo'][:40]}")
                continue

            content = r.content
            ct = r.headers.get("Content-Type", "").lower()

            # Alguns links retornam HTML com meta refresh para o PDF real
            # Ex: <meta http-equiv="refresh" content="0; url=/arquivos/nome.pdf">
            if b"<meta http-equiv" in content[:500] or (b"<html" in content[:500].lower() and len(content) < 5000):
                m_redirect = re.search(rb'url=([^"\'>\s]+\.pdf)', content, re.IGNORECASE)
                if m_redirect:
                    pdf_rel_url = m_redirect.group(1).decode("utf-8", errors="replace")
                    pdf_real_url = urljoin(BASE_URL, pdf_rel_url)
                    logger.info(f"  [{i+1}/{len(para_baixar)}] Seguindo redirect → {pdf_rel_url[:60]}")
                    r2 = self._get(pdf_real_url)
                    if r2 and (r2.content[:4] == b"%PDF" or len(r2.content) > 1000):
                        content = r2.content
                        doc["ext"] = "pdf"
                    else:
                        logger.warning(f"  [{i+1}/{len(para_baixar)}] Redirect não levou a PDF: {doc['titulo'][:40]}")
                        continue
                else:
                    logger.warning(f"  [{i+1}/{len(para_baixar)}] HTML sem redirect, pulando: {doc['titulo'][:40]}")
                    continue

            # Verifica tipo real pelo content-type ou magic bytes
            if content[:4] == b"%PDF":
                doc["ext"] = "pdf"
            elif len(content) < 500:
                logger.warning(f"  [{i+1}/{len(para_baixar)}] Arquivo muito pequeno ({len(content)}B), pulando: {doc['titulo'][:40]}")
                continue

            # Nome final sempre .pdf
            nome_arq = f"{sigla}_{data}_{titulo_slug}.pdf"
            dest = CONSELHOS_PDF_DIR / nome_arq

            dest.write_bytes(content)
            doc["pdf_path"] = str(dest)
            baixados.append(doc)
            logger.info(f"  [{i+1}/{len(para_baixar)}] Baixado: {nome_arq} ({len(content)//1024}KB)")

        logger.info(f"Concluído: {len(baixados)}/{len(para_baixar)} documentos baixados")
        return baixados

    # ------------------------------------------------------------------
    # SALVAR METADADOS
    # ------------------------------------------------------------------
    def salvar_metadados(self, docs: list[dict] = None):
        """Salva metadados dos documentos em JSON para o painel."""
        if docs is None:
            docs = self.docs

        # Serializa (remove pdf_path que é local)
        dados = []
        for d in docs:
            dados.append({
                "titulo": d["titulo"],
                "data": d.get("data", ""),
                "data_display": d.get("data_display", ""),
                "conselho_sigla": d["conselho_sigla"],
                "conselho_nome": d["conselho_nome"],
                "tipo": d["tipo"],
                "url": d["url"],
                "is_pdf": d.get("is_pdf", False),
                "pdf_path": d.get("pdf_path", ""),
            })

        CONSELHOS_DATA_PATH.write_text(
            json.dumps(dados, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info(f"Metadados salvos: {CONSELHOS_DATA_PATH} ({len(dados)} docs)")
        return CONSELHOS_DATA_PATH

    # ------------------------------------------------------------------
    # RESUMO POR CONSELHO (para o painel)
    # ------------------------------------------------------------------
    def resumo_por_conselho(self, docs: list[dict] = None) -> dict:
        """
        Agrupa documentos por conselho para exibição no painel.

        Returns:
            Dict com sigla → {nome, docs: [...], total, ultimo_doc}
        """
        if docs is None:
            docs = self.docs

        agrupado = {}
        for d in docs:
            sigla = d["conselho_sigla"]
            if sigla not in agrupado:
                agrupado[sigla] = {
                    "sigla": sigla,
                    "nome": d["conselho_nome"],
                    "docs": [],
                    "total": 0,
                    "ultimo_doc": "",
                }
            agrupado[sigla]["docs"].append({
                "titulo": d["titulo"],
                "data": d.get("data", ""),
                "tipo": d["tipo"],
                "url": d["url"],
            })
            agrupado[sigla]["total"] += 1
            if d.get("data", "") > agrupado[sigla]["ultimo_doc"]:
                agrupado[sigla]["ultimo_doc"] = d["data"]

        # Ordena por último documento (mais recente primeiro)
        return dict(sorted(agrupado.items(),
                          key=lambda x: x[1]["ultimo_doc"], reverse=True))


# === CLI ===
if __name__ == "__main__":
    import argparse

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Scraper Casa dos Conselhos — Ilhabela")
    parser.add_argument("--desde", default="2026-03-01", help="Data mínima YYYY-MM-DD (default: 2026-03-01)")
    parser.add_argument("--baixar", type=int, default=0, help="Baixar N documentos (0 = só listar)")
    parser.add_argument("--baixar-todos", action="store_true", help="Baixar todos os docs do período")
    args = parser.parse_args()

    scraper = ConselhosScraper()

    # 1. Coleta listagem
    docs = scraper.coletar(desde=args.desde)
    print(f"\nTotal: {len(docs)} documentos desde {args.desde}\n")

    # 2. Resumo por conselho
    resumo = scraper.resumo_por_conselho()
    for sigla, info in resumo.items():
        print(f"  {sigla:10s} — {info['nome']:35s} | {info['total']:3d} docs | último: {info['ultimo_doc']}")

    # 3. Salva metadados
    scraper.salvar_metadados()
    print(f"\nMetadados salvos em {CONSELHOS_DATA_PATH}")

    # 4. Baixa se pedido
    if args.baixar_todos:
        print(f"\nBaixando todos os {len(docs)} documentos...")
        baixados = scraper.baixar_pdfs()
        print(f"Baixados: {len(baixados)}")
    elif args.baixar > 0:
        print(f"\nBaixando {args.baixar} documentos mais recentes...")
        baixados = scraper.baixar_pdfs(limite=args.baixar)
        for d in baixados:
            print(f"  {d.get('pdf_path', 'FALHA')}")
    else:
        print("\nPara baixar documentos, use: --baixar 10 ou --baixar-todos")
