"""
Scraper da Câmara Municipal de Ilhabela.
v3 - Usa Playwright pra navegar e requests pra baixar PDFs.

O site da Câmara bloqueia requests diretos (409), mas os PDFs
são acessíveis por URL direta. Então:
1. Playwright navega e preenche o formulário de busca
2. Extrai os hrefs dos ícones PDF na tabela de resultados
3. requests baixa os PDFs (funciona direto)
"""
import re
import json
import time
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests as req

from config import PDF_DIR, DATA_DIR, REQUEST_DELAY

logger = logging.getLogger(__name__)

BASE_URL_CAMARA = "https://www.camarailhabela.sp.gov.br"

PAGINAS = {
    "pautas": {
        "url": f"{BASE_URL_CAMARA}/portal_transparencia_pautas.php",
        "nome": "Pautas das Sessões",
    },
    "atas": {
        "url": f"{BASE_URL_CAMARA}/portal_transparencia_atas_sessoes.php",
        "nome": "Atas das Sessões",
    },
    "projetos": {
        "url": f"{BASE_URL_CAMARA}/projetos_de_lei.php",
        "nome": "Projetos de Lei",
    },
}

CAMARA_PDF_DIR = PDF_DIR / "camara"
CAMARA_PDF_DIR.mkdir(parents=True, exist_ok=True)
HISTORICO_PATH = DATA_DIR / "camara_historico.json"


