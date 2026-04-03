"""
P.O.V.O. — Download da Base Local
===================================
Script de uso ÚNICO para montar a base de dados local.
Não analisa nada — só baixa e organiza os PDFs nas pastas certas.

Após rodar este script, use o botão "Re-analisar Local" no painel P.O.V.O.

O QUE BAIXA:
  1. Diário Oficial — todas as edições de Março 2026
  2. Câmara — todas as atas disponíveis desde Março 2026
  3. Base Legal — documentos de referência (Lei Orgânica, Regimento,
                  Plano Diretor, Código de Posturas)

PASTAS DE DESTINO:
  data/pdfs/            -> Diário Oficial  (padrão: do_{edicao}_{data}.pdf)
  data/pdfs/camara/     -> Atas da Câmara
  data/pdfs/base_legal/ -> Documentos de referência (NÃO entram na análise)

USO:
  python baixar_base.py

  Flags opcionais:
    --so-do         Baixa apenas Diário Oficial
    --so-camara     Baixa apenas Câmara
    --so-base       Baixa apenas Base Legal
    --force         Re-baixa mesmo que o arquivo já exista
"""

import argparse
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("baixar_base")

# ── Pastas ─────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).parent
PDF_DO     = BASE_DIR / "data" / "pdfs"
PDF_CAMARA = BASE_DIR / "data" / "pdfs" / "camara"
PDF_BASE   = BASE_DIR / "data" / "pdfs" / "base_legal"
for d in (PDF_DO, PDF_CAMARA, PDF_BASE):
    d.mkdir(parents=True, exist_ok=True)

# ── URLs base ──────────────────────────────────────────────────────────────────
BASE_PREF   = "https://www.ilhabela.sp.gov.br"
BASE_CAMARA = "https://www.camarailhabela.sp.gov.br"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9",
}
DELAY   = 2
TIMEOUT = 30


# ══════════════════════════════════════════════════════════════════════════════
# UTILITÁRIOS
# ══════════════════════════════════════════════════════════════════════════════

def _get(url: str, **kw):
    for tentativa in range(1, 4):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT,
                             allow_redirects=True, **kw)
            r.raise_for_status()
            time.sleep(DELAY)
            return r
        except requests.RequestException as e:
            log.warning(f"  [tentativa {tentativa}/3] {e}")
            if tentativa < 3:
                time.sleep(DELAY * tentativa)
    return None


def _salvar_pdf(conteudo: bytes, caminho: Path) -> bool:
    if not conteudo or conteudo[:5] != b"%PDF-":
        log.warning(f"  nao e PDF valido ({len(conteudo)} bytes)")
        return False
    caminho.write_bytes(conteudo)
    log.info(f"  OK  {caminho.name}  ({len(conteudo)/1024:.0f} KB)")
    return True


def _ja_existe(caminho: Path, force: bool) -> bool:
    if caminho.exists() and caminho.stat().st_size > 1024 and not force:
        log.info(f"  JA EXISTE: {caminho.name}")
        return True
    return False


