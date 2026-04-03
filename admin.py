"""
P.O.V.O. — Painel de Administracao
Servidor admin para gerenciar o sistema. Porta 9000.

Funcionalidades:
  - Dashboard de status e metricas
  - Gerenciar reports (listar, deletar, reprocessar)
  - Gerenciar cidades (ativar/desativar, meta.json)
  - Erros reportados pelos usuarios
  - Notificacoes (for commit) para usuarios
  - Logs do pipeline
  - Metricas de custo e uso

Auth via POVO_ADMIN_KEY no .env.
Toda acao destrutiva requer dupla confirmacao.
"""
import hashlib
import json
import logging
import os
import secrets
import uuid
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template_string, request, session

_env_path = Path(__file__).parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path)

logger = logging.getLogger(__name__)

# === Config ===
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = DATA_DIR / "reports"
DEPLOY_DIR = BASE_DIR / "deploy"
ERROS_PATH = DATA_DIR / "erros_reportados.json"
ADMIN_LOG_PATH = DATA_DIR / "admin_log.json"
METRICAS_PATH = DATA_DIR / "metricas.json"

ADMIN_KEY = os.getenv("POVO_ADMIN_KEY", "")
SESSION_TIMEOUT_HOURS = 4

# Custos Sonnet (USD por 1M tokens)
CUSTO_INPUT_PER_M = 3.0
CUSTO_OUTPUT_PER_M = 15.0

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _ler_json(path: Path, default=None):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return default if default is not None else {}


def _salvar_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _log_acao(acao: str, detalhes: str = ""):
    log = _ler_json(ADMIN_LOG_PATH, [])
    log.append({
        "timestamp": datetime.now().isoformat(),
        "acao": acao,
        "detalhes": detalhes,
        "session": session.get("admin_hash", "?")[:8],
    })
    # Manter ultimos 500 registros
    _salvar_json(ADMIN_LOG_PATH, log[-500:])


# ══════════════════════════════════════════════════════════════════════════════
# AUTH
# ══════════════════════════════════════════════════════════════════════════════

def requer_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin_autenticado"):
            return jsonify({"error": "Nao autenticado"}), 401
        # Timeout
        login_time = session.get("admin_login_time", "")
        if login_time:
            try:
                dt = datetime.fromisoformat(login_time)
                if datetime.now() - dt > timedelta(hours=SESSION_TIMEOUT_HOURS):
                    session.clear()
                    return jsonify({"error": "Sessao expirada"}), 401
            except ValueError:
                pass
        return f(*args, **kwargs)
    return decorated


@app.route("/api/auth", methods=["POST"])
def auth():
    """Login com POVO_ADMIN_KEY."""
    data = request.get_json() or {}
    senha = data.get("senha", "")

    if not ADMIN_KEY:
        return jsonify({"error": "POVO_ADMIN_KEY nao configurada no .env"}), 500

    if senha == ADMIN_KEY:
        session["admin_autenticado"] = True
        session["admin_login_time"] = datetime.now().isoformat()
        session["admin_hash"] = hashlib.sha256(secrets.token_bytes(16)).hexdigest()
        _log_acao("login", "Login bem-sucedido")
        return jsonify({"ok": True})

    return jsonify({"error": "Senha incorreta"}), 403


@app.route("/api/logout", methods=["POST"])
def logout():
    _log_acao("logout")
    session.clear()
    return jsonify({"ok": True})


# ══════════════════════════════════════════════════════════════════════════════
# DASHBOARD / STATUS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/status")
@requer_auth
def api_status():
    """Stats gerais do sistema."""
    from sync import listar_cidades

    cidades = listar_cidades()

    # Contar reports por cidade
    stats_cidades = []
    total_reports = 0
    total_tokens_in = 0
    total_tokens_out = 0

    for c in cidades:
        slug = c["slug"]
        reports = list(REPORTS_DIR.glob("*_dados.json"))
        n_reports = len(reports)
        total_reports += n_reports

        # Somar tokens dos reports
        t_in = 0
        t_out = 0
        for rp in reports:
            try:
                d = json.loads(rp.read_text(encoding="utf-8"))
                t_in += d.get("_tokens_input", 0)
                t_out += d.get("_tokens_output", 0)
            except (json.JSONDecodeError, OSError):
                pass

        total_tokens_in += t_in
        total_tokens_out += t_out

        stats_cidades.append({
            "slug": slug,
            "nome": c.get("nome", slug),
            "uf": c.get("uf", "??"),
            "status": c.get("status", "?"),
            "reports": n_reports,
            "tokens_in": t_in,
            "tokens_out": t_out,
        })

    custo_usd = (total_tokens_in / 1_000_000 * CUSTO_INPUT_PER_M
                 + total_tokens_out / 1_000_000 * CUSTO_OUTPUT_PER_M)

    # Erros
    erros = _ler_json(ERROS_PATH, [])
    erros_abertos = len([e for e in erros if not e.get("resolvido")])

    return jsonify({
        "cidades": stats_cidades,
        "total_reports": total_reports,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "custo_estimado_usd": round(custo_usd, 4),
        "custo_estimado_brl": round(custo_usd * 5.5, 2),
        "erros_abertos": erros_abertos,
        "erros_total": len(erros),
    })


