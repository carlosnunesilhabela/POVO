"""
Páginas Amarelas — Diretório de contatos públicos de Ilhabela.

Compila dados de múltiplas fontes:
- Site da prefeitura (secretarias, estrutura organizacional)
- Site da Câmara (vereadores — requer Playwright)
- Busca web (MP, Defensoria, TCE)
- Diário Oficial (nomeações/exonerações via preprocessor)

Dados salvos em data/paginas_amarelas.json
"""
import json
import logging
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from config import DATA_DIR, REQUEST_TIMEOUT, USER_AGENT
from cidade_ctx import get_ctx, CidadeCtx

logger = logging.getLogger(__name__)

PAGINAS_AMARELAS_PATH = DATA_DIR / "paginas_amarelas.json"

# ====================================================================
# ESTRUTURA BASE (dados curados + scraping)
# ====================================================================

def _dados_base(ctx=None) -> dict:
    """Retorna estrutura base com dados curados de fontes públicas."""
    ctx = ctx or get_ctx()
    if ctx.slug == "ilhabela":
        return _dados_base_ilhabela()
    return _dados_base_generico(ctx)


def _dados_base_generico(ctx) -> dict:
    """Estrutura base genérica para qualquer município."""
    return {
        "atualizado_em": "",
        "fonte": "Scraping automático + curadoria pública",
        "executivo": {"prefeito": {}, "secretarias": []},
        "camara": {"vereadores": []},
        "controle_externo": {
            "mp": {"nome": f"Ministério Público — {ctx.municipio}", "nota": "Busque em www.mpsp.mp.br para contatos locais"},
            "defensoria": {"nome": f"Defensoria Pública — {ctx.municipio}", "telefone": "0800 773 4340"},
            "tce": {"nome": "Tribunal de Contas do Estado de São Paulo", "telefone": "0800 800 7575 / (11) 99508-7638", "site": "https://www.tce.sp.gov.br", "transparencia": f"https://transparencia.tce.sp.gov.br/municipio/{ctx.slug}"},
        },
        "servicos": {}, "conselhos": {}, "sociedade_civil": [],
    }


def _dados_base_ilhabela() -> dict:
    """Estrutura base com dados curados de Ilhabela."""
    return {
        "atualizado_em": "",
        "fonte": "Scraping automático + curadoria pública",

        "executivo": {
            "prefeito": {
                "nome": "Antonio Luiz Colucci",
                "cargo": "Prefeito Municipal",
                "mandato": "2025–2028",
                "telefone": "(12) 3896-9200 ramal 9204",
                "email": "gabinete@ilhabela.sp.gov.br",
                "endereco": "R. Pref. Mariano Procópio de Araújo Carvalho, 86 - Perequê",
            },
            "secretarias": [],
        },

        "camara": {
            "telefone": "(12) 3896-9600",
            "endereco": "Av. Dona Germana, 85 - Centro - Ilhabela - SP - CEP 11635-134",
            "vereadores": [],
        },

        "controle_externo": {
            "mp": {
                "nome": "Promotoria de Justiça de Ilhabela",
                "promotor": "Raul Agripino dos Santos Pinto",
                "cargo": "1º Promotor de Justiça",
                "telefone": "(12) 3895-8911",
                "email": "pjilhabela@mpsp.mp.br",
                "endereco": "R. Benedito dos Anjos Sampaio, 29 - Ilhabela - CEP 11630-000",
            },
            "defensoria": {
                "nome": "Defensoria Pública — São Sebastião",
                "telefone": "0800 773 4340",
                "endereco": "R. Ipiranga, 50 - Centro, São Sebastião",
                "nota": "Atende Ilhabela. Agendamento pelo site ou telefone.",
            },
            "tce": {
                "nome": "Tribunal de Contas do Estado de São Paulo",
                "telefone": "0800 800 7575 / (11) 99508-7638",
                "site": "https://www.tce.sp.gov.br",
                "transparencia": "https://transparencia.tce.sp.gov.br/municipio/ilhabela",
            },
        },

        "servicos": {
            "conselho_tutelar": {
                "nome": "Conselho Tutelar de Ilhabela",
                "telefone": "(12) 3896-3932 / 3896-1023",
                "horario": "8h às 18h",
                "endereco": "R. Luiz Ameixeiro, 33 Sl 2 - Perequê - CEP 11633-052",
            },
            "procon": {
                "nome": "PROCON Ilhabela",
                "telefone": "(12) 3896-9200 ramais 9016/9017/9018",
                "email": "procon@ilhabela.sp.gov.br",
                "endereco": "Av. Princesa Isabel, 1333 - Perequê",
            },
            "ouvidoria": {
                "nome": "Ouvidoria Municipal",
                "responsavel": "Emerson Afonso Leite Panace",
                "telefone": "(12) 3896-9200 ramal 9286",
            },
            "bombeiros": {
                "nome": "Corpo de Bombeiros",
                "telefone": "193 / (12) 3895-1045",
            },
            "capitania": {
                "nome": "Capitania dos Portos",
                "telefone": "(12) 3892-1555",
            },
        },

        "conselhos": {},

        "sociedade_civil": [],
    }