def _get_rapido(url: str):
    """GET com timeout curto e sem retry — para varredura de URLs incertas."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=5,
                         allow_redirects=True)
        time.sleep(0.5)
        if r.status_code == 200:
            return r
        return None
    except requests.RequestException:
        return None


def _extrair_url_pdf_do(ver_id: str):
    """Extrai URL real do PDF da página de visualização do DO."""
    from bs4 import BeautifulSoup
    url = f"{BASE_PREF}/portal/diario-oficial/ver/{ver_id}"
    r = _get(url)
    if not r:
        return None
    html = r.text

    m = re.search(r"file=([^\"'&\s]+\.pdf)", html)
    if m:
        u = m.group(1)
        return u if u.startswith("http") else f"{BASE_PREF}{u}"

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["embed", "iframe", "object"]):
        src = tag.get("src") or tag.get("data", "")
        if ".pdf" in src.lower():
            return src if src.startswith("http") else f"{BASE_PREF}{src}"

    m = re.search(r"(/uploads/[^\"\'\s<>]+\.pdf)", html)
    if m:
        return f"{BASE_PREF}{m.group(1)}"

    matches = re.findall(r"(https?://[^\"\'\s<>]+\.pdf)", html)
    if matches:
        return matches[0]

    return None


# ══════════════════════════════════════════════════════════════════════════════
# PARTE 1 — DIÁRIO OFICIAL (Março 2026)
# ══════════════════════════════════════════════════════════════════════════════

def baixar_diario_oficial(force=False):
    from bs4 import BeautifulSoup
    log.info("=" * 60)
    log.info("PARTE 1 — DIARIO OFICIAL  (Março 2026)")
    log.info("=" * 60)

    # Lista edições via API
    log.info("Consultando API de dados abertos...")
    r = _get(f"{BASE_PREF}/portal/dados-abertos/diario-oficial/2026")
    if not r:
        log.error("Falha na API do Diário Oficial")
        return
    try:
        dados = r.json().get("dados", [])
    except Exception as e:
        log.error(f"Erro ao parsear JSON: {e}")
        return

    # Filtra Março 2026
    marco = [ed for ed in dados if str(ed.get("data", "")).startswith("2026-03")]
    log.info(f"Total 2026: {len(dados)}  |  Março 2026: {len(marco)}")

    if not marco:
        log.warning("Nenhuma edição de Março encontrada.")
        return

    # Mapeia edicao -> ver_id via scraping da listagem
    log.info("Mapeando edicoes para ver_ids...")
    mapa_ver = {}
    for pagina in range(1, 6):
        url_pag = f"{BASE_PREF}/portal/diario-oficial/{pagina}/0/0/0/0"
        rp = _get(url_pag)
        if not rp:
            break
        soup = BeautifulSoup(rp.text, "html.parser")
        for link in soup.find_all("a", href=True):
            m_ver = re.search(r"/diario-oficial/ver/(\d+)", link["href"])
            if not m_ver:
                continue
            ver_id = m_ver.group(1)
            texto = link.get_text(" ", strip=True)
            cont = link.find_parent(["div", "li", "article"])
            if cont:
                texto = cont.get_text(" ")
            m_ed = re.search(r"Edi[cç][aã]o\s*n[oº°]?\s*(\d+)", texto)
            if m_ed:
                num = m_ed.group(1)
                if num not in mapa_ver:
                    mapa_ver[num] = ver_id
        if len(mapa_ver) >= 80:
            break

    log.info(f"Edicoes mapeadas: {len(mapa_ver)}")

    # Baixa cada edição de março
    baixados = 0
    for ed in sorted(marco, key=lambda x: x["data"]):
        num  = str(ed["edicao"])
        data = str(ed["data"])[:10]
        nome = f"do_{num}_{data}.pdf"
        dest = PDF_DO / nome

        log.info(f"\nEdicao {num}  ({data})")
        if _ja_existe(dest, force):
            baixados += 1
            continue

        ver_id = mapa_ver.get(num)
        if not ver_id:
            log.warning(f"  ver_id nao encontrado para edicao {num}")
            continue

        pdf_url = _extrair_url_pdf_do(ver_id)
        if not pdf_url:
            log.error(f"  URL do PDF nao encontrada")
            continue

        rp = _get(pdf_url)
        if rp and _salvar_pdf(rp.content, dest):
            baixados += 1
        else:
            log.error(f"  Falha ao baixar")

    log.info(f"\n>> Diário Oficial: {baixados}/{len(marco)} edicoes salvas")


# ══════════════════════════════════════════════════════════════════════════════
# PARTE 2 — ATAS DA CÂMARA (desde Março 2026)
# ══════════════════════════════════════════════════════════════════════════════

def baixar_atas_camara(force=False):
    log.info("=" * 60)
    log.info("PARTE 2 — CAMARA MUNICIPAL  (atas desde Marco 2026)")
    log.info("=" * 60)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.error(
            "Playwright nao instalado!\n"
            "  pip install playwright\n"
            "  playwright install chromium"
        )
        return

    url_atas = f"{BASE_CAMARA}/portal_transparencia_atas_sessoes.php"
    links_encontrados = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=HEADERS["User-Agent"], locale="pt-BR")
        page = ctx.new_page()

        log.info(f"Abrindo: {url_atas}")
        page.goto(url_atas, wait_until="networkidle", timeout=30000)
        time.sleep(2)

        # Aceita cookies
        for txt in ["Prosseguir", "Aceitar", "OK"]:
            try:
                b = page.locator(f"text='{txt}'")
                if b.count() > 0 and b.first.is_visible(timeout=1500):
                    b.first.click()
                    time.sleep(1)
                    break
            except Exception:
                pass

        # Seleciona 2026
        _selecionar_ano_camara(page, 2026)
        page.wait_for_load_state("networkidle", timeout=20000)
        time.sleep(3)

        # Extrai links PDF
        vistos = set()
        links_el = page.locator("a[href*='.pdf']")
        for i in range(links_el.count()):
            try:
                href = links_el.nth(i).get_attribute("href") or ""
                if not href or href in vistos:
                    continue
                vistos.add(href)
                url_c = href if href.startswith("http") else urljoin(BASE_CAMARA + "/", href)

                # Pega texto da linha
                try:
                    titulo = links_el.nth(i).evaluate(
                        "el => el.closest('tr') ? el.closest('tr').innerText : el.innerText"
                    ).strip()
                except Exception:
                    titulo = href.split("/")[-1]

                links_encontrados.append({"url": url_c, "titulo": titulo})
            except Exception:
                pass

        log.info(f"Links PDF encontrados na pagina: {len(links_encontrados)}")
        browser.close()

    # Filtra por março 2026 em diante
    links_marco = []
    for item in links_encontrados:
        txt = item["titulo"].upper()
        m = re.search(r"(\d{2})/(\d{2})/(\d{4})", txt)
        if m:
            dia, mes, ano = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if (ano == 2026 and mes >= 3) or ano > 2026:
                links_marco.append(item)
        else:
            links_marco.append(item)  # sem data reconhecível: inclui

    log.info(f"Links desde Marco 2026: {len(links_marco)}")

    # Baixa via requests (funciona direto, sem Playwright)
    baixados = 0
    for item in links_marco:
        titulo = item["titulo"].strip()
        url = item["url"]

        # Gera nome de arquivo
        m = re.search(r"(\d{2})/(\d{2})/(\d{4})", titulo)
        if m:
            d, mes, a = m.group(1), m.group(2), m.group(3)
            tipo = "ordinaria" if "ORDIN" in titulo.upper() else (
                   "extraordinaria" if "EXTRAORD" in titulo.upper() else "sessao")
            nome = f"camara_ata_{tipo}_{a}-{mes}-{d}.pdf"
        else:
            tail = url.rstrip("/").split("/")[-1]
            nome = f"camara_ata_{tail}" if tail.endswith(".pdf") else f"camara_ata_{tail}.pdf"

        dest = PDF_CAMARA / nome
        log.info(f"\n{titulo[:70]}")

        if _ja_existe(dest, force):
            baixados += 1
            continue

        rp = _get(url)
        if rp and _salvar_pdf(rp.content, dest):
            baixados += 1
        else:
            log.error(f"  Falha ao baixar")

    log.info(f"\n>> Câmara: {baixados} atas salvas em {PDF_CAMARA}")


def _selecionar_ano_camara(page, ano: int):
    """Seleciona o ano no formulário da Câmara e submete."""
    ano_str = str(ano)
    sels = page.locator("select")
    for i in range(sels.count()):
        sel = sels.nth(i)
        try:
            opts = sel.locator("option")
            for j in range(opts.count()):
                if ano_str in (opts.nth(j).inner_text() or ""):
                    sel.select_option(label=ano_str)
                    log.info(f"Ano {ano} selecionado")
                    for s in ["input[type='submit']", "button[type='submit']",
                              "input[value*='uscar']", "input[value*='esquis']"]:
                        try:
                            btn = page.locator(s).first
                            if btn.is_visible(timeout=1000):
                                btn.click()
                                return
                        except Exception:
                            pass
                    page.keyboard.press("Enter")
                    return
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════════════
# PARTE 3 — BASE LEGAL
# ══════════════════════════════════════════════════════════════════════════════

BASE_LEGAL_DOCS = [
    {
        "nome":   "lei_organica_municipal.pdf",
        "titulo": "Lei Orgânica do Município de Ilhabela",
        "dica_url": f"{BASE_CAMARA}",
        "urls": [
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/lei_organica.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/lei-organica.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/leiorganica.pdf",
            f"{BASE_CAMARA}/lei_organica_municipal.pdf",
            f"{BASE_PREF}/uploads/lei_organica.pdf",
            f"{BASE_PREF}/uploads/lei-organica.pdf",
        ],
        "palavras_playwright": ["lei orgânica", "lei organica", "lei_organica"],
    },
    {
        "nome":   "regimento_interno_camara.pdf",
        "titulo": "Regimento Interno da Câmara Municipal",
        "dica_url": f"{BASE_CAMARA}",
        "urls": [
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/regimento_interno.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/regimento-interno.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/regimentointerno.pdf",
            f"{BASE_CAMARA}/regimento_interno.pdf",
            f"{BASE_PREF}/uploads/regimento_interno.pdf",
        ],
        "palavras_playwright": ["regimento interno", "regimento_interno"],
    },
    {
        "nome":   "plano_diretor_ilhabela.pdf",
        "titulo": "Plano Diretor do Município de Ilhabela",
        "dica_url": f"{BASE_PREF}/portal/legislacao",
        "urls": [
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/plano_diretor.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/planodiretor.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/plano-diretor.pdf",
            f"{BASE_PREF}/uploads/plano_diretor.pdf",
            f"{BASE_PREF}/uploads/planodiretor.pdf",
            f"{BASE_PREF}/uploads/plano-diretor.pdf",
        ],
        "palavras_playwright": ["plano diretor", "plano_diretor"],
    },
    {
        "nome":   "codigo_posturas_ilhabela.pdf",
        "titulo": "Código de Posturas do Município",
        "dica_url": f"{BASE_PREF}/portal/legislacao",
        "urls": [
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/codigo_postura.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/codigo-postura.pdf",
            f"{BASE_CAMARA}/MDMwMTgxMDA3/documentos/codigopostura.pdf",
            f"{BASE_PREF}/uploads/codigo_posturas.pdf",
            f"{BASE_PREF}/uploads/codigo-posturas.pdf",
        ],
        "palavras_playwright": ["código de posturas", "codigo de posturas", "codigo_postura"],
    },
]


def baixar_base_legal(force=False):
    log.info("=" * 60)
    log.info("PARTE 3 — BASE LEGAL (referencia, nao entra na analise)")
    log.info("=" * 60)

    nao_encontrados = []

    for doc in BASE_LEGAL_DOCS:
        dest = PDF_BASE / doc["nome"]
        log.info(f"\n-> {doc['titulo']}")

        if _ja_existe(dest, force):
            continue

        # Tenta cada URL rapidamente — sem retry, timeout curto
        # Se o primeiro 404 de um dominio confirma que o padrao nao existe,
        # para de tentar URLs do mesmo dominio/padrao
        baixou = False
        dominios_404 = set()

        for url in doc["urls"]:
            # Extrai dominio + primeiro nivel do path
            from urllib.parse import urlparse
            p = urlparse(url)
            prefixo = p.netloc + "/" + p.path.split("/")[1]
            if prefixo in dominios_404:
                log.info(f"   pulando (dominio ja deu 404): {url}")
                continue

            log.info(f"   tentando: {url}")
            r = _get_rapido(url)
            if r and r.content[:5] == b"%PDF-":
                if _salvar_pdf(r.content, dest):
                    baixou = True
                    break
            elif r:
                ct = r.headers.get("Content-Type", "?")
                log.info(f"   nao e PDF ({ct[:40]})")
            else:
                # 404 ou timeout — marca o prefixo
                dominios_404.add(prefixo)
                log.info(f"   nao encontrado")

        if not baixou:
            nao_encontrados.append(doc)

    # Segunda tentativa via Playwright — só se tiver pendentes
    if nao_encontrados:
        log.info(f"\nTentando {len(nao_encontrados)} doc(s) via Playwright...")
        _base_legal_playwright(nao_encontrados, force)

    # Resumo final
    baixados = sum(1 for doc in BASE_LEGAL_DOCS if (PDF_BASE / doc["nome"]).exists())
    ainda_faltam = [
        doc for doc in BASE_LEGAL_DOCS
        if not (PDF_BASE / doc["nome"]).exists()
    ]

    log.info(f"\n>> Base legal: {baixados}/{len(BASE_LEGAL_DOCS)} documentos salvos")

    if ainda_faltam:
        print()
        print("=" * 60)
        print("  DOCUMENTOS NAO ENCONTRADOS AUTOMATICAMENTE")
        print("  Salve manualmente em:")
        print(f"  {PDF_BASE}")
        print()
        for doc in ainda_faltam:
            print(f"  [ ] {doc['titulo']}")
            print(f"      -> salvar como: {doc['nome']}")
            if doc.get("dica_url"):
                print(f"      -> procurar em: {doc['dica_url']}")
        print()
        print("  Dica: no site da Camara, procure em:")
        print(f"  {BASE_CAMARA} -> menu Legislacao ou Transparencia")
        print("=" * 60)


def _base_legal_playwright(pendentes: list, force: bool):
    """Usa Playwright para varrer a Câmara em busca dos docs estáticos."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return

    # Páginas a varrer para encontrar os docs estáticos
    paginas_a_varrer = [
        f"{BASE_CAMARA}/",
        f"{BASE_CAMARA}/portal_transparencia_atas_sessoes.php",
        f"{BASE_CAMARA}/legislacao.php",
        f"{BASE_CAMARA}/documentos.php",
    ]

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=HEADERS["User-Agent"], locale="pt-BR")
        page = ctx.new_page()

        # Coleta todos os links PDF de todas as páginas
        todos_links = {}   # url -> texto
        for url_pag in paginas_a_varrer:
            try:
                page.goto(url_pag, wait_until="networkidle", timeout=20000)
                time.sleep(1)
                links_el = page.locator("a[href*='.pdf']")
                for i in range(links_el.count()):
                    try:
                        href = links_el.nth(i).get_attribute("href") or ""
                        txt  = links_el.nth(i).inner_text().strip().lower()
                        if href:
                            url_c = href if href.startswith("http") else urljoin(BASE_CAMARA + "/", href)
                            todos_links[url_c] = txt
                    except Exception:
                        pass
            except Exception as e:
                log.warning(f"  Erro ao navegar {url_pag}: {e}")

        log.info(f"  Total de links PDF coletados: {len(todos_links)}")
        browser.close()

    # Para cada doc pendente, procura nas palavras-chave
    for doc in pendentes:
        dest = PDF_BASE / doc["nome"]
        if _ja_existe(dest, force):
            continue

        palavras = doc.get("palavras_playwright", [])
        for url_c, texto in todos_links.items():
            url_l = url_c.lower()
            if any(p in texto or p in url_l for p in palavras):
                log.info(f"  Playwright encontrou: {url_c}")
                r = _get(url_c)
                if r and _salvar_pdf(r.content, dest):
                    break


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="P.O.V.O. — Download da base local (uso unico)"
    )
    parser.add_argument("--so-do",     action="store_true", help="So Diario Oficial")
    parser.add_argument("--so-camara", action="store_true", help="So atas da Camara")
    parser.add_argument("--so-base",   action="store_true", help="So base legal")
    parser.add_argument("--force",     action="store_true", help="Re-baixa existentes")
    args = parser.parse_args()

    qualquer = args.so_do or args.so_camara or args.so_base
    tudo = not qualquer

    inicio = datetime.now()
    log.info("=" * 60)
    log.info("  P.O.V.O. -- Download da Base Local")
    log.info(f"  {inicio.strftime('%d/%m/%Y %H:%M')}")
    log.info("=" * 60)

    if tudo or args.so_do:
        print()
        baixar_diario_oficial(force=args.force)

    if tudo or args.so_camara:
        print()
        baixar_atas_camara(force=args.force)

    if tudo or args.so_base:
        print()
        baixar_base_legal(force=args.force)

    duracao = (datetime.now() - inicio).total_seconds()
    print()
    log.info("=" * 60)
    log.info(f"  Concluido em {duracao:.0f}s")
    log.info(f"  DOs:        {PDF_DO}")
    log.info(f"  Camara:     {PDF_CAMARA}")
    log.info(f"  Base legal: {PDF_BASE}")
    log.info("=" * 60)
    log.info("  Abra o P.O.V.O. e clique em 'Re-analisar Local'")
    log.info("=" * 60)


if __name__ == "__main__":
    main()