# ══════════════════════════════════════════════════════════════════════════════
# REPORTS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/reports")
@requer_auth
def api_reports():
    """Lista todos os reports."""
    fonte = request.args.get("fonte", "")  # do, cam, con
    reports = []

    for rp in sorted(REPORTS_DIR.glob("*_dados.json"), reverse=True):
        nome = rp.stem.replace("_dados", "")
        if fonte and not nome.startswith(fonte):
            continue
        try:
            d = json.loads(rp.read_text(encoding="utf-8"))
            reports.append({
                "id": nome,
                "fonte": d.get("fonte", "?"),
                "edicao": d.get("edicao", "?"),
                "data": d.get("data", "?"),
                "tokens_in": d.get("_tokens_input", 0),
                "tokens_out": d.get("_tokens_output", 0),
                "n_itens": len(d.get("itens", [])),
                "n_alertas": len(d.get("alertas", [])),
                "erro": d.get("erro"),
            })
        except (json.JSONDecodeError, OSError):
            reports.append({"id": nome, "fonte": "?", "erro": "JSON invalido"})

    return jsonify({"reports": reports, "total": len(reports)})


@app.route("/api/reports/<report_id>")
@requer_auth
def api_report_detalhe(report_id):
    """Detalhes de um report."""
    json_path = REPORTS_DIR / f"{report_id}_dados.json"
    md_path = REPORTS_DIR / f"{report_id}.md"

    if not json_path.exists():
        return jsonify({"error": "Report nao encontrado"}), 404

    dados = _ler_json(json_path)
    md_content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""

    return jsonify({"id": report_id, "dados": dados, "markdown": md_content})


@app.route("/api/reports/<report_id>", methods=["DELETE"])
@requer_auth
def api_report_deletar(report_id):
    """Deletar report (requer confirmacao no header)."""
    confirmacao = request.headers.get("X-Confirm", "")
    if confirmacao != "CONFIRMAR":
        return jsonify({"error": "Header X-Confirm: CONFIRMAR obrigatorio"}), 400

    json_path = REPORTS_DIR / f"{report_id}_dados.json"
    md_path = REPORTS_DIR / f"{report_id}.md"

    if not json_path.exists():
        return jsonify({"error": "Report nao encontrado"}), 404

    deletados = []
    if json_path.exists():
        json_path.unlink()
        deletados.append(json_path.name)
    if md_path.exists():
        md_path.unlink()
        deletados.append(md_path.name)

    _log_acao("deletar_report", f"{report_id} ({', '.join(deletados)})")
    return jsonify({"ok": True, "deletados": deletados})


# ══════════════════════════════════════════════════════════════════════════════
# CIDADES
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/cidades")
@requer_auth
def api_cidades():
    """Lista cidades com detalhes admin."""
    from sync import listar_cidades, info_cidade
    cidades = listar_cidades()
    resultado = []
    for c in cidades:
        meta = info_cidade(c["slug"])
        det_path = DEPLOY_DIR / c["slug"] / "deteccao.json"
        resultado.append({
            **c,
            "meta": meta,
            "tem_deteccao": det_path.exists(),
            "tem_config": (DEPLOY_DIR / c["slug"] / "config.py").exists(),
        })
    return jsonify({"cidades": resultado})


# ══════════════════════════════════════════════════════════════════════════════
# ERROS REPORTADOS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/erros")
@requer_auth
def api_erros():
    """Lista erros reportados."""
    erros = _ler_json(ERROS_PATH, [])
    mostrar = request.args.get("mostrar", "abertos")
    if mostrar == "abertos":
        erros = [e for e in erros if not e.get("resolvido")]
    elif mostrar == "resolvidos":
        erros = [e for e in erros if e.get("resolvido")]
    return jsonify({"erros": erros, "total": len(erros)})


@app.route("/api/erros/<erro_id>/resolver", methods=["POST"])
@requer_auth
def api_erro_resolver(erro_id):
    """Marca erro como resolvido."""
    erros = _ler_json(ERROS_PATH, [])
    for e in erros:
        if e.get("id") == erro_id:
            e["resolvido"] = True
            e["resolvido_em"] = datetime.now().isoformat()
            _salvar_json(ERROS_PATH, erros)
            _log_acao("resolver_erro", erro_id)
            return jsonify({"ok": True})
    return jsonify({"error": "Erro nao encontrado"}), 404


# ══════════════════════════════════════════════════════════════════════════════
# NOTIFICACOES
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/notificacoes")
@requer_auth
def api_notificacoes():
    """Lista notificacoes ativas."""
    from sync import _git_show
    raw = _git_show("notificacoes.json")
    if raw:
        try:
            return jsonify(json.loads(raw.decode("utf-8")))
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass
    return jsonify({"notificacoes": []})


