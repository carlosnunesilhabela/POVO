"""
P.O.V.O. — Scraper Factory
============================
Ponte de integração entre o pipeline existente (povo.py / main.py)
e o scraper universal.

COMO FUNCIONA:
  Em vez de:
      from scraper import DiarioScraper     ← só Ilhabela
  
  Use:
      from scraper_factory import criar_scraper_do
      scraper = criar_scraper_do()          ← qualquer município

  O factory detecta:
    1. Se existe deploy/{slug}/deteccao.json → usa scraper universal
    2. Se existe config com TIPO_ESTRUTURA_DO → usa scraper universal
    3. Senão → fallback pro DiarioScraper original de Ilhabela

  O retorno de scraper.coletar() é SEMPRE o mesmo formato:
    [{
        "edicao": str,
        "data": str,
        "pdf_path": Path,
        "url_original": str,
        "download_url": str,   # pode não existir no universal
    }]

INTEGRAÇÃO COM povo.py:
  Basta trocar UMA linha no run_pipeline:
    - from scraper import DiarioScraper
    + from scraper_factory import criar_scraper_do
  
  E trocar:
    - scraper = DiarioScraper()
    - edicoes = scraper.coletar(dias=dias)
    + scraper = criar_scraper_do(callback=emit)
    + edicoes = scraper.coletar(dias=dias)
"""
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
DEPLOY_DIR = BASE_DIR / "deploy"


def _detectar_municipio_deploy() -> dict | None:
    """
    Detecta se existe configuração de deploy para algum município.
    
    Procura em:
      1. deploy/{qualquer_slug}/deteccao.json
      2. deploy/municipio_atual.json (marcador de qual deploy usar)
    
    Retorna o dict do deteccao.json ou None.
    """
    if not DEPLOY_DIR.exists():
        return None

    # Se existe marcador de município ativo
    marcador = DEPLOY_DIR / "municipio_ativo.json"
    if marcador.exists():
        try:
            info = json.loads(marcador.read_text(encoding="utf-8"))
            slug = info.get("slug", "")
            det_path = DEPLOY_DIR / slug / "deteccao.json"
            if det_path.exists():
                det = json.loads(det_path.read_text(encoding="utf-8"))
                logger.info(f"Deploy ativo: {det.get('municipio', slug)}/{det.get('uf', '?')}")
                return det
        except Exception as e:
            logger.warning(f"Erro ao ler marcador ativo: {e}")

    # Senão, procura qualquer deploy disponível
    for subdir in sorted(DEPLOY_DIR.iterdir()):
        if subdir.is_dir():
            det_path = subdir / "deteccao.json"
            if det_path.exists():
                try:
                    det = json.loads(det_path.read_text(encoding="utf-8"))
                    logger.info(f"Deploy encontrado: {det.get('municipio', subdir.name)}")
                    return det
                except Exception:
                    continue

    return None


def _eh_ilhabela() -> bool:
    """Verifica se o config.py atual é de Ilhabela (padrão original)."""
    try:
        from config import BASE_URL
        return "ilhabela" in BASE_URL.lower()
    except Exception:
        return True  # Se não tem config, assume Ilhabela (original)


class ScraperAdaptavel:
    """
    Wrapper que adapta o scraper universal para a interface
    esperada pelo povo.py.
    
    Mantém a mesma API:
      - scraper.coletar(dias=N) → [{edicao, data, pdf_path, url_original}]
    """

    def __init__(self, deteccao: dict, callback=None):
        from scraper_universal import ConfigMunicipio, DiarioUniversal

        self.config = ConfigMunicipio(cfg=deteccao)
        self.scraper = DiarioUniversal(self.config, callback=callback)
        self.municipio = self.config.municipio
        self.uf = self.config.uf

    def coletar(
        self,
        dias: int = 7,
        edicao_especifica: str = None,
        force: bool = False,
    ) -> list[dict]:
        """
        Coleta edições — mesma interface do DiarioScraper original.
        """
        return self.scraper.coletar(
            dias=dias,
            edicao_especifica=edicao_especifica,
            force=force,
        )

    def listar_edicoes(self, ano: int = None) -> list[dict]:
        """Atalho para listar edições via estratégia."""
        return self.scraper.estrategia.listar_edicoes(ano)