# ====================================================================
# SCRAPER: SECRETARIAS DA PREFEITURA
# ====================================================================

def _decode_cf_email(encoded: str) -> str:
    """Decodifica emails protegidos pelo CloudFlare (data-cfemail)."""
    try:
        r = int(encoded[:2], 16)
        return "".join(
            chr(int(encoded[i:i + 2], 16) ^ r)
            for i in range(2, len(encoded), 2)
        )
    except Exception:
        return ""


def _encontrar_url_secretarias(base_url: str) -> str | None:
    """Tenta encontrar a URL da página de secretarias a partir da base."""
    candidatas = [
        f"{base_url}/portal/secretarias",
        f"{base_url}/secretarias",
        f"{base_url}/estrutura-administrativa",
        f"{base_url}/orgaos",
        f"{base_url}/governo/secretarias",
    ]
    for url in candidatas:
        try:
            r = requests.head(url, timeout=10, headers={"User-Agent": USER_AGENT}, allow_redirects=True)
            if r.status_code < 400:
                return url
        except Exception:
            pass
    return None


def _extrair_secretarias_links(soup, base_url: str) -> list[dict]:
    """Extrai secretarias a partir de links na página (estratégia por links)."""
    termos = ["secretaria", "gabinete", "fundo social", "departamento"]
    secretarias = []
    vistos = set()

    for link in soup.find_all("a", href=True):
        texto = link.get_text(strip=True)
        if not texto or len(texto) < 10 or len(texto) > 120:
            continue
        texto_lower = texto.lower()
        if any(t in texto_lower for t in termos) and texto not in vistos:
            vistos.add(texto)
            href = link.get("href", "")
            if href and not href.startswith("http"):
                from urllib.parse import urljoin
                href = urljoin(base_url, href)
            secretarias.append({
                "nome": texto,
                "responsavel": "",
                "telefone": "",
                "email": "",
                "endereco": "",
                "url": href,
            })

    return secretarias