@app.route("/api/notificacoes", methods=["POST"])
@requer_auth
def api_notificacao_criar():
    """Cria notificacao e commita na branch dados."""
    from sync import _git, _git_show, _git_fetch_dados, GITHUB_BRANCH

    data = request.get_json() or {}
    titulo = data.get("titulo", "").strip()
    mensagem = data.get("mensagem", "").strip()
    nivel = data.get("nivel", "info")
    escopo = data.get("escopo", "geral")
    cidade = data.get("cidade")

    if not titulo or not mensagem:
        return jsonify({"error": "titulo e mensagem obrigatorios"}), 400

    nova = {
        "id": str(uuid.uuid4())[:8],
        "timestamp": datetime.now().isoformat(),
        "titulo": titulo,
        "mensagem": mensagem,
        "nivel": nivel,
        "escopo": escopo,
        "cidade": cidade,
        "ativa": True,
    }

    # Ler notificacoes existentes da branch dados
    _git_fetch_dados()
    raw = _git_show("notificacoes.json")
    if raw:
        try:
            dados = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            dados = {"notificacoes": []}
    else:
        dados = {"notificacoes": []}

    dados["notificacoes"].append(nova)

    # Salvar localmente e commitar
    notif_path = DATA_DIR / "notificacoes_staging.json"
    _salvar_json(notif_path, dados)

    # Commitar na branch dados via git
    import subprocess
    try:
        subprocess.run(
            ["git", "stash"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )
        subprocess.run(
            ["git", "checkout", GITHUB_BRANCH], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )

        dest = BASE_DIR / "notificacoes.json"
        dest.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")

        subprocess.run(
            ["git", "add", "notificacoes.json"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )
        subprocess.run(
            ["git", "commit", "-m", f"notificacao: {titulo[:50]}"],
            cwd=str(BASE_DIR), capture_output=True, timeout=10
        )
        subprocess.run(
            ["git", "push", "origin", GITHUB_BRANCH], cwd=str(BASE_DIR),
            capture_output=True, timeout=30
        )

        subprocess.run(
            ["git", "checkout", "main"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )
        subprocess.run(
            ["git", "stash", "pop"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )

        _log_acao("criar_notificacao", f"{titulo} [{nivel}/{escopo}]")
        return jsonify({"ok": True, "notificacao": nova})

    except Exception as e:
        # Tenta voltar pra main
        subprocess.run(
            ["git", "checkout", "main"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )
        subprocess.run(
            ["git", "stash", "pop"], cwd=str(BASE_DIR),
            capture_output=True, timeout=10
        )
        return jsonify({"error": f"Erro ao commitar: {e}"}), 500


@app.route("/api/notificacoes/<notif_id>", methods=["DELETE"])
@requer_auth
def api_notificacao_remover(notif_id):
    """Desativa notificacao."""
    from sync import _git_show
    raw = _git_show("notificacoes.json")
    if not raw:
        return jsonify({"error": "Sem notificacoes"}), 404

    try:
        dados = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return jsonify({"error": "JSON invalido"}), 500

    for n in dados.get("notificacoes", []):
        if n.get("id") == notif_id:
            n["ativa"] = False
            _log_acao("desativar_notificacao", notif_id)
            # Salvar localmente (commit manual depois)
            _salvar_json(DATA_DIR / "notificacoes_staging.json", dados)
            return jsonify({"ok": True})

    return jsonify({"error": "Notificacao nao encontrada"}), 404


# ══════════════════════════════════════════════════════════════════════════════
# LOGS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/logs")
@requer_auth
def api_logs():
    """Logs de acao do admin."""
    log = _ler_json(ADMIN_LOG_PATH, [])
    return jsonify({"logs": log[-100:]})


# ══════════════════════════════════════════════════════════════════════════════
# METRICAS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/metricas")
@requer_auth
def api_metricas():
    """Metricas detalhadas de uso e custo."""
    reports = list(REPORTS_DIR.glob("*_dados.json"))

    tokens_in = 0
    tokens_out = 0
    por_fonte = {"diario_oficial": 0, "camara": 0, "conselhos": 0, "outro": 0}
    por_dia = {}

    for rp in reports:
        try:
            d = json.loads(rp.read_text(encoding="utf-8"))
            t_in = d.get("_tokens_input", 0)
            t_out = d.get("_tokens_output", 0)
            tokens_in += t_in
            tokens_out += t_out

            fonte = d.get("fonte", "outro")
            if fonte.startswith("camara"):
                por_fonte["camara"] += 1
            elif fonte == "diario_oficial":
                por_fonte["diario_oficial"] += 1
            elif fonte == "conselhos":
                por_fonte["conselhos"] += 1
            else:
                por_fonte["outro"] += 1

            data = d.get("data", "?")
            if data != "?":
                por_dia.setdefault(data, {"reports": 0, "tokens_in": 0, "tokens_out": 0})
                por_dia[data]["reports"] += 1
                por_dia[data]["tokens_in"] += t_in
                por_dia[data]["tokens_out"] += t_out

        except (json.JSONDecodeError, OSError):
            pass

    custo_usd = (tokens_in / 1_000_000 * CUSTO_INPUT_PER_M
                 + tokens_out / 1_000_000 * CUSTO_OUTPUT_PER_M)

    return jsonify({
        "total_reports": len(reports),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "custo_usd": round(custo_usd, 4),
        "custo_brl": round(custo_usd * 5.5, 2),
        "por_fonte": por_fonte,
        "por_dia": [{"data": k, **v} for k, v in sorted(por_dia.items())],
    })


# ══════════════════════════════════════════════════════════════════════════════
# REGRAS APRENDIDAS (LICITACOES)
# ══════════════════════════════════════════════════════════════════════════════

REGRAS_APRENDIDAS_PATH = DATA_DIR / "licitacoes" / "regras_aprendidas.json"


@app.route("/api/regras-aprendidas")
@requer_auth
def api_regras_aprendidas():
    """Lista regras aprendidas (keywords e contextos) das correções de tags."""
    regras = {"keywords": [], "contextos": []}
    if REGRAS_APRENDIDAS_PATH.exists():
        try:
            regras = json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    return jsonify(regras)


@app.route("/api/regras-aprendidas/contexto/<int:idx>/derivar", methods=["POST"])
@requer_auth
def api_derivar_keyword(idx):
    """
    Dado um contexto salvo por correção humana, usa Claude para propor keywords.
    O admin revisa, ajusta e aprova — aí vira regra keyword ativa.
    """
    regras = {"keywords": [], "contextos": []}
    if REGRAS_APRENDIDAS_PATH.exists():
        try:
            regras = json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass

    contextos = regras.get("contextos", [])
    if idx < 0 or idx >= len(contextos):
        return jsonify({"error": "indice invalido"}), 404

    ctx = contextos[idx]

    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        return jsonify({"error": "ANTHROPIC_API_KEY nao configurada"}), 500

    try:
        import anthropic
        from config import CLAUDE_MODEL

        client = anthropic.Anthropic(api_key=api_key)

        prompt = (
            f"Voce e um classificador de licitacoes publicas brasileiras.\n\n"
            f"Um usuario corrigiu a tag '{ctx['campo']}' de um edital para '{ctx['valor']}'.\n"
            f"Explicacao do usuario sobre por que essa classificacao esta correta:\n"
            f"\"{ctx.get('explicacao', '')}\"\n\n"
            f"Texto do edital (trecho):\n"
            f"\"{ctx.get('origem_texto', '')}\"\n\n"
            f"Proponha de 1 a 3 palavras-chave (regex simples, lowercase, sem acentos) que, "
            f"se encontradas no objeto/descricao de um edital, indicariam que o campo "
            f"'{ctx['campo']}' deve ser '{ctx['valor']}'.\n\n"
            f"Regras:\n"
            f"- Cada keyword deve ser especifica o suficiente para nao gerar falsos positivos\n"
            f"- Use palavras que aparecem no texto real de editais\n"
            f"- Prefira termos tecnicos ou descritivos (ex: 'pavimentacao', 'recapeamento')\n"
            f"- Evite termos muito genericos (ex: 'servico', 'material', 'contratacao')\n\n"
            f"Responda APENAS com JSON no formato:\n"
            f'{{"keywords": ["keyword1", "keyword2"], "justificativa": "explicacao breve"}}'
        )

        response = client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )

        resposta = response.content[0].text.strip()
        if resposta.startswith("```"):
            resposta = resposta.split("\n", 1)[-1]
        if resposta.endswith("```"):
            resposta = resposta.rsplit("```", 1)[0]

        sugestoes = json.loads(resposta)
        _log_acao("derivar_keyword", f"contexto[{idx}] campo={ctx['campo']} valor={ctx['valor']} → {sugestoes.get('keywords', [])}")

        return jsonify({
            "ok": True,
            "contexto": ctx,
            "sugestoes": sugestoes.get("keywords", []),
            "justificativa": sugestoes.get("justificativa", ""),
        })

    except json.JSONDecodeError:
        return jsonify({"error": "Resposta da IA nao foi JSON valido", "resposta_bruta": resposta}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/regras-aprendidas/contexto/<int:idx>/aprovar", methods=["POST"])
@requer_auth
def api_aprovar_keyword(idx):
    """
    Admin aprova uma keyword derivada: move do contexto para regra keyword ativa.
    Body: {"keyword": "a_keyword", "campo": "tipo_objeto", "valor": "OBRA"}
    """
    data = request.get_json()
    keyword = (data.get("keyword") or "").strip().lower()
    if not keyword:
        return jsonify({"error": "keyword obrigatoria"}), 400

    regras = {"keywords": [], "contextos": []}
    if REGRAS_APRENDIDAS_PATH.exists():
        try:
            regras = json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass

    contextos = regras.get("contextos", [])
    if idx < 0 or idx >= len(contextos):
        return jsonify({"error": "indice invalido"}), 404

    ctx = contextos[idx]

    # Evita duplicata
    existentes = [r["keyword"] for r in regras.get("keywords", [])]
    if keyword in existentes:
        return jsonify({"error": f"keyword '{keyword}' ja existe"}), 409

    regras.setdefault("keywords", []).append({
        "campo": data.get("campo", ctx["campo"]),
        "valor": data.get("valor", ctx["valor"]),
        "keyword": keyword,
        "origem_edital": ctx.get("origem_edital", ""),
        "origem_texto": ctx.get("origem_texto", ""),
        "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "_derivada_de_contexto": idx,
    })

    # Marca contexto como derivado
    contextos[idx]["_derivada"] = True

    REGRAS_APRENDIDAS_PATH.write_text(
        json.dumps(regras, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _log_acao("aprovar_keyword", f"'{keyword}' derivada de contexto[{idx}] campo={ctx['campo']} valor={ctx['valor']}")
    return jsonify({"ok": True, "keyword": keyword, "total_keywords": len(regras["keywords"])})


@app.route("/api/regras-aprendidas/<tipo>/<int:idx>", methods=["DELETE"])
@requer_auth
def api_remover_regra(tipo, idx):
    """Remove uma regra aprendida (keyword ou contexto)."""
    if tipo not in ("keywords", "contextos"):
        return jsonify({"error": "tipo invalido"}), 400

    regras = {"keywords": [], "contextos": []}
    if REGRAS_APRENDIDAS_PATH.exists():
        try:
            regras = json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass

    lista = regras.get(tipo, [])
    if idx < 0 or idx >= len(lista):
        return jsonify({"error": "indice invalido"}), 404

    removida = lista.pop(idx)
    REGRAS_APRENDIDAS_PATH.write_text(
        json.dumps(regras, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _log_acao("regra_removida", f"{tipo}: {removida.get('keyword', removida.get('explicacao', '?'))}")
    return jsonify({"ok": True, "removida": removida})


# ══════════════════════════════════════════════════════════════════════════════
# ROTA PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


# ══════════════════════════════════════════════════════════════════════════════
# ENDPOINT PUBLICO: REPORTAR ERRO (chamado pelo povo.py, sem auth admin)
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/reportar-erro", methods=["POST"])
def api_reportar_erro_public():
    """Recebe report de erro do usuario (povo.py). Sem auth admin."""
    data = request.get_json() or {}
    erro = {
        "id": str(uuid.uuid4())[:8],
        "timestamp": datetime.now().isoformat(),
        "cidade": data.get("cidade", "?"),
        "pagina": data.get("pagina", "?"),
        "elemento": data.get("elemento", ""),
        "descricao": data.get("descricao", ""),
        "info_correta": data.get("info_correta", ""),
        "report_id": data.get("report_id", ""),
        "resolvido": False,
        "resolvido_em": None,
    }

    erros = _ler_json(ERROS_PATH, [])
    erros.append(erro)
    _salvar_json(ERROS_PATH, erros)

    return jsonify({"ok": True, "id": erro["id"]})


# ══════════════════════════════════════════════════════════════════════════════
# HTML TEMPLATE
# ══════════════════════════════════════════════════════════════════════════════

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"><title>P.O.V.O. — ADMIN</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#080c12;font-family:'JetBrains Mono',monospace;color:#c2c8d0;font-size:13px;line-height:1.7;padding:20px;max-width:1100px;margin:0 auto}
.bar{background:#131920;padding:10px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730;border-radius:8px 8px 0 0}
.main{background:#0a0e14;padding:20px;border-radius:0 0 8px 8px;border:1px solid #1e2730;border-top:0}
.sec{border:1px solid #1e2730;margin:0 0 14px;padding:12px 14px}
.sec-h{color:#e24b4a;margin-bottom:8px;font-size:12px;letter-spacing:1px}
.dim{color:#4a5568}.grn{color:#3d9a6e}.red{color:#e24b4a}.amb{color:#e2b340}.blu{color:#5b9bd5}.pur{color:#9b8ce8}
.btn{background:transparent;border:1px solid #1e2730;color:#c2c8d0;padding:8px 14px;font-family:inherit;font-size:12px;cursor:pointer;transition:.2s}
.btn:hover{border-color:#4a5568;background:#131920}
.btn-danger{border-color:#5a1e1e;color:#e24b4a}.btn-danger:hover{background:#1a0808;border-color:#e24b4a}
.btn-grn{border-color:#1e3a28;color:#3d9a6e}.btn-grn:hover{background:#0a1410;border-color:#3d9a6e}
.btn-amb{border-color:#5a4a1e;color:#e2b340}.btn-amb:hover{background:#1a1408;border-color:#e2b340}
input,textarea,select{background:#080c12;border:1px solid #1e2730;color:#c2c8d0;padding:8px 12px;font-family:inherit;font-size:12px;width:100%}
input:focus,textarea:focus{border-color:#9b8ce8;outline:none}
.stat-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px;margin-bottom:14px}
.stat-box{border:1px solid #1e2730;padding:10px;text-align:center}
.stat-box .val{font-size:20px;font-weight:700;color:#e2b340}
.stat-box .lbl{font-size:10px;color:#4a5568;letter-spacing:1px;margin-top:4px}
.tab-bar{display:flex;gap:0;margin-bottom:14px;border-bottom:1px solid #1e2730}
.tab{padding:8px 16px;cursor:pointer;color:#4a5568;border-bottom:2px solid transparent;font-size:12px}
.tab:hover{color:#c2c8d0}.tab.active{color:#e24b4a;border-bottom-color:#e24b4a}
.report-row{display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid #0d1117;font-size:12px}
.report-row:hover{background:#0d1117}
.erro-card{border:1px solid #5a1e1e;padding:10px;margin-bottom:8px;background:#0a0808}
.erro-card.resolvido{border-color:#1e3a28;background:#0a0e0a}
.notif-card{border:1px solid #5a4a1e;padding:10px;margin-bottom:8px}
.modal-bg{display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.8);z-index:999;justify-content:center;align-items:center}
.modal-bg.show{display:flex}
.modal{background:#0a0e14;border:2px solid #e24b4a;padding:20px;max-width:500px;width:90%}
.modal h3{color:#e24b4a;margin-bottom:12px;font-size:14px}
@keyframes blink{0%,100%{opacity:1}50%{opacity:0}}
</style></head><body>

<div class="bar">
<span style="color:#e24b4a;font-weight:700;letter-spacing:2px">P.O.V.O. ADMIN</span>
<span>
<span class="dim" id="auth-status">nao autenticado</span>
<button class="btn" id="btn-logout" onclick="doLogout()" style="display:none;margin-left:8px">sair</button>
</span>
</div>

<div class="main">

<!-- LOGIN -->
<div id="sec-login">
<div style="text-align:center;padding:40px 0">
<div style="color:#e24b4a;font-size:16px;letter-spacing:3px;margin-bottom:20px">[ AUTENTICACAO ]</div>
<input type="password" id="inp-senha" placeholder="POVO_ADMIN_KEY" style="max-width:300px;text-align:center" onkeydown="if(event.key==='Enter')doLogin()">
<br><br>
<button class="btn btn-danger" onclick="doLogin()">ENTRAR</button>
<div id="login-erro" style="color:#e24b4a;margin-top:10px;font-size:11px"></div>
</div>
</div>

<!-- DASHBOARD -->
<div id="sec-dashboard" style="display:none">

<div class="tab-bar">
<div class="tab active" onclick="showTab('dashboard')">Dashboard</div>
<div class="tab" onclick="showTab('reports')">Reports</div>
<div class="tab" onclick="showTab('erros')">Erros</div>
<div class="tab" onclick="showTab('notificacoes')">Notificacoes</div>
<div class="tab" onclick="showTab('metricas')">Metricas</div>
<div class="tab" onclick="showTab('logs')">Logs</div>
</div>

<!-- TAB: Dashboard -->
<div class="tab-content" id="tab-dashboard">
<div class="stat-grid" id="stats-grid">
<div class="stat-box"><div class="val" id="st-reports">-</div><div class="lbl">REPORTS</div></div>
<div class="stat-box"><div class="val" id="st-cidades">-</div><div class="lbl">CIDADES</div></div>
<div class="stat-box"><div class="val" id="st-erros">-</div><div class="lbl">ERROS ABERTOS</div></div>
<div class="stat-box"><div class="val" id="st-tokens">-</div><div class="lbl">TOKENS (K)</div></div>
<div class="stat-box"><div class="val" id="st-custo-usd">-</div><div class="lbl">CUSTO USD</div></div>
<div class="stat-box"><div class="val" id="st-custo-brl">-</div><div class="lbl">CUSTO BRL</div></div>
</div>
<div class="sec">
<div class="sec-h">[ CIDADES ]</div>
<div id="cidades-list"></div>
</div>
</div>

<!-- TAB: Reports -->
<div class="tab-content" id="tab-reports" style="display:none">
<div style="margin-bottom:10px;display:flex;gap:8px;align-items:center">
<span class="dim">Filtrar:</span>
<button class="btn" onclick="loadReports('')">Todos</button>
<button class="btn" onclick="loadReports('do')">DO</button>
<button class="btn" onclick="loadReports('cam')">Camara</button>
<button class="btn" onclick="loadReports('con')">Conselhos</button>
</div>
<div id="reports-list"></div>
</div>

<!-- TAB: Erros -->
<div class="tab-content" id="tab-erros" style="display:none">
<div style="margin-bottom:10px;display:flex;gap:8px">
<button class="btn btn-danger" onclick="loadErros('abertos')">Abertos</button>
<button class="btn" onclick="loadErros('resolvidos')">Resolvidos</button>
<button class="btn" onclick="loadErros('todos')">Todos</button>
</div>
<div id="erros-list"></div>
</div>

<!-- TAB: Notificacoes -->
<div class="tab-content" id="tab-notificacoes" style="display:none">
<div class="sec">
<div class="sec-h">[ NOVA NOTIFICACAO ]</div>
<input id="notif-titulo" placeholder="Titulo" style="margin-bottom:6px">
<textarea id="notif-msg" placeholder="Mensagem" rows="3" style="margin-bottom:6px"></textarea>
<div style="display:flex;gap:8px;margin-bottom:8px">
<select id="notif-nivel" style="width:auto"><option value="info">info</option><option value="warn">atencao</option><option value="urgente">urgente</option></select>
<select id="notif-escopo" style="width:auto"><option value="geral">geral</option><option value="cidade">cidade especifica</option></select>
<input id="notif-cidade" placeholder="slug cidade (se escopo=cidade)" style="width:200px">
</div>
<button class="btn btn-amb" onclick="criarNotificacao()">Enviar Notificacao</button>
</div>
<div id="notif-list" style="margin-top:10px"></div>
</div>

<!-- TAB: Metricas -->
<div class="tab-content" id="tab-metricas" style="display:none">
<div id="metricas-content"></div>
</div>

<!-- TAB: Logs -->
<div class="tab-content" id="tab-logs" style="display:none">
<div id="logs-content" style="font-size:11px;max-height:500px;overflow-y:auto"></div>
</div>

</div><!-- /sec-dashboard -->
</div><!-- /main -->

<!-- MODAL CONFIRMACAO -->
<div class="modal-bg" id="modal-confirm">
<div class="modal">
<h3 id="modal-title">Confirmar acao</h3>
<div id="modal-body" style="margin-bottom:14px"></div>
<div id="modal-input-sec" style="display:none;margin-bottom:10px">
<input id="modal-input" placeholder='Digite "CONFIRMAR"'>
</div>
<div style="display:flex;gap:8px">
<button class="btn btn-danger" id="modal-ok" onclick="modalConfirm()">Confirmar</button>
<button class="btn" onclick="modalCancel()">Cancelar</button>
</div>
</div>
</div>

<script>
let autenticado=false;
let pendingAction=null;
let pendingRequiresInput=false;

function doLogin(){
  const senha=document.getElementById('inp-senha').value;
  fetch('/api/auth',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({senha})})
  .then(r=>r.json()).then(d=>{
    if(d.ok){
      autenticado=true;
      document.getElementById('sec-login').style.display='none';
      document.getElementById('sec-dashboard').style.display='block';
      document.getElementById('auth-status').textContent='admin';
      document.getElementById('auth-status').style.color='#3d9a6e';
      document.getElementById('btn-logout').style.display='inline';
      loadDashboard();
    } else {
      document.getElementById('login-erro').textContent=d.error||'Erro';
    }
  });
}

function doLogout(){
  fetch('/api/logout',{method:'POST'}).then(()=>location.reload());
}

function showTab(name){
  document.querySelectorAll('.tab-content').forEach(el=>el.style.display='none');
  document.querySelectorAll('.tab').forEach(el=>el.classList.remove('active'));
  document.getElementById('tab-'+name).style.display='block';
  event.target.classList.add('active');
  if(name==='dashboard')loadDashboard();
  if(name==='reports')loadReports('');
  if(name==='erros')loadErros('abertos');
  if(name==='notificacoes')loadNotificacoes();
  if(name==='metricas')loadMetricas();
  if(name==='logs')loadLogs();
}

function loadDashboard(){
  fetch('/api/status').then(r=>r.json()).then(d=>{
    document.getElementById('st-reports').textContent=d.total_reports;
    document.getElementById('st-cidades').textContent=d.cidades.length;
    document.getElementById('st-erros').textContent=d.erros_abertos;
    const tk=Math.round((d.total_tokens_in+d.total_tokens_out)/1000);
    document.getElementById('st-tokens').textContent=tk>0?tk+'K':'0';
    document.getElementById('st-custo-usd').textContent='$'+d.custo_estimado_usd;
    document.getElementById('st-custo-brl').textContent='R$'+d.custo_estimado_brl;

    let h='';
    d.cidades.forEach(c=>{
      const sc=c.status==='ativo'?'grn':c.status==='beta'?'amb':'dim';
      h+=`<div class="report-row">
        <span><span class="${sc}">[${c.status}]</span> ${c.nome}/${c.uf}</span>
        <span class="dim">${c.reports} reports | ${Math.round((c.tokens_in+c.tokens_out)/1000)}K tokens</span>
      </div>`;
    });
    document.getElementById('cidades-list').innerHTML=h||'<span class="dim">Nenhuma cidade</span>';
  });
}

function loadReports(fonte){
  const q=fonte?'?fonte='+fonte:'';
  fetch('/api/reports'+q).then(r=>r.json()).then(d=>{
    let h=`<div class="dim" style="margin-bottom:8px">${d.total} reports</div>`;
    d.reports.forEach(r=>{
      const erroTag=r.erro?'<span class="red">[ERRO]</span> ':'';
      h+=`<div class="report-row">
        <span>${erroTag}<span class="amb">${r.id}</span> <span class="dim">${r.fonte} | ${r.data}</span></span>
        <span>
          <span class="dim">${r.n_itens}it ${r.n_alertas}al</span>
          <button class="btn btn-danger" style="padding:2px 8px;font-size:10px;margin-left:6px" onclick="deletarReport('${r.id}')">x</button>
        </span>
      </div>`;
    });
    document.getElementById('reports-list').innerHTML=h;
  });
}

function deletarReport(id){
  pendingAction=()=>{
    fetch('/api/reports/'+id,{method:'DELETE',headers:{'X-Confirm':'CONFIRMAR'}})
    .then(r=>r.json()).then(d=>{
      if(d.ok){loadReports('')}
    });
  };
  pendingRequiresInput=true;
  document.getElementById('modal-title').textContent='DELETAR REPORT';
  document.getElementById('modal-body').innerHTML='<span class="red">'+id+'</span><br><br>Esta acao e irreversivel. Digite <span class="red">CONFIRMAR</span> abaixo.';
  document.getElementById('modal-input-sec').style.display='block';
  document.getElementById('modal-input').value='';
  document.getElementById('modal-confirm').classList.add('show');
}

function modalConfirm(){
  if(pendingRequiresInput){
    const v=document.getElementById('modal-input').value.trim();
    if(v!=='CONFIRMAR'){document.getElementById('modal-input').style.borderColor='#e24b4a';return}
  }
  document.getElementById('modal-confirm').classList.remove('show');
  if(pendingAction)pendingAction();
  pendingAction=null;
  pendingRequiresInput=false;
}

function modalCancel(){
  document.getElementById('modal-confirm').classList.remove('show');
  pendingAction=null;
  pendingRequiresInput=false;
}

function loadErros(mostrar){
  fetch('/api/erros?mostrar='+mostrar).then(r=>r.json()).then(d=>{
    let h=`<div class="dim" style="margin-bottom:8px">${d.total} erros</div>`;
    d.erros.forEach(e=>{
      const cls=e.resolvido?'erro-card resolvido':'erro-card';
      h+=`<div class="${cls}">
        <div style="display:flex;justify-content:space-between">
          <span class="${e.resolvido?'grn':'red'}">[${e.id}]</span>
          <span class="dim">${e.timestamp||'?'}</span>
        </div>
        <div style="margin-top:4px"><span class="amb">${e.cidade||'?'}</span> — ${e.pagina||'?'}</div>
        <div style="margin-top:4px">${e.descricao||e.mensagem||''}</div>
        ${e.elemento?'<div class="dim" style="margin-top:2px">Elemento: '+e.elemento+'</div>':''}
        ${e.info_correta?'<div style="margin-top:2px;color:#3d9a6e">Correcao sugerida: '+e.info_correta+'</div>':''}
        ${!e.resolvido?'<button class="btn btn-grn" style="margin-top:6px;padding:3px 10px;font-size:10px" onclick="resolverErro(\''+e.id+'\')">Resolver</button>':'<span class="grn dim" style="font-size:10px">Resolvido em '+(e.resolvido_em||'?')+'</span>'}
      </div>`;
    });
    document.getElementById('erros-list').innerHTML=h||'<span class="dim">Nenhum erro</span>';
  });
}

function resolverErro(id){
  fetch('/api/erros/'+id+'/resolver',{method:'POST'}).then(r=>r.json()).then(()=>loadErros('abertos'));
}

function loadNotificacoes(){
  fetch('/api/notificacoes').then(r=>r.json()).then(d=>{
    let h='';
    (d.notificacoes||[]).forEach(n=>{
      if(!n.ativa)return;
      const nc=n.nivel==='urgente'?'red':n.nivel==='warn'?'amb':'blu';
      h+=`<div class="notif-card">
        <span class="${nc}">[${n.nivel}]</span> <strong>${n.titulo}</strong>
        <span class="dim"> — ${n.escopo}${n.cidade?' ('+n.cidade+')':''}</span>
        <div style="margin-top:4px">${n.mensagem}</div>
        <div class="dim" style="font-size:10px;margin-top:4px">${n.timestamp}</div>
      </div>`;
    });
    document.getElementById('notif-list').innerHTML=h||'<span class="dim">Nenhuma notificacao ativa</span>';
  });
}

function criarNotificacao(){
  const titulo=document.getElementById('notif-titulo').value.trim();
  const mensagem=document.getElementById('notif-msg').value.trim();
  const nivel=document.getElementById('notif-nivel').value;
  const escopo=document.getElementById('notif-escopo').value;
  const cidade=document.getElementById('notif-cidade').value.trim()||null;
  if(!titulo||!mensagem)return;

  fetch('/api/notificacoes',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({titulo,mensagem,nivel,escopo,cidade})
  }).then(r=>r.json()).then(d=>{
    if(d.ok){
      document.getElementById('notif-titulo').value='';
      document.getElementById('notif-msg').value='';
      loadNotificacoes();
    }
  });
}

function loadMetricas(){
  fetch('/api/metricas').then(r=>r.json()).then(d=>{
    let h='<div class="stat-grid">';
    h+=`<div class="stat-box"><div class="val">${d.total_reports}</div><div class="lbl">REPORTS</div></div>`;
    h+=`<div class="stat-box"><div class="val">${Math.round(d.tokens_in/1000)}K</div><div class="lbl">TOKENS IN</div></div>`;
    h+=`<div class="stat-box"><div class="val">${Math.round(d.tokens_out/1000)}K</div><div class="lbl">TOKENS OUT</div></div>`;
    h+=`<div class="stat-box"><div class="val">$${d.custo_usd}</div><div class="lbl">CUSTO USD</div></div>`;
    h+=`<div class="stat-box"><div class="val">R$${d.custo_brl}</div><div class="lbl">CUSTO BRL</div></div>`;
    h+='</div>';

    h+='<div class="sec"><div class="sec-h">[ POR FONTE ]</div>';
    Object.entries(d.por_fonte).forEach(([k,v])=>{
      h+=`<div class="report-row"><span>${k}</span><span class="amb">${v}</span></div>`;
    });
    h+='</div>';

    if(d.por_dia.length>0){
      h+='<div class="sec"><div class="sec-h">[ POR DIA ]</div>';
      d.por_dia.slice(-14).forEach(dia=>{
        h+=`<div class="report-row"><span>${dia.data}</span><span class="dim">${dia.reports} reports | ${Math.round((dia.tokens_in+dia.tokens_out)/1000)}K tokens</span></div>`;
      });
      h+='</div>';
    }

    document.getElementById('metricas-content').innerHTML=h;
  });
}

function loadLogs(){
  fetch('/api/logs').then(r=>r.json()).then(d=>{
    let h='';
    d.logs.reverse().forEach(l=>{
      h+=`<div class="report-row"><span class="dim">${l.timestamp}</span><span class="amb">${l.acao}</span><span class="dim">${l.detalhes||''}</span></div>`;
    });
    document.getElementById('logs-content').innerHTML=h||'<span class="dim">Sem logs</span>';
  });
}

document.getElementById('inp-senha').focus();
</script>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    print("=" * 50)
    print("  P.O.V.O. ADMIN")
    print("  http://localhost:9000")
    if not ADMIN_KEY:
        print("  !! POVO_ADMIN_KEY nao configurada !!")
        print("  Adicione ao .env: POVO_ADMIN_KEY=sua_senha")
    print("=" * 50)
    app.run(debug=False, host="0.0.0.0", port=9000, threaded=True)