def criar_scraper_do(callback=None, forcar_universal: bool = False, cidade_slug: str = None):
    """
    Factory principal — cria o scraper correto para o município.

    Parâmetros:
        callback: função emit(msg, level) para enviar status à GUI
        forcar_universal: se True, nunca usa o DiarioScraper original
        cidade_slug: slug da cidade (None = cidade ativa)

    Retorna:
        Instância de ScraperAdaptavel (universal) ou DiarioScraper (Ilhabela)
    """
    # Determina a cidade ativa
    if not cidade_slug:
        from cidade_ctx import get_ctx
        cidade_slug = get_ctx().slug

    # 1. Se é Ilhabela e não forçou universal, usa o scraper original (otimizado)
    if cidade_slug == "ilhabela" and not forcar_universal:
        logger.info("Usando DiarioScraper original (Ilhabela)")
        if callback:
            callback(">> Scraper Ilhabela (original)", "info")
        from scraper import DiarioScraper
        return DiarioScraper()

    # 2. Busca deteccao.json da cidade específica
    det_path = DEPLOY_DIR / cidade_slug / "deteccao.json"
    if det_path.exists():
        try:
            deteccao = json.loads(det_path.read_text(encoding="utf-8"))
            mun = deteccao.get("municipio", cidade_slug)
            uf = deteccao.get("uf", "?")
            logger.info(f"Usando scraper universal para {mun}/{uf}")
            if callback:
                callback(f">> Scraper universal: {mun}/{uf}", "info")
            return ScraperAdaptavel(deteccao, callback=callback)
        except Exception as e:
            logger.error(f"Erro ao carregar deteccao.json de {cidade_slug}: {e}")

    # 3. Fallback: tenta o scraper original
    logger.warning(f"Sem deteccao.json para {cidade_slug}, tentando scraper original")
    from scraper import DiarioScraper
    return DiarioScraper()

    # 3. Fallback: tenta construir detecção mínima do config.py existente
    try:
        from config import (
            BASE_URL, MUNICIPIO, UF,
            DIARIO_LISTAGEM_URL, TIPO_ESTRUTURA_DO,
        )
        det_minimo = {
            "municipio": MUNICIPIO,
            "uf": UF,
            "base_url": BASE_URL,
            "tipo_estrutura": TIPO_ESTRUTURA_DO,
            "url_listagem": DIARIO_LISTAGEM_URL,
        }
        # Tenta importar campos opcionais
        try:
            from config import DIARIO_DADOS_ABERTOS_URL
            det_minimo["url_api"] = DIARIO_DADOS_ABERTOS_URL
        except ImportError:
            pass
        try:
            from config import PAGINACAO_TIPO, PAGINACAO_PARAM, VIEWER_TIPO
            det_minimo["paginacao"] = PAGINACAO_TIPO
            det_minimo["param_paginacao"] = PAGINACAO_PARAM
            det_minimo["viewer_tipo"] = VIEWER_TIPO
        except ImportError:
            pass

        logger.info(f"Config {MUNICIPIO}/{UF} detectado — usando scraper universal")
        if callback:
            callback(f">> Config detectado: {MUNICIPIO}/{UF}", "info")
        return ScraperAdaptavel(det_minimo, callback=callback)

    except ImportError:
        # Sem config com MUNICIPIO → usa Ilhabela original
        logger.info("Fallback: DiarioScraper Ilhabela")
        from scraper import DiarioScraper
        return DiarioScraper()