def scrape_secretarias(ctx=None) -> list[dict]:
    """Coleta secretarias do site da prefeitura.

    Estrutura do site (texto):
        Nome da Secretaria
        Nome do Responsável
        Horário
        Telefone
        Email
        Endereço
        Ver mais
    """
    ctx = ctx or get_ctx()
    url = _encontrar_url_secretarias(ctx.base_url)
    if not url:
        logger.warning(f"Pagina de secretarias nao encontrada em {ctx.base_url}")
        return []
    logger.info(f"Coletando secretarias de {url}...")

    try:
        r = requests.get(url, timeout=REQUEST_TIMEOUT,
                         headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
    except Exception as e:
        logger.error(f"Erro ao acessar secretarias: {e}")
        return []

    soup = BeautifulSoup(r.text, "lxml")

    # Estratégia 1: links (funciona para muitos sites)
    secretarias_links = _extrair_secretarias_links(soup, ctx.base_url)
    if len(secretarias_links) >= 5:
        logger.info(f"Encontradas {len(secretarias_links)} secretarias (via links)")
        return secretarias_links

    # Estratégia 2: parsing de texto (Ilhabela e sites similares)
    # Decodifica emails protegidos pelo CloudFlare
    for cf in soup.find_all("span", class_="__cf_email__"):
        encoded = cf.get("data-cfemail", "")
        if encoded:
            decoded = _decode_cf_email(encoded)
            cf.replace_with(decoded)
    for cf in soup.find_all(attrs={"data-cfemail": True}):
        encoded = cf.get("data-cfemail", "")
        if encoded:
            decoded = _decode_cf_email(encoded)
            cf.replace_with(decoded)

    texto = soup.get_text("\n", strip=True)

    # Divide em blocos: cada bloco começa com "Secretaria Municipal" ou "Gabinete" etc
    blocos = re.split(
        r"\n(?=Secretaria Municipal|Gabinete do Prefeito|Departamento de|Fundo Social)",
        texto,
    )

    secretarias = []
    for bloco in blocos:
        linhas = [l.strip() for l in bloco.strip().split("\n") if l.strip()]
        if len(linhas) < 3:
            continue

        nome_sec = linhas[0]
        if not any(k in nome_sec.lower() for k in ["secretaria", "gabinete", "departamento", "fundo"]):
            continue

        # Linha 2: responsável (nome de pessoa — não começa com número nem horário)
        responsavel = ""
        telefone = ""
        email = ""
        endereco = ""

        for linha in linhas[1:]:
            if linha.lower().startswith("ver mais"):
                continue
            # Email
            m_email = re.search(r"[\w.+-]+@[\w.]+\.(?:gov\.br|br)", linha)
            if m_email:
                email = m_email.group(0)
                continue
            # Telefone
            if re.match(r"^\(?\d{2}\)?[\s-]*\d{4}", linha):
                telefone = linha
                continue
            # Horário (ex: "10:00 às 17:00")
            if re.match(r"^\d{1,2}:\d{2}", linha):
                continue
            # Endereço (começa com Rua, Av, Prefeitura, etc)
            if re.match(r"^(?:Rua|Av\.|Avenida|R\.|Prefeitura|Pra[çc]a)", linha):
                endereco = linha
                continue
            # Cargo específico (ex: "Prefeito Municipal - Nome")
            m_cargo = re.match(r"^(?:Prefeito|Vice)[^-]*-\s*(.+)", linha)
            if m_cargo:
                responsavel = m_cargo.group(1).strip()
                continue
            # Se não é nada acima e parece nome de pessoa (primeira linha após título)
            if (not responsavel
                    and re.match(r"^[A-ZÀ-Ú][a-zà-ú]", linha)
                    and len(linha) < 80
                    and "ir para" not in linha.lower()
                    and "prefeitura" not in linha.lower()
                    and "cookie" not in linha.lower()
                    and "aceitar" not in linha.lower()
                    and "acessibilidade" not in linha.lower()):
                responsavel = linha
                continue

        # Pula cabeçalho da página e linhas de navegação
        if "prefeitura municipal" in nome_sec.lower():
            continue

        secretarias.append({
            "nome": nome_sec,
            "responsavel": responsavel,
            "telefone": telefone,
            "email": email,
            "endereco": endereco,
        })

    logger.info(f"Encontradas {len(secretarias)} secretarias")
    return secretarias


# ====================================================================
# SCRAPER: VEREADORES DA CÂMARA (Playwright)
# ====================================================================

def scrape_vereadores(ctx=None) -> list[dict]:
    """Coleta vereadores do site da Câmara via Playwright (JS rendering)."""
    ctx = ctx or get_ctx()
    if ctx.slug != "ilhabela":
        logger.info(f"scrape_vereadores: sem suporte para {ctx.slug} (apenas Ilhabela)")
        return []
    logger.info("Coletando vereadores da Câmara (Playwright)...")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright não instalado. Usando dados estáticos dos vereadores.")
        return _vereadores_estaticos()

    vereadores = []
    base = "https://www.camarailhabela.sp.gov.br"
    ids_conhecidos = [70, 80, 63, 76, 69, 72, 82, 83, 84, 61, 41]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )
            page = ctx.new_page()

            for vid in ids_conhecidos:
                try:
                    url = f"{base}/detalhes_vereador.php?Id={vid}"
                    page.goto(url, timeout=15000)
                    page.wait_for_load_state("networkidle", timeout=10000)

                    content = page.content()
                    soup = BeautifulSoup(content, "lxml")
                    texto = soup.get_text("\n", strip=True)

                    # Nome e partido: padrão "VEREADOR(A)\nNome Completo (Apelido) -\nPartido"
                    nome = ""
                    partido = ""
                    m_ver = re.search(
                        r"VEREADOR\(A\)\s*\n\s*(.+?)(?:\s*-\s*\n\s*(.+?)(?:\n|$)|\s*\n)",
                        texto,
                    )
                    if m_ver:
                        nome = m_ver.group(1).strip().rstrip("-").strip()
                        partido = (m_ver.group(2) or "").strip()

                    if not nome:
                        m_nome = re.search(r"Vereador[a]?\s+(.+?)(?:\s*[-|]|$)", texto)
                        nome = m_nome.group(1).strip() if m_nome else f"Vereador ID {vid}"

                    # Email
                    m_email = re.search(r"[\w.+-]+@camarailhabela\.sp\.gov\.br", texto)
                    email = m_email.group(0) if m_email else ""

                    # Foto
                    imgs = soup.find_all("img", src=re.compile(r"vereador", re.I))
                    foto_url = ""
                    if imgs:
                        src = imgs[0].get("src", "")
                        if src and not src.startswith("http"):
                            src = f"{base}/{src.lstrip('./')}"
                        foto_url = src

                    vereadores.append({
                        "nome": nome,
                        "partido": partido,
                        "email": email,
                        "foto_url": foto_url,
                        "perfil_url": url,
                        "id": vid,
                    })
                    logger.info(f"  Vereador {vid}: {nome} ({partido})")
                    time.sleep(1)

                except Exception as e:
                    logger.warning(f"  Erro vereador {vid}: {e}")

            browser.close()

    except Exception as e:
        logger.error(f"Erro Playwright: {e}")
        return _vereadores_estaticos()

    if not vereadores:
        return _vereadores_estaticos()

    return vereadores