class CamaraScraper:
    def __init__(self):
        self.browser = None
        self.context = None
        self.page = None
        self.historico = self._carregar_historico()

    # ------------------------------------------------------------------
    # Histórico
    # ------------------------------------------------------------------
    def _carregar_historico(self) -> dict:
        if HISTORICO_PATH.exists():
            try:
                return json.loads(HISTORICO_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"baixados": []}

    def _salvar_historico(self):
        HISTORICO_PATH.write_text(
            json.dumps(self.historico, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _ja_baixado(self, url: str) -> bool:
        return url in self.historico["baixados"]

    def _marcar_baixado(self, url: str):
        if url not in self.historico["baixados"]:
            self.historico["baixados"].append(url)

    # ------------------------------------------------------------------
    # Browser
    # ------------------------------------------------------------------
    def _iniciar_browser(self):
        if self.browser:
            return
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self.browser = self._pw.chromium.launch(headless=True)
            self.context = self.browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                locale="pt-BR",
            )
            self.page = self.context.new_page()
            logger.info("Navegador Playwright iniciado")
        except ImportError:
            raise ImportError(
                "Playwright não está instalado. Execute:\n"
                "  pip install playwright\n"
                "  playwright install chromium"
            )

    def _fechar_browser(self):
        if self.browser:
            try:
                self.browser.close()
                self._pw.stop()
            except Exception:
                pass
            self.browser = None
            logger.info("Navegador fechado")

    def _aceitar_cookies(self):
        try:
            for texto in ["Prosseguir", "prosseguir", "Aceitar", "OK"]:
                botao = self.page.locator(f"text='{texto}'")
                if botao.count() > 0 and botao.first.is_visible(timeout=2000):
                    botao.first.click()
                    time.sleep(1)
                    logger.info("Cookies aceitos")
                    return
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Navegar, buscar e extrair links
    # ------------------------------------------------------------------
    def _navegar_buscar_e_extrair(self, url: str, ano: int) -> list[dict]:
        """
        1. Abre a página
        2. Seleciona o ano
        3. Submete
        4. Extrai hrefs dos PDFs da tabela de resultados
        """
        logger.info(f"Navegando: {url}")
        self.page.goto(url, wait_until="networkidle", timeout=30000)
        time.sleep(2)
        self._aceitar_cookies()

        ano_str = str(ano)

        # === PREENCHE O ANO ===
        # Tenta todos os selects da página
        preencheu = False
        selects = self.page.locator("select")
        for i in range(selects.count()):
            sel = selects.nth(i)
            try:
                options = sel.locator("option")
                for j in range(options.count()):
                    if ano_str in (options.nth(j).inner_text() or ""):
                        sel.select_option(label=ano_str)
                        preencheu = True
                        logger.info(f"Ano {ano} selecionado no dropdown #{i}")
                        break
                    val = options.nth(j).get_attribute("value") or ""
                    if val == ano_str:
                        sel.select_option(value=ano_str)
                        preencheu = True
                        logger.info(f"Ano {ano} selecionado por value no dropdown #{i}")
                        break
                if preencheu:
                    break
            except Exception:
                continue

        # Se não achou dropdown, tenta input
        if not preencheu:
            inputs = self.page.locator("input[type='text'], input[type='number']")
            for i in range(inputs.count()):
                inp = inputs.nth(i)
                try:
                    inp.fill(ano_str)
                    preencheu = True
                    logger.info(f"Ano {ano} digitado em input #{i}")
                    break
                except Exception:
                    continue

        if not preencheu:
            logger.warning("Não conseguiu preencher o ano!")

        # === SUBMETE O FORMULÁRIO ===
        submeteu = False
        # Tenta vários seletores de botão
        for seletor in [
            "input[type='submit']",
            "button[type='submit']",
            "input[value*='esquis']",
            "input[value*='uscar']",
            "input[value*='onsult']",
            "button >> text=Pesquisar",
            "button >> text=Buscar",
            "button >> text=Consultar",
        ]:
            try:
                btn = self.page.locator(seletor).first
                if btn.is_visible(timeout=1000):
                    btn.click()
                    submeteu = True
                    logger.info(f"Submetido via: {seletor}")
                    break
            except Exception:
                continue

        if not submeteu:
            # Último recurso: Enter
            self.page.keyboard.press("Enter")
            logger.info("Submetido via Enter")

        # Aguarda a página de resultados
        self.page.wait_for_load_state("networkidle", timeout=20000)
        time.sleep(3)

        # Verifica se a URL mudou pra #view (como no screenshot)
        current_url = self.page.url
        logger.info(f"URL após busca: {current_url}")

        # === EXTRAI LINKS DE PDFs ===
        return self._extrair_pdf_links()

    # Documentos estáticos do site que NÃO devem ser baixados
    DOCUMENTOS_IGNORAR = [
        "lei_organica", "lei-organica", "leiorganica",
        "regimento_interno", "regimento-interno", "regimentointerno",
        "codigo_postura", "codigo-postura", "codigopostura",
        "plano_diretor", "plano-diretor", "planodiretor",
        "uso_do_solo", "uso-do-solo", "usodosolo", "uso_solo",
        "tabela", "tabela_honorarios",
        "leisconcurso", "processo_seletivo",
    ]

    def _url_e_documento_estatico(self, url: str) -> bool:
        """Verifica se a URL é de um documento estático/referência."""
        url_lower = url.lower()
        return any(doc in url_lower for doc in self.DOCUMENTOS_IGNORAR)

    def _extrair_pdf_links(self) -> list[dict]:
        """
        Extrai links de PDF da página de resultados.
        FILTRA documentos estáticos do menu (lei orgânica, regimento, etc).

        Procura por:
        1. Links (<a>) que contêm imagens (ícone PDF)
        2. Links que apontam pra .pdf
        3. Links dentro de tabelas com texto de sessão/projeto
        """
        resultados = []
        urls_vistas = set()

        # Pega o HTML completo pra análise
        html = self.page.content()

        # Método 1: Todos os <a> com href contendo .pdf
        links = self.page.locator("a[href*='.pdf']")
        count = links.count()
        logger.info(f"Links com .pdf no href: {count}")

        for i in range(count):
            try:
                link = links.nth(i)
                href = link.get_attribute("href") or ""
                if not href or href in urls_vistas:
                    continue

                url_completa = href
                if not href.startswith("http"):
                    url_completa = urljoin(BASE_URL_CAMARA + "/", href)

                urls_vistas.add(href)

                # Filtra documentos estáticos do menu
                if self._url_e_documento_estatico(url_completa):
                    logger.debug(f"Ignorando documento estático: {href}")
                    continue

                # Pega o texto da linha inteira (tr pai)
                titulo = ""
                data = ""

                try:
                    # Sobe até a <tr> pai
                    tr = link.locator("xpath=ancestor::tr")
                    if tr.count() > 0:
                        texto_tr = tr.first.inner_text()
                        # Extrai data (DD/MM/YYYY)
                        m = re.search(r"(\d{2}/\d{2}/\d{4})", texto_tr)
                        if m:
                            data = m.group(1)
                        # Extrai título (SESSÃO ORDINÁRIA etc)
                        m2 = re.search(
                            r"(SESS[ÃA]O\s+(?:ORDIN[ÁA]RIA|EXTRAORDIN[ÁA]RIA)"
                            r"[^\n]*\d{2}/\d{2}/\d{4})",
                            texto_tr, re.IGNORECASE
                        )
                        if m2:
                            titulo = m2.group(1).strip()
                        elif not titulo:
                            # Tenta PL / Projeto de Lei
                            m3 = re.search(
                                r"((?:PL|PROJETO\s+DE\s+LEI)[^\n]+)",
                                texto_tr, re.IGNORECASE
                            )
                            if m3:
                                titulo = m3.group(1).strip()
                except Exception:
                    pass

                if not titulo:
                    titulo = Path(href).stem

                # Normaliza data
                data_iso = ""
                m = re.match(r"(\d{2})/(\d{2})/(\d{4})", data)
                if m:
                    data_iso = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"

                resultados.append({
                    "titulo": titulo,
                    "data": data,
                    "data_iso": data_iso,
                    "url_pdf": url_completa,
                })

            except Exception as e:
                logger.debug(f"Erro no link {i}: {e}")

        # Método 2: Se não achou via href, procura no HTML bruto
        if not resultados:
            logger.info("Nenhum link .pdf direto, buscando no HTML bruto...")
            # Padrão: /MDMwMTgxMDA3/documentos/.../YYYY/hash.pdf
            matches = re.findall(
                r'href=["\']([^"\']*?/documentos/[^"\']*?\.pdf)["\']',
                html, re.IGNORECASE
            )
            for href in matches:
                if href in urls_vistas:
                    continue
                urls_vistas.add(href)

                url_completa = href
                if not href.startswith("http"):
                    url_completa = urljoin(BASE_URL_CAMARA + "/", href)

                if self._url_e_documento_estatico(url_completa):
                    continue

                resultados.append({
                    "titulo": Path(href).stem,
                    "data": "",
                    "data_iso": "",
                    "url_pdf": url_completa,
                })

        # Método 3: Qualquer link com /documentos/ ou /docs/
        if not resultados:
            logger.info("Buscando padrão /docs/ no HTML...")
            matches = re.findall(
                r'href=["\']([^"\']*?/docs/[^"\']*?\.pdf)["\']',
                html, re.IGNORECASE
            )
            for href in matches:
                if href in urls_vistas:
                    continue
                urls_vistas.add(href)

                url_completa = href
                if not href.startswith("http"):
                    url_completa = urljoin(BASE_URL_CAMARA + "/", href)

                if self._url_e_documento_estatico(url_completa):
                    continue

                resultados.append({
                    "titulo": Path(href).stem,
                    "data": "",
                    "data_iso": "",
                    "url_pdf": url_completa,
                })

        # Método 4: Links onclick que abrem PDFs
        if not resultados:
            logger.info("Buscando em onclick/javascript...")
            matches = re.findall(
                r"(?:window\.open|location\.href|window\.location)"
                r"\s*[\(=]\s*['\"]([^'\"]*\.pdf)['\"]",
                html, re.IGNORECASE
            )
            for href in matches:
                if href in urls_vistas:
                    continue
                urls_vistas.add(href)

                url_completa = href
                if not href.startswith("http"):
                    url_completa = urljoin(BASE_URL_CAMARA + "/", href)

                if self._url_e_documento_estatico(url_completa):
                    continue

                resultados.append({
                    "titulo": Path(href).stem,
                    "data": "",
                    "data_iso": "",
                    "url_pdf": url_completa,
                })

        # Se ainda nada, salva o HTML pra debug
        if not resultados:
            debug_path = DATA_DIR / "camara_debug_page.html"
            debug_path.write_text(html, encoding="utf-8")
            logger.warning(
                f"Nenhum PDF encontrado! HTML salvo em {debug_path} pra debug."
            )

        logger.info(f"Total de PDFs encontrados: {len(resultados)}")
        return resultados

    # ------------------------------------------------------------------
    # Download (via requests — funciona direto!)
    # ------------------------------------------------------------------
    def _baixar_pdf(self, url: str, tipo: str, titulo: str) -> Path | None:
        """Baixa PDF via requests (URLs diretas funcionam)."""
        nome_limpo = re.sub(r'[^\w\-.]', '_', titulo)[:80]
        filename = f"camara_{tipo}_{nome_limpo}.pdf"
        filepath = CAMARA_PDF_DIR / filename

        if filepath.exists() and filepath.stat().st_size > 500:
            logger.info(f"Já existe: {filepath.name}")
            return filepath

        logger.info(f"Baixando: {titulo[:60]}...")

        try:
            resp = req.get(
                url,
                timeout=30,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    ),
                },
                allow_redirects=True,
            )

            if resp.content[:5] == b"%PDF-" or "pdf" in resp.headers.get(
                "Content-Type", ""
            ).lower():
                filepath.write_bytes(resp.content)
                size = len(resp.content)
                logger.info(f"Salvo: {filepath.name} ({size:,} bytes)")
                return filepath
            else:
                logger.warning(
                    f"Não é PDF ({resp.status_code}, "
                    f"Content-Type: {resp.headers.get('Content-Type', '?')})"
                )
                return None

        except Exception as e:
            logger.error(f"Erro ao baixar {url}: {e}")
            return None

    # ------------------------------------------------------------------
    # Pipeline por tipo
    # ------------------------------------------------------------------
    def _coletar_tipo(
        self, tipo: str, ano: int, force: bool = False, limite: int = 1
    ) -> list[dict]:
        config = PAGINAS.get(tipo)
        if not config:
            return []

        logger.info(f"\n📋 {config['nome']} — {ano} (limite: {limite})")

        docs = self._navegar_buscar_e_extrair(config["url"], ano)

        if not docs:
            logger.info(f"Nenhum documento encontrado para {config['nome']}")
            return []

        # Ordena por data (mais recente primeiro)
        docs.sort(key=lambda d: d.get("data_iso", ""), reverse=True)

        # Filtra já baixados
        if not force:
            novos = [d for d in docs if not self._ja_baixado(d["url_pdf"])]
            if len(novos) < len(docs):
                logger.info(
                    f"{len(docs) - len(novos)} já baixados, {len(novos)} novos"
                )
            docs = novos

        # Aplica limite (pega só os N mais recentes)
        if limite and len(docs) > limite:
            logger.info(f"Limitando a {limite} mais recente(s) de {len(docs)} disponíveis")
            docs = docs[:limite]

        # Baixa os PDFs
        resultados = []
        for doc in docs:
            pdf_path = self._baixar_pdf(doc["url_pdf"], tipo, doc["titulo"])

            if pdf_path:
                self._marcar_baixado(doc["url_pdf"])
                resultados.append({
                    "tipo": tipo,
                    "titulo": doc["titulo"],
                    "data": doc["data_iso"] or doc["data"],
                    "pdf_path": pdf_path,
                    "url_original": doc["url_pdf"],
                })

            time.sleep(REQUEST_DELAY)

        logger.info(f"✅ {config['nome']}: {len(resultados)} baixados")
        return resultados

    # ------------------------------------------------------------------
    # Pipeline completo
    # ------------------------------------------------------------------
    def coletar(
        self,
        ano: int = None,
        tipos: list[str] = None,
        force: bool = False,
        limite: int = 1,
    ) -> list[dict]:
        """
        Pipeline principal.

        Args:
            ano: Ano para buscar (padrão: atual)
            tipos: ["pautas", "atas", "projetos"] (padrão: todos)
            force: Rebaixa mesmo se já baixado
            limite: Quantos documentos mais recentes pegar por tipo
                    (padrão: 1 = só o mais recente. 0 = todos)
        """
        if ano is None:
            ano = datetime.now().year
        if tipos is None:
            tipos = ["pautas", "atas", "projetos"]

        todos = []

        try:
            self._iniciar_browser()

            for tipo in tipos:
                resultado = self._coletar_tipo(tipo, ano, force, limite)
                todos.extend(resultado)

        except ImportError as e:
            logger.error(str(e))
            raise
        except Exception as e:
            logger.error(f"Erro na coleta da Câmara: {e}")
            import traceback
            traceback.print_exc()
        finally:
            self._salvar_historico()
            self._fechar_browser()

        logger.info(f"\n📊 Total Câmara: {len(todos)} documentos")
        return todos


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    print("=" * 50)
    print("Teste do Scraper da Câmara de Ilhabela")
    print("=" * 50)

    scraper = CamaraScraper()

    try:
        resultados = scraper.coletar(ano=2026, tipos=["atas"])

        print(f"\nResultados: {len(resultados)}")
        for r in resultados[:5]:
            print(f"  [{r['tipo']}] {r['titulo'][:60]} — {r['data']}")

        if not resultados:
            print("\nNenhum resultado.")
            print("Verifique o arquivo data/camara_debug_page.html")

    except ImportError as e:
        print(f"\n⚠️  {e}")
    except Exception as e:
        print(f"\n❌ Erro: {e}")
        import traceback
        traceback.print_exc()