# ══════════════════════════════════════════════════════════════════════════════
# UTILITÁRIOS DE DEPLOY
# ══════════════════════════════════════════════════════════════════════════════
def listar_deploys() -> list[dict]:
    """Lista todos os deploys disponíveis."""
    deploys = []
    if not DEPLOY_DIR.exists():
        return deploys

    for subdir in sorted(DEPLOY_DIR.iterdir()):
        if subdir.is_dir():
            det_path = subdir / "deteccao.json"
            if det_path.exists():
                try:
                    det = json.loads(det_path.read_text(encoding="utf-8"))
                    deploys.append({
                        "slug": subdir.name,
                        "municipio": det.get("municipio", subdir.name),
                        "uf": det.get("uf", "?"),
                        "tipo": det.get("tipo_estrutura", "?"),
                        "confianca": det.get("confianca", 0),
                        "path": str(subdir),
                    })
                except Exception:
                    pass
    return deploys


def ativar_deploy(slug: str) -> bool:
    """Define qual deploy usar como município ativo."""
    det_path = DEPLOY_DIR / slug / "deteccao.json"
    if not det_path.exists():
        return False

    marcador = DEPLOY_DIR / "municipio_ativo.json"
    marcador.write_text(
        json.dumps({"slug": slug}, indent=2),
        encoding="utf-8",
    )
    logger.info(f"Deploy ativado: {slug}")
    return True


def desativar_deploy() -> bool:
    """Remove marcador de deploy ativo — volta ao padrão (Ilhabela)."""
    marcador = DEPLOY_DIR / "municipio_ativo.json"
    if marcador.exists():
        marcador.unlink()
        logger.info("Deploy desativado — voltando ao padrão")
        return True
    return False


def info_deploy_ativo() -> dict | None:
    """Retorna info do deploy ativo ou None."""
    det = _detectar_municipio_deploy()
    if det:
        return {
            "municipio": det.get("municipio", "?"),
            "uf": det.get("uf", "?"),
            "tipo": det.get("tipo_estrutura", "?"),
            "base_url": det.get("base_url", "?"),
            "confianca": det.get("confianca", 0),
        }
    return None


# ══════════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser(description="P.O.V.O. — Scraper Factory")
    parser.add_argument("--listar", action="store_true",
                        help="Lista deploys disponíveis")
    parser.add_argument("--ativar", type=str, default=None,
                        help="Ativa um deploy pelo slug")
    parser.add_argument("--desativar", action="store_true",
                        help="Desativa deploy (volta ao padrão)")
    parser.add_argument("--info", action="store_true",
                        help="Mostra info do deploy ativo")
    parser.add_argument("--teste", action="store_true",
                        help="Testa o scraper ativo")

    args = parser.parse_args()

    if args.listar:
        deploys = listar_deploys()
        if deploys:
            print(f"\n{'='*50}")
            print("Deploys disponíveis:")
            for d in deploys:
                print(f"  [{d['slug']}] {d['municipio']}/{d['uf']} "
                      f"— {d['tipo']} — confiança: {d['confianca']}%")
        else:
            print("Nenhum deploy configurado.")
            print("Execute implantacao.py para configurar um município.")

    elif args.ativar:
        if ativar_deploy(args.ativar):
            print(f"Deploy '{args.ativar}' ativado.")
        else:
            print(f"Deploy '{args.ativar}' não encontrado.")

    elif args.desativar:
        desativar_deploy()
        print("Deploy desativado — voltando ao padrão.")

    elif args.info:
        info = info_deploy_ativo()
        if info:
            print(f"\nDeploy ativo:")
            for k, v in info.items():
                print(f"  {k}: {v}")
        else:
            print("Nenhum deploy ativo — usando Ilhabela (padrão).")

    elif args.teste:
        def _emit(msg, level="info"):
            print(f"  [{level}] {msg}")

        scraper = criar_scraper_do(callback=_emit)
        print(f"\nScraper: {type(scraper).__name__}")
        print("Testando coleta (7 dias)...\n")
        resultado = scraper.coletar(dias=7)
        print(f"\n{'='*50}")
        print(f"Resultado: {len(resultado)} edições")
        for r in resultado:
            print(f"  Ed. {r['edicao']} — {r['data']}")