def _vereadores_estaticos(ctx=None) -> list[dict]:
    """Dados estáticos dos vereadores (fallback quando Playwright falha)."""
    ctx = ctx or get_ctx()
    if ctx.slug != "ilhabela":
        return []
    b = "https://www.camarailhabela.sp.gov.br"
    f = f"{b}/painel/vereadores"
    return [
        {"nome": "Ezequiel de Jesus Alves (Ezequiel Alves)", "partido": "PL", "email": "vereadorezequielalves@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_28012021102249.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=70", "id": 70, "nota": "Presidente da Câmara"},
        {"nome": "Eduardo de Oliveira Santos (Eduardinho)", "partido": "Republicanos", "email": "vereadoreduardinho@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_18032025111530.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=80", "id": 80},
        {"nome": "Antônio Marcos Silva Batista (Marquinhos Guti)", "partido": "Republicanos", "email": "vereadormarquinhosguti@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_09022017124331.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=63", "id": 63},
        {"nome": "José Pereira da Silva (Zé Preto)", "partido": "PP", "email": "vereadorzepreto@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_28012021105608.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=76", "id": 76},
        {"nome": "Alexander Augusto Jesus dos Santos (Leléco Augusto)", "partido": "PP", "email": "vereadorleleco@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_28012021101942.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=69", "id": 69},
        {"nome": "Edilson Cesar dos Santos (Edilson da Ilha)", "partido": "PL", "email": "vereadoredilson@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_28012021102741.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=72", "id": 72},
        {"nome": "Elionalva Rodrigues de Oliveira (Enfermeira Nalva)", "partido": "PL", "email": "ver.nalvaenfermeira@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_18032025141057.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=82", "id": 82},
        {"nome": "José Milton Xavier de Melo (Pastor José Milton)", "partido": "Republicanos", "email": "vereador.prjosemilton@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_18032025141129.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=83", "id": 83},
        {"nome": "Manoel Anizio da Silva Junior (Manuh Junior)", "partido": "PSDB", "email": "vereadormanuhjr@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_18032025141202.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=84", "id": 84},
        {"nome": "Nanci Peres de Araújo Zanato (Nanci Zanato)", "partido": "PL", "email": "vereadorananci@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_09022017125859.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=61", "id": 61},
        {"nome": "Thiago Souza Santos (Dr. Thiago)", "partido": "Republicanos", "email": "vereadordrthiago@camarailhabela.sp.gov.br", "foto_url": f"{f}/vereador_01022013143716.jpg", "perfil_url": f"{b}/detalhes_vereador.php?Id=41", "id": 41},
    ]


# ====================================================================
# COMPILAR TUDO
# ====================================================================

def compilar_paginas_amarelas(usar_playwright: bool = True, slug: str = None) -> dict:
    """Compila o diretório completo de contatos públicos."""
    from datetime import datetime

    ctx = get_ctx(slug)
    dados = _dados_base(ctx)
    dados["atualizado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Secretarias
    secretarias = scrape_secretarias(ctx)
    if secretarias:
        dados["executivo"]["secretarias"] = secretarias

    # Vereadores
    if usar_playwright:
        vereadores = scrape_vereadores(ctx)
    else:
        vereadores = _vereadores_estaticos(ctx)
    dados["camara"]["vereadores"] = vereadores

    # Salva JSON
    PAGINAS_AMARELAS_PATH.write_text(
        json.dumps(dados, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info(f"Páginas Amarelas salvas: {PAGINAS_AMARELAS_PATH}")
    logger.info(f"  {len(secretarias)} secretarias, {len(vereadores)} vereadores")

    return dados


# ====================================================================
# CLI
# ====================================================================

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    import argparse
    parser = argparse.ArgumentParser(description="Páginas Amarelas — Ilhabela")
    parser.add_argument("--sem-playwright", action="store_true",
                        help="Não usar Playwright (dados estáticos dos vereadores)")
    args = parser.parse_args()

    dados = compilar_paginas_amarelas(usar_playwright=not args.sem_playwright)

    print(f"\n=== PÁGINAS AMARELAS ===")
    print(f"Secretarias: {len(dados['executivo']['secretarias'])}")
    print(f"Vereadores: {len(dados['camara']['vereadores'])}")
    print(f"\nSalvo em: {PAGINAS_AMARELAS_PATH}")
