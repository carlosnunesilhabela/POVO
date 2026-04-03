"""
Contexto de cidade — helper central para carregar config de qualquer município.

Uso:
    from cidade_ctx import get_ctx

    ctx = get_ctx()          # cidade ativa (seletor > POVO_MUNICIPIO > ilhabela)
    ctx = get_ctx("limeira") # cidade específica

    ctx.municipio   # "Limeira"
    ctx.uf          # "SP"
    ctx.slug        # "limeira"
    ctx.base_url    # "https://www.limeira.sp.gov.br"
    ctx.descricao   # ""
"""
import importlib.util
import json
from pathlib import Path

BASE_DIR = Path(__file__).parent
DEPLOY_DIR = BASE_DIR / "deploy"
SYNC_STATE_PATH = BASE_DIR / "data" / "sync_state.json"


class CidadeCtx:
    """Contexto imutável de uma cidade."""

    __slots__ = ("municipio", "uf", "slug", "base_url", "descricao")

    def __init__(self, slug: str):
        self.slug = slug
        self.municipio = slug.title()
        self.uf = "SP"
        self.base_url = ""
        self.descricao = ""
        self._load(slug)

    def _load(self, slug: str):
        config_path = DEPLOY_DIR / slug / "config.py"
        if not config_path.exists():
            return
        spec = importlib.util.spec_from_file_location(
            f"deploy.{slug}.config", config_path
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.municipio = getattr(mod, "MUNICIPIO", slug.title())
        self.uf = getattr(mod, "UF", "SP")
        self.base_url = getattr(mod, "BASE_URL", "")
        self.descricao = getattr(mod, "MUNICIPIO_DESCRICAO", "")

    def __repr__(self):
        return f"CidadeCtx({self.slug!r}: {self.municipio}/{self.uf})"


def _cidade_ativa_sync() -> str | None:
    """Lê cidade ativa do sync_state.json (setada pelo seletor UI)."""
    try:
        if SYNC_STATE_PATH.exists():
            estado = json.loads(SYNC_STATE_PATH.read_text(encoding="utf-8"))
            return estado.get("cidade_ativa")
    except Exception:
        pass
    return None


def _cidade_default() -> str:
    """Cidade default do config.py (POVO_MUNICIPIO ou ilhabela)."""
    import os
    return os.getenv("POVO_MUNICIPIO", "ilhabela")


def get_ctx(slug: str = None) -> CidadeCtx:
    """
    Retorna contexto da cidade.

    Prioridade:
        1. slug explícito (se fornecido)
        2. cidade ativa no seletor UI (sync_state.json)
        3. POVO_MUNICIPIO env var
        4. ilhabela (default)
    """
    if not slug:
        slug = _cidade_ativa_sync() or _cidade_default()
    return CidadeCtx(slug)
