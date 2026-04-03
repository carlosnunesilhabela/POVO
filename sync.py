"""
Sincronizacao de dados com o repositorio central (GitHub branch 'dados').

Usa git para acessar a branch dados do mesmo repo (funciona com repo privado).
Offline-first: se nao ha internet, usa dados locais sem erro.
Reports sao copiados para data/reports/ (local, por cidade selecionada).
"""
import hashlib
import json
import logging
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# === Diretorios ===
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
SYNC_STATE_PATH = DATA_DIR / "sync_state.json"
CIDADES_CACHE_PATH = DATA_DIR / "cidades_cache.json"

GITHUB_BRANCH = "dados"
VERSAO_LOCAL = "2.1.0-alpha"


# ══════════════════════════════════════════════════════════════════════════════
# GIT HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _git(*args, timeout=30) -> str | None:
    """Roda comando git e retorna stdout ou None se falhar."""
    try:
        result = subprocess.run(
            ["git"] + list(args),
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        logger.debug(f"git {' '.join(args)} falhou: {result.stderr.strip()}")
        return None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        logger.debug(f"git nao disponivel: {e}")
        return None


def _git_fetch_dados() -> bool:
    """Faz fetch da branch dados do remote."""
    result = _git("fetch", "origin", GITHUB_BRANCH, timeout=60)
    return result is not None


def _git_show(path: str) -> bytes | None:
    """Le um arquivo da branch dados via git show."""
    try:
        result = subprocess.run(
            ["git", "show", f"origin/{GITHUB_BRANCH}:{path}"],
            cwd=str(BASE_DIR),
            capture_output=True,
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout
        return None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def _git_ls_tree(path: str) -> list[str]:
    """Lista arquivos de um diretorio na branch dados."""
    output = _git("ls-tree", "--name-only", f"origin/{GITHUB_BRANCH}", path + "/")
    if output:
        return [line.split("/")[-1] for line in output.splitlines() if line.strip()]
    return []


# ══════════════════════════════════════════════════════════════════════════════
# ESTADO LOCAL
# ══════════════════════════════════════════════════════════════════════════════

def _carregar_estado() -> dict:
    if SYNC_STATE_PATH.exists():
        try:
            return json.loads(SYNC_STATE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"cidade_ativa": None, "ultima_sync": {}, "versao_remota": None}


def _salvar_estado(estado: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SYNC_STATE_PATH.write_text(
        json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def get_cidade_ativa() -> str | None:
    return _carregar_estado().get("cidade_ativa")


def set_cidade_ativa(slug: str):
    estado = _carregar_estado()
    estado["cidade_ativa"] = slug
    _salvar_estado(estado)


# ══════════════════════════════════════════════════════════════════════════════
# LISTAR CIDADES
# ══════════════════════════════════════════════════════════════════════════════

def _cidades_deploy_local():
    """Lista cidades configuradas localmente em deploy/."""
    deploy_dir = BASE_DIR / "deploy"
    cidades = []
    if deploy_dir.exists():
        for d in sorted(deploy_dir.iterdir()):
            if d.is_dir() and (d / "config.py").exists():
                nome = d.name.replace("_", " ").title()
                uf = "??"
                try:
                    cfg_text = (d / "config.py").read_text(encoding="utf-8")
                    import re as _re
                    m_nome = _re.search(r'MUNICIPIO\s*=\s*["\'](.+?)["\']', cfg_text)
                    m_uf = _re.search(r'UF\s*=\s*["\'](.+?)["\']', cfg_text)
                    if m_nome: nome = m_nome.group(1)
                    if m_uf: uf = m_uf.group(1)
                except OSError:
                    pass
                cidades.append({"slug": d.name, "nome": nome, "uf": uf, "status": "local", "descricao": "", "fontes": ["diario_oficial"]})
    return cidades


def _mesclar_cidades(remotas, locais):
    """Mescla cidades remotas/cache com locais (deploy/), sem duplicatas."""
    por_slug = {c["slug"]: c for c in remotas}
    for local in locais:
        if local["slug"] not in por_slug:
            por_slug[local["slug"]] = local
    return sorted(por_slug.values(), key=lambda c: c["slug"])


def listar_cidades(callback=None) -> list[dict]:
    """
    Busca lista de cidades da branch dados (via git).
    Fallback: cache local → deploy/ local.
    Sempre mescla com deploy/ local para incluir cidades implantadas localmente.
    """
    locais = _cidades_deploy_local()
    remotas = []

    # Tenta fetch + leitura via git
    online = _git_fetch_dados()

    if online:
        raw = _git_show("cidades.json")
        if raw:
            try:
                dados = json.loads(raw.decode("utf-8"))

                # Salva cache
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                CIDADES_CACHE_PATH.write_text(
                    json.dumps(dados, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )

                estado = _carregar_estado()
                estado["versao_remota"] = dados.get("versao")
                _salvar_estado(estado)

                remotas = dados.get("cidades", [])
                cidades = _mesclar_cidades(remotas, locais)
                if callback:
                    callback(f">> {len(cidades)} cidades disponveis (online + local)", "ok")
                return cidades
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass

    # Fallback: cache local
    if CIDADES_CACHE_PATH.exists():
        try:
            dados = json.loads(CIDADES_CACHE_PATH.read_text(encoding="utf-8"))
            remotas = dados.get("cidades", [])
            cidades = _mesclar_cidades(remotas, locais)
            if callback:
                callback(f">> {len(cidades)} cidades (cache + local)", "warn")
            return cidades
        except (json.JSONDecodeError, OSError):
            pass

    # Fallback: apenas deploy/ local
    if callback:
        callback(f">> {len(locais)} cidades (deploy/ local)", "warn")
    return locais


# ══════════════════════════════════════════════════════════════════════════════
# SINCRONIZAR CIDADE
# ══════════════════════════════════════════════════════════════════════════════

def sincronizar_cidade(slug: str, callback=None) -> dict:
    """
    Baixa reports novos/atualizados da branch dados via git.
    Se a cidade mudou, limpa reports antigos antes de baixar.

    Retorna: {novos, total_local, online, erro}
    """
    resultado = {"novos": 0, "total_local": 0, "online": False, "erro": None}

    reports_dir = DATA_DIR / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    # Se a cidade mudou, limpa reports antigos
    estado = _carregar_estado()
    cidade_anterior = estado.get("cidade_ativa")
    if cidade_anterior and cidade_anterior != slug:
        if callback:
            callback(f">> Trocando de {cidade_anterior} para {slug} — limpando reports antigos", "info")
        for f in reports_dir.glob("*"):
            if f.is_file():
                f.unlink()

    # Fetch branch dados
    online = _git_fetch_dados()
    if not online:
        if callback:
            callback(f">> Sem internet — usando dados locais de {slug}", "warn")
        resultado["total_local"] = len(list(reports_dir.glob("*_dados.json")))
        return resultado

    resultado["online"] = True

    # Listar reports remotos
    arquivos = _git_ls_tree(f"{slug}/reports")
    if not arquivos:
        if callback:
            callback(f">> Nenhum report disponivel para {slug} — cidade sem analises ainda", "warn")
        resultado["total_local"] = len(list(reports_dir.glob("*_dados.json")))
        return resultado

    if callback:
        callback(f">> Sincronizando {slug}: {len(arquivos)} arquivos remotos", "info")

    baixados = 0
    for nome in arquivos:
        destino = reports_dir / nome
        if destino.exists():
            continue

        raw = _git_show(f"{slug}/reports/{nome}")
        if raw:
            destino.write_bytes(raw)
            baixados += 1
            if callback and baixados % 10 == 0:
                callback(f">> Baixados {baixados} arquivos...", "info")

    resultado["novos"] = baixados

    # Licitacoes index
    lic_raw = _git_show(f"{slug}/licitacoes/index.json")
    if lic_raw:
        lic_dir = DATA_DIR / "licitacoes"
        lic_dir.mkdir(parents=True, exist_ok=True)
        lic_dest = lic_dir / "index.json"
        if not lic_dest.exists() or len(lic_raw) > lic_dest.stat().st_size:
            lic_dest.write_bytes(lic_raw)
            if callback:
                callback(f">> Index de licitacoes sincronizado", "info")

    # Atualizar estado
    estado = _carregar_estado()
    estado["ultima_sync"][slug] = datetime.now().isoformat()
    _salvar_estado(estado)

    resultado["total_local"] = len(list(reports_dir.glob("*_dados.json")))

    if callback:
        callback(
            f">> Sync {slug}: {baixados} novos, {resultado['total_local']} reports locais",
            "ok",
        )

    return resultado


# ══════════════════════════════════════════════════════════════════════════════
# VERIFICAR ATUALIZACOES
# ══════════════════════════════════════════════════════════════════════════════

def _parsear_versao(v: str) -> tuple:
    """Parseia '2.1.0-alpha' → (2, 1, 0) para comparação numérica."""
    try:
        # Remove sufixo (-alpha, -beta, etc)
        base = v.split("-")[0] if "-" in v else v
        partes = [int(x) for x in base.split(".")]
        while len(partes) < 3:
            partes.append(0)
        return tuple(partes[:3])
    except (ValueError, AttributeError):
        return (0, 0, 0)


def verificar_atualizacoes() -> dict:
    """Verifica se ha versao nova no remote (branch main). Retorna {versao_local, versao_remota, atualizado, online}."""
    base = {
        "versao_local": VERSAO_LOCAL,
        "versao_remota": None,
        "atualizado": True,
        "online": False,
    }

    # Busca versão da branch main (código), não da branch dados
    _git("fetch", "origin", "main", timeout=30)
    try:
        result = subprocess.run(
            ["git", "show", "origin/main:sync.py"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if result.returncode == 0:
            base["online"] = True
            for linha in result.stdout.splitlines():
                if linha.strip().startswith("VERSAO_LOCAL"):
                    versao_remota = linha.split("=", 1)[1].strip().strip('"').strip("'")
                    base["versao_remota"] = versao_remota
                    # Só é "desatualizado" se remota > local (nunca downgrade)
                    v_local = _parsear_versao(VERSAO_LOCAL)
                    v_remota = _parsear_versao(versao_remota)
                    base["atualizado"] = v_local >= v_remota
                    break
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass

    return base


def atualizar_codigo() -> dict:
    """Faz git pull origin main para atualizar o código. Retorna {ok, msg, versao_antes, versao_depois}."""
    resultado = {
        "ok": False,
        "msg": "",
        "versao_antes": VERSAO_LOCAL,
        "versao_depois": VERSAO_LOCAL,
    }

    # Verifica se é um repo git
    git_dir = BASE_DIR / ".git"
    if not git_dir.exists():
        resultado["msg"] = "Diretório não é um repositório git. Baixe novamente do GitHub."
        return resultado

    # Verifica se há alterações locais que impediriam o pull
    status = _git("status", "--porcelain")
    if status and status.strip():
        # Tenta stash para não perder alterações do usuário (.env, data/, etc)
        _git("stash", "push", "-m", "povo-auto-update", timeout=30)

    # Faz o pull
    try:
        result = subprocess.run(
            ["git", "pull", "origin", "main", "--ff-only"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if result.returncode == 0:
            resultado["ok"] = True
            resultado["msg"] = "Atualização concluída."
            # Lê a versão do sync.py atualizado
            try:
                sync_path = BASE_DIR / "sync.py"
                conteudo = sync_path.read_text(encoding="utf-8")
                for linha in conteudo.splitlines():
                    if linha.strip().startswith("VERSAO_LOCAL"):
                        # Extrai valor entre aspas
                        resultado["versao_depois"] = linha.split("=", 1)[1].strip().strip('"').strip("'")
                        break
            except OSError:
                pass
        else:
            erro = result.stderr.strip() or result.stdout.strip()
            if "CONFLICT" in erro or "conflict" in erro.lower():
                resultado["msg"] = "Conflito detectado. Faça backup da pasta e clone novamente."
                _git("merge", "--abort", timeout=15)
            elif "fatal" in erro.lower():
                resultado["msg"] = f"Erro git: {erro[:200]}"
            else:
                resultado["msg"] = f"Falha na atualização: {erro[:200]}"
    except subprocess.TimeoutExpired:
        resultado["msg"] = "Timeout — conexão lenta. Tente novamente."
    except (FileNotFoundError, OSError) as e:
        resultado["msg"] = f"Git não encontrado: {e}"

    # Restaura stash se existir
    if status and status.strip():
        _git("stash", "pop", timeout=15)

    return resultado


# ══════════════════════════════════════════════════════════════════════════════
# INFO DA CIDADE
# ══════════════════════════════════════════════════════════════════════════════

def info_cidade(slug: str) -> dict:
    """Retorna metadata de uma cidade (remota ou cache)."""
    raw = _git_show(f"{slug}/meta.json")
    if raw:
        try:
            return json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass

    # Fallback: cidades cache
    if CIDADES_CACHE_PATH.exists():
        try:
            dados = json.loads(CIDADES_CACHE_PATH.read_text(encoding="utf-8"))
            for c in dados.get("cidades", []):
                if c["slug"] == slug:
                    return c
        except (json.JSONDecodeError, OSError):
            pass

    return {"slug": slug, "nome": slug.replace("_", " ").title(), "uf": "??"}


# ══════════════════════════════════════════════════════════════════════════════
# HASH DE INTEGRIDADE (SHA256)
# ══════════════════════════════════════════════════════════════════════════════

HASHES_FILENAME = "hashes.json"


def _hashes_path() -> Path:
    return DATA_DIR / HASHES_FILENAME


def _carregar_hashes() -> dict:
    p = _hashes_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _salvar_hashes(hashes: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _hashes_path().write_text(
        json.dumps(hashes, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def calcular_hash(content: bytes) -> str:
    """Calcula SHA256 de um conteudo binario."""
    return hashlib.sha256(content).hexdigest()


def registrar_pdf(filepath: Path, content: bytes = None):
    """
    Registra hash SHA256 de um PDF baixado.
    Chamado pelos scrapers apos salvar o arquivo.
    """
    if content is None:
        if filepath.exists():
            content = filepath.read_bytes()
        else:
            return

    sha256 = calcular_hash(content)
    hashes = _carregar_hashes()
    hashes[filepath.name] = {
        "sha256": sha256,
        "tamanho": len(content),
        "data_coleta": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    _salvar_hashes(hashes)
    logger.debug(f"Hash registrado: {filepath.name} → {sha256[:16]}...")


def verificar_integridade(filepath: Path) -> dict:
    """
    Verifica integridade de um PDF contra o hash registrado.

    Retorna: {verificado: bool, hash_ok: bool | None, sha256: str, registrado: str | None}
    """
    if not filepath.exists():
        return {"verificado": False, "hash_ok": None, "sha256": None, "registrado": None}

    content = filepath.read_bytes()
    sha256_atual = calcular_hash(content)

    hashes = _carregar_hashes()
    registro = hashes.get(filepath.name)

    if registro:
        return {
            "verificado": True,
            "hash_ok": sha256_atual == registro["sha256"],
            "sha256": sha256_atual,
            "registrado": registro["sha256"],
        }

    return {"verificado": False, "hash_ok": None, "sha256": sha256_atual, "registrado": None}


# ══════════════════════════════════════════════════════════════════════════════
# NOTIFICACOES
# ══════════════════════════════════════════════════════════════════════════════

def buscar_notificacoes(cidade: str = None) -> list[dict]:
    """
    Busca notificacoes ativas da branch dados.
    Filtra por cidade ou retorna as gerais.
    """
    raw = _git_show("notificacoes.json")
    if not raw:
        return []

    try:
        dados = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []

    notifs = []
    for n in dados.get("notificacoes", []):
        if not n.get("ativa", True):
            continue
        escopo = n.get("escopo", "geral")
        if escopo == "geral" or (escopo == "cidade" and n.get("cidade") == cidade):
            notifs.append(n)

    return notifs


# ══════════════════════════════════════════════════════════════════════════════
# UPLOAD — publica reports na branch dados via git
# ══════════════════════════════════════════════════════════════════════════════

def publicar_reports(slug: str, callback=None) -> dict:
    """
    Publica reports locais de uma cidade na branch dados do GitHub.

    Fluxo: stash → checkout dados → copia reports → commit → push → checkout main → stash pop

    Retorna: {publicados: int, erro: str|None}
    """
    resultado = {"publicados": 0, "erro": None}
    reports_dir = DATA_DIR / "reports"
    reports_locais = list(reports_dir.glob("*_dados.json")) + list(reports_dir.glob("*.md"))

    if not reports_locais:
        if callback:
            callback(f">> Nenhum report local para publicar", "warn")
        return resultado

    # Filtra apenas reports desta cidade
    reports_cidade = []
    for f in reports_locais:
        if f.suffix == ".json" and f.name.endswith("_dados.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("cidade", "ilhabela") == slug:
                    reports_cidade.append(f)
                    # Inclui o .md correspondente
                    md = f.parent / f.name.replace("_dados.json", ".md")
                    if md.exists():
                        reports_cidade.append(md)
            except Exception:
                pass

    if not reports_cidade:
        if callback:
            callback(f">> Nenhum report de {slug} para publicar", "warn")
        return resultado

    if callback:
        callback(f">> Publicando {len(reports_cidade)} arquivos de {slug}...", "info")

    try:
        # Stash mudanças na main (se houver)
        _git("stash", "--include-untracked", timeout=15)

        # Checkout branch dados
        r = _git("checkout", GITHUB_BRANCH, timeout=15)
        if r is None:
            resultado["erro"] = "Falha ao trocar para branch dados"
            _git("stash", "pop", timeout=10)
            return resultado

        # Copia reports para {slug}/reports/
        dest_dir = BASE_DIR / slug / "reports"
        dest_dir.mkdir(parents=True, exist_ok=True)

        copiados = 0
        for f in reports_cidade:
            dest = dest_dir / f.name
            shutil.copy2(f, dest)
            copiados += 1

        # Atualiza meta.json
        meta_path = BASE_DIR / slug / "meta.json"
        meta = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        meta["slug"] = slug
        meta["total_reports"] = len(list(dest_dir.glob("*_dados.json")))
        meta["ultima_publicacao"] = datetime.now().isoformat()
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

        # Paginas amarelas (se existir)
        pa_local = DATA_DIR / "paginas_amarelas.json"
        if pa_local.exists():
            try:
                pa = json.loads(pa_local.read_text(encoding="utf-8"))
                if pa.get("slug", pa.get("municipio", "").lower()) == slug:
                    pa_dest = BASE_DIR / slug / "paginas_amarelas.json"
                    shutil.copy2(pa_local, pa_dest)
                    _git("add", f"{slug}/paginas_amarelas.json")
            except Exception:
                pass

        # Licitacoes index (se existir)
        lic_local = DATA_DIR / "licitacoes" / "index.json"
        if lic_local.exists():
            lic_dest_dir = BASE_DIR / slug / "licitacoes"
            lic_dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(lic_local, lic_dest_dir / "index.json")
            _git("add", f"{slug}/licitacoes/index.json")

        # Git add + commit + push
        _git("add", f"{slug}/")
        status = _git("diff", "--cached", "--quiet")
        if status is not None:
            # Nada mudou
            if callback:
                callback(f">> Nada novo para publicar", "info")
        else:
            msg = f"dados: {slug} — {copiados} reports ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
            _git("commit", "-m", msg, timeout=30)
            r = _git("push", "origin", GITHUB_BRANCH, timeout=60)
            if r is None:
                resultado["erro"] = "Push falhou — verifique permissões"
                if callback:
                    callback(
                        ">> Nao foi possivel compartilhar os reports. "
                        "Para que outros usuarios recebam suas analises, "
                        "configure autenticacao git (token GitHub ou chave SSH). "
                        "Seus reports foram salvos localmente.",
                        "warn",
                    )
            else:
                resultado["publicados"] = copiados
                if callback:
                    callback(f">> Publicados {copiados} arquivos de {slug}", "ok")

    except Exception as e:
        resultado["erro"] = str(e)
        if callback:
            callback(f">> Erro na publicacao: {e}", "error")

    finally:
        # Volta pra main
        _git("checkout", "main", timeout=15)
        _git("stash", "pop", timeout=10)

    return resultado


# ══════════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    def _print(msg, level="info", **kw):
        print(f"[{level}] {msg}")

    if len(sys.argv) > 1 and sys.argv[1] == "--cidades":
        cidades = listar_cidades(callback=_print)
        for c in cidades:
            print(f"  {c['nome']}/{c.get('uf', '??')} [{c.get('status', '?')}] — {c.get('slug')}")

    elif len(sys.argv) > 1 and sys.argv[1] == "--sync":
        slug = sys.argv[2] if len(sys.argv) > 2 else "ilhabela"
        res = sincronizar_cidade(slug, callback=_print)
        print(f"\nResultado: {json.dumps(res, indent=2)}")

    elif len(sys.argv) > 1 and sys.argv[1] == "--versao":
        res = verificar_atualizacoes()
        print(f"Local:  {res['versao_local']}")
        print(f"Remota: {res['versao_remota'] or '(offline)'}")
        print(f"Status: {'atualizado' if res['atualizado'] else 'NOVA VERSAO DISPONIVEL'}")

    else:
        print("Uso:")
        print("  python sync.py --cidades     # listar cidades")
        print("  python sync.py --sync [slug]  # sincronizar cidade")
        print("  python sync.py --versao       # verificar versao")
