"""
P.O.V.O. — Painel de Observação e Visibilidade Oficial
Interface web com estética terminal/hacker.
Radio P.O.V.O. integrada.

Uso:
    python povo.py
    Abre http://localhost:5000 no navegador
"""
import json
import os
import sys
import threading
import queue
import time
import logging
from datetime import datetime
from pathlib import Path
from flask import Flask, Response, jsonify, render_template_string, request as flask_request

from config import PDF_DIR, REPORTS_DIR, DATA_DIR
from cidade_ctx import get_ctx
from sync import listar_cidades, sincronizar_cidade, info_cidade, set_cidade_ativa, get_cidade_ativa, verificar_atualizacoes, atualizar_codigo, buscar_notificacoes, publicar_reports

app = Flask(__name__)
status_queue = queue.Queue()
abort_flag = threading.Event()
is_running = False
run_stats = {
    "start_time": None,
    "tokens_in": 0,
    "tokens_out": 0,
    "docs_total": 0,
    "docs_done": 0,
    "pdfs_baixados": 0,
    "bytes_baixados": 0,
    "erros": 0,
}

logger = logging.getLogger("povo")


# ==================================================================
# HELPERS DE LABEL LEGÍVEL
# ==================================================================
def _fmt_data(data_str: str) -> str:
    """'2026-03-26 18:02:00' ou '2026-03-26' → '26/03/2026'."""
    if not data_str:
        return "?"
    try:
        return datetime.strptime(str(data_str)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return str(data_str)[:10]


def _label_fonte(dados: dict) -> str:
    """Gera label humano a partir dos metadados do JSON salvo.
    DO  → 'Diário Oficial — Ed. 1790 — 26/03/2026'
    CAM → 'Câmara — Sessão Ordinária — 10/03/2026'
    """
    fonte = dados.get("fonte", "")
    if fonte == "diario_oficial":
        edicao = dados.get("edicao", "?")
        data = _fmt_data(dados.get("data", ""))
        return f"Diário Oficial — Ed. {edicao} — {data}"
    elif fonte.startswith("camara"):
        titulo = dados.get("titulo_original", "")
        data_sessao = _fmt_data(dados.get("data_sessao", ""))
        tipo = dados.get("tipo_sessao", "").replace("_", " ").title()
        if titulo:
            return f"Câmara — {titulo}"
        if tipo:
            return f"Câmara — Sessão {tipo} — {data_sessao}"
        return f"Câmara — {data_sessao}"
    return dados.get("relatorio", "?")


def emit(msg, level="info", **extra):
    """Envia mensagem de status para a UI."""
    data = {
        "msg": msg,
        "level": level,
        "time": datetime.now().strftime("%H:%M:%S"),
        "stats": {
            "elapsed": (
                round(time.time() - run_stats["start_time"], 1)
                if run_stats["start_time"] else 0
            ),
            "tokens_in": run_stats["tokens_in"],
            "tokens_out": run_stats["tokens_out"],
            "docs_total": run_stats["docs_total"],
            "docs_done": run_stats["docs_done"],
            "pdfs": run_stats["pdfs_baixados"],
            "bytes": run_stats["bytes_baixados"],
            "erros": run_stats["erros"],
            "pct": (
                round(run_stats["docs_done"] / run_stats["docs_total"] * 100)
                if run_stats["docs_total"] > 0 else 0
            ),
        },
    }
    data.update(extra)
    status_queue.put(json.dumps(data))


def reset_stats():
    run_stats.update({
        "start_time": time.time(),
        "tokens_in": 0, "tokens_out": 0,
        "docs_total": 0, "docs_done": 0,
        "pdfs_baixados": 0, "bytes_baixados": 0, "erros": 0,
    })


def run_pipeline(fontes, dias=7, camara_tipos=None, camara_limite=1, max_do=0):
    global is_running
    if camara_tipos is None:
        camara_tipos = ["atas"]
    abort_flag.clear()
    is_running = True
    reset_stats()
    _ctx = get_ctx()
    _cidade_slug = _ctx.slug

    try:
        emit("Iniciando P.O.V.O...", "start")

        # === DIÁRIO OFICIAL ===
        if "diario" in fontes and not abort_flag.is_set():
            emit(">> Conectando ao Diario Oficial...")
            try:
                from scraper_factory import criar_scraper_do
                scraper = criar_scraper_do(callback=emit)
                emit(">> Consultando edicoes recentes...")
                edicoes = scraper.coletar(dias=dias)
                if max_do > 0 and len(edicoes) > max_do:
                    edicoes = edicoes[:max_do]

                if not edicoes:
                    emit(">> Nenhuma edicao nova encontrada", "warn")
                else:
                    run_stats["pdfs_baixados"] += len(edicoes)
                    total_bytes = 0
                    for ed in edicoes:
                        sz = ed["pdf_path"].stat().st_size
                        run_stats["bytes_baixados"] += sz
                        total_bytes += sz
                    emit(f">> {len(edicoes)} PDF(s) baixado(s) ({total_bytes // 1024} KB total)", "ok")

                    from extractor import PDFExtractor
                    from analyzer import DiarioAnalyzer
                    from reporter import ReportGenerator

                    extractor = PDFExtractor()
                    analyzer = DiarioAnalyzer(get_ctx().slug)
                    reporter = ReportGenerator(get_ctx().slug)

                    run_stats["docs_total"] += len(edicoes)

                    for i, ed in enumerate(edicoes):
                        if abort_flag.is_set():
                            break
                        try:
                            emit(f">> [{i+1}/{len(edicoes)}] Extraindo Ed. {ed['edicao']}...")
                            result = extractor.extrair_texto(ed["pdf_path"])
                            texto = result["texto_completo"]
                            n_pags = result['num_paginas']
                            n_chars = len(texto)
                            if len(texto.strip()) < 50:
                                emit(f">> Ed. {ed['edicao']}: texto curto ({n_chars} chars), pulando", "warn")
                                run_stats["docs_done"] += 1
                                continue

                            if abort_flag.is_set():
                                break
                            emit(f">> [{i+1}/{len(edicoes)}] Analisando Ed. {ed['edicao']} ({n_pags} pags, {n_chars // 1000}K chars)...")
                            analise = analyzer.analisar(
                                texto=texto, edicao=ed["edicao"], data=ed["data"],
                            )
                            run_stats["tokens_in"] += analise.get("_tokens_input", 0)
                            run_stats["tokens_out"] += analise.get("_tokens_output", 0)

                            n_it = len(analise.get("itens", []))
                            n_al = len(analise.get("alertas", []))
                            emit(f">> Ed. {ed['edicao']}: {n_it} itens, {n_al} alertas", "ok")

                            nome = f"do_{ed['edicao']}_{datetime.now().strftime('%Y-%m-%d')}"
                            analise["_fonte"] = "diario_oficial"
                            reporter.salvar_relatorio([analise], nome=nome)

                            json_path = REPORTS_DIR / f"{nome}_dados.json"
                            a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                            a_copy["fonte"] = "diario_oficial"
                            a_copy["url_original"] = ed.get("url_original", "")
                            a_copy["relatorio"] = f"{nome}.md"
                            a_copy["cidade"] = get_ctx().slug
                            a_copy["edicao"] = ed.get("edicao", analise.get("edicao", ""))
                            a_copy["data"] = ed.get("data", analise.get("data", ""))
                            json_path.write_text(
                                json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8",
                            )
                            emit(f">> Relatorio salvo: {nome}", "ok")
                            run_stats["docs_done"] += 1

                        except Exception as e:
                            emit(f">> Erro Ed. {ed['edicao']}: {e}", "error")
                            run_stats["erros"] += 1
                            run_stats["docs_done"] += 1

                    # Após processar edições: atualizar índice DO (Tier 1) e enriquecer com LLM
                    if not abort_flag.is_set():
                        try:
                            emit(">> Atualizando indice DO (Tier 1)...")
                            edicoes_novas = [str(ed["edicao"]) for ed in edicoes]
                            _gerar_do_index()
                            emit(">> Indice atualizado. Enriquecendo itens com IA...")
                            result_enrich = _enriquecer_do_index(
                                callback=emit, apenas_edicoes=edicoes_novas,
                            )
                            run_stats["tokens_in"] += result_enrich.get("tokens", 0) // 2
                            run_stats["tokens_out"] += result_enrich.get("tokens", 0) // 2
                        except Exception as e:
                            emit(f">> Erro no enriquecimento DO: {e}", "warn")

            except Exception as e:
                emit(f">> Erro no Diario Oficial: {e}", "error")
                run_stats["erros"] += 1

        # === CÂMARA ===
        if "camara" in fontes and not abort_flag.is_set():
            emit(">> Conectando a Camara Municipal...")
            try:
                from camara_scraper import CamaraScraper
                scraper_cam = CamaraScraper()
                emit(f">> Buscando {', '.join(camara_tipos)}...")
                docs = scraper_cam.coletar(
                    ano=datetime.now().year, tipos=camara_tipos, limite=camara_limite,
                )
                if not docs:
                    emit(">> Nenhum documento novo da Camara", "warn")
                else:
                    run_stats["pdfs_baixados"] += len(docs)
                    total_bytes = 0
                    for d in docs:
                        sz = d["pdf_path"].stat().st_size
                        run_stats["bytes_baixados"] += sz
                        total_bytes += sz
                    tipos_str = ", ".join(f"{t}: {sum(1 for x in docs if x['tipo']==t)}" for t in set(x['tipo'] for x in docs))
                    emit(f">> {len(docs)} PDF(s) baixado(s) ({total_bytes // 1024} KB) — {tipos_str}", "ok")

                    from extractor import PDFExtractor
                    from analyzer import DiarioAnalyzer
                    from reporter import ReportGenerator
                    extractor = PDFExtractor()
                    analyzer = DiarioAnalyzer(get_ctx().slug)
                    reporter = ReportGenerator(get_ctx().slug)

                    run_stats["docs_total"] += len(docs)

                    for i, doc in enumerate(docs):
                        if abort_flag.is_set():
                            break
                        try:
                            emit(f">> [{i+1}/{len(docs)}] Extraindo: {doc['titulo'][:50]}...")
                            result = extractor.extrair_texto(doc["pdf_path"])
                            texto = result["texto_completo"]
                            n_pags = result['num_paginas']
                            if len(texto.strip()) < 50:
                                emit(f">> Texto curto ({len(texto)} chars), pulando", "warn")
                                run_stats["docs_done"] += 1
                                continue

                            if abort_flag.is_set():
                                break
                            emit(f">> [{i+1}/{len(docs)}] Analisando Camara ({n_pags} pags)...")
                            analise = analyzer.analisar_camara(
                                texto=texto, titulo=doc["titulo"],
                                data=doc.get("data", ""), tipo=doc["tipo"],
                            )
                            run_stats["tokens_in"] += analise.get("_tokens_input", 0)
                            run_stats["tokens_out"] += analise.get("_tokens_output", 0)

                            n_pl = len(analise.get("projetos_lei_votados", []))
                            n_req = len(analise.get("requerimentos", []))
                            n_al = len(analise.get("alertas", []))
                            emit(f">> Camara: {n_pl} PLs, {n_req} reqs, {n_al} alertas", "ok")

                            # Nome único por documento (inclui stem do PDF)
                            pdf_stem = Path(doc["pdf_path"]).stem[:40]
                            nome = f"cam_{doc['tipo']}_{pdf_stem}_{datetime.now().strftime('%Y-%m-%d')}"
                            analise["_fonte"] = f"camara_{doc['tipo']}"

                            if not hasattr(reporter, 'salvar_relatorio_camara'):
                                _patch_reporter()
                            reporter.salvar_relatorio_camara([analise], nome=nome)

                            json_path = REPORTS_DIR / f"{nome}_dados.json"
                            a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                            a_copy["fonte"] = f"camara_{doc['tipo']}"
                            a_copy["url_original"] = doc.get("url_original", "")
                            a_copy["relatorio"] = f"{nome}.md"
                            a_copy["cidade"] = get_ctx().slug
                            a_copy["titulo_original"] = analise.get("_titulo", doc.get("titulo", ""))
                            json_path.write_text(
                                json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8",
                            )
                            emit(f">> Relatorio Camara salvo: {nome}", "ok")
                            run_stats["docs_done"] += 1

                        except Exception as e:
                            emit(f">> Erro Camara: {e}", "error")
                            run_stats["erros"] += 1
                            run_stats["docs_done"] += 1
            except ImportError:
                emit(">> Playwright nao instalado. Pulando Camara.", "warn")
            except Exception as e:
                emit(f">> Erro na Camara: {e}", "error")
                run_stats["erros"] += 1

        # === CONSELHOS ===
        if "conselhos" in fontes and not abort_flag.is_set():
            emit(">> Conectando aos Conselhos Municipais...")
            try:
                from conselhos_scraper import ConselhosScraper
                scraper_con = ConselhosScraper()
                emit(">> Coletando documentos dos conselhos (portal de arquivos)...")
                docs_con = scraper_con.coletar_portal()
                if not docs_con:
                    emit(">> Nenhum documento de conselho encontrado", "warn")
                else:
                    # Resumo por conselho
                    from collections import Counter
                    por_sigla = Counter(d["conselho_sigla"] for d in docs_con)
                    resumo = ", ".join(f"{s}: {n}" for s, n in por_sigla.most_common())
                    emit(f">> {len(docs_con)} documento(s) encontrado(s) — {resumo}")
                    # Limita a 2 docs mais recentes por conselho para não estourar
                    docs_para_baixar = []
                    _contagem = {}
                    for dc in docs_con:  # já ordenados por data desc
                        s = dc["conselho_sigla"]
                        _contagem[s] = _contagem.get(s, 0) + 1
                        if _contagem[s] <= 2:
                            docs_para_baixar.append(dc)
                    emit(f">> Baixando {len(docs_para_baixar)} PDFs (2 mais recentes por conselho)...")
                    baixados = scraper_con.baixar_pdfs(docs_para_baixar)
                    scraper_con.salvar_metadados(docs_con)

                    if not baixados:
                        emit(">> Nenhum PDF baixado", "warn")
                    else:
                        run_stats["pdfs_baixados"] += len(baixados)
                        total_bytes = 0
                        for d in baixados:
                            p = Path(d.get("pdf_path", ""))
                            if p.exists():
                                sz = p.stat().st_size
                                run_stats["bytes_baixados"] += sz
                                total_bytes += sz
                        emit(f">> {len(baixados)} PDF(s) baixado(s) ({total_bytes // 1024} KB)", "ok")

                        from extractor import PDFExtractor
                        from analyzer import DiarioAnalyzer
                        from reporter import ReportGenerator
                        extractor = PDFExtractor()
                        analyzer = DiarioAnalyzer(get_ctx().slug)
                        reporter = ReportGenerator(get_ctx().slug)

                        run_stats["docs_total"] += len(baixados)

                        for i, doc in enumerate(baixados):
                            if abort_flag.is_set():
                                break
                            pdf_path = doc.get("pdf_path", "")
                            if not pdf_path or not Path(pdf_path).exists():
                                run_stats["docs_done"] += 1
                                continue
                            try:
                                sigla = doc.get("conselho_sigla", "?")
                                emit(f">> [{i+1}/{len(baixados)}] Extraindo: {sigla} — {doc['titulo'][:45]}...")
                                result = extractor.extrair_texto(pdf_path)
                                texto = result["texto_completo"]
                                n_pags = result['num_paginas']
                                if len(texto.strip()) < 50:
                                    emit(f">> {sigla}: texto curto ({len(texto)} chars), pulando", "warn")
                                    run_stats["docs_done"] += 1
                                    continue

                                if abort_flag.is_set():
                                    break
                                emit(f">> [{i+1}/{len(baixados)}] Analisando {sigla} ({n_pags} pags, {len(texto)//1000}K chars)...")
                                analise = analyzer.analisar_conselhos(
                                    texto=texto,
                                    titulo=doc["titulo"],
                                    data=doc.get("data", ""),
                                    conselho_sigla=sigla,
                                    conselho_nome=doc.get("conselho_nome", ""),
                                    tipo_doc=doc.get("tipo", "ATA"),
                                )
                                run_stats["tokens_in"] += analise.get("_tokens_input", 0)
                                run_stats["tokens_out"] += analise.get("_tokens_output", 0)

                                n_delib = len(analise.get("deliberacoes", []))
                                n_disc = len(analise.get("discussoes", []))
                                n_al = len(analise.get("alertas", []))
                                emit(f">> {sigla}: {n_delib} deliberacoes, {n_disc} discussoes, {n_al} alertas", "ok")

                                pdf_stem = Path(pdf_path).stem[:40]
                                nome = f"con_{sigla}_{pdf_stem}_{datetime.now().strftime('%Y-%m-%d')}"

                                if not hasattr(reporter, 'salvar_relatorio_conselhos'):
                                    _patch_reporter_conselhos()
                                reporter.salvar_relatorio_conselhos([analise], nome=nome)

                                json_path = REPORTS_DIR / f"{nome}_dados.json"
                                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                                a_copy["fonte"] = "conselhos"
                                a_copy["url_original"] = doc.get("url", "")
                                a_copy["relatorio"] = f"{nome}.md"
                                a_copy["cidade"] = get_ctx().slug
                                a_copy["conselho_sigla"] = sigla
                                a_copy["conselho_nome"] = doc.get("conselho_nome", "")
                                a_copy["titulo_original"] = doc.get("titulo", "")
                                json_path.write_text(
                                    json.dumps(a_copy, indent=2, ensure_ascii=False),
                                    encoding="utf-8",
                                )
                                emit(f">> Relatorio Conselho salvo: {nome}", "ok")
                                run_stats["docs_done"] += 1

                            except Exception as e:
                                emit(f">> Erro Conselho {doc.get('conselho_sigla','?')}: {e}", "error")
                                run_stats["erros"] += 1
                                run_stats["docs_done"] += 1
            except Exception as e:
                emit(f">> Erro nos Conselhos: {e}", "error")
                run_stats["erros"] += 1

        if abort_flag.is_set():
            emit("OPERACAO ABORTADA (XABU)", "abort")
        else:
            # Auto-publicar reports no servidor central
            try:
                emit(">> Publicando no servidor central...")
                pub = publicar_reports(_cidade_slug, callback=emit)
                if pub["publicados"] > 0:
                    emit(f">> {pub['publicados']} arquivos publicados", "ok")
                elif pub.get("erro"):
                    emit(
                        ">> Reports salvos localmente, mas nao foram compartilhados. "
                        "Configure autenticacao git para contribuir com a comunidade.",
                        "warn",
                    )
            except Exception as e:
                emit(
                    f">> Publicacao falhou: {e}. "
                    "Reports salvos localmente. Configure autenticacao git "
                    "(token GitHub ou chave SSH) para compartilhar.",
                    "warn",
                )
            emit("P.O.V.O. concluido.", "done")

    except Exception as e:
        emit(f"Erro fatal: {e}", "error")
    finally:
        is_running = False


# === ROTAS ===
@app.route("/")
def index():
    ctx = get_ctx()
    return render_template_string(HTML_TEMPLATE, municipio=ctx.municipio, uf=ctx.uf, cidade_ativa=ctx.slug)


@app.route("/api/cidades")
def api_cidades():
    """Lista cidades disponveis para selecao."""
    cidades = listar_cidades()
    ativa = get_cidade_ativa()
    return jsonify({"cidades": cidades, "cidade_ativa": ativa})


@app.route("/api/selecionar-cidade", methods=["POST"])
def api_selecionar_cidade():
    """Seleciona uma cidade e sincroniza seus reports."""
    data = flask_request.get_json()
    slug = data.get("slug", "")
    if not slug:
        return jsonify({"error": "slug obrigatorio"}), 400

    set_cidade_ativa(slug)
    resultado = sincronizar_cidade(slug, callback=emit)
    meta = info_cidade(slug)

    return jsonify({
        "ok": True,
        "slug": slug,
        "nome": meta.get("nome", slug),
        "uf": meta.get("uf", "??"),
        "sync": resultado,
    })


@app.route("/api/notificacoes")
def api_notificacoes():
    """Retorna notificacoes ativas para esta cidade."""
    cidade = get_cidade_ativa() or "ilhabela"
    notifs = buscar_notificacoes(cidade)
    return jsonify({"notificacoes": notifs})


# ====================================================================
# COMUNICADOR — rota principal + API
# ====================================================================

@app.route("/comunicador")
def comunicador_page():
    """Interface do Comunicador — geração de conteúdo para redes sociais."""
    from comunicador_template import COMUNICADOR_TEMPLATE
    ctx = get_ctx()
    return render_template_string(COMUNICADOR_TEMPLATE, municipio=ctx.municipio, uf=ctx.uf, cidade_ativa=ctx.slug)


@app.route("/api/comunicador/gerar", methods=["POST"])
def api_comunicador_gerar():
    """Gera rascunho de flash diário ou newsletter."""
    from comunicador import gerar_flash_diario
    data = flask_request.get_json() or {}
    edicao = data.get("edicao")
    data_ref = data.get("data_referencia")
    resultado = gerar_flash_diario(edicao=edicao, data_ref=data_ref)
    return jsonify(resultado)


@app.route("/api/comunicador/rascunhos")
def api_comunicador_rascunhos():
    """Lista rascunhos salvos."""
    from comunicador import listar_rascunhos
    return jsonify({"rascunhos": listar_rascunhos()})


@app.route("/api/comunicador/rascunho/<rascunho_id>")
def api_comunicador_rascunho(rascunho_id):
    """Retorna rascunho completo por ID."""
    from comunicador import obter_rascunho
    r = obter_rascunho(rascunho_id)
    if not r:
        return jsonify({"error": "rascunho nao encontrado"}), 404
    return jsonify(r)


@app.route("/api/comunicador/rascunho/<rascunho_id>", methods=["PUT"])
def api_comunicador_salvar_rascunho(rascunho_id):
    """Salva edições do operador em um rascunho."""
    from comunicador import obter_rascunho, salvar_rascunho
    r = obter_rascunho(rascunho_id)
    if not r:
        return jsonify({"error": "rascunho nao encontrado"}), 404
    updates = flask_request.get_json() or {}
    if "cards" in updates:
        r["cards"] = updates["cards"]
    if "texto_whatsapp" in updates:
        r["texto_whatsapp"] = updates["texto_whatsapp"]
    r["editado"] = True
    r["_editado_em"] = datetime.now().isoformat()
    salvar_rascunho(r)
    return jsonify({"ok": True})


@app.route("/api/comunicador/pesos")
def api_comunicador_pesos():
    """Retorna pesos de relevância configurados."""
    from comunicador import carregar_pesos
    return jsonify(carregar_pesos())


@app.route("/api/comunicador/pesos", methods=["PUT"])
def api_comunicador_salvar_pesos():
    """Atualiza pesos de relevância."""
    from comunicador import carregar_pesos, salvar_pesos
    pesos = flask_request.get_json() or {}
    atual = carregar_pesos()
    if "pesos" in pesos:
        atual["pesos"] = pesos["pesos"]
    if "limiar_destaque" in pesos:
        atual["limiar_destaque"] = pesos["limiar_destaque"]
    if "max_cards" in pesos:
        atual["max_cards"] = pesos["max_cards"]
    salvar_pesos(atual)
    return jsonify({"ok": True})


@app.route("/api/comunicador/itens-do")
def api_comunicador_itens_do():
    """Retorna itens DO com peso calculado para o seletor do comunicador."""
    from comunicador import carregar_pesos, _calcular_peso_item, _carregar_itens_do
    edicao = flask_request.args.get("edicao")
    pesos = carregar_pesos()
    itens = _carregar_itens_do(edicao=edicao)
    resultado = []
    for item in itens:
        peso = _calcular_peso_item(item, pesos)
        resultado.append({
            "id": item.get("id", ""),
            "titulo": item.get("titulo", ""),
            "resumo": item.get("resumo", ""),
            "categoria": item.get("categoria", ""),
            "relevancia": item.get("relevancia", ""),
            "peso": peso,
            "edicao": item.get("_edicao", ""),
            "detalhes": item.get("detalhes", {}),
            "fonte": f"DO Ed. {item.get('_edicao', '?')}",
            "texto_original_trecho": item.get("texto_original_trecho", ""),
            "_tipo_bloco": item.get("_tipo_bloco", ""),
            "_analisado_llm": item.get("_analisado_llm", False),
        })
    resultado.sort(key=lambda x: x["peso"], reverse=True)
    return jsonify({"ok": True, "itens": resultado, "total": len(resultado)})


@app.route("/api/comunicador/expandir-card", methods=["POST"])
def api_comunicador_expandir():
    """Expande um card via LLM: gera versão com mais texto ou divide em múltiplos cards."""
    from comunicador import CAMADA_ETICA_COMUNICADOR
    data = flask_request.get_json() or {}
    card = data.get("card", {})
    modo = data.get("modo", "expandir")  # "expandir" ou "dividir"

    if not card.get("titulo") and not card.get("corpo"):
        return jsonify({"ok": False, "error": "card vazio"})

    from config import ANTHROPIC_API_KEY, CLAUDE_MODEL
    if not ANTHROPIC_API_KEY:
        return jsonify({"ok": False, "error": "API key nao configurada"})

    import anthropic
    ctx = get_ctx()
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    if modo == "expandir":
        instrucao = (
            "Expanda o texto deste card com 2-3 linhas adicionais de contexto factual. "
            "Use tom jornalístico acessível ao cidadão. NUNCA copie jargão jurídico. "
            "NUNCA nomes de pessoas — apenas cargos. "
            "Retorne JSON: {\"titulo\": \"...\", \"corpo\": \"texto expandido\"}"
        )
    else:
        instrucao = (
            "Divida o conteúdo deste card em 2 ou 3 cards separados, cada um focando em um aspecto diferente. "
            "Use tom jornalístico acessível ao cidadão. NUNCA copie jargão jurídico. "
            "NUNCA nomes de pessoas — apenas cargos. "
            "Retorne JSON: {\"cards\": [{\"titulo\": \"...\", \"corpo\": \"...\"}, ...]}"
        )

    system_prompt = CAMADA_ETICA_COMUNICADOR + f"\nMunicípio: {ctx.municipio}/{ctx.uf}\n" + instrucao

    try:
        response = client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": json.dumps(card, ensure_ascii=False)}],
        )
        texto = response.content[0].text.strip()
        if texto.startswith("```"):
            texto = texto.split("\n", 1)[-1]
        if texto.endswith("```"):
            texto = texto.rsplit("```", 1)[0]
        resultado = json.loads(texto.strip())
        resultado["ok"] = True
        return jsonify(resultado)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/verificar-atualizacao")
def api_verificar_atualizacao():
    """Verifica se ha versao nova disponivel no GitHub."""
    try:
        info = verificar_atualizacoes()
        return jsonify(info)
    except Exception as e:
        return jsonify({"versao_local": "", "versao_remota": None, "atualizado": True, "online": False, "erro": str(e)})


@app.route("/api/atualizar", methods=["POST"])
def api_atualizar():
    """Faz git pull e retorna resultado. Após sucesso, agenda reinício do servidor."""
    try:
        resultado = atualizar_codigo()
        if resultado["ok"]:
            # Agenda reinício em 2s para dar tempo de responder ao cliente
            def _reiniciar():
                time.sleep(2)
                logging.info("Reiniciando servidor após atualização...")
                os.execv(sys.executable, [sys.executable] + sys.argv)
            threading.Thread(target=_reiniciar, daemon=True).start()
        return jsonify(resultado)
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Erro inesperado: {e}"})


# ====================================================================
# API — DIÁRIO OFICIAL: ÍNDICE TIER 1 + CORREÇÃO
# ====================================================================

DO_INDEX_PATH = DATA_DIR / "do_index.json"
DO_REGRAS_PATH = DATA_DIR / "do_regras_aprendidas.json"

# Prompt para enriquecimento LLM de itens DO (Tier 2)
_DO_ENRICH_PROMPT = """
## CONTEXTO
Você analisa um item específico do Diário Oficial de {municipio}-{uf}.

## TAREFA
Analise este trecho e retorne APENAS um JSON com:
{{
    "titulo": "Título curto e contextualizado (estilo manchete técnica, 8-15 palavras). NÃO repita o número do ato — descreva O QUE ele faz.",
    "descricao": "2-3 frases factuais ricas: o que aconteceu, quem são as partes, valores concretos, objeto, impacto prático. Linguagem direta, informativa, sem juridiquês.",
    "categoria": "ID da categoria (inexigibilidade|desapropriacao|obras|licitacoes|decretos|nomeacoes|disciplinar|meioambiente|financas|ferias)",
    "relevancia": "critica|alta|media|baixa",
    "tipo_ato": "tipo do ato (lei|decreto|portaria|contrato|aditivo|ata_rp|edital|credenciamento|inexigibilidade|dispensa|aviso|resolucao|errata|outro)",
    "alertas": [
        {{
            "nivel": "🔴|🟠|🔵",
            "tipo": "RELEVANTE|MUDANÇA|ATENÇÃO|CONTEXTO",
            "titulo": "Título curto",
            "descricao": "Descrição factual RICA com dados concretos"
        }}
    ],
    "partes_envolvidas": ["nomes/empresas/órgãos"],
    "valores": ["R$ X"],
    "datas_relevantes": ["datas"],
    "numeros_referencia": ["nº contrato, nº decreto, nº processo, CNPJ, etc"]
}}

## EXEMPLOS DE BOM TÍTULO + DESCRIÇÃO:
- titulo: "Transposição orçamentária de R$ 300 mil autorizada"
  descricao: "Lei 1.774/2026 autoriza transposição de R$ 300.000 no FMAS, transferindo recursos do Serviço de Acolhimentos para Serviço de Convivência e Fortalecimento de Vínculos."
- titulo: "Credenciamento TPA define ordem de classificação"
  descricao: "Move Mais classificada em 1º lugar para operar cobrança automática da TPA via TAG/RFID, com Sem Parar em 2º. Credenciamento CHP 001/2026 define empresas autorizadas para a principal receita turística municipal."
- titulo: "Hospital Mario Covas recebe equipamentos de R$ 250 mil"
  descricao: "Contrato 031/2026 com Dräger do Brasil por R$ 250.809 para foco cirúrgico e aparelho de anestesia. Pregão Eletrônico 058A/2025."

## REGRAS:
- O título deve ser INFORMATIVO — dizer o que aconteceu, não repetir "Decreto nº X" ou "Lei nº Y"
- A descrição deve ser RICA — valores, nomes, CNPJs, objetos concretos
- SEMPRE extraia numeros_referencia: nº de contrato, processo SEI, CNPJ, nº de decreto, nº de lei, nº de pregão — mesmo que o trecho seja curto. Esses números são ESSENCIAIS para cruzamento de dados.
- Se o trecho é um extrato/ata sem detalhes, descreva o que ESTÁ no trecho e marque relevância "baixa". Mas AINDA extraia qualquer número de referência visível.
- Se for relatório financeiro (RREO, demonstrativo, balanço): extraia os valores-chave (receita total, despesa total, saldo) e o período. Use relevância "alta".
- NUNCA inclua texto fora do JSON
"""


def _gerar_do_index() -> dict:
    """Gera índice de itens DO a partir dos PDFs, usando extração Tier 1."""
    from extractor import PDFExtractor
    from preprocessor import preprocessar_do

    extractor = PDFExtractor()
    pdfs = sorted(PDF_DIR.glob("diario_ilhabela_ed*.pdf"))
    itens = []

    for pdf_i, pdf in enumerate(pdfs):
        if abort_flag.is_set():
            logger.info("Geração de índice DO cancelada pelo usuário")
            break
        ed_num = pdf.stem.replace("diario_ilhabela_ed", "")
        try:
            r = extractor.extrair_texto(str(pdf))
            texto = r.get("texto_completo", "")
            if len(texto) < 50:
                continue
            pre = preprocessar_do(texto)
            for i, item in enumerate(pre.itens_extraidos):
                d = item.to_dict()
                d["id"] = f"do_{ed_num}_{i}"
                d["_edicao"] = ed_num
                d["_num_paginas"] = r.get("num_paginas", 0)
                itens.append(d)
        except Exception as ex:
            logger.warning(f"Erro ao processar DO {ed_num}: {ex}")

    # Carrega correções manuais anteriores
    correcoes = {}
    if DO_INDEX_PATH.exists():
        try:
            ant = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
            for item_ant in ant.get("itens", []):
                if item_ant.get("_correcao_manual"):
                    correcoes[item_ant["id"]] = item_ant
        except Exception:
            pass

    # Aplica correções manuais
    for item in itens:
        ant = correcoes.get(item["id"])
        if ant and ant.get("_correcao_manual"):
            item["_correcao_manual"] = ant["_correcao_manual"]
            for campo in ("categoria",):
                if ant["_correcao_manual"].get(campo):
                    item[campo] = ant[campo]

    dados = {
        "itens": itens,
        "total": len(itens),
        "atualizado_em": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    DO_INDEX_PATH.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    return dados


def _enriquecer_do_index(callback=None, apenas_edicoes=None):
    """Enriquece itens do índice DO com LLM (Tier 2 automático).

    Percorre itens não analisados, envia cada bloco ao LLM e salva
    progressivamente. Custo: ~R$0,01/item.

    Args:
        callback: função para reportar progresso (ex: emit)
        apenas_edicoes: lista de edições para filtrar (None = todas)
    """
    from config import ANTHROPIC_API_KEY
    if not ANTHROPIC_API_KEY:
        if callback:
            callback(">> Enriquecimento LLM: ANTHROPIC_API_KEY nao configurada", "warn")
        return {"analisados": 0, "erros": 0}

    if not DO_INDEX_PATH.exists():
        return {"analisados": 0, "erros": 0}

    dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
    itens = dados.get("itens", [])

    # Filtrar itens pendentes
    pendentes = [
        it for it in itens
        if not it.get("_analisado_llm")
        and (apenas_edicoes is None or it.get("_edicao") in apenas_edicoes)
    ]

    if not pendentes:
        if callback:
            callback(">> Todos os itens DO ja foram enriquecidos por IA", "ok")
        return {"analisados": 0, "erros": 0}

    if callback:
        callback(f">> Enriquecendo {len(pendentes)} itens DO com IA...")

    from analyzer import DiarioAnalyzer, CAMADA_ETICA
    from extractor import PDFExtractor
    from preprocessor import preprocessar_do
    from cidade_ctx import get_ctx

    ctx = get_ctx()
    analyzer = DiarioAnalyzer(ctx.slug)
    extractor = PDFExtractor()

    system_prompt = CAMADA_ETICA + _DO_ENRICH_PROMPT.format(
        municipio=ctx.municipio, uf=ctx.uf,
    )

    analisados = 0
    erros = 0
    tokens_total = 0

    # Cache de textos extraídos por edição (evita re-extrair PDF para cada item)
    _cache_pre = {}

    for idx_p, item in enumerate(pendentes):
        if abort_flag.is_set():
            break

        item_id = item.get("id", "")
        ed_num = item.get("_edicao", "")

        # Pega texto do bloco (completo se possível)
        texto_bloco = item.get("texto_original_trecho", "")
        if len(texto_bloco) < 200 and ed_num:
            # Extrai texto completo do PDF (com cache por edição)
            if ed_num not in _cache_pre:
                pdf_path = PDF_DIR / f"diario_ilhabela_ed{ed_num}.pdf"
                if pdf_path.exists():
                    try:
                        r = extractor.extrair_texto(str(pdf_path))
                        _cache_pre[ed_num] = preprocessar_do(r.get("texto_completo", ""))
                    except Exception:
                        _cache_pre[ed_num] = None

            pre = _cache_pre.get(ed_num)
            if pre:
                parts = item_id.split("_")
                if len(parts) >= 3:
                    bloco_idx = int(parts[-1])
                    if bloco_idx < len(pre.blocos):
                        texto_bloco = pre.blocos[bloco_idx].texto[:3000]

        if len(texto_bloco) < 30:
            erros += 1
            continue

        try:
            cat_pre = item.get("categoria", "?")
            rel_pre = item.get("relevancia", "?")
            prompt_item = (
                f'Categoria pré-classificada: "{cat_pre}" — corrija se necessário.\n'
                f'Relevância pré-classificada: "{rel_pre}" — refine com base no conteúdo.\n\n'
                f"Analise este trecho do Diário Oficial (Edição {ed_num}):\n\n{texto_bloco}"
            )

            resultado = analyzer._chamar_api(system_prompt, prompt_item, f"DO item {item_id}")

            # Enriquece o item
            # Preserva título original do regex como referência
            if not item.get("_titulo_tier1"):
                item["_titulo_tier1"] = item.get("titulo", "")
            # Título e descrição inteligentes do LLM
            if resultado.get("titulo"):
                item["titulo"] = resultado["titulo"]
            item["descricao"] = resultado.get("descricao", resultado.get("resumo", ""))
            # Compat: resumo = descricao (para código que usa resumo)
            item["resumo"] = item["descricao"]
            if resultado.get("categoria"):
                item["categoria"] = resultado["categoria"]
            if resultado.get("relevancia"):
                item["relevancia"] = resultado["relevancia"]
            if resultado.get("tipo_ato"):
                item["tipo_ato"] = resultado["tipo_ato"]
            item["detalhes"] = {
                "partes_envolvidas": resultado.get("partes_envolvidas", []),
                "valores": resultado.get("valores", []),
                "datas_relevantes": resultado.get("datas_relevantes", []),
                "numeros_referencia": resultado.get("numeros_referencia", []),
            }
            item["_alertas_llm"] = resultado.get("alertas", [])
            item["_analisado_llm"] = True
            item["_tokens_input"] = resultado.get("_tokens_input", 0)
            item["_tokens_output"] = resultado.get("_tokens_output", 0)
            tokens_total += resultado.get("_tokens_input", 0) + resultado.get("_tokens_output", 0)

            analisados += 1

            if callback:
                callback(f">> DO [{analisados}/{len(pendentes)}] {item.get('titulo', '?')[:50]}", "ok")

            # Salva a cada 5 itens (proteção contra crash)
            if analisados % 5 == 0:
                DO_INDEX_PATH.write_text(
                    json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
                )

        except Exception as e:
            erros += 1
            if callback:
                callback(f">> Erro DO item {item_id}: {e}", "warn")

    # Salva final
    dados["atualizado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    DO_INDEX_PATH.write_text(
        json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    if callback:
        callback(
            f">> DO enriquecido: {analisados} itens analisados, {erros} erros, ~{tokens_total} tokens",
            "ok",
        )

    return {"analisados": analisados, "erros": erros, "tokens": tokens_total}


@app.route("/api/do/index", methods=["GET"])
def api_do_index():
    """Retorna índice de itens DO em cache (sem re-extração)."""
    try:
        if DO_INDEX_PATH.exists():
            dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
            return jsonify({"ok": True, **dados, "cache": True})
        return jsonify({"ok": True, "itens": [], "total": 0, "cache": False})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/do/gerar-index", methods=["POST"])
def api_do_gerar_index():
    """Gera/atualiza índice de itens DO a partir dos PDFs (Tier 1, sem LLM)."""
    try:
        dados = _gerar_do_index()
        return jsonify({"ok": True, **dados})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/do/enriquecer", methods=["POST"])
def api_do_enriquecer():
    """Enriquece todos os itens DO pendentes com LLM (Tier 2)."""
    try:
        result = _enriquecer_do_index()
        dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8")) if DO_INDEX_PATH.exists() else {}
        return jsonify({"ok": True, **result, "itens": dados.get("itens", []), "total": dados.get("total", 0)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/do/corrigir-categoria/<item_id>", methods=["POST"])
def api_do_corrigir_categoria(item_id):
    """Corrige a categoria de um item DO."""
    data = flask_request.get_json()
    nova_cat = data.get("categoria", "").strip()

    categorias_validas = (
        "inexigibilidade", "desapropriacao", "obras", "licitacoes",
        "decretos", "nomeacoes", "disciplinar", "meioambiente", "financas", "ferias",
    )
    if nova_cat not in categorias_validas:
        return jsonify({"error": "categoria invalida"}), 400

    try:
        if not DO_INDEX_PATH.exists():
            return jsonify({"error": "indice nao encontrado"}), 404
        dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
        for item in dados["itens"]:
            if item.get("id") == item_id:
                item["categoria"] = nova_cat
                correcao = item.get("_correcao_manual", {})
                correcao["categoria"] = True
                item["_correcao_manual"] = correcao
                DO_INDEX_PATH.write_text(
                    json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                return jsonify({"ok": True, "item": item})
        return jsonify({"error": "item nao encontrado"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/do/regra-aprendida", methods=["POST"])
def api_do_regra_aprendida():
    """Salva regra aprendida para classificação DO (keyword ou contexto)."""
    data = flask_request.get_json()
    tipo = data.get("tipo")
    campo = data.get("campo")
    valor = data.get("valor", "").strip()
    conteudo = data.get("conteudo", "").strip()
    item_id = data.get("item_id", "")
    item_texto = data.get("item_texto", "")

    if tipo not in ("keyword", "contexto") or not campo or not valor or not conteudo:
        return jsonify({"error": "dados incompletos"}), 400

    try:
        regras = {"keywords": [], "contextos": []}
        if DO_REGRAS_PATH.exists():
            regras = json.loads(DO_REGRAS_PATH.read_text(encoding="utf-8"))

        entrada = {
            "campo": campo,
            "valor": valor,
            "conteudo": conteudo,
            "item_id": item_id,
            "item_texto": item_texto[:200],
            "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

        if tipo == "keyword":
            regras.setdefault("keywords", []).append(entrada)
        else:
            entrada["_derivada"] = False
            regras.setdefault("contextos", []).append(entrada)

        DO_REGRAS_PATH.write_text(
            json.dumps(regras, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return jsonify({"ok": True, "tipo": tipo, "total": len(regras.get("keywords", [])) + len(regras.get("contextos", []))})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/do/analisar-item/<item_id>", methods=["POST"])
def api_do_analisar_item(item_id):
    """Analisa um item DO individual com LLM (Modo 1 — direcionado)."""
    try:
        if not DO_INDEX_PATH.exists():
            return jsonify({"error": "indice nao encontrado"}), 404

        dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
        item = None
        for it in dados["itens"]:
            if it.get("id") == item_id:
                item = it
                break
        if not item:
            return jsonify({"error": "item nao encontrado"}), 404

        texto_bloco = item.get("texto_original_trecho", "")
        # Tenta pegar texto completo do PDF se o trecho é curto
        if len(texto_bloco) < 200:
            ed_num = item.get("_edicao", "")
            pdf_path = PDF_DIR / f"diario_ilhabela_ed{ed_num}.pdf"
            if pdf_path.exists():
                from extractor import PDFExtractor
                from preprocessor import preprocessar_do
                ext = PDFExtractor()
                r = ext.extrair_texto(str(pdf_path))
                pre = preprocessar_do(r.get("texto_completo", ""))
                # Encontra o bloco correspondente pelo índice no ID
                parts = item_id.split("_")
                if len(parts) >= 3:
                    bloco_idx = int(parts[-1])
                    if bloco_idx < len(pre.blocos):
                        texto_bloco = pre.blocos[bloco_idx].texto[:3000]

        if len(texto_bloco) < 30:
            return jsonify({"error": "texto insuficiente para analise"}), 400

        from analyzer import DiarioAnalyzer, CAMADA_ETICA
        from cidade_ctx import get_ctx
        ctx = get_ctx()

        analyzer = DiarioAnalyzer(ctx.slug)

        system_prompt = CAMADA_ETICA + _DO_ENRICH_PROMPT.format(
            municipio=ctx.municipio, uf=ctx.uf,
        )

        cat_pre = item.get("categoria", "?")
        rel_pre = item.get("relevancia", "?")
        prompt = (
            f'Categoria pré-classificada: "{cat_pre}" — corrija se necessário.\n'
            f'Relevância pré-classificada: "{rel_pre}" — refine com base no conteúdo.\n\n'
            f"Analise este trecho do Diário Oficial (Edição {item.get('_edicao', '?')}):\n\n{texto_bloco}"
        )

        resultado = analyzer._chamar_api(system_prompt, prompt, f"DO item {item_id}")

        # Enriquece o item no índice
        if not item.get("_titulo_tier1"):
            item["_titulo_tier1"] = item.get("titulo", "")
        if resultado.get("titulo"):
            item["titulo"] = resultado["titulo"]
        item["descricao"] = resultado.get("descricao", resultado.get("resumo", ""))
        item["resumo"] = item["descricao"]
        if resultado.get("categoria"):
            item["categoria"] = resultado["categoria"]
        if resultado.get("relevancia"):
            item["relevancia"] = resultado["relevancia"]
        if resultado.get("tipo_ato"):
            item["tipo_ato"] = resultado["tipo_ato"]
        item["detalhes"] = {
            "partes_envolvidas": resultado.get("partes_envolvidas", []),
            "valores": resultado.get("valores", []),
            "datas_relevantes": resultado.get("datas_relevantes", []),
            "numeros_referencia": resultado.get("numeros_referencia", []),
        }
        item["_alertas_llm"] = resultado.get("alertas", [])
        item["_analisado_llm"] = True
        item["_tokens_input"] = resultado.get("_tokens_input", 0)
        item["_tokens_output"] = resultado.get("_tokens_output", 0)

        # Salva de volta no índice
        DO_INDEX_PATH.write_text(
            json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        return jsonify({
            "ok": True,
            "item": item,
            "tokens_input": resultado.get("_tokens_input", 0),
            "tokens_output": resultado.get("_tokens_output", 0),
        })

    except json.JSONDecodeError as e:
        return jsonify({"error": f"LLM retornou JSON invalido: {e}"}), 500
    except Exception as e:
        logger.error(f"Erro ao analisar item DO {item_id}: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/api/reportar-erro", methods=["POST"])
def api_reportar_erro():
    """Recebe report de erro do usuario."""
    import uuid
    data = flask_request.get_json() or {}
    erro = {
        "id": str(uuid.uuid4())[:8],
        "timestamp": datetime.now().isoformat(),
        "cidade": data.get("cidade", get_ctx().municipio),
        "pagina": data.get("pagina", "?"),
        "elemento": data.get("elemento", ""),
        "descricao": data.get("descricao", ""),
        "info_correta": data.get("info_correta", ""),
        "report_id": data.get("report_id", ""),
        "resolvido": False,
        "resolvido_em": None,
    }
    erros_path = DATA_DIR / "erros_reportados.json"
    erros = []
    if erros_path.exists():
        try:
            erros = json.loads(erros_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    erros.append(erro)
    erros_path.write_text(json.dumps(erros, indent=2, ensure_ascii=False), encoding="utf-8")
    return jsonify({"ok": True, "id": erro["id"]})


@app.route("/api/config-check")
def api_config_check():
    """Verifica se a API key está configurada."""
    import os
    key = os.getenv("ANTHROPIC_API_KEY", "")
    tem_key = bool(key and key != "sua-chave-aqui" and len(key) > 10)
    return jsonify({"api_key": tem_key})

@app.route("/api/status")
def stream_status():
    def gen():
        while True:
            try:
                msg = status_queue.get(timeout=30)
                yield f"data: {msg}\n\n"
            except queue.Empty:
                yield f"data: {json.dumps({'msg':'','level':'ping','stats':{}})}\n\n"
    return Response(gen(), mimetype="text/event-stream")

@app.route("/api/run/<fontes>")
def run(fontes):
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    t = threading.Thread(target=run_pipeline, args=(fontes.split("+"),), daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/teste-inicial")
def teste_inicial():
    """Teste inicial: 1 DO + 1 ata da câmara (últimos 3 dias)."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    t = threading.Thread(
        target=run_pipeline,
        args=(["diario", "camara"],),
        kwargs={"dias": 3, "camara_tipos": ["atas"], "camara_limite": 1, "max_do": 1},
        daemon=True,
    )
    t.start()
    return jsonify({"ok": True})

@app.route("/api/varredura-custom", methods=["POST"])
def varredura_custom():
    """Varredura personalizada com datas e fontes escolhidas."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    data = flask_request.get_json() or {}
    data_ini = data.get("data_ini", "")
    data_fim = data.get("data_fim", "")
    usar_do = data.get("diario", True)
    usar_cam = data.get("camara", True)

    # Calcula dias entre data_ini e hoje (ou data_fim)
    from datetime import date
    try:
        d_ini = date.fromisoformat(data_ini) if data_ini else date.today()
        d_fim = date.fromisoformat(data_fim) if data_fim else date.today()
        dias = (d_fim - d_ini).days + 1
        if dias < 1:
            dias = 7
        if dias > 90:
            dias = 90
    except ValueError:
        dias = 7

    fontes = []
    if usar_do:
        fontes.append("diario")
    if usar_cam:
        fontes.append("camara")
    if not fontes:
        return jsonify({"error": "Selecione ao menos uma fonte"}), 400

    t = threading.Thread(
        target=run_pipeline,
        args=(fontes,),
        kwargs={"dias": dias, "camara_tipos": ["atas"], "camara_limite": 5},
        daemon=True,
    )
    t.start()
    return jsonify({"ok": True, "dias": dias, "fontes": fontes})

@app.route("/api/licitacoes/index", methods=["GET"])
def api_licitacoes_index():
    """Retorna index de licitações em cache (sem scraping)."""
    try:
        from licitacoes_scraper import INDEX_PATH
        if INDEX_PATH.exists():
            dados = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
            editais = dados.get("editais", [])
            return jsonify({
                "ok": True,
                "editais": editais,
                "total": len(editais),
                "atualizado_em": dados.get("atualizado_em", ""),
                "cache": True,
            })
        return jsonify({"ok": True, "editais": [], "total": 0, "cache": False})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/licitacoes/buscar", methods=["POST"])
def api_licitacoes_buscar():
    """Busca editais de licitação (varredura completa do portal)."""
    data = flask_request.get_json() or {}
    data_inicio = data.get("data_inicio", "")
    data_fim = data.get("data_fim", "")

    try:
        from licitacoes_scraper import criar_scraper_licitacoes, INDEX_PATH
        scraper = criar_scraper_licitacoes(callback=emit)

        # Carrega index existente para preservar dados já extraídos (valores, etc)
        editais_anteriores = {}
        if INDEX_PATH.exists():
            try:
                ant = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
                for ed in ant.get("editais", []):
                    editais_anteriores[ed.get("id")] = ed
            except Exception:
                pass

        novos_editais = scraper.listar(data_inicio=data_inicio, data_fim=data_fim)

        # Detalha cada edital novo (docs + contratos da página — sem baixar PDF)
        for i, ed in enumerate(novos_editais):
            novos_editais[i] = scraper.detalhar(ed)
            # Preserva dados já extraídos (valor_estimado, julgamento, etc)
            ant = editais_anteriores.get(ed.get("id"))
            if ant:
                for campo in ("valor_estimado", "valor_fonte", "julgamento", "_sem_valor", "valor_llm"):
                    if ant.get(campo) and not novos_editais[i].get(campo):
                        novos_editais[i][campo] = ant[campo]
                # Preservar tags corrigidos manualmente
                tag_manual = ant.get("_tag_manual", {})
                if tag_manual:
                    novos_editais[i]["_tag_manual"] = tag_manual
                    for campo_tag in ("tipo_objeto", "subtipo_objeto", "setor"):
                        if tag_manual.get(campo_tag):
                            novos_editais[i][campo_tag] = ant[campo_tag]
                # Preservar valor apontado por humano
                if ant.get("valor_fonte") == "humano":
                    for campo_val in ("valor_estimado", "valor_fonte", "valor_llm", "_sem_valor", "_valor_rastreio"):
                        if ant.get(campo_val) is not None:
                            novos_editais[i][campo_val] = ant[campo_val]
            time.sleep(0.3)

        # Mescla: novos sobrescrevem existentes (por ID), existentes fora do período permanecem
        mesclado = dict(editais_anteriores)
        for ed in novos_editais:
            mesclado[ed.get("id")] = ed
        todos = sorted(mesclado.values(), key=lambda e: e.get("data_publicacao", "0000"), reverse=True)

        scraper.salvar_index(todos)

        # Retorna só os do período solicitado para exibição
        exibir = todos
        if data_inicio:
            exibir = [e for e in exibir if e.get("data_publicacao", "9999") >= data_inicio]
        if data_fim:
            exibir = [e for e in exibir if e.get("data_publicacao", "0000") <= data_fim]

        return jsonify({"ok": True, "editais": exibir, "total": len(exibir), "total_index": len(todos)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/licitacoes/detalhes/<edital_id>", methods=["POST"])
def api_licitacoes_detalhes(edital_id):
    """Obter detalhes: baixa PDF do edital e extrai valor estimado."""
    try:
        from licitacoes_scraper import criar_scraper_licitacoes, INDEX_PATH
        import json as _json

        if not INDEX_PATH.exists():
            return jsonify({"error": "Rode uma busca primeiro"}), 400
        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        edital = next((e for e in dados.get("editais", []) if e.get("id") == edital_id), None)
        if not edital:
            return jsonify({"error": f"Edital {edital_id} nao encontrado"}), 404

        scraper = criar_scraper_licitacoes()
        if not edital.get("documentos"):
            edital = scraper.detalhar(edital)
        edital = scraper.obter_detalhes(edital)

        # Marca _sem_valor se regex não encontrou
        if not edital.get("valor_estimado") and not edital.get("valor_contratado"):
            edital["_sem_valor"] = True

        # Atualiza no index
        for i, e in enumerate(dados["editais"]):
            if e.get("id") == edital_id:
                dados["editais"][i] = edital
                break
        INDEX_PATH.write_text(_json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")

        return jsonify({"ok": True, "edital": edital})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/licitacoes/offline/<edital_id>", methods=["POST"])
def api_licitacoes_offline(edital_id):
    """Baixa todos os documentos de um edital para acesso offline."""
    try:
        from licitacoes_scraper import criar_scraper_licitacoes, LICITACOES_DIR, INDEX_PATH
        import json as _json

        # Carrega index
        if not INDEX_PATH.exists():
            return jsonify({"error": "Rode uma busca primeiro"}), 400
        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        edital = next((e for e in dados.get("editais", []) if e.get("id") == edital_id), None)
        if not edital:
            return jsonify({"error": f"Edital {edital_id} nao encontrado no index"}), 404

        scraper = criar_scraper_licitacoes()
        # Detalha se não tem documentos
        if not edital.get("documentos"):
            edital = scraper.detalhar(edital)
        edital = scraper.baixar_edital(edital, offline=True)

        return jsonify({
            "ok": True,
            "arquivos": edital.get("_arquivos_locais", []),
            "pasta": edital.get("_pasta", ""),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/licitacoes/extrair-valor-ia/<edital_id>", methods=["POST"])
def api_licitacoes_extrair_valor_ia(edital_id):
    """Extrai valor estimado via LLM (fallback quando regex falha)."""
    try:
        from licitacoes_scraper import criar_scraper_licitacoes, INDEX_PATH
        import json as _json

        if not INDEX_PATH.exists():
            return jsonify({"error": "Rode uma busca primeiro"}), 400
        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        edital = next((e for e in dados.get("editais", []) if e.get("id") == edital_id), None)
        if not edital:
            return jsonify({"error": f"Edital {edital_id} nao encontrado"}), 404

        scraper = criar_scraper_licitacoes(callback=emit)
        if not edital.get("documentos"):
            edital = scraper.detalhar(edital)
        edital = scraper.extrair_valor_llm(edital)

        # Atualiza no index
        for i, e in enumerate(dados["editais"]):
            if e.get("id") == edital_id:
                dados["editais"][i] = edital
                break
        INDEX_PATH.write_text(_json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")

        return jsonify({"ok": True, "edital": edital})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/licitacoes/corrigir-tag/<edital_id>", methods=["POST"])
def api_corrigir_tag(edital_id):
    """Corrige tag de um edital (tipo_objeto, subtipo_objeto, setor)."""
    data = flask_request.get_json()
    campo = data.get("campo")
    valor = data.get("valor", "").strip()

    campos_validos = ("tipo_objeto", "subtipo_objeto", "setor")
    if campo not in campos_validos or not valor:
        return jsonify({"error": "campo ou valor invalido"}), 400

    try:
        from licitacoes_scraper import INDEX_PATH
        import json as _json
        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        for ed in dados["editais"]:
            if str(ed.get("id")) == str(edital_id):
                ed[campo] = valor
                tag_manual = ed.get("_tag_manual", {})
                tag_manual[campo] = True
                ed["_tag_manual"] = tag_manual
                INDEX_PATH.write_text(
                    _json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                return jsonify({"ok": True, "edital": ed})
        return jsonify({"error": "edital nao encontrado"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/licitacoes/regra-aprendida", methods=["POST"])
def api_regra_aprendida():
    """Salva regra aprendida (keyword ou contexto) a partir de correção humana."""
    data = flask_request.get_json()
    tipo = data.get("tipo")  # "keyword" ou "contexto"
    campo = data.get("campo")
    valor = data.get("valor", "").strip()
    conteudo = data.get("conteudo", "").strip()  # keyword ou explicação de contexto
    edital_id = data.get("edital_id", "")
    edital_texto = data.get("edital_texto", "")

    if tipo not in ("keyword", "contexto") or not campo or not valor or not conteudo:
        return jsonify({"error": "dados incompletos"}), 400

    try:
        from licitacoes_scraper import REGRAS_APRENDIDAS_PATH
        import json as _json

        regras = {"keywords": [], "contextos": []}
        if REGRAS_APRENDIDAS_PATH.exists():
            try:
                regras = _json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass

        entrada = {
            "campo": campo,
            "valor": valor,
            "origem_edital": edital_id,
            "origem_texto": edital_texto[:200],
            "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

        if tipo == "keyword":
            entrada["keyword"] = conteudo.lower()
            # Evita duplicata
            existentes = [r["keyword"] for r in regras.get("keywords", [])]
            if entrada["keyword"] not in existentes:
                regras.setdefault("keywords", []).append(entrada)
        else:
            entrada["explicacao"] = conteudo
            entrada["_derivada"] = False  # flag para ferramenta futura do admin
            regras.setdefault("contextos", []).append(entrada)

        REGRAS_APRENDIDAS_PATH.write_text(
            _json.dumps(regras, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return jsonify({"ok": True, "tipo": tipo, "total_keywords": len(regras.get("keywords", [])), "total_contextos": len(regras.get("contextos", []))})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/licitacoes/apontar-valor/<edital_id>", methods=["POST"])
def api_apontar_valor(edital_id):
    """Registra valor apontado manualmente por humano, com rastreabilidade ao documento fonte."""
    data = flask_request.get_json()
    valor = data.get("valor", "").strip()
    tipo = data.get("tipo", "estimado")  # "estimado" ou "contratado"
    trecho = data.get("trecho", "").strip()
    documentos_fonte = data.get("documentos_fonte", [])  # nomes dos docs de onde veio
    problemas = data.get("problemas", [])  # ex: ["pdf_imagem", "ilegivel"]

    if not valor:
        return jsonify({"error": "valor obrigatorio"}), 400

    try:
        from licitacoes_scraper import INDEX_PATH, REGRAS_APRENDIDAS_PATH
        import json as _json

        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        edital = None
        for ed in dados["editais"]:
            if str(ed.get("id")) == str(edital_id):
                if tipo == "contratado":
                    ed["valor_contratado"] = valor
                else:
                    ed["valor_estimado"] = valor
                ed["valor_fonte"] = "humano"
                ed["valor_llm"] = False
                ed["_sem_valor"] = False
                ed["_valor_rastreio"] = {
                    "trecho": trecho[:500] if trecho else "",
                    "documentos_fonte": documentos_fonte,
                    "tipo": tipo,
                    "problemas": problemas,
                    "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
                edital = ed
                break

        if not edital:
            return jsonify({"error": "edital nao encontrado"}), 404

        INDEX_PATH.write_text(
            _json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        # Salvar padrão de extração como regra aprendida (se tiver trecho)
        if trecho:
            regras = {"keywords": [], "contextos": []}
            if REGRAS_APRENDIDAS_PATH.exists():
                try:
                    regras = _json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    pass

            regras.setdefault("padroes_valor", []).append({
                "trecho": trecho[:500],
                "valor_encontrado": valor,
                "documentos_fonte": documentos_fonte,
                "origem_edital": edital_id,
                "origem_texto": (edital.get("titulo", "") + " " + edital.get("descricao", ""))[:200],
                "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
            })
            REGRAS_APRENDIDAS_PATH.write_text(
                _json.dumps(regras, indent=2, ensure_ascii=False), encoding="utf-8"
            )

        return jsonify({"ok": True, "edital": edital})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/licitacoes/reclassificar-valor/<edital_id>", methods=["POST"])
def api_reclassificar_valor(edital_id):
    """Reclassifica valor de estimado→contratado ou vice-versa."""
    data = flask_request.get_json()
    de = data.get("de")  # "estimado" ou "contratado"
    para = data.get("para")

    if de not in ("estimado", "contratado") or para not in ("estimado", "contratado") or de == para:
        return jsonify({"error": "parametros invalidos"}), 400

    try:
        from licitacoes_scraper import INDEX_PATH
        import json as _json

        dados = _json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        for ed in dados["editais"]:
            if str(ed.get("id")) == str(edital_id):
                campo_de = "valor_estimado" if de == "estimado" else "valor_contratado"
                campo_para = "valor_estimado" if para == "estimado" else "valor_contratado"
                valor = ed.get(campo_de, "")
                if valor:
                    ed[campo_para] = valor
                    ed[campo_de] = ""
                    ed["valor_fonte"] = "humano"
                    ed["_reclassificado"] = {
                        "de": de, "para": para,
                        "data": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    }
                INDEX_PATH.write_text(
                    _json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                return jsonify({"ok": True})

        return jsonify({"error": "edital nao encontrado"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/publicar")
def api_publicar():
    """Publica reports locais na branch dados do GitHub."""
    global is_running
    if is_running:
        return jsonify({"error": "Pipeline em execucao, aguarde"}), 409
    slug = get_ctx().slug
    def _run():
        global is_running
        is_running = True
        try:
            emit(f">> Publicando reports de {slug}...", "start")
            resultado = publicar_reports(slug, callback=emit)
            if resultado["erro"]:
                emit(f">> Erro: {resultado['erro']}", "error")
            emit("P.O.V.O. concluido.", "done")
        except Exception as e:
            emit(f">> Erro: {e}", "error")
        finally:
            is_running = False
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/conselhos/<sigla>/analisar", methods=["POST"])
def analisar_conselho(sigla):
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    sigla = sigla.upper()
    def _run():
        global is_running
        is_running = True
        try:
            emit(f"=== CONSELHO {sigla}: ultimas 3 ATAs ===", "start")
            from conselhos_scraper import ConselhosScraper
            scraper_con = ConselhosScraper()
            emit(f">> Coletando documentos do portal ({sigla})...")
            todos_docs = scraper_con.coletar_portal()
            docs_sigla = [d for d in todos_docs if d.get("conselho_sigla") == sigla and d.get("tipo", "").upper() in ("ATA", "")]
            if not docs_sigla:
                docs_sigla = [d for d in todos_docs if d.get("conselho_sigla") == sigla]
            docs_sigla.sort(key=lambda x: x.get("data", ""), reverse=True)
            docs_sigla = docs_sigla[:3]
            if not docs_sigla:
                emit(f">> Nenhum documento encontrado para {sigla}", "warn")
                emit("", "done")
                return
            emit(f">> {len(docs_sigla)} documento(s) encontrado(s)")
            baixados = scraper_con.baixar_pdfs(docs_sigla, limite=3)
            if not baixados:
                emit(f">> Nenhum PDF baixado para {sigla}", "warn")
                emit("", "done")
                return
            emit(f">> {len(baixados)} PDF(s) baixado(s)", "ok")
            from extractor import PDFExtractor
            from analyzer import DiarioAnalyzer
            from reporter import ReportGenerator
            extractor = PDFExtractor()
            _slug = get_ctx().slug
            analyzer = DiarioAnalyzer(_slug)
            reporter = ReportGenerator(_slug)
            if not hasattr(reporter, "salvar_relatorio_conselhos"):
                _patch_reporter_conselhos()
            for i, doc in enumerate(baixados):
                if abort_flag.is_set():
                    break
                pdf_path = doc.get("pdf_path")
                if not pdf_path:
                    continue
                try:
                    emit(f">> [{i+1}/{len(baixados)}] Extraindo {doc.get('titulo','')[:50]}...")
                    result = extractor.extrair_texto(pdf_path)
                    texto = result["texto_completo"]
                    if len(texto.strip()) < 50:
                        emit(f">> Texto muito curto, pulando", "warn")
                        continue
                    emit(f">> [{i+1}/{len(baixados)}] Analisando...")
                    analise = analyzer.analisar_conselhos(texto=texto, titulo=doc.get("titulo", ""), data=doc.get("data", ""), conselho_sigla=sigla, conselho_nome=doc.get("conselho_nome", ""), tipo_doc=doc.get("tipo", "ATA"))
                    n_del = len(analise.get("deliberacoes", []))
                    n_al = len(analise.get("alertas", []))
                    emit(f">> {sigla}: {n_del} deliberacoes, {n_al} alertas", "ok")
                    titulo_slug = doc.get("titulo", "doc")[:40]
                    titulo_slug = "".join(c if c.isalnum() or c in " _-" else "_" for c in titulo_slug).strip()[:30]
                    nome = f"con_{sigla}_{sigla}_{doc.get('data','')}_{titulo_slug}_{datetime.now().strftime('%Y-%m-%d')}"
                    analise["_fonte"] = "conselhos"
                    reporter.salvar_relatorio_conselhos([analise], nome=nome)
                    json_path = REPORTS_DIR / f"{nome}_dados.json"
                    a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                    a_copy["fonte"] = "conselhos"
                    a_copy["url_original"] = doc.get("url", "")
                    a_copy["relatorio"] = f"{nome}.md"
                    a_copy["cidade"] = _slug
                    a_copy["conselho_sigla"] = sigla
                    a_copy["conselho_nome"] = doc.get("conselho_nome", "")
                    a_copy["titulo_original"] = doc.get("titulo", "")
                    json_path.write_text(json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8")
                    run_stats["docs_done"] += 1
                except Exception as e:
                    emit(f">> Erro {sigla}: {e}", "error")
            emit(f">> {sigla}: pipeline concluido", "ok")
            emit("P.O.V.O. concluido.", "done")
        except Exception as e:
            emit(f">> Erro: {e}", "error")
            emit("", "done")
        finally:
            is_running = False
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/teste")
def teste():
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    def run_test():
        emit("=== MODO TESTE ===", "start")
        emit(">> Limpando dados anteriores...")
        for f in PDF_DIR.glob("*.pdf"):
            f.unlink()
        cam_dir = PDF_DIR / "camara"
        if cam_dir.exists():
            for f in cam_dir.glob("*.pdf"):
                f.unlink()
        for f in REPORTS_DIR.glob("*"):
            f.unlink()
        hist = DATA_DIR / "camara_historico.json"
        if hist.exists():
            hist.unlink()
        emit(">> Dados limpos.", "ok")
        run_pipeline(["diario", "camara"], dias=3, camara_tipos=["atas"], camara_limite=1)
    t = threading.Thread(target=run_test, daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/xabu")
def xabu():
    global is_running
    abort_flag.set()
    is_running = False
    emit(">>> XABU ACIONADO — cancelando operacao", "abort")
    return jsonify({"ok": True})

@app.route("/api/paginas-amarelas")
def api_paginas_amarelas():
    pa_path = DATA_DIR / "paginas_amarelas.json"
    if pa_path.exists():
        return jsonify(json.loads(pa_path.read_text(encoding="utf-8")))
    return jsonify({"erro": "Dados não coletados ainda. Rode o scraper."}), 404

@app.route("/api/paginas-amarelas/atualizar")
def api_paginas_amarelas_atualizar():
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    def _run():
        global is_running
        is_running = True
        try:
            emit(">> Coletando Paginas Amarelas...", "start")
            from paginas_amarelas import compilar_paginas_amarelas
            dados = compilar_paginas_amarelas(usar_playwright=True)
            n_sec = len(dados.get("executivo", {}).get("secretarias", []))
            n_ver = len(dados.get("camara", {}).get("vereadores", []))
            emit(f">> Paginas Amarelas: {n_sec} secretarias, {n_ver} vereadores", "ok")
            emit("Paginas Amarelas atualizadas.", "done")
        except Exception as e:
            emit(f">> Erro Paginas Amarelas: {e}", "error")
        finally:
            is_running = False
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/local")
def run_local():
    """Re-analisa PDFs já em disco — sem fetch externo."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    t = threading.Thread(target=_run_pipeline_local, daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/reanalisar/<json_nome>")
def reanalisar(json_nome):
    """Re-analisa um documento individual a partir do JSON existente."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    json_path = REPORTS_DIR / json_nome
    if not json_path.exists():
        return jsonify({"error": "JSON nao encontrado"}), 404
    try:
        dados = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return jsonify({"error": "Erro ao ler JSON"}), 500
    fonte = dados.get("fonte", "")
    edicao = dados.get("edicao", "")
    data_doc = dados.get("data", "")
    titulo = dados.get("titulo_original", "")
    # Encontra o PDF correspondente
    pdf_path = None
    if fonte == "diario_oficial" and edicao:
        # Procura do_{edicao}_*.pdf
        matches = list(PDF_DIR.glob(f"do_{edicao}_*.pdf"))
        if not matches:
            matches = list(PDF_DIR.glob(f"diario*{edicao}*.pdf"))
        if matches:
            pdf_path = matches[0]
    elif fonte == "conselhos":
        import re
        stem = json_nome.replace("_dados.json", "")
        m = re.match(r"con_\w+_\w+_(.+)_\d{4}-\d{2}-\d{2}$", stem)
        if m:
            pdf_fragment = m.group(1)
            matches = list((PDF_DIR / "conselhos").glob(f"*{pdf_fragment}*"))
            if matches:
                pdf_path = matches[0]
        if not pdf_path:
            sigla = dados.get("conselho_sigla", "")
            data_doc_short = (data_doc or "")[:10]
            if sigla:
                matches = list((PDF_DIR / "conselhos").glob(f"{sigla}_*{data_doc_short}*.pdf"))
                if matches:
                    pdf_path = matches[0]
    elif fonte.startswith("camara"):
        relatorio = dados.get("relatorio", "")
        # Deriva o stem do PDF a partir do nome do relatório
        # cam_atas_{stem}_{data}_dados.json → stem é o nome do PDF
        stem = json_nome.replace("_dados.json", "")
        # Remove prefixo cam_atas_ e sufixo _YYYY-MM-DD
        import re
        m = re.match(r"cam_atas_(.+)_\d{4}-\d{2}-\d{2}$", stem)
        if m:
            pdf_stem = m.group(1)
            matches = list((PDF_DIR / "camara").glob(f"{pdf_stem}.pdf"))
            if matches:
                pdf_path = matches[0]
    if not pdf_path or not pdf_path.exists():
        return jsonify({"error": f"PDF nao encontrado para {json_nome}"}), 404
    def _run():
        global is_running
        abort_flag.clear()
        is_running = True
        reset_stats()
        try:
            emit(f"=== RE-ANALISE: {pdf_path.name} ===", "start")
            from extractor import PDFExtractor
            from analyzer import DiarioAnalyzer
            from reporter import ReportGenerator
            extractor = PDFExtractor()
            analyzer  = DiarioAnalyzer(get_ctx().slug)
            reporter  = ReportGenerator(get_ctx().slug)
            result = extractor.extrair_texto(pdf_path)
            texto  = result["texto_completo"]
            if len(texto.strip()) < 50:
                emit(f">> Texto muito curto, abortando", "warn")
                return
            run_stats["docs_total"] = 1
            if fonte == "diario_oficial":
                analise = analyzer.analisar(texto=texto, edicao=edicao, data=data_doc)
                analise["_fonte"] = "diario_oficial"
                nome = json_nome.replace("_dados.json", "")
                reporter.salvar_relatorio([analise], nome=nome)
                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                a_copy["fonte"] = "diario_oficial"
                a_copy["url_original"] = dados.get("url_original", "")
                a_copy["relatorio"]    = f"{nome}.md"
                a_copy["cidade"] = get_ctx().slug
                a_copy["edicao"] = edicao
                a_copy["data"]   = data_doc
            elif fonte == "conselhos":
                sigla = dados.get("conselho_sigla", "")
                conselho_nome = dados.get("conselho_nome", "")
                tipo_doc = dados.get("tipo", "ATA")
                analise = analyzer.analisar_conselhos(texto=texto, titulo=titulo or pdf_path.stem, data=data_doc or datetime.now().strftime("%Y-%m-%d"), conselho_sigla=sigla, conselho_nome=conselho_nome, tipo_doc=tipo_doc)
                analise["_fonte"] = "conselhos"
                if not hasattr(reporter, "salvar_relatorio_conselhos"):
                    _patch_reporter_conselhos()
                nome = json_nome.replace("_dados.json", "")
                reporter.salvar_relatorio_conselhos([analise], nome=nome)
                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                a_copy["fonte"] = "conselhos"
                a_copy["url_original"] = dados.get("url_original", "")
                a_copy["relatorio"] = f"{nome}.md"
                a_copy["cidade"] = get_ctx().slug
                a_copy["conselho_sigla"] = sigla
                a_copy["conselho_nome"] = conselho_nome
                a_copy["titulo_original"] = titulo
            else:
                analise = analyzer.analisar_camara(
                    texto=texto, titulo=titulo or pdf_path.stem,
                    data=data_doc or datetime.now().strftime("%Y-%m-%d"),
                    tipo="atas",
                )
                analise["_fonte"] = fonte
                nome = json_nome.replace("_dados.json", "")
                if not hasattr(reporter, "salvar_relatorio_camara"):
                    _patch_reporter()
                reporter.salvar_relatorio_camara([analise], nome=nome)
                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                a_copy["fonte"]          = fonte
                a_copy["url_original"]   = dados.get("url_original", "")
                a_copy["relatorio"]      = f"{nome}.md"
                a_copy["cidade"] = get_ctx().slug
                a_copy["titulo_original"] = analise.get("_titulo", titulo)
            run_stats["tokens_in"]  += analise.get("_tokens_input", 0)
            run_stats["tokens_out"] += analise.get("_tokens_output", 0)
            json_path.write_text(json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8")
            run_stats["docs_done"] = 1
            emit(f">> Re-analise concluida: {nome}", "ok")
            emit("P.O.V.O. concluido.", "done")
        except Exception as e:
            emit(f">> Erro: {e}", "error")
        finally:
            is_running = False
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/base-legal")
def base_legal_lista():
    base_dir = PDF_DIR / "base_legal"
    docs = []
    if base_dir.exists():
        for f in sorted(base_dir.glob("*.pdf")):
            titulo = f.stem.replace("_", " ").replace("-", " ").title()
            docs.append({
                "nome": f.name,
                "titulo": titulo,
                "tamanho": f"{f.stat().st_size / 1024:.0f} KB",
            })
    return jsonify({"docs": docs})


@app.route("/api/base-legal/ver/<nome>")
def ver_base_legal(nome):
    from flask import send_file
    pdf_path = PDF_DIR / "base_legal" / nome
    if not pdf_path.exists() or pdf_path.suffix != ".pdf":
        return "Nao encontrado", 404
    return send_file(pdf_path, mimetype="application/pdf")


@app.route("/api/local-zerar")
def run_local_zerar():
    """Re-analisa PDFs locais zerando relatórios existentes."""
    global is_running
    if is_running:
        return jsonify({"error": "Ja em execucao"}), 409
    t = threading.Thread(target=lambda: _run_pipeline_local(zerar=True), daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/report/<nome>")
def get_report(nome):
    """Serve relatório na estética P.O.V.O."""
    return _render_report(nome)


@app.route("/api/detalhar/<json_nome>")
def detalhar(json_nome):
    """Análise extra de pontos de atenção via IA."""
    return _render_detalhar(json_nome)

@app.route("/api/dados")
def dados_resumo():
    dados = {
        "alertas": [], "relatorios": [], "stats_do": {},
        "agenda": [],
        "stats_camara": {"sessoes": 0, "total_req": 0, "req_fisc": 0,
                         "req_obra": 0, "req_hom": 0, "vereadores": {},
                         "proposicoes": {}},
        "stats_conselhos": {"conselhos": {}, "total_docs": 0,
                            "total_deliberacoes": 0, "deliberacoes_com_fundo": 0,
                            "conflitos_normativos": 0,
                            "processos_eleitorais": 0,
                            "divergencias": 0},
        "n_relatorios": 0,
    }
    cidade_ativa = get_ctx().slug
    cat_counts = {}
    sc = dados["stats_camara"]
    sc["proposicoes"] = {}
    scon = dados["stats_conselhos"]
    hoje = datetime.now().strftime("%Y-%m-%d")

    for f in sorted(REPORTS_DIR.glob("*_dados.json"), reverse=True)[:50]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            report_cidade = d.get("cidade", "ilhabela")
            if report_cidade != cidade_ativa:
                continue
            fonte = d.get("fonte", "")
            url_orig = d.get("url_original", "")
            relatorio = d.get("relatorio", "")
            label = _label_fonte(d)

            dados["relatorios"].append({
                "nome": relatorio, "fonte": fonte,
                "url_original": url_orig, "data": f.name[:20], "label": label,
            })
            dados["n_relatorios"] += 1

            for al in d.get("alertas", []):
                if isinstance(al, dict):
                    al["_url_original"] = url_orig
                    al["_relatorio"] = relatorio
                    al["_fonte"] = fonte
                    al["_label"] = label
                    dados["alertas"].append(al)
                    # Extrai APENAS eventos agendáveis (convocações, audiências, reuniões de conselho)
                    titulo_al = (al.get("titulo", "") + " " + al.get("descricao", "")).lower()
                    palavras_evento = ["audiência pública", "audiencia publica",
                                       "convocação para", "convocacao para",
                                       "reunião de conselho", "reuniao de conselho",
                                       "reunião do conselho", "reuniao do conselho",
                                       "eleição de conselho", "eleicao de conselho",
                                       "edital de convocação", "edital de convocacao"]
                    if any(p in titulo_al for p in palavras_evento):
                        dados_al = al.get("dados", {})
                        ev_data = str(dados_al.get("data", ""))[:10]
                        # Só entra na agenda se tiver data futura
                        if ev_data and ev_data >= hoje:
                            dados["agenda"].append({
                                "titulo": al.get("titulo", ""),
                                "desc": al.get("descricao", ""),
                                "data": ev_data,
                                "fonte": label,
                                "url": url_orig,
                                "tipo": "alerta",
                            })

            # Audiências públicas da Câmara
            for aud in d.get("audiencias_publicas", []):
                dados["agenda"].append({
                    "titulo": f"Audiência Pública: {aud.get('tema', '?')}",
                    "desc": f"{'Obrigatória' if aud.get('obrigatoria') else 'Facultativa'}",
                    "data": aud.get("data", ""),
                    "fonte": label,
                    "url": url_orig,
                    "tipo": "audiencia",
                })

            if fonte == "diario_oficial":
                for cat, n in d.get("estatisticas", {}).get("por_categoria", {}).items():
                    cat_counts[cat] = cat_counts.get(cat, 0) + n

            if fonte.startswith("camara"):
                sc["sessoes"] += 1
                fisc = d.get("indice_fiscalizacao", {})
                sc["total_req"] += fisc.get("total_requerimentos", 0)
                sc["req_fisc"]  += fisc.get("requerimentos_fiscalizacao", 0)
                sc["req_obra"]  += fisc.get("requerimentos_obra", 0)
                sc["req_hom"]   += fisc.get("requerimentos_homenagem", 0)
                # Tipos de proposições
                tp = d.get("tipos_proposicoes", {})
                for k, v in tp.items():
                    sc["proposicoes"][k] = sc["proposicoes"].get(k, 0) + (v or 0)
                for p in d.get("perfil_vereadores", []):
                    nome = p.get("nome", "?")
                    if nome not in sc["vereadores"]:
                        sc["vereadores"][nome] = {"pls": 0, "ind": 0, "req": 0, "fisc": 0}
                    v = sc["vereadores"][nome]
                    v["pls"]  += p.get("pls_apresentados", 0)
                    v["ind"]  += p.get("indicacoes", 0)
                    v["req"]  += p.get("requerimentos", 0)
                    v["fisc"] += p.get("requerimentos_fiscalizacao", 0)

            if fonte == "conselhos":
                scon["total_docs"] += 1
                sigla = d.get("conselho_sigla", "?")
                cnome = d.get("conselho_nome", "")
                if sigla not in scon["conselhos"]:
                    scon["conselhos"][sigla] = {
                        "nome": cnome, "docs": 0, "deliberacoes": 0,
                        "divergencias": 0, "fundos": 0, "conflitos": 0,
                        "proc_eleitorais": 0, "ultimo_doc": "",
                        "lista_docs": [],
                    }
                c = scon["conselhos"][sigla]
                c["docs"] += 1
                data_doc = d.get("data_documento", d.get("data", ""))
                if data_doc > c["ultimo_doc"]:
                    c["ultimo_doc"] = data_doc
                est = d.get("estatisticas", {})
                n_delib = est.get("total_deliberacoes", 0)
                n_fundo = est.get("deliberacoes_com_fundo", 0)
                n_div = est.get("discussoes_com_divergencia", 0)
                n_conf = est.get("deliberacoes_conflito_normativo", 0)
                n_eleit = est.get("total_processos_eleitorais", 0)
                c["deliberacoes"] += n_delib
                c["divergencias"] += n_div
                c["fundos"] += n_fundo
                c["conflitos"] += n_conf
                c["proc_eleitorais"] += n_eleit
                scon["total_deliberacoes"] += n_delib
                scon["deliberacoes_com_fundo"] += n_fundo
                scon["conflitos_normativos"] += n_conf
                scon["processos_eleitorais"] += n_eleit
                scon["divergencias"] += n_div
                # Adiciona doc à lista do conselho
                titulo_orig = d.get("titulo_original", d.get("resumo_geral", "")[:60])
                tipo_doc = d.get("tipo_documento", "")
                c["lista_docs"].append({
                    "titulo": titulo_orig,
                    "tipo": tipo_doc,
                    "data": data_doc,
                    "url": d.get("url_original", ""),
                    "relatorio": d.get("relatorio", ""),
                })

        except Exception:
            pass

    dados["stats_do"] = cat_counts

    # Conselhos prioritários: garante que todos apareçam + alerta de ATA faltante
    _PRIO = {"CMMA", "CONFIRO", "CMPDSAI", "COMTUR", "CMH", "COMPCI", "COMUS"}
    _PRIO_NOMES = {
        "CMMA": "Meio Ambiente", "CONFIRO": "Royalties (CONFIRO)",
        "CMPDSAI": "Plano Diretor", "COMTUR": "Turismo",
        "CMH": "Habitação", "COMPCI": "Políticas Culturais",
        "COMUS": "Saúde (COMUS)",
    }
    try:
        _con_meta = DATA_DIR / "conselhos_docs.json"
        _ultimos = {}
        if _con_meta.exists():
            _con_docs = json.loads(_con_meta.read_text(encoding="utf-8"))
            for cd in _con_docs:
                s = cd.get("conselho_sigla", "")
                dt = cd.get("data", "")
                if s and dt > _ultimos.get(s, ""):
                    _ultimos[s] = dt
        for s, info in scon["conselhos"].items():
            if info["ultimo_doc"] > _ultimos.get(s, ""):
                _ultimos[s] = info["ultimo_doc"]
        # Garante que todos os prioritários apareçam na seção
        for s in _PRIO:
            if s not in scon["conselhos"]:
                scon["conselhos"][s] = {
                    "nome": _PRIO_NOMES.get(s, s), "docs": 0, "deliberacoes": 0,
                    "divergencias": 0, "fundos": 0, "conflitos": 0,
                    "proc_eleitorais": 0, "ultimo_doc": _ultimos.get(s, ""),
                    "lista_docs": [],
                }
            elif not scon["conselhos"][s]["ultimo_doc"] and s in _ultimos:
                scon["conselhos"][s]["ultimo_doc"] = _ultimos[s]
        # Alerta de ATA faltante (sem doc em 2026)
        for s in _PRIO:
            ultimo = _ultimos.get(s, "")
            if not ultimo or ultimo < "2026-01-01":
                cnome = scon["conselhos"].get(s, {}).get("nome", _PRIO_NOMES.get(s, s))
                if ultimo:
                    desc = (
                        f"{cnome} ({s}) — nenhuma ATA encontrada em 2026. "
                        f"Último documento: {_fmt_data(ultimo)}."
                    )
                else:
                    desc = f"{cnome} ({s}) — nenhuma ATA encontrada no portal de arquivos."
                dados["alertas"].append({
                    "nivel": "🟠",
                    "tipo": "AUSÊNCIA",
                    "titulo": f"ATA faltante: {s}",
                    "descricao": desc,
                    "dados": {"data": ultimo, "partes": [s]},
                    "_fonte": "conselhos",
                    "_label": f"Conselho {s}",
                })
    except Exception:
        pass

    ordem = {"\U0001f534": 0, "\U0001f7e0": 1, "\U0001f535": 2}
    dados["alertas"].sort(key=lambda x: ordem.get(x.get("nivel", "\U0001f7e0"), 1))
    # Deduplica agenda, filtra eventos passados, ordena por data
    seen = set()
    agenda_dedup = []
    for ev in dados["agenda"]:
        key = ev["titulo"][:60]
        if key in seen:
            continue
        seen.add(key)
        # Filtra: só eventos de hoje em diante (ou sem data definida)
        ev_data = str(ev.get("data", ""))[:10]
        if ev_data and ev_data < hoje:
            continue
        agenda_dedup.append(ev)
    dados["agenda"] = sorted(agenda_dedup, key=lambda x: x.get("data", "9999"), reverse=False)[:15]
    return jsonify(dados)


ETICA_MODAL_HTML = """
<div id="modal-etica-page" style="display:none;position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.85);z-index:200;align-items:flex-start;justify-content:center;padding:20px;overflow-y:auto">
<div style="background:#080c12;border:1px solid #3d9a6e;max-width:680px;width:100%;font-family:JetBrains Mono,monospace;margin:auto">
<div style="background:#131920;padding:10px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730">
<span style="color:#e2b340;font-size:12px;letter-spacing:1px">[ MANUAL — P.O.V.O. ]</span>
<button onclick="document.getElementById(&quot;modal-etica-page&quot;).style.display=&quot;none&quot;" style="background:none;border:1px solid #5f6b7a;color:#5f6b7a;font-size:11px;cursor:pointer;padding:2px 8px">fechar</button>
</div>
<div style="padding:16px;max-height:75vh;overflow-y:auto;font-size:12px;line-height:1.8;color:#9aa0a8">
<div style="color:#e24b4a;margin-bottom:8px;font-size:12px">&#9888; LIMITACOES &mdash; leia antes de usar qualquer dado</div>
Este material e gerado por inteligencia artificial a partir de documentos publicos oficiais.<br><br>
&bull; A IA pode cometer erros de extracao, classificacao ou interpretacao<br>
&bull; PDFs escaneados podem nao ter texto extraido corretamente<br>
&bull; <b>Nao constitui parecer juridico, tecnico ou contabil</b><br>
&bull; Nao substitui consulta a profissionais qualificados<br>
&bull; Sempre consulte o documento original antes de qualquer uso formal<br><br>
<div style="color:#e2b340;font-size:11px;margin-bottom:4px">PRINCIPIO CENTRAL</div>
O P.O.V.O. nao investiga, nao acusa, nao opina. Organiza as informacoes de forma que falem por si mesmas.
Dados acima de retorica. Codigo etico v1.2 | AGPL-3.0 | {{ municipio }}, {{ uf }}
</div></div></div>
<script>
function abrirEtica(){document.getElementById("modal-etica-page").style.display="flex";}
document.addEventListener("DOMContentLoaded",function(){
  var m=document.getElementById("modal-etica-page");
  if(m)m.addEventListener("click",function(e){if(e.target===this)this.style.display="none";});
});
</script>"""


REPORT_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{background:#080c12;font-family:'JetBrains Mono',monospace;color:#c2c8d0;font-size:13px;line-height:1.7;padding:0}
.top-bar{background:#131920;padding:10px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730;position:sticky;top:0;z-index:10}
.container{max-width:850px;margin:0 auto;padding:20px}
.dim{color:#5f6b7a}.grn{color:#3d9a6e}.red{color:#e24b4a}.amb{color:#e2b340}.blu{color:#5b9bd5}
.sec-h{color:#e2b340;margin-bottom:8px;font-size:13px;letter-spacing:1px}
.btn-link{display:inline-block;background:#131920;padding:8px 16px;font-family:inherit;font-size:13px;text-decoration:none;margin:8px 4px 8px 0;border-radius:0}
.btn-grn{color:#3d9a6e;border:1px solid #2d5a3e}
.btn-amb{color:#e2b340;border:1px solid #5a4a1e}
.btn-print{color:#9b8ce8;border:1px solid #4a3d8f;cursor:pointer;background:#131920;font-family:'JetBrains Mono',monospace;font-size:13px}
.btn-print:hover{background:#1a1630}
.report-body{white-space:pre-wrap;line-height:1.8;margin:16px 0;padding:16px;border:1px solid #1e2730;background:#0a0e14}
.item-card{margin:8px 0;padding:10px;border:1px solid #1e2730}
@media print{
  .top-bar,.no-print{display:none !important}
  body{background:#fff;color:#000;font-size:11px}
  .report-body{background:#fff;border:none;color:#000;white-space:pre-wrap}
  .container{max-width:100%;padding:0}
  .sec-h{color:#000}
  .dim{color:#555}.grn{color:#1a6b3c}.red{color:#b00}.amb{color:#7a5700}.blu{color:#1a4a8a}
  .item-card{border:1px solid #ccc}
  a{color:inherit;text-decoration:none}
}
"""

DISCLAIMER_REPORT = (
    '<div style="border:1px solid #5a1e1e;padding:12px;margin:20px 0;'
    'font-size:11px;color:#7a8290;line-height:1.6">'
    '<span style="color:#e24b4a;font-size:12px">AVISO IMPORTANTE</span><br>'
    'Este material foi gerado automaticamente a partir de documentos publicos '
    'oficiais e tem finalidade exclusivamente informativa. '
    'NAO utilize como base para decisoes sem consulta ao documento original '
    'e a profissionais qualificados. '
    '<span style="color:#5f6b7a">Codigo etico v1.2 | P.O.V.O.</span></div>'
)

DISCLAIMER_DETALHAR = (
    '<div style="border:2px solid #8b0000;padding:14px;margin:20px 0;'
    'font-size:12px;color:#c2c8d0;line-height:1.7;background:#1a0a0a">'
    '<span style="color:#ff2020;font-size:13px;font-weight:500">'
    'AVISO LEGAL IMPORTANTE</span><br><br>'
    'A analise abaixo foi gerada INTEIRAMENTE por inteligencia artificial '
    'e representa uma <span style="color:#ff2020">OPINIAO AUTOMATIZADA</span>. '
    'Esta analise:<br>'
    '- NAO constitui parecer juridico, tecnico ou profissional<br>'
    '- PODE conter erros, omissoes e interpretacoes equivocadas<br>'
    '- NAO substitui consulta a advogados, contadores, engenheiros<br>'
    '- NAO deve ser base unica para decisoes de qualquer natureza<br>'
    '- SERVE exclusivamente como ponto de partida para investigacao humana<br><br>'
    '<span style="color:#e2b340">Sempre consulte o documento original e '
    'profissionais qualificados.</span><br>'
    '<span style="color:#5f6b7a">Codigo etico v1.2 | P.O.V.O.</span></div>'
)


def _render_report(nome):
    md_path = REPORTS_DIR / nome
    json_name = nome.replace(".md", "_dados.json")
    json_path = REPORTS_DIR / json_name

    if not md_path.exists() or md_path.suffix != ".md":
        return "Relatorio nao encontrado", 404

    content = md_path.read_text(encoding="utf-8")
    dados = {}
    if json_path.exists():
        try:
            dados = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    url_original = dados.get("url_original", "")
    fonte = dados.get("fonte", "")
    fonte_label = "Diario Oficial" if fonte == "diario_oficial" else "Camara Municipal"
    doc_label = _label_fonte(dados)

    # Stats
    n_itens = dados.get("estatisticas", {}).get("total_itens", 0)
    n_alertas = len([a for a in dados.get("alertas", []) if isinstance(a, dict)])

    stats_boxes = ""
    if fonte == "diario_oficial":
        cats = dados.get("estatisticas", {}).get("por_categoria", {})
        colors = {"inexigibilidade": "red", "desapropriacao": "red", "obras": "amb", "disciplinar": "amb"}
        boxes = []
        for cat, n in cats.items():
            if n > 0:
                c = colors.get(cat, "")
                label = cat.replace("_", " ").title()
                boxes.append(f'<div style="background:#131920;padding:6px 12px;border:1px solid #1e2730;text-align:center"><div class="dim" style="font-size:11px">{label}</div><div class="{c}" style="font-size:16px">{n}</div></div>')
        if boxes:
            stats_boxes = '<div style="display:flex;gap:10px;flex-wrap:wrap;margin:12px 0">' + "".join(boxes) + "</div>"

    elif fonte.startswith("camara"):
        # === ESTATÍSTICAS DA SESSÃO (Câmara) ===
        fisc = dados.get("indice_fiscalizacao", {})
        total_req = fisc.get("total_requerimentos", 0)
        req_fisc = fisc.get("requerimentos_fiscalizacao", 0)
        req_obra = fisc.get("requerimentos_obra", 0)
        req_hom = fisc.get("requerimentos_homenagem", 0)
        req_out = fisc.get("requerimentos_outros", 0)
        tp = dados.get("tipos_proposicoes", {})
        perfis = dados.get("perfil_vereadores", [])

        sb = '<div class="sec-h" style="margin-top:8px">[ ESTATÍSTICAS DA SESSÃO ]</div>'

        # Requerimentos
        if total_req > 0:
            pct_fisc = round((req_fisc / total_req) * 100) if total_req else 0
            sb += '<div style="display:flex;gap:10px;flex-wrap:wrap;margin:8px 0">'
            for label, val, c in [
                ("Requerimentos", total_req, ""),
                ("Acompanhamento", f"{req_fisc} ({pct_fisc}%)", "grn" if req_fisc else "red"),
                ("Obras", req_obra, "amb"),
                ("Homenagens", req_hom, ""),
            ]:
                sb += f'<div style="background:#131920;padding:6px 12px;border:1px solid #1e2730;text-align:center"><div class="dim" style="font-size:11px">{label}</div><div class="{c}" style="font-size:16px">{val}</div></div>'
            sb += '</div>'

        # Tipos de proposições
        tp_with_val = {k: v for k, v in tp.items() if v and v > 0}
        if tp_with_val:
            sb += '<div style="display:flex;gap:10px;flex-wrap:wrap;margin:8px 0">'
            for k, v in sorted(tp_with_val.items(), key=lambda x: -x[1]):
                label = k.replace("_", " ").title()
                sb += f'<div style="background:#131920;padding:4px 10px;border:1px solid #1e2730;text-align:center"><div class="dim" style="font-size:10px">{label}</div><div style="font-size:14px">{v}</div></div>'
            sb += '</div>'

        # Perfil vereadores resumo
        if perfis:
            sb += '<div style="margin:8px 0;font-size:12px">'
            sb += '<span class="dim">Vereadores ativos:</span> '
            nomes = []
            for p in sorted(perfis, key=lambda x: -(x.get("requerimentos", 0) + x.get("pls_apresentados", 0))):
                n = p.get("nome", "?")
                acts = []
                if p.get("pls_apresentados"): acts.append(f'{p["pls_apresentados"]}PL')
                if p.get("requerimentos"): acts.append(f'{p["requerimentos"]}req')
                if p.get("indicacoes"): acts.append(f'{p["indicacoes"]}ind')
                if acts:
                    nomes.append(f'<span style="color:#c2c8d0">{n}</span> <span class="dim">({",".join(acts)})</span>')
            sb += ', '.join(nomes) + '</div>'

        stats_boxes = sb

    # Alertas com citação de fonte
    alertas_html = ""
    for al in dados.get("alertas", []):
        if isinstance(al, dict):
            nv = al.get("nivel", "")
            c = "red" if "\U0001f534" in nv else ("blu" if "\U0001f535" in nv else "amb")
            if url_original:
                cit = (f'<a href="{url_original}" target="_blank" '
                       f'style="color:#5f6b7a;font-size:11px;text-decoration:none;'
                       f'border-bottom:1px dashed #2a3a4a" title="Abrir documento original">'
                       f'📎 {doc_label}</a>')
            else:
                cit = f'<span style="color:#5f6b7a;font-size:11px">📎 {doc_label}</span>'
            alertas_html += (
                f'<div style="margin:4px 0"><span class="{c}">[{al.get("tipo","")}]</span> {al.get("titulo","")}</div>'
                f'<div style="color:#b0b8c2;padding-left:20px;margin-bottom:2px;font-size:12px">{al.get("descricao","")}</div>'
                f'<div style="padding-left:20px;margin-bottom:10px">{cit}</div>'
            )

    # PLs / Atos destacados
    highlights = ""
    pls = dados.get("projetos_lei_votados", [])
    if pls:
        highlights = '<div class="sec-h" style="margin-top:16px">[ PROJETOS DE LEI ]</div>'
        for pl in pls:
            res = (pl.get("resultado", "?")).upper()
            c = "grn" if res == "APROVADO" else ("red" if res == "REJEITADO" else "amb")
            urg = " [URGENCIA]" if pl.get("regime_urgencia") else ""
            highlights += f'<div class="item-card"><span class="{c}">{pl.get("numero","?")} — {res}{urg}</span><br><span>{pl.get("ementa","")}</span><br><span class="dim">Autor: {pl.get("autor","")} | Tema: {pl.get("tema","?")}</span></div>'
    else:
        itens = dados.get("itens", [])
        destaques = [i for i in itens if i.get("relevancia") in ("critica", "alta")]
        if destaques:
            highlights = '<div class="sec-h" style="margin-top:16px">[ ATOS DE DESTAQUE ]</div>'
            for d in destaques[:5]:
                c = "red" if d.get("relevancia") == "critica" else "amb"
                highlights += f'<div class="item-card"><span class="{c}">[{d.get("categoria","").upper()}]</span> {d.get("titulo","")}<br><span class="dim">{d.get("resumo","")}</span></div>'

    # Buttons
    btn_orig = f'<a href="{url_original}" target="_blank" class="btn-link btn-grn">VER DOCUMENTO OFICIAL</a>' if url_original else ""
    btn_det = f'<a href="/api/detalhar/{json_name}" target="_blank" class="btn-link btn-amb">GERAR RELATÓRIO DETALHADO</a>'
    btn_print = '<button class="btn-link btn-print" onclick="window.print()">🖨 IMPRIMIR / EXPORTAR PDF</button>'
    btn_orig_top = (
        f'<div style="margin-bottom:10px">'
        f'<a href="{url_original}" target="_blank" '
        f'style="background:#131920;color:#3d9a6e;border:1px solid #2d5a3e;'
        f'padding:9px 18px;font-family:inherit;font-size:13px;'
        f'text-decoration:none;display:inline-block;letter-spacing:.5px">'
        f'▶ VER DOCUMENTO ORIGINAL</a></div>'
    ) if url_original else ""

    content_esc = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>P.O.V.O. — {doc_label}</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>{REPORT_CSS}</style></head><body>
<div class="top-bar no-print"><span style="color:#3d9a6e;font-weight:500;letter-spacing:1px">P.O.V.O.</span><span style="display:flex;align-items:center;gap:8px">{btn_orig}<button onclick="abrirEtica()" style="background:none;border:1px solid #2a3a4a;color:#5f6b7a;font-family:'JetBrains Mono',monospace;font-size:11px;cursor:pointer;padding:3px 8px" title="Ética & Metodologia">⚠ ética</button><a href="/" style="color:#5f6b7a;text-decoration:none;font-size:12px;margin-left:4px">voltar ao painel</a></span></div>
<div class="container">
{btn_orig_top}
<div style="color:#e2b340;font-size:15px;margin-bottom:4px">[ {doc_label} ]</div>
<div style="display:flex;gap:20px;flex-wrap:wrap;margin:8px 0;font-size:13px"><span class="dim">Fonte:</span> <span>{fonte_label}</span><span class="dim">Itens:</span> <span>{n_itens}</span><span class="dim">Alertas:</span> <span class="{"red" if n_alertas else ""}">{n_alertas}</span></div>
{stats_boxes}
<div class="no-print" style="margin:10px 0">{btn_orig} {btn_det} {btn_print}</div>
{'<div class="sec-h" style="margin-top:16px">[ ALERTAS ]</div>' + alertas_html if alertas_html else ''}
{highlights}
<div class="sec-h" style="margin-top:20px">[ RELATORIO COMPLETO ]</div>
<div class="report-body">{content_esc}</div>
{DISCLAIMER_REPORT}
<div class="no-print" style="text-align:center;padding:20px 0"><a href="/" style="color:#3d9a6e;text-decoration:none">voltar ao painel P.O.V.O.</a></div>

{ETICA_MODAL_HTML}
</div></body></html>"""


def _render_detalhar(json_nome):
    json_path = REPORTS_DIR / json_nome
    if not json_path.exists():
        return "Dados nao encontrados", 404
    try:
        dados = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return "Erro ao ler dados", 500

    itens_resumo = []
    for item in dados.get("itens", []):
        det = item.get("detalhes", {})
        itens_resumo.append(f"- [{item.get('categoria','')}] {item.get('titulo','')}: {item.get('resumo','')} Valores: {det.get('valores',[])} Partes: {det.get('partes_envolvidas',[])}")
    for pl in dados.get("projetos_lei_votados", []):
        itens_resumo.append(f"- [PL] {pl.get('numero','')}: {pl.get('ementa','')} Autor: {pl.get('autor','')} Resultado: {pl.get('resultado','')}")
    # Câmara
    for req in dados.get("requerimentos", []):
        itens_resumo.append(f"- [REQ] {req.get('numero','')}: {req.get('assunto','')} Autor: {req.get('autor','')} Resultado: {req.get('resultado','')}")
    for ind in dados.get("indicacoes", []):
        itens_resumo.append(f"- [IND] {ind.get('numero','')}: {ind.get('assunto','')} Autor: {ind.get('autor','')}")
    for deb in dados.get("debates", []):
        itens_resumo.append(f"- [DEBATE] {deb.get('tema','')}: {deb.get('resumo','')}")
    # Conselhos
    for delib in dados.get("deliberacoes", []):
        valor = f" | {delib.get('valor_fundo','')}" if delib.get("valor_fundo") else ""
        conflito = " [CONFLITO NORMATIVO]" if delib.get("possivel_conflito_normativo") else ""
        itens_resumo.append(f"- [DELIBERAÇÃO] {delib.get('assunto','')}: {delib.get('resultado','')}{valor}{conflito}")
    for disc in dados.get("discussoes", []):
        div = " [DIVERGÊNCIA]" if disc.get("houve_divergencia") else ""
        itens_resumo.append(f"- [DISCUSSÃO{div}] {disc.get('tema','')}")
    for proc in dados.get("processos_eleitorais", []):
        itens_resumo.append(f"- [PROCESSO ELEITORAL] {proc.get('tipo','')}: {proc.get('conselho_alvo','')} — {', '.join(proc.get('candidatos',[]))}")
    for al in dados.get("alertas", []):
        if isinstance(al, dict):
            itens_resumo.append(f"- [ALERTA {al.get('tipo','')}] {al.get('titulo','')}: {al.get('descricao','')}")

    if not itens_resumo:
        return _detalhar_page("Sem itens para analisar", [])

    try:
        from analyzer import DiarioAnalyzer, CAMADA_ETICA
        _ctx = get_ctx()
        analyzer = DiarioAnalyzer(_ctx.slug)
        prompt_sis = CAMADA_ETICA + f"""
## TAREFA: ANÁLISE DE PONTOS DE ATENÇÃO
Analise itens de documentos públicos de {_ctx.municipio}-{_ctx.uf}. Identifique POSSÍVEIS PONTOS DE ATENÇÃO:
- Jurídica (conformidade com leis federais/estaduais/municipais)
- Ambiental{f' ({_ctx.descricao})' if _ctx.descricao else ''}
- Financeira (valores, percentuais, economicidade)
- Administrativa (processos, prazos, procedimentos)
- Social (impacto na população)

REGRAS: Nunca acuse. Use "ponto que merece verificação", "recomenda-se conferir".
Cite leis quando possível. Seja específico. Na dúvida: "sugerimos consulta a profissional".

Retorne APENAS JSON:
{{"pontos_atencao":[{{"area":"juridica|ambiental|financeira|administrativa|social","titulo":"...","descricao":"...","fundamentacao":"lei aplicável","recomendacao":"o que verificar"}}],"resumo":"2-3 frases"}}
"""
        resp = analyzer.client.messages.create(
            model="claude-sonnet-4-20250514", max_tokens=4096,
            system=prompt_sis,
            messages=[{"role": "user", "content": f"Analise:\n\n" + "\n".join(itens_resumo)}],
        )
        txt = resp.content[0].text.strip()
        if txt.startswith("```"):
            txt = txt.split("\n", 1)[-1]
        if txt.endswith("```"):
            txt = txt.rsplit("```", 1)[0]
        r = json.loads(txt.strip())
        return _detalhar_page(r.get("resumo", ""), r.get("pontos_atencao", []))
    except Exception as e:
        return _detalhar_page(f"Erro na analise: {e}", [])


def _detalhar_page(resumo, pontos):
    area_colors = {"juridica": "#e24b4a", "ambiental": "#3d9a6e", "financeira": "#e2b340", "administrativa": "#5b9bd5", "social": "#9b8ce8"}
    ph = ""
    for p in pontos:
        cor = area_colors.get(p.get("area", ""), "#5f6b7a")
        ph += f'<div style="border:1px solid #1e2730;padding:12px;margin:8px 0"><span style="color:{cor};font-size:12px;text-transform:uppercase;letter-spacing:1px">[{p.get("area","?")}]</span> <span style="color:#c2c8d0">{p.get("titulo","")}</span><br><div style="color:#b5bcc5;margin:6px 0;font-size:13px;line-height:1.6">{p.get("descricao","")}</div>'
        if p.get("fundamentacao"):
            ph += f'<div style="color:#5b9bd5;font-size:12px">Fundamentacao: {p["fundamentacao"]}</div>'
        if p.get("recomendacao"):
            ph += f'<div style="color:#3d9a6e;font-size:12px;margin-top:4px">Recomendacao: {p["recomendacao"]}</div>'
        ph += '</div>'
    legend = '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:20px 0">' + "".join(f'<span style="background:#131920;color:{c};padding:3px 8px;font-size:11px;border:1px solid {c}40">{a}</span>' for a, c in area_colors.items()) + '</div>'
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>P.O.V.O. — Pontos de Atencao</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>{REPORT_CSS}</style></head><body>
<div class="top-bar"><span style="color:#e2b340;font-weight:500;letter-spacing:1px">P.O.V.O. — RELATORIO DETALHADO</span><span style="display:flex;align-items:center;gap:8px"><button onclick="abrirEtica()" style="background:none;border:1px solid #2a3a4a;color:#5f6b7a;font-family:'JetBrains Mono',monospace;font-size:11px;cursor:pointer;padding:3px 8px">📖 Manual</button><a href="/" style="color:#5f6b7a;text-decoration:none;font-size:12px">voltar ao painel</a></span></div>
<div class="container">
{DISCLAIMER_DETALHAR}
<div style="color:#e2b340;font-size:14px;margin:16px 0 8px;letter-spacing:1px">[ RESUMO ]</div>
<div style="color:#b5bcc5;margin-bottom:16px;line-height:1.7">{resumo}</div>
<div style="color:#e2b340;font-size:14px;margin:16px 0 8px;letter-spacing:1px">[ PONTOS IDENTIFICADOS: {len(pontos)} ]</div>
{ph if ph else '<div style="color:#5f6b7a">Nenhum ponto de atencao identificado.</div>'}
{legend}
{DISCLAIMER_DETALHAR}
<div style="text-align:center;padding:20px 0"><a href="/" style="color:#3d9a6e;text-decoration:none">voltar ao painel P.O.V.O.</a></div>

{ETICA_MODAL_HTML}
</div></body></html>"""


def _run_pipeline_local(zerar=False):
    """Processa PDFs já em disco sem fazer nenhum fetch externo."""
    global is_running
    abort_flag.clear()
    is_running = True
    reset_stats()
    try:
        LIMITE_DO  = 5   # ultimos DOs
        LIMITE_CAM = 10  # ultimas atas

        modo = "ZERAR + REPROCESSAR" if zerar else "SÓ NOVAS ADIÇÕES"
        emit(f"=== MODO LOCAL — {modo} ===", "start")

        if zerar:
            emit(">> Limpando relatórios existentes...")
            for f in REPORTS_DIR.glob("*"):
                try: f.unlink()
                except Exception: pass
            emit(">> Relatórios removidos.", "ok")

        # Ordena por nome (do_NNNN_YYYY-MM-DD.pdf) — mais recente = maior
        todos_do = sorted(PDF_DIR.glob("*.pdf"), reverse=True)
        cam_dir  = PDF_DIR / "camara"
        todos_cam = sorted(cam_dir.glob("*.pdf"), reverse=True) if cam_dir.exists() else []

        pdfs_do  = todos_do[:LIMITE_DO]
        pdfs_cam = todos_cam[:LIMITE_CAM]

        total = len(pdfs_do) + len(pdfs_cam)
        if not total:
            emit(f">> Nenhum PDF encontrado em {PDF_DIR}", "warn")
            emit("P.O.V.O. concluido.", "done")
            return

        emit(f">> {len(todos_do)} DO(s) em disco — processando {len(pdfs_do)} mais recente(s)")
        emit(f">> {len(todos_cam)} ata(s) em disco — processando {len(pdfs_cam)} mais recente(s)")
        run_stats["docs_total"] = total

        from extractor import PDFExtractor
        from analyzer import DiarioAnalyzer
        from reporter import ReportGenerator

        extractor = PDFExtractor()
        analyzer = DiarioAnalyzer(get_ctx().slug)
        reporter = ReportGenerator(get_ctx().slug)

        # --- Diário Oficial ---
        for pdf in pdfs_do:
            if abort_flag.is_set():
                break
            try:
                # Verifica se já tem JSON (modo só novas adições)
                parts = pdf.stem.split("_")
                edicao_chk = parts[1] if len(parts) > 1 else pdf.stem
                data_chk   = parts[2] if len(parts) > 2 else datetime.now().strftime("%Y-%m-%d")
                nome_chk   = f"do_{edicao_chk}_{data_chk}"
                if not zerar and (REPORTS_DIR / f"{nome_chk}_dados.json").exists():
                    emit(f">> Ed. {edicao_chk}: já analisada, pulando", "info")
                    run_stats["docs_done"] += 1
                    continue
                emit(f">> Extraindo: {pdf.name}...")
                result = extractor.extrair_texto(pdf)
                texto = result["texto_completo"]
                if len(texto.strip()) < 50:
                    emit(f">> {pdf.name}: texto muito curto, pulando", "warn")
                    run_stats["docs_done"] += 1
                    continue

                # Extrai edicao/data do nome: do_1790_2026-03-26.pdf
                # Também suporta: diario_ilhabela_ed1789.pdf
                import re as _re
                _stem = pdf.stem
                _m_ed = _re.search(r'(?:ed|edicao|edi[cç][aã]o)[_\-]?(\d+)', _stem, _re.I)
                _m_data = _re.search(r'(\d{4}-\d{2}-\d{2})', _stem)
                _parts = _stem.split("_")
                if _m_ed:
                    edicao = _m_ed.group(1)
                elif _parts[0] == 'do' and len(_parts) > 1 and _parts[1].isdigit():
                    edicao = _parts[1]
                else:
                    edicao = _stem
                data = _m_data.group(1) if _m_data else (
                    _parts[2] if len(_parts) > 2 and _re.match(r'\d{4}-\d{2}-\d{2}', _parts[2]) else
                    datetime.now().strftime("%Y-%m-%d")
                )

                if abort_flag.is_set(): break
                emit(f">> Analisando Ed. {edicao} ({result['num_paginas']} pags)...")
                analise = analyzer.analisar(texto=texto, edicao=edicao, data=data)
                run_stats["tokens_in"] += analise.get("_tokens_input", 0)
                run_stats["tokens_out"] += analise.get("_tokens_output", 0)

                n_al = len(analise.get("alertas", []))
                emit(f">> Ed. {edicao}: {n_al} alertas", "ok")

                nome = f"do_{edicao}_{datetime.now().strftime('%Y-%m-%d')}"
                analise["_fonte"] = "diario_oficial"
                reporter.salvar_relatorio([analise], nome=nome)

                json_path = REPORTS_DIR / f"{nome}_dados.json"
                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                a_copy["fonte"] = "diario_oficial"
                a_copy["url_original"] = ""
                a_copy["relatorio"] = f"{nome}.md"
                a_copy["cidade"] = get_ctx().slug
                a_copy["edicao"] = edicao
                a_copy["data"] = data
                json_path.write_text(json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8")
                emit(f">> Relatorio salvo: {nome}", "ok")
                run_stats["docs_done"] += 1

            except Exception as e:
                emit(f">> Erro {pdf.name}: {e}", "error")
                run_stats["erros"] += 1
                run_stats["docs_done"] += 1

        # --- Câmara ---
        for pdf in pdfs_cam:
            if abort_flag.is_set():
                break
            try:
                # Verifica se já tem JSON (modo só novas adições)
                # Usa glob: o nome inclui a data de geração que pode ser diferente
                jsons_existentes = list(REPORTS_DIR.glob(f"cam_atas_{pdf.stem}_*_dados.json"))
                if not zerar and jsons_existentes:
                    emit(f">> {pdf.name}: já analisada, pulando", "info")
                    run_stats["docs_done"] += 1
                    continue
                emit(f">> Extraindo Camara: {pdf.name}...")
                result = extractor.extrair_texto(pdf)
                texto = result["texto_completo"]
                if len(texto.strip()) < 50:
                    emit(f">> {pdf.name}: texto muito curto, pulando", "warn")
                    run_stats["docs_done"] += 1
                    continue

                titulo = pdf.stem.replace("_", " ").title()
                if abort_flag.is_set(): break
                emit(f">> Analisando: {titulo[:50]}...")
                analise = analyzer.analisar_camara(
                    texto=texto,
                    titulo=titulo,
                    data=datetime.now().strftime("%Y-%m-%d"),
                    tipo="atas",
                )
                run_stats["tokens_in"] += analise.get("_tokens_input", 0)
                run_stats["tokens_out"] += analise.get("_tokens_output", 0)

                n_al = len(analise.get("alertas", []))
                emit(f">> Camara: {n_al} alertas", "ok")

                nome = f"cam_atas_{pdf.stem}_{datetime.now().strftime('%Y-%m-%d')}"
                analise["_fonte"] = "camara_atas"

                if not hasattr(reporter, "salvar_relatorio_camara"):
                    _patch_reporter()
                reporter.salvar_relatorio_camara([analise], nome=nome)

                json_path = REPORTS_DIR / f"{nome}_dados.json"
                a_copy = {k: v for k, v in analise.items() if not k.startswith("_")}
                a_copy["fonte"] = "camara_atas"
                a_copy["url_original"] = ""
                a_copy["relatorio"] = f"{nome}.md"
                a_copy["cidade"] = get_ctx().slug
                a_copy["titulo_original"] = analise.get("_titulo", titulo)
                json_path.write_text(json.dumps(a_copy, indent=2, ensure_ascii=False), encoding="utf-8")
                emit(f">> Relatorio Camara salvo: {nome}", "ok")
                run_stats["docs_done"] += 1

            except Exception as e:
                emit(f">> Erro {pdf.name}: {e}", "error")
                run_stats["erros"] += 1
                run_stats["docs_done"] += 1

        if abort_flag.is_set():
            emit("OPERACAO ABORTADA (XABU)", "abort")
        else:
            emit("P.O.V.O. concluido.", "done")

    except Exception as e:
        emit(f"Erro fatal: {e}", "error")
    finally:
        is_running = False


# ==================================================================
# HTML TEMPLATE (painel principal)
# ==================================================================
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"><title>P.O.V.O.</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#080c12;font-family:'JetBrains Mono',monospace;color:#c2c8d0;font-size:14px;line-height:1.7;padding:20px;max-width:900px;margin:0 auto}
.bar{background:#131920;padding:10px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730;border-radius:8px 8px 0 0}
.main{background:#0a0e14;padding:20px;border-radius:0 0 8px 8px;border:1px solid #1e2730;border-top:0}
.sec{border:1px solid #1e2730;margin:0 0 16px;padding:14px 16px}
.sec-h{color:#e2b340;margin-bottom:10px;font-size:13px;letter-spacing:1px}
.dim{color:#5f6b7a}.grn{color:#3d9a6e}.red{color:#e24b4a}.amb{color:#e2b340}.blu{color:#5b9bd5}
.al-row{margin:6px 0}.al-detail{color:#b0b8c2;padding-left:24px;font-size:13px;margin-bottom:8px}
.al-links{padding-left:24px;font-size:12px;margin-bottom:10px;display:flex;gap:12px}
.al-links a{color:#3d9a6e;text-decoration:none;border-bottom:1px dashed #2d5a3e}
.al-links a:hover{color:#5bcea0;border-color:#5bcea0}
.al-cit{color:#5f6b7a !important;font-size:11px;border-bottom:1px dashed #2a3a4a !important}
.al-cit:hover{color:#7a8aaa !important;border-color:#7a8aaa !important}
.al-cit-plain{color:#5f6b7a;font-size:11px}
.rpt-item{display:flex;gap:8px;padding:5px 0;border-bottom:1px solid #131920;font-size:13px;align-items:center}
.rpt-item a{color:#3d9a6e;text-decoration:none}.rpt-item a:hover{text-decoration:underline}
.rpt-fonte{color:#5f6b7a;min-width:40px}
.btn-reload{background:none;border:none;color:#5f6b7a;cursor:pointer;font-size:14px;padding:0 4px;line-height:1;transition:color .15s;flex-shrink:0}
.btn-reload:hover{color:#e2b340}
.btn-reload:disabled{opacity:.3;cursor:not-allowed}
.btn-etica{background:none;border:1px solid #2a3a4a;color:#5f6b7a;font-family:'JetBrains Mono',monospace;font-size:11px;cursor:pointer;padding:3px 8px;border-radius:0;transition:all .2s;white-space:nowrap}
.btn-etica:hover{color:#e2b340;border-color:#5a4a1e}
.stat-grid{display:flex;gap:12px;flex-wrap:wrap}
.stat-box{background:#131920;padding:10px 16px;border:1px solid #1e2730;min-width:90px;text-align:center}
.stat-label{color:#5f6b7a;font-size:12px}.stat-num{font-size:18px;margin-top:2px}
.ctrl{margin:0 0 16px;padding:16px 18px;border:2px solid #3d9a6e;box-shadow:3px 3px 0 #1a3d2a;position:relative}
.ctrl::before{content:'';position:absolute;top:-1px;left:-1px;right:-1px;bottom:-1px;border:1px solid #2a6e4a;pointer-events:none}
.ctrl::after{content:'';position:absolute;top:1px;left:1px;right:5px;bottom:5px;border:1px solid rgba(61,154,110,0.15);pointer-events:none}
.btn-grid{display:flex;gap:10px;flex-wrap:wrap}
.btn{background:#131920;padding:12px 20px;border:1px solid #2d5a3e;color:#3d9a6e;font-family:inherit;font-size:14px;cursor:pointer;border-radius:0;transition:all .15s}
.btn:hover{background:#1a2620;box-shadow:1px 1px 0 #2d5a3e}
.btn:active{transform:translate(1px,1px);box-shadow:none}
.btn:disabled{opacity:.4;cursor:not-allowed}
.btn-warn{border-color:#5a4a1e;color:#e2b340}.btn-warn:hover{background:#1f1e14}
.btn-danger{border-color:#5a1e1e;color:#e24b4a}.btn-danger:hover{background:#1f1414}
.btn-xabu{border-color:#8b0000;color:#ff2020;font-weight:700;letter-spacing:2px;padding:12px 30px}.btn-xabu:hover{background:#2a0a0a}
.btn-teste{border-color:#4a3d8f;color:#9b8ce8}.btn-teste:hover{background:#1a1630}
.btn-local{border-color:#2a4a6e;color:#5b9bd5}.btn-local:hover{background:#141a28}
.alert-tab{background:none;border:none;border-bottom:2px solid transparent;color:#5f6b7a;font-family:inherit;font-size:11px;letter-spacing:1px;padding:6px 14px;cursor:pointer;transition:all .15s}
.alert-tab:hover{color:#c2c8d0}.alert-tab.active{color:#e2b340;border-bottom-color:#e2b340}
.status-line{font-size:13px;color:#5f6b7a;min-height:24px;padding:8px 0;border-top:1px solid #1e2730;margin-top:12px}
.status-line.running{color:#e2b340}.status-line.ok{color:#3d9a6e}.status-line.error{color:#e24b4a}.status-line.abort{color:#ff2020}
.progress-bar{height:4px;background:#1e2730;margin:8px 0;border-radius:2px;overflow:hidden}
.progress-fill{height:100%;background:#3d9a6e;transition:width .3s;width:0}
.dev-stats{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:#5f6b7a;padding:6px 0;border-top:1px solid #131920;margin-top:8px}
.dev-stats span{color:#5b6b7a}
.disc{color:#5f6b7a;font-size:12px;line-height:1.6;padding:12px 0;margin-top:8px}
.disc a{color:#3d9a6e;text-decoration:none}.disc a:hover{text-decoration:underline}
.viz{display:flex;gap:2px;align-items:flex-end;height:18px}
.viz-bar{width:3px;background:#1e2730;height:3px;transition:height .05s}
.viz-bar.on-metal{background:#e24b4a}.viz-bar.on-ambient{background:#5b9bd5}.viz-bar.on-bossa{background:#3d9a6e}
.radio-ctrl{display:flex;gap:6px;align-items:center}
.radio-btn{background:none;border:1px solid #1e2730;color:#5f6b7a;font-family:inherit;font-size:11px;cursor:pointer;padding:3px 8px;border-radius:0;transition:all .2s}
.radio-btn:hover{color:#c2c8d0;border-color:#5f6b7a}
.radio-btn.active{border-color:#3d9a6e;color:#3d9a6e}
.radio-label{color:#5f6b7a;font-size:11px}
@keyframes blink{0%,50%{opacity:1}51%,100%{opacity:0}}
.etab{background:none;border:none;border-right:1px solid #1e2730;color:#5f6b7a;font-family:'JetBrains Mono',monospace;font-size:12px;cursor:pointer;padding:10px 16px;white-space:nowrap;transition:all .15s}
.etab:hover{color:#c2c8d0;background:#131920}
.etab.active{color:#e2b340;background:#0a0e14;border-bottom:2px solid #e2b340}
.etica-h{color:#e2b340;font-size:13px;margin:16px 0 8px;letter-spacing:1px}
.etica-warn{border:1px solid #5a1e1e;padding:12px;margin:8px 0;background:#0d0808}
.etica-ok{border-left:3px solid #3d9a6e;padding:6px 12px;margin:4px 0;background:#080e0a}
.etica-bad{border-left:3px solid #e24b4a;padding:6px 12px;margin:4px 0;background:#0e0808}
.etica-table{width:100%;border-collapse:collapse;margin:8px 0;font-size:12px}
.etica-table th{color:#e2b340;text-align:left;padding:6px 8px;border-bottom:1px solid #1e2730}
.etica-table td{padding:5px 8px;border-bottom:1px solid #131920;color:#9aa0a8}
.etica-pipe{font-family:'JetBrains Mono',monospace;font-size:11px;color:#5f6b7a;background:#080c12;padding:12px;margin:8px 0;line-height:1.6;border-left:2px solid #1e2730}
.etica-brasil{color:#3d9a6e;font-size:11px;line-height:1.4;margin-top:16px}
</style>
</head><body>

<div class="bar">
<span style="display:flex;align-items:center;gap:10px">
<span style="color:#3d9a6e;font-size:15px;font-weight:500;letter-spacing:1px">P.O.V.O.</span>
<span id="sistema-status" style="font-size:10px;letter-spacing:1px;color:#3d9a6e;border:1px solid #1e3a28;padding:2px 8px">SISTEMA: OK</span>
</span>
<span style="display:flex;align-items:center;gap:10px">
<button onclick="abrirReportErro()" style="background:transparent;border:1px solid #5a1e1e;color:#e24b4a;padding:3px 8px;font-family:inherit;font-size:10px;cursor:pointer;letter-spacing:1px" title="Reportar informacao incorreta">REPORTAR ERRO</button>
<button class="btn-etica" onclick="abrirEtica('limitacoes')">📖 Manual</button>
<span class="viz" id="viz"></span>
<span class="radio-ctrl">
<span class="radio-label" style="font-size:11px;letter-spacing:2px;color:#3d9a6e">RÁDIO</span>
<button class="radio-btn" id="rb-ambient" onclick="selectStation('ambient')">ambient</button>
<button class="radio-btn" id="rb-bossa"   onclick="selectStation('bossa')">bossa nova</button>
<button class="radio-btn" id="rb-metal"   onclick="selectStation('metal')">metal</button>
</span>
<span style="color:#5f6b7a;font-size:12px">v2.1α</span>
</span>
</div>

<div class="main">

<!-- ============ TELA INICIAL ============ -->
<div id="tela-inicial">
<pre style="margin:0 0 6px;color:#2d5a3e;font-size:14px;line-height:1.25">

    ____      ____     _    __      ____
   / __ \    / __ \   | |  / /    / __ \
  / /_/ /   / / / /   | | / /    / / / /
 / ____/   / /_/ /    | |/ /    / /_/ /
/_/    ▪   \____/  ▪  |___/  ▪  \____/

</pre>
<div style="color:#2d5a3e;margin-bottom:2px;font-size:13px;letter-spacing:1px">Painel de Observacao e Visibilidade Oficial</div>
<div style="color:#5f6b7a;margin-bottom:16px;font-size:12px">Organizacao cidada de atos publicos</div>

<!-- SELETOR DE CIDADE -->
<div id="cidade-seletor" style="margin-bottom:20px">
<div style="color:#9b8ce8;font-size:12px;letter-spacing:2px;margin-bottom:10px">[ SELECIONAR MUNICIPIO ]</div>
<div id="cidade-lista" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
<span class="dim" style="font-size:12px">Carregando cidades...</span>
</div>
<div style="color:#e2b340;font-size:10px;margin-top:4px;padding:4px 8px;border:1px solid #5a4a1e;background:#1f1e14;display:inline-block">⚠ Multi-cidades em implementacao — selecione Ilhabela</div>
<div id="cidade-sync-status" style="font-size:11px;color:#5f6b7a;min-height:16px"></div>
</div>

<!-- FERRAMENTAS (oculto ate selecionar cidade) -->
<div id="ferramentas-sec" style="display:none">
<div style="color:#e2b340;font-size:12px;letter-spacing:2px;margin-bottom:12px">[ FERRAMENTAS ]</div>
<div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px">
<button class="btn btn-warn" onclick="abrirFerramenta('monitor')" style="padding:16px 24px;font-size:14px">
<span style="font-size:16px">&#9632;</span> Monitor<br><span style="font-size:11px;color:#9aa0a8;font-weight:400">D.O. + Camara + Conselhos</span>
</button>
<button class="btn btn-local" onclick="abrirFerramenta('paginas-amarelas')" style="padding:16px 24px;font-size:14px">
<span style="font-size:16px">&#9742;</span> Paginas Amarelas<br><span style="font-size:11px;color:#9aa0a8;font-weight:400">Contatos publicos</span>
</button>
<button class="btn" style="padding:16px 24px;font-size:14px;border-color:#1e2730;color:#5f6b7a;cursor:default;opacity:0.5" disabled>
<span style="font-size:16px">&#9638;</span> Financeiro<br><span style="font-size:11px;color:#5f6b7a;font-weight:400">Em breve</span>
</button>
<button class="btn" onclick="abrirFerramenta('licitacoes')" style="padding:16px 24px;font-size:14px;border-color:#5a1e1e;color:#e24b4a">
<span style="font-size:16px">&#9638;</span> Licitacoes<br><span style="font-size:11px;color:#9aa0a8;font-weight:400">Editais & Contratos</span>
</button>
<button class="btn" onclick="abrirFerramenta('diario')" style="padding:16px 24px;font-size:14px;border-color:#3d9a6e;color:#3d9a6e">
<span style="font-size:16px">&#9638;</span> Diario Oficial<br><span style="font-size:11px;color:#9aa0a8;font-weight:400">Itens & Classificacao</span>
</button>
<button class="btn" onclick="window.location='/comunicador'" style="padding:16px 24px;font-size:14px;border-color:#2563eb;color:#2563eb">
<span style="font-size:16px">&#128240;</span> Comunicador<br><span style="font-size:11px;color:#9aa0a8;font-weight:400">Instagram & WhatsApp</span>
</button>
<button class="btn" style="padding:16px 24px;font-size:14px;border-color:#1e2730;color:#5f6b7a;cursor:default" disabled>
<span style="font-size:16px">&#9656;</span> Nexo<br><span style="font-size:11px;font-weight:400">em breve</span>
</button>
</div>
</div><!-- /ferramentas-sec -->
</div><!-- /tela-inicial -->

<!-- ============ FERRAMENTAS (ocultas até seleção) ============ -->

<!-- MONITOR -->
<div id="tool-monitor" style="display:none">
<div style="margin-bottom:12px;display:flex;justify-content:space-between;align-items:center">
<span style="color:#e2b340;font-size:12px;letter-spacing:2px">[ MONITOR ]</span>
<button class="btn-etica" onclick="voltarInicio()" style="font-size:11px">&#9664; voltar</button>
</div>

<div class="sec" id="alertas-sec">
<div class="sec-h">[ DESTAQUES RECENTES ]</div>
<div style="display:flex;gap:0;margin-bottom:10px;border-bottom:1px solid #1e2730" id="alertas-tabs">
<button class="alert-tab active" onclick="filtrarAlertas('todos',this)">GERAL</button>
<button class="alert-tab" onclick="filtrarAlertas('diario_oficial',this)">D.O.</button>
<button class="alert-tab" onclick="filtrarAlertas('camara',this)">Camara</button>
<button class="alert-tab" onclick="filtrarAlertas('conselhos',this)">Conselhos</button>
</div>
<div id="alertas-list"><span class="dim">Nenhum alerta ainda. Rode uma varredura.</span></div>
</div>

<div class="sec" id="agenda-sec"><div class="sec-h">[ AGENDA — PRÓXIMOS EVENTOS ]</div>
<div id="agenda-content" style="color:#5f6b7a">Rode uma varredura para popular a agenda</div></div>

<div class="sec" id="fisc-sec">
<div class="sec-h">[ CÂMARA — ESTATÍSTICAS DAS SESSÕES ]</div>
<div id="fisc-content" class="dim">Aguardando dados da Camara...</div>
</div>

<div class="sec" id="con-sec">
<div class="sec-h">[ CONSELHOS MUNICIPAIS ]</div>
<div id="con-content" class="dim">Rode a varredura de Conselhos para popular esta secao.</div>
</div>

<div class="sec" id="do-sec"><div class="sec-h">[ DIARIO OFICIAL  acumulado ]</div>
<div id="do-content" class="dim">Aguardando varredura...</div></div>

<div class="sec" id="base-legal-sec" style="display:none">
<div class="sec-h">[ BASE LEGAL MUNICIPAL ]</div>
<div id="base-legal-list"></div>
</div>

<div class="sec" id="reports-sec" style="display:none">
<div class="sec-h">[ RELATORIOS GERADOS ]</div>
<div id="reports-list"></div>
</div>

<div class="ctrl">
<div class="sec-h" style="color:#3d9a6e">[ PAINEL DE CONTROLE ]</div>
<div class="btn-grid">
<button class="btn btn-grn" id="btn-teste" onclick="runTesteInicial()" style="font-size:13px">Teste Inicial (1 DO + 1 Ata)</button>
<button class="btn btn-warn" id="btn-all" onclick="runPipeline('diario+camara')">Varredura (novas edicoes)</button>
<button class="btn" id="btn-custom" onclick="toggleVarreduraCustom()" style="border-color:#9b8ce8;color:#9b8ce8">Varredura Personalizada</button>
<button class="btn btn-local" id="btn-con" onclick="runPipeline('conselhos')" style="border-color:#5b9bd5;color:#5b9bd5">Conselhos Municipais</button>
<button class="btn btn-local" id="btn-local" onclick="runLocalDialog()">Atualizar Local</button>
<button class="btn btn-grn" id="btn-pub" onclick="publicarReports()" style="border-color:#2d5a3e">Publicar no Servidor</button>
<button class="btn btn-xabu" id="btn-xabu" onclick="xabu()" style="display:none">X A B U</button>
</div>
<div id="varredura-custom" style="display:none;margin-top:10px;padding:12px;border:1px solid #4a3d8f;background:#0a0e14">
<div style="color:#9b8ce8;font-size:11px;letter-spacing:1px;margin-bottom:8px">[ VARREDURA PERSONALIZADA ]</div>
<div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-bottom:10px">
<div style="display:flex;flex-direction:column;gap:3px">
<label style="color:#5f6b7a;font-size:10px">DATA INICIAL</label>
<input type="date" id="vc-data-ini" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:6px 10px">
</div>
<div style="display:flex;flex-direction:column;gap:3px">
<label style="color:#5f6b7a;font-size:10px">DATA FINAL</label>
<input type="date" id="vc-data-fim" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:6px 10px">
</div>
<div style="display:flex;gap:10px;align-items:center">
<label style="color:#5f6b7a;font-size:11px;cursor:pointer"><input type="checkbox" id="vc-do" checked style="margin-right:4px">D.O.</label>
<label style="color:#5f6b7a;font-size:11px;cursor:pointer"><input type="checkbox" id="vc-cam" checked style="margin-right:4px">Camara</label>
</div>
<button class="btn btn-grn" onclick="runVarreduraCustom()" style="padding:6px 16px;font-size:12px">Executar</button>
</div>
</div>
<div class="progress-bar"><div class="progress-fill" id="progress-fill"></div></div>
<div class="status-line" id="status-line">
<span class="dim">$ povo</span> <span style="animation:blink 1s infinite;color:#3d9a6e">_</span>
</div>
<div class="dev-stats" id="dev-stats" style="display:none">
<span>Tempo: <span id="ds-elapsed">0s</span></span>
<span>Progresso: <span id="ds-pct">0%</span></span>
<span>Tokens: <span id="ds-tokens">0 in / 0 out</span></span>
<span>Custo: <span id="ds-cost">~R$ 0,00</span></span>
<span>PDFs: <span id="ds-pdfs">0</span></span>
<span>Bytes: <span id="ds-bytes">0 KB</span></span>
<span>Erros: <span id="ds-erros">0</span></span>
</div>
</div>

<div id="modal-local" style="display:none;position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.7);z-index:100;align-items:center;justify-content:center">
<div style="background:#0a0e14;border:1px solid #3d9a6e;padding:24px;max-width:460px;width:90%;font-family:'JetBrains Mono',monospace">
<div style="color:#e2b340;margin-bottom:12px;letter-spacing:1px">[ ATUALIZAR LOCAL ]</div>
<div style="color:#9aa0a8;font-size:13px;margin-bottom:16px;line-height:1.8">
PDFs em disco: <span id="modal-count" class="grn">...</span><br>
Relatórios já gerados: <span id="modal-rpts" class="grn">...</span>
</div>
<div style="border:1px solid #1e2730;padding:10px 12px;margin-bottom:16px;font-size:12px;line-height:1.8">
<div style="color:#3d9a6e;margin-bottom:4px">Só novas adições</div>
<div class="dim">Analisa apenas PDFs sem relatório. PDFs e relatórios existentes são preservados.</div>
</div>
<div style="border:1px solid #5a1e1e;padding:10px 12px;margin-bottom:16px;font-size:12px;line-height:1.8">
<div style="color:#e24b4a;margin-bottom:4px">Reprocessar tudo</div>
<div class="dim">Apaga todos os relatórios (JSONs e MDs) e re-analisa todos os PDFs em disco.<br><span style="color:#e2b340">Os PDFs nunca são apagados.</span> Novo fetch não é feito.</div>
</div>
<div style="display:flex;gap:10px;flex-wrap:wrap">
<button class="btn btn-local" onclick="runLocal(false)" style="flex:1">Só novas adições</button>
<button class="btn btn-danger" onclick="runLocal(true)" style="flex:1">Reprocessar tudo</button>
<button class="btn" onclick="fecharModal()" style="flex:1">Cancelar</button>
</div>
</div>
</div>

<div style="color:#1e3a28;font-size:12px"><span class="dim">$</span> <span class="grn">povo</span> --modo painel<span style="animation:blink 1s infinite;color:#3d9a6e">_</span></div>
</div>
<!-- fim tool-monitor -->

<!-- PAGINAS AMARELAS -->
<div id="tool-paginas-amarelas" style="display:none">
<div style="margin-bottom:12px;display:flex;justify-content:space-between;align-items:center">
<span style="color:#e2b340;font-size:12px;letter-spacing:2px">[ PAGINAS AMARELAS ]</span>
<span style="display:flex;gap:8px">
<button class="btn btn-local" onclick="atualizarPA()" id="btn-pa-update" style="padding:6px 12px;font-size:11px">Atualizar dados</button>
<button class="btn-etica" onclick="voltarInicio()" style="font-size:11px">&#9664; voltar</button>
</span>
</div>
<div id="pa-content"><span class="dim">Carregando...</span></div>
</div>

<!-- FINANCEIRO -->
<div id="tool-financeiro" style="display:none">
<div style="margin-bottom:12px;display:flex;justify-content:space-between;align-items:center">
<span style="color:#e2b340;font-size:12px;letter-spacing:2px">[ FINANCEIRO ]</span>
<button class="btn-etica" onclick="voltarInicio()" style="font-size:11px">&#9664; voltar</button>
</div>
<div class="sec">
<div class="sec-h">&#9638; Analise Financeira do Municipio</div>
<div class="dim" style="font-size:13px;line-height:1.8">
Em construcao. Esta ferramenta vai organizar dados financeiros:<br>
&bull; Empenhos, liquidacoes, pagamentos<br>
&bull; Minimos constitucionais (saude 15%, educacao 25%)<br>
&bull; Receitas: royalties, FPM, ICMS, TPA<br>
&bull; Superavit/deficit e reservas<br>
&bull; Historico de gastos por secretaria<br><br>
<span style="color:#e2b340">Fonte dos dados: Diario Oficial (categoria financas) + portal de transparencia</span>
</div>
</div>
</div>

<!-- LICITAÇÕES & CONTRATOS -->
<div id="tool-licitacoes" style="display:none">
<div style="margin-bottom:12px;display:flex;justify-content:space-between;align-items:center">
<span style="color:#e24b4a;font-size:12px;letter-spacing:2px">[ LICITACOES & CONTRATOS ]</span>
<button class="btn-etica" onclick="voltarInicio()" style="font-size:11px">&#9664; voltar</button>
</div>

<div class="sec">
<div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-bottom:10px">
<div style="display:flex;flex-direction:column;gap:3px">
<label style="color:#5f6b7a;font-size:10px">DE</label>
<input type="date" id="lic-inicio" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:6px 10px">
</div>
<div style="display:flex;flex-direction:column;gap:3px">
<label style="color:#5f6b7a;font-size:10px">ATÉ</label>
<input type="date" id="lic-fim" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:6px 10px">
</div>
<button class="btn" onclick="buscarLicitacoes()" id="btn-lic-buscar" style="padding:6px 16px;font-size:12px;border-color:#e2b340;color:#e2b340">&#8635; Atualizar Varredura</button>
</div>
<div id="lic-status" style="font-size:11px;color:#5f6b7a;min-height:16px"></div>
</div>

<div id="lic-busca-local" style="display:none;margin-bottom:10px">
<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
<div style="flex:1;min-width:200px;position:relative">
<input type="text" id="lic-busca-texto" placeholder="Buscar por palavra-chave (ex: pavimentação, saúde, uniformes, nome da empresa...)" style="width:100%;background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:8px 12px;padding-right:30px" oninput="filtrarLicBusca()">
<span onclick="document.getElementById('lic-busca-texto').value='';filtrarLicBusca()" style="position:absolute;right:8px;top:50%;transform:translateY(-50%);color:#5f6b7a;cursor:pointer;font-size:14px;display:none" id="lic-busca-limpar">✕</span>
</div>
<button class="btn" onclick="salvarFiltroBusca()" style="padding:6px 12px;font-size:11px;border-color:#5b9bd5;color:#5b9bd5;white-space:nowrap" title="Salvar busca atual como filtro">+ Salvar filtro</button>
<button class="btn" onclick="toggleFiltrosSalvos()" id="btn-filtros-salvos" style="padding:6px 12px;font-size:11px;border-color:#9b8ce8;color:#9b8ce8;white-space:nowrap;display:none">📁 Filtros salvos</button>
</div>
<div id="lic-filtros-salvos" style="display:none;margin-top:8px;padding:8px 10px;border:1px solid #1e2730"></div>
<div id="lic-busca-resultado" style="font-size:11px;color:#5f6b7a;margin-top:4px;min-height:16px"></div>
</div>

<div id="lic-filtros" style="display:none;margin-bottom:10px">
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin-bottom:6px">TIPO:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="lic-filtro-tipo-edital"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">NATUREZA:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="lic-filtro-btns"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">SETOR:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="lic-filtro-setor"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">ORDENAR:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="lic-ordenar"></div>
<div id="lic-soma" style="margin-top:6px;font-size:12px;color:#e2b340"></div>
<div id="lic-acoes-lote" style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap"></div>
</div>

<div style="padding:6px 10px;margin-bottom:10px;font-size:10px;color:#e2b340;border:1px solid #3a2a0a;letter-spacing:0.5px" id="lic-disclaimer" style="display:none">&#9888; CONSULTE SEMPRE O DOCUMENTO ORIGINAL — valores e classificações são extraídos automaticamente e podem conter imprecisões.</div>
<div id="lic-apikey-aviso" style="display:none;padding:6px 10px;margin-bottom:10px;font-size:11px;color:#e24b4a;border:1px solid #5a1e1e;line-height:1.6">&#9888; <b>API KEY não configurada</b> — funções com IA (Extrair via LLM) não funcionarão.<br><span class="dim">Edite o arquivo <code>.env</code> e adicione: <code>ANTHROPIC_API_KEY=sua-chave</code> — obtenha em <a href="https://console.anthropic.com" target="_blank" style="color:#5b9bd5">console.anthropic.com</a><br>Busca, detalhes via regex e navegação funcionam normalmente sem API key.</span></div>

<div id="lic-lista"></div>
</div>

<!-- ============ FERRAMENTA: DIÁRIO OFICIAL ============ -->
<div id="tool-diario" style="display:none">
<div style="margin-bottom:12px;display:flex;justify-content:space-between;align-items:center">
<span style="color:#3d9a6e;font-size:12px;letter-spacing:2px">[ DIARIO OFICIAL — ITENS EXTRAIDOS ]</span>
<button class="btn-etica" onclick="voltarInicio()" style="font-size:11px">&#9664; voltar</button>
</div>

<div class="sec">
<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
<button class="btn" onclick="gerarDOIndex(this)" id="btn-do-gerar" style="padding:6px 16px;font-size:12px;border-color:#3d9a6e;color:#3d9a6e">&#8635; Extrair/Atualizar (Tier 1)</button>
<button class="btn" onclick="enriquecerDOTodos(this)" id="btn-do-enriquecer" style="padding:6px 16px;font-size:12px;border-color:#9b8ce8;color:#9b8ce8">&#9733; Enriquecer todos com IA</button>
<span id="do-status" style="font-size:11px;color:#5f6b7a"></span>
</div>
</div>

<div id="do-busca-local" style="display:none;margin-bottom:10px">
<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
<div style="flex:1;min-width:200px;position:relative">
<input type="text" id="do-busca-texto" placeholder="Buscar por palavra-chave (ex: pavimentacao, escola, contrato, conselho...)" style="width:100%;background:#080c12;border:1px solid #1e2730;color:#c2c8d0;font-family:inherit;font-size:13px;padding:8px 12px;padding-right:30px" oninput="filtrarDOBusca()">
<span onclick="document.getElementById('do-busca-texto').value='';filtrarDOBusca()" style="position:absolute;right:8px;top:50%;transform:translateY(-50%);color:#5f6b7a;cursor:pointer;font-size:14px;display:none" id="do-busca-limpar">&times;</span>
</div>
</div>
<div id="do-busca-resultado" style="font-size:11px;color:#5f6b7a;margin-top:4px;min-height:16px"></div>
</div>

<div id="do-filtros" style="display:none;margin-bottom:10px">
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin-bottom:6px">CATEGORIA:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="do-filtro-cat"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">RELEVANCIA:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="do-filtro-rel"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">EDICAO:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="do-filtro-ed"></div>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:1px;margin:8px 0 6px">ORDENAR:</div>
<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center" id="do-ordenar"></div>
</div>

<div style="padding:6px 10px;margin-bottom:10px;font-size:10px;color:#3d9a6e;border:1px solid #1a3a2a;letter-spacing:0.5px;display:none" id="do-disclaimer">Itens extraidos automaticamente por regex (Tier 1, sem IA). Clique na categoria para corrigir.</div>

<div id="do-barra-selecao" style="display:none;position:sticky;top:0;z-index:50;background:#131920;border:1px solid #9b8ce8;padding:8px 14px;margin-bottom:10px;align-items:center;gap:12px;flex-wrap:wrap">
<span style="color:#9b8ce8;font-size:12px" id="do-sel-count">0 selecionados</span>
<button class="btn" style="font-size:11px;padding:4px 14px;border-color:#9b8ce8;color:#9b8ce8" onclick="analisarLoteDO()">&#9733; Analisar selecionados</button>
<button class="btn" style="font-size:10px;padding:3px 10px;border-color:#5f6b7a;color:#5f6b7a" onclick="selecionarTodosDO()">Selecionar todos</button>
<button class="btn" style="font-size:10px;padding:3px 10px;border-color:#5f6b7a;color:#5f6b7a" onclick="_doSelecionados.clear();atualizarBarraSelDO();renderDOItens()">Limpar</button>
<span id="do-lote-status" style="font-size:11px;color:#e2b340"></span>
</div>

<div id="do-lista"></div>
</div>

</div>
<!-- fim .main -->

<div class="disc">
Este material foi gerado automaticamente a partir de documentos publicos oficiais e tem finalidade exclusivamente informativa. Pode haver limitacoes de extracao, resumo ou contexto. Recomenda-se consulta ao documento original.<br>
<a href="#" onclick="abrirEtica('limitacoes');return false">⚠ Limitações</a> &nbsp;|&nbsp;
<a href="#" onclick="abrirEtica('publico');return false">📖 Manual</a> &nbsp;|&nbsp;
<span class="dim">P.O.V.O. — AGPL-3.0 — <span data-cidade-nome>{{ municipio }}, {{ uf }}</span></span>
</div>

<div id="modal-etica" style="display:none;position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.85);z-index:200;align-items:flex-start;justify-content:center;padding:20px;overflow-y:auto">
<div style="background:#080c12;border:1px solid #3d9a6e;max-width:720px;width:100%;font-family:'JetBrains Mono',monospace;margin:auto">

<div style="background:#131920;padding:12px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e2730;position:sticky;top:0;z-index:10">
<span style="color:#e2b340;letter-spacing:1px;font-size:13px">[ MANUAL — P.O.V.O. v2.1 ]</span>
<button onclick="fecharEtica()" style="background:none;border:1px solid #5f6b7a;color:#5f6b7a;font-family:inherit;font-size:12px;cursor:pointer;padding:3px 10px">fechar</button>
</div>

<div style="display:flex;gap:0;border-bottom:1px solid #1e2730;overflow-x:auto">
<button class="etab" id="etab-limitacoes" onclick="mudarAba('limitacoes')">⚠ Limitações</button>
<button class="etab" id="etab-publico" onclick="mudarAba('publico')">Para o público</button>
<button class="etab" id="etab-ia" onclick="mudarAba('ia')">Para a IA</button>
<button class="etab" id="etab-metodologia" onclick="mudarAba('metodologia')">Metodologia</button>
<button class="etab" id="etab-tagueamento" onclick="mudarAba('tagueamento')">Tagueamento & Valores</button>
<button class="etab" id="etab-historico" onclick="mudarAba('historico')">Histórico</button>
</div>

<div id="etica-content" style="padding:20px;max-height:70vh;overflow-y:auto;line-height:1.8;font-size:13px;color:#c2c8d0"></div>

</div>
</div>

<script src="https://cdnjs.cloudflare.com/ajax/libs/tone/14.8.49/Tone.min.js"></script>
<script>
// === STATUS ===
const statusEl=document.getElementById('status-line');
const xabuBtn=document.getElementById('btn-xabu');
const devStats=document.getElementById('dev-stats');
const progFill=document.getElementById('progress-fill');
let evtSource=null;

function connectSSE(){
  if(evtSource)evtSource.close();
  evtSource=new EventSource('/api/status');
  evtSource.onmessage=function(e){
    const d=JSON.parse(e.data);
    if(d.level==='ping')return;
    const cls={start:'running',info:'running',ok:'ok',warn:'',error:'error',done:'ok',abort:'abort'}[d.level]||'';
    statusEl.className='status-line '+(cls||'');
    const pre=({ok:'[ok]',error:'[!!]',warn:'[--]',abort:'[XX]',start:'[>>]'})[d.level]||'[..]';
    statusEl.innerHTML='<span class="dim">['+d.time+']</span> '+pre+' '+d.msg;

    if(d.stats){
      const s=d.stats;
      devStats.style.display='flex';
      document.getElementById('ds-elapsed').textContent=s.elapsed+'s';
      document.getElementById('ds-pct').textContent=s.pct+'%';
      document.getElementById('ds-tokens').textContent=(s.tokens_in||0).toLocaleString()+' in / '+(s.tokens_out||0).toLocaleString()+' out';
      const costUsd=((s.tokens_in||0)*3/1e6+(s.tokens_out||0)*15/1e6);
      const costBrl=(costUsd*5.5).toFixed(2);
      document.getElementById('ds-cost').textContent='~R$ '+costBrl+' (~$'+costUsd.toFixed(3)+')';
      document.getElementById('ds-pdfs').textContent=s.pdfs||0;
      document.getElementById('ds-bytes').textContent=((s.bytes||0)/1024).toFixed(0)+' KB';
      document.getElementById('ds-erros').textContent=s.erros||0;
      progFill.style.width=(s.pct||0)+'%';
    }
    if(d.level==='done'||d.level==='abort'){setButtons(false);loadDados();progFill.style.width='100%';progFill.style.background=d.level==='abort'?'#e24b4a':'#3d9a6e'}

    // Atualiza indicador de status do sistema
    const sysEl=document.getElementById('sistema-status');
    if(sysEl){
      const estados={
        start:['ANALISANDO...','#e2b340','#5a4a1e'],
        info:['ANALISANDO...','#e2b340','#5a4a1e'],
        ok:['SISTEMA: OK','#3d9a6e','#1e3a28'],
        error:['ERRO','#e24b4a','#5a1e1e'],
        done:['SISTEMA: OK','#3d9a6e','#1e3a28'],
        abort:['XABU','#e24b4a','#5a1e1e'],
        warn:['ANALISANDO...','#e2b340','#5a4a1e'],
      };
      const [txt,cor,brd]=estados[d.level]||['SISTEMA: OK','#3d9a6e','#1e3a28'];
      sysEl.textContent=txt;
      sysEl.style.color=cor;
      sysEl.style.borderColor=brd;
    }

    // Banner persistente quando push falha por falta de auth git
    if(d.level==='warn' && d.msg && (d.msg.includes('autenticacao git') || d.msg.includes('nao foram compartilhados'))){
      let gb=document.getElementById('git-auth-banner');
      if(!gb){
        gb=document.createElement('div');
        gb.id='git-auth-banner';
        gb.style.cssText='border:1px solid #e2b340;background:#1a1608;padding:10px 14px;margin-bottom:12px;font-size:12px;line-height:1.8;position:relative';
        gb.innerHTML='<span style="color:#e2b340;font-weight:700">⚠ Publicação indisponível</span>'
          +'<span style="color:#9aa0a8"> — seus reports foram salvos localmente, mas não puderam ser compartilhados.</span><br>'
          +'<span class="dim">Para contribuir com a comunidade, configure autenticação git:</span><br>'
          +'<span style="color:#c2c8d0">1.</span> <span class="dim">Token GitHub:</span> <span style="color:#5b9bd5">git remote set-url origin https://&lt;TOKEN&gt;@github.com/usuario/repo.git</span><br>'
          +'<span style="color:#c2c8d0">2.</span> <span class="dim">Ou chave SSH:</span> <span style="color:#5b9bd5">git remote set-url origin git@github.com:usuario/repo.git</span><br>'
          +'<button onclick="this.parentElement.remove()" style="position:absolute;top:6px;right:8px;background:none;border:1px solid #5f6b7a;color:#5f6b7a;font-size:10px;cursor:pointer;padding:1px 6px">x</button>';
        const main=document.querySelector('.main');
        if(main)main.insertBefore(gb,main.firstChild);
      }
    }
  };
}
connectSSE();

// === SELETOR DE CIDADE ===
let cidadeAtiva = null;

function carregarCidades(){
  fetch('/api/cidades').then(r=>r.json()).then(d=>{
    const lista = document.getElementById('cidade-lista');
    if(!d.cidades || d.cidades.length===0){
      lista.innerHTML='<span class="dim">Nenhuma cidade disponivel</span>';
      return;
    }
    cidadeAtiva = d.cidade_ativa;
    let h='';
    d.cidades.forEach(c=>{
      const ativo = c.slug === cidadeAtiva;
      const statusColor = c.status==='ativo'?'#3d9a6e':c.status==='beta'?'#e2b340':'#5f6b7a';
      const borderColor = ativo?'#9b8ce8':'#1e2730';
      const bg = ativo?'#131920':'transparent';
      h+=`<button class="btn" onclick="selecionarCidade('${c.slug}')" `
        +`style="padding:12px 18px;font-size:13px;border-color:${borderColor};background:${bg}">`
        +`<span style="color:${statusColor};font-size:15px">${ativo?'&#9654; ':''}</span>`
        +`${c.nome}<span style="color:#5f6b7a">/${c.uf}</span>`
        +`<br><span style="font-size:10px;color:#5f6b7a">${c.descricao?c.descricao.substring(0,50):c.status}</span>`
        +`</button>`;
    });
    lista.innerHTML=h;

    // Se ja tem cidade ativa, mostra ferramentas e carrega dados
    if(cidadeAtiva){
      document.getElementById('ferramentas-sec').style.display='block';
      document.getElementById('cidade-sync-status').innerHTML=
        '<span style="color:#3d9a6e">&#9632;</span> <span class="dim">'+cidadeAtiva+' selecionada</span>';
      loadDados();
    }
  }).catch(()=>{
    document.getElementById('cidade-lista').innerHTML=
      '<span class="dim">Erro ao carregar cidades</span>';
  });
}

function selecionarCidade(slug){
  const statusEl=document.getElementById('cidade-sync-status');
  statusEl.innerHTML='<span class="amb">Sincronizando '+slug+'...</span>';
  document.getElementById('ferramentas-sec').style.display='none';

  fetch('/api/selecionar-cidade',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({slug:slug})
  }).then(r=>r.json()).then(d=>{
    if(d.ok){
      cidadeAtiva=slug;
      const sync=d.sync||{};
      let info=d.nome+'/'+d.uf;
      if(sync.novos>0) info+=' — '+sync.novos+' novos reports baixados';
      info+=' ('+sync.total_local+' reports locais)';
      statusEl.innerHTML='<span style="color:#3d9a6e">&#9632;</span> <span class="dim">'+info+'</span>';
      document.getElementById('ferramentas-sec').style.display='block';
      carregarCidades(); // refresh botoes
      loadDados();
    } else {
      statusEl.innerHTML='<span class="red">Erro: '+(d.error||'?')+'</span>';
    }
  }).catch(e=>{
    statusEl.innerHTML='<span class="red">Erro de conexao</span>';
  });
}

// Carrega cidades e notificacoes ao iniciar
carregarCidades();
carregarNotificacoes();

function carregarNotificacoes(){
  fetch('/api/notificacoes').then(r=>r.json()).then(d=>{
    const notifs=d.notificacoes||[];
    if(notifs.length===0)return;
    let banner=document.getElementById('notif-banner');
    if(!banner){
      banner=document.createElement('div');
      banner.id='notif-banner';
      banner.style.cssText='margin-bottom:12px';
      const main=document.querySelector('.main');
      if(main)main.insertBefore(banner,main.firstChild);
    }
    let h='';
    notifs.forEach(n=>{
      const cor=n.nivel==='urgente'?'#e24b4a':n.nivel==='warn'?'#e2b340':'#5b9bd5';
      const bg=n.nivel==='urgente'?'#1a0808':'#0a0e14';
      h+=`<div style="border:1px solid ${cor};background:${bg};padding:8px 12px;margin-bottom:6px;font-size:12px">`
        +`<span style="color:${cor};font-weight:700">[${n.nivel.toUpperCase()}]</span> `
        +`<span style="color:#c2c8d0">${n.titulo}</span> `
        +`<span class="dim">— ${n.mensagem}</span></div>`;
    });
    banner.innerHTML=h;
  }).catch(()=>{});
}

// === NAVEGAÇÃO FERRAMENTAS ===
const toolIds=['tool-monitor','tool-paginas-amarelas','tool-financeiro','tool-licitacoes','tool-diario'];
function abrirFerramenta(nome){
  document.getElementById('tela-inicial').style.display='none';
  toolIds.forEach(id=>{document.getElementById(id).style.display='none'});
  const el=document.getElementById('tool-'+nome);
  if(el){el.style.display='block'}
  if(nome==='monitor')loadDados();
  if(nome==='paginas-amarelas')loadPA();
  if(nome==='licitacoes')carregarLicitacoesCache();
  if(nome==='diario')carregarDOCache();
}

function atualizarPA(){
  document.getElementById('btn-pa-update').disabled=true;
  document.getElementById('pa-content').innerHTML='<span class="amb">Coletando dados... aguarde.</span>';
  fetch('/api/paginas-amarelas/atualizar').then(()=>{
    setTimeout(()=>{loadPA();document.getElementById('btn-pa-update').disabled=false},8000);
  });
}

function loadPA(){
  fetch('/api/paginas-amarelas').then(r=>r.json()).then(d=>{
    if(d.erro){document.getElementById('pa-content').innerHTML='<span class="dim">'+d.erro+' Clique "Atualizar dados".</span>';return}
    let h='';
    h+='<div class="dim" style="font-size:11px;margin-bottom:12px">Atualizado: '+(d.atualizado_em||'?')+' | <a href="#" onclick="atualizarPA();return false" style="color:#3d9a6e">atualizar</a></div>';

    // EXECUTIVO
    h+='<div class="sec"><div class="sec-h">EXECUTIVO</div>';
    const pref=d.executivo?.prefeito;
    if(pref){
      h+='<div style="padding:8px 0;border-bottom:1px solid #1e2730;margin-bottom:8px">';
      h+='<span style="color:#e2b340;font-weight:bold">'+pref.nome+'</span> <span class="dim">— '+pref.cargo+' ('+pref.mandato+')</span><br>';
      h+='<span class="dim" style="font-size:12px">'+pref.telefone+' | '+pref.email+'</span></div>';
    }
    const secs=d.executivo?.secretarias||[];
    secs.forEach(s=>{
      h+='<div style="padding:4px 0;border-bottom:1px solid #0a0e14;font-size:12px">';
      h+='<span style="color:#5b9bd5">'+s.nome+'</span>';
      if(s.responsavel)h+=' — <span style="color:#c2c8d0">'+s.responsavel+'</span>';
      h+='<br>';
      const info=[];
      if(s.telefone)info.push(s.telefone);
      if(s.email)info.push('<a href="mailto:'+s.email+'" style="color:#3d9a6e;text-decoration:none">'+s.email+'</a>');
      if(info.length)h+='<span class="dim">'+info.join(' | ')+'</span>';
      h+='</div>';
    });
    h+='</div>';

    // CAMARA
    h+='<div class="sec"><div class="sec-h">CÂMARA MUNICIPAL</div>';
    h+='<div class="dim" style="font-size:12px;margin-bottom:8px">'+d.camara.endereco+' | '+d.camara.telefone+'</div>';
    const vers=d.camara?.vereadores||[];
    h+='<div style="display:flex;flex-wrap:wrap;gap:10px">';
    vers.forEach(v=>{
      const foto=v.foto_url?'<img src="'+v.foto_url+'" style="width:48px;height:48px;object-fit:cover;border:1px solid #1e2730;margin-right:8px;float:left" onerror="this.style.display=\'none\'">':'';
      const partido=v.partido?' <span class="dim">('+v.partido+')</span>':'';
      const nota=v.nota?' <span class="amb" style="font-size:10px">'+v.nota+'</span>':'';
      const email=v.email?'<br><span class="dim" style="font-size:11px">'+v.email+'</span>':'';
      h+='<div style="background:#0a0e14;border:1px solid #1e2730;padding:8px;min-width:200px;flex:1;font-size:12px">';
      h+=foto;
      h+='<a href="'+v.perfil_url+'" target="_blank" style="color:#c2c8d0;text-decoration:none;font-weight:bold">'+v.nome+'</a>'+partido+nota+email;
      h+='<div style="clear:both"></div></div>';
    });
    h+='</div></div>';

    // CONTROLE EXTERNO
    h+='<div class="sec"><div class="sec-h">CONTROLE EXTERNO</div>';
    const ce=d.controle_externo||{};
    ['mp','defensoria','tce'].forEach(k=>{
      const c=ce[k];if(!c)return;
      h+='<div style="padding:6px 0;border-bottom:1px solid #0a0e14;font-size:12px">';
      h+='<span style="color:#e2b340">'+c.nome+'</span>';
      if(c.promotor)h+=' — <span style="color:#c2c8d0">'+c.promotor+'</span> <span class="dim">('+c.cargo+')</span>';
      h+='<br><span class="dim">';
      const info=[];
      if(c.telefone)info.push(c.telefone);
      if(c.email)info.push(c.email);
      if(c.endereco)info.push(c.endereco);
      if(c.nota)info.push(c.nota);
      h+=info.join(' | ')+'</span></div>';
    });
    h+='</div>';

    // SERVICOS
    h+='<div class="sec"><div class="sec-h">SERVICOS PUBLICOS</div>';
    const sv=d.servicos||{};
    Object.values(sv).forEach(s=>{
      h+='<div style="padding:4px 0;border-bottom:1px solid #0a0e14;font-size:12px">';
      h+='<span style="color:#3d9a6e">'+s.nome+'</span>';
      if(s.responsavel)h+=' — '+s.responsavel;
      const info=[];
      if(s.telefone)info.push(s.telefone);
      if(s.email)info.push(s.email);
      if(s.horario)info.push(s.horario);
      if(info.length)h+='<br><span class="dim">'+info.join(' | ')+'</span>';
      h+='</div>';
    });
    h+='</div>';

    document.getElementById('pa-content').innerHTML=h;
  }).catch(()=>{
    document.getElementById('pa-content').innerHTML='<span class="dim">Dados nao coletados. Clique "Atualizar dados".</span>';
  });
}
function voltarInicio(){
  toolIds.forEach(id=>{document.getElementById(id).style.display='none'});
  document.getElementById('tela-inicial').style.display='block';
}

function setButtons(r){
  document.querySelectorAll('.btn,.btn-local').forEach(b=>b.disabled=r);
  xabuBtn.style.display=r?'inline-block':'none';xabuBtn.disabled=false;
  if(r){progFill.style.width='0';progFill.style.background='#3d9a6e'}
}

function filtrarAlertas(fonte,btn){
  document.querySelectorAll('.alert-tab').forEach(t=>t.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.al-item').forEach(el=>{
    if(fonte==='todos'){el.style.display='';}
    else{el.style.display=el.dataset.fonte===fonte?'':'none';}
  });
}
function runPipeline(f){setButtons(true);fetch('/api/run/'+f)}
function runTesteInicial(){setButtons(true);fetch('/api/teste-inicial')}
function publicarReports(){setButtons(true);fetch('/api/publicar')}

let _licEditais=[];
let _licEditaisTodos=[];
let _licFiltroAtivo='todos';
let _licFiltroSetor='todos';
let _licFiltroTipoEdital='todos';
let _licCacheCarregado=false;
let _licOperando=false;
let _licFiltroBusca=false;
let _licOrdem='data_desc';
let _licBuscaTexto='';

function _licLock(on){
  _licOperando=on;
  document.querySelectorAll('#tool-licitacoes button').forEach(b=>{
    if(!b.dataset.licActive)b.disabled=on;
  });
}


function carregarLicitacoesCache(){
  // Defaults: último mês
  const elI=document.getElementById('lic-inicio');
  const elF=document.getElementById('lic-fim');
  if(!elI.value){
    const d=new Date();d.setDate(d.getDate()-30);
    elI.value=d.toISOString().split('T')[0];
  }
  if(!elF.value)elF.value=new Date().toISOString().split('T')[0];
  // Checa API key
  fetch('/api/config-check').then(r=>r.json()).then(d=>{
    document.getElementById('lic-apikey-aviso').style.display=d.api_key?'none':'block';
  }).catch(()=>{});
  const st=document.getElementById('lic-status');
  st.innerHTML='<span class="dim">Carregando dados...</span>';
  fetch('/api/licitacoes/index').then(r=>r.json()).then(d=>{
    if(d.ok&&d.editais&&d.editais.length>0){
      _licEditaisTodos=d.editais;
      _licEditais=d.editais;
      _licFiltroAtivo='todos';
      _licFiltroBusca=false;
      _licCacheCarregado=true;
      const dt=d.atualizado_em?(' — atualizado em '+d.atualizado_em.replace('T',' ').substring(0,16)):'';
      st.innerHTML='<span class="grn">'+d.total+' editais em cache'+dt+'</span>';
      montarFiltrosLic();
      renderLicitacoes();
    }else{
      st.innerHTML='<span class="dim">Nenhum dado em cache. Clique em Atualizar Varredura para buscar editais.</span>';
    }
  }).catch(()=>{
    st.innerHTML='<span class="dim">Sem cache. Clique em Atualizar Varredura.</span>';
  });
}

function buscarLicitacoes(){
  if(_licOperando)return;
  const btn=document.getElementById('btn-lic-buscar');
  const st=document.getElementById('lic-status');
  _licLock(true);btn.dataset.licActive='1';btn.disabled=false;btn.disabled=true;
  btn.innerHTML='&#8635; Buscando...';
  st.innerHTML='<span class="amb">Consultando portal de licitacoes...</span>';
  const di=document.getElementById('lic-inicio').value||'';
  const df=document.getElementById('lic-fim').value||'';
  fetch('/api/licitacoes/buscar',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({data_inicio:di,data_fim:df})
  }).then(r=>r.json()).then(d=>{
    delete btn.dataset.licActive;_licLock(false);
    btn.innerHTML='&#8635; Atualizar Varredura';
    if(d.error){st.innerHTML='<span class="red">[!!] '+d.error+'</span>';return;}
    const extra=d.total_index?' <span class="dim">('+d.total_index+' no index total)</span>':'';
    if(d.total_index)_licEditaisTodos=[];// force reload on next "exibir todos"
    if(d.editais&&d.editais.length>0){
      st.innerHTML='<span class="grn">'+d.total+' editais no periodo'+extra+'</span>';
      _licEditais=d.editais;
      _licFiltroBusca=true;
    }else{
      st.innerHTML='<span class="amb">Nenhum edital novo no periodo'+extra+'</span>';
    }
    _licFiltroAtivo='todos';
    _licFiltroSetor='todos';
    montarFiltrosLic();
    renderLicitacoes();
  }).catch(e=>{
    delete btn.dataset.licActive;_licLock(false);
    btn.innerHTML='&#8635; Atualizar Varredura';
    st.innerHTML='<span class="red">Erro de conexao</span>';
  });
}

const _setorNomes={saude:'Saúde',educacao:'Educação',meio_ambiente:'Meio Ambiente',infraestrutura:'Infraestrutura',administracao:'Administração',assistencia_social:'Assistência Social',cultura_turismo:'Cultura/Turismo',seguranca:'Segurança'};

function montarFiltrosLic(){
  const tipos={};const setores={};const tiposEdital={};
  _licEditais.forEach(ed=>{
    const t=ed.tipo_objeto||'OUTRO';
    tipos[t]=(tipos[t]||0)+1;
    const s=ed.setor||'';
    if(s)setores[s]=(setores[s]||0)+1;
    const te=ed.tipo_edital||'?';
    tiposEdital[te]=(tiposEdital[te]||0)+1;
  });
  // Filtro tipo edital (Licitação, Compra Direta, Chamamento)
  const tediv=document.getElementById('lic-filtro-tipo-edital');
  let teh='<button class="alert-tab'+ (_licFiltroTipoEdital==='todos'?' active':'')+'" onclick="filtrarLicTipoEdital(\'todos\',this)">TODOS ('+_licEditais.length+')</button>';
  Object.entries(tiposEdital).sort((a,b)=>b[1]-a[1]).forEach(([te,n])=>{
    teh+='<button class="alert-tab'+(te===_licFiltroTipoEdital?' active':'')+'" onclick="filtrarLicTipoEdital(\''+te+'\',this)">'+te+' ('+n+')</button>';
  });
  tediv.innerHTML=teh;
  // Filtro natureza
  const div=document.getElementById('lic-filtro-btns');
  let h='<button class="alert-tab'+(_licFiltroAtivo==='todos'?' active':'')+'" onclick="filtrarLic(\'todos\',this)">TODOS ('+_licEditais.length+')</button>';
  Object.entries(tipos).sort((a,b)=>b[1]-a[1]).forEach(([t,n])=>{
    h+='<button class="alert-tab'+(t===_licFiltroAtivo?' active':'')+'" onclick="filtrarLic(\''+t+'\',this)">'+t+' ('+n+')</button>';
  });
  div.innerHTML=h;
  // Filtro setor
  const sdiv=document.getElementById('lic-filtro-setor');
  let sh='<button class="alert-tab'+(_licFiltroSetor==='todos'?' active':'')+'" onclick="filtrarLicSetor(\'todos\',this)">TODOS</button>';
  Object.entries(setores).sort((a,b)=>b[1]-a[1]).forEach(([s,n])=>{
    const nome=_setorNomes[s]||s;
    sh+='<button class="alert-tab'+(s===_licFiltroSetor?' active':'')+'" onclick="filtrarLicSetor(\''+s+'\',this)">'+nome+' ('+n+')</button>';
  });
  sdiv.innerHTML=sh;
  // Ordenação
  const odiv=document.getElementById('lic-ordenar');
  const ordens=[['data_desc','Data ↓'],['data_asc','Data ↑'],['valor_desc','Valor ↓'],['valor_asc','Valor ↑']];
  let oh='';
  ordens.forEach(([k,label])=>{
    oh+='<button class="alert-tab'+(k===_licOrdem?' active':'')+'" onclick="ordenarLic(\''+k+'\',this)">'+label+'</button>';
  });
  odiv.innerHTML=oh;
  document.getElementById('lic-filtros').style.display='block';
  document.getElementById('lic-busca-local').style.display='block';
  document.getElementById('lic-disclaimer').style.display='block';
  atualizarFiltrosSalvosBtn();
  atualizarSomaLic();
  atualizarAcoesLoteLic();
}

// === BUSCA LOCAL POR TEXTO ===
function filtrarLicBusca(){
  const input=document.getElementById('lic-busca-texto');
  const limpar=document.getElementById('lic-busca-limpar');
  _licBuscaTexto=input.value.trim();
  limpar.style.display=_licBuscaTexto?'block':'none';
  const res=document.getElementById('lic-busca-resultado');
  if(_licBuscaTexto){
    const n=_licFiltrados().length;
    res.innerHTML=n+' edital(is) encontrado(s) para "<span style="color:#e2b340">'+_licBuscaTexto+'</span>"';
  }else{
    res.innerHTML='';
  }
  montarFiltrosLic();
  renderLicitacoes();
}

// === FILTROS SALVOS (localStorage) ===
function _getFiltrosSalvos(){
  try{return JSON.parse(localStorage.getItem('povo_lic_filtros')||'[]')}catch(e){return[]}
}
function _setFiltrosSalvos(arr){
  localStorage.setItem('povo_lic_filtros',JSON.stringify(arr));
}

function salvarFiltroBusca(){
  const texto=document.getElementById('lic-busca-texto').value.trim();
  if(!texto){
    document.getElementById('lic-busca-texto').style.borderColor='#e24b4a';
    setTimeout(()=>{document.getElementById('lic-busca-texto').style.borderColor='#1e2730'},1500);
    return;
  }
  const filtros=_getFiltrosSalvos();
  if(filtros.some(f=>f.texto===texto)){
    document.getElementById('lic-busca-resultado').innerHTML='<span style="color:#e2b340">Filtro "'+texto+'" já existe</span>';
    return;
  }
  filtros.push({
    texto:texto,
    tipo:_licFiltroAtivo,
    setor:_licFiltroSetor,
    tipoEdital:_licFiltroTipoEdital,
    data:new Date().toISOString().split('T')[0],
    resultados:_licFiltrados().length
  });
  _setFiltrosSalvos(filtros);
  atualizarFiltrosSalvosBtn();
  document.getElementById('lic-busca-resultado').innerHTML='<span style="color:#3d9a6e">Filtro "'+texto+'" salvo</span>';
}

function atualizarFiltrosSalvosBtn(){
  const filtros=_getFiltrosSalvos();
  const btn=document.getElementById('btn-filtros-salvos');
  if(filtros.length>0){
    btn.style.display='inline-block';
    btn.textContent='\uD83D\uDCC1 Filtros salvos ('+filtros.length+')';
  }else{
    btn.style.display='none';
  }
}

function toggleFiltrosSalvos(){
  const el=document.getElementById('lic-filtros-salvos');
  if(el.style.display==='block'){el.style.display='none';return;}
  const filtros=_getFiltrosSalvos();
  if(!filtros.length){el.style.display='none';return;}
  let h='<div style="color:#9b8ce8;font-size:10px;letter-spacing:1px;margin-bottom:6px">FILTROS SALVOS</div>';
  filtros.forEach((f,i)=>{
    const extra=f.tipo&&f.tipo!=='todos'?' | '+f.tipo:'';
    const extra2=f.setor&&f.setor!=='todos'?' | '+(_setorNomes[f.setor]||f.setor):'';
    h+='<div style="display:flex;justify-content:space-between;align-items:center;padding:4px 0;border-bottom:1px solid #131920">'
      +'<a href="#" onclick="aplicarFiltroSalvo('+i+');return false" style="color:#c2c8d0;text-decoration:none;font-size:12px">'
      +'<span style="color:#e2b340">'+f.texto+'</span>'
      +'<span class="dim"> — '+f.data+extra+extra2+'</span></a>'
      +'<button onclick="removerFiltroSalvo('+i+')" style="background:none;border:none;color:#5f6b7a;cursor:pointer;font-size:11px;padding:2px 6px" title="Remover filtro">✕</button>'
      +'</div>';
  });
  el.innerHTML=h;
  el.style.display='block';
}

function aplicarFiltroSalvo(idx){
  const filtros=_getFiltrosSalvos();
  const f=filtros[idx];
  if(!f)return;
  document.getElementById('lic-busca-texto').value=f.texto;
  _licBuscaTexto=f.texto;
  document.getElementById('lic-busca-limpar').style.display='block';
  if(f.tipo)_licFiltroAtivo=f.tipo;
  if(f.setor)_licFiltroSetor=f.setor;
  if(f.tipoEdital)_licFiltroTipoEdital=f.tipoEdital;
  montarFiltrosLic();
  renderLicitacoes();
  const n=_licFiltrados().length;
  document.getElementById('lic-busca-resultado').innerHTML=n+' edital(is) para "<span style="color:#e2b340">'+f.texto+'</span>"';
  document.getElementById('lic-filtros-salvos').style.display='none';
}

function removerFiltroSalvo(idx){
  const filtros=_getFiltrosSalvos();
  filtros.splice(idx,1);
  _setFiltrosSalvos(filtros);
  atualizarFiltrosSalvosBtn();
  if(filtros.length>0){toggleFiltrosSalvos();toggleFiltrosSalvos();}
  else{document.getElementById('lic-filtros-salvos').style.display='none';}
}

function filtrarLic(tipo,btn){
  document.querySelectorAll('#lic-filtro-btns .alert-tab').forEach(t=>t.classList.remove('active'));
  btn.classList.add('active');
  _licFiltroAtivo=tipo;
  renderLicitacoes();atualizarSomaLic();atualizarAcoesLoteLic();
}

function filtrarLicSetor(setor,btn){
  document.querySelectorAll('#lic-filtro-setor .alert-tab').forEach(t=>t.classList.remove('active'));
  btn.classList.add('active');
  _licFiltroSetor=setor;
  renderLicitacoes();atualizarSomaLic();atualizarAcoesLoteLic();
}

function filtrarLicTipoEdital(tipo,btn){
  document.querySelectorAll('#lic-filtro-tipo-edital .alert-tab').forEach(t=>t.classList.remove('active'));
  btn.classList.add('active');
  _licFiltroTipoEdital=tipo;
  renderLicitacoes();atualizarSomaLic();atualizarAcoesLoteLic();
}

function ordenarLic(ordem,btn){
  document.querySelectorAll('#lic-ordenar .alert-tab').forEach(t=>t.classList.remove('active'));
  btn.classList.add('active');
  _licOrdem=ordem;
  renderLicitacoes();
}

function _parseValor(v){
  if(!v)return 0;
  const m=v.replace(/[R$\s.]/g,'').replace(',','.');
  const n=parseFloat(m);
  return isNaN(n)?0:n;
}

function _licFiltrados(){
  let arr=_licEditais.filter(e=>{
    if(_licFiltroTipoEdital!=='todos'&&(e.tipo_edital||'')!==_licFiltroTipoEdital)return false;
    if(_licFiltroAtivo!=='todos'&&e.tipo_objeto!==_licFiltroAtivo)return false;
    if(_licFiltroSetor!=='todos'&&(e.setor||'')!==_licFiltroSetor)return false;
    if(_licBuscaTexto){
      const q=_licBuscaTexto.toLowerCase();
      let _empresas='';if(e.contratos)e.contratos.forEach(c=>{_empresas+=' '+(c.empresa||'')});
      const txt=((e.titulo||'')+' '+(e.descricao||'')+' '+(e.objeto||'')+' '+(e.modalidade||'')+' '+(e.num_processo||'')+' '+(e.num_edital||'')+_empresas).toLowerCase();
      if(!txt.includes(q))return false;
    }
    return true;
  });
  if(_licOrdem==='data_desc')arr.sort((a,b)=>(b.data_publicacao||'').localeCompare(a.data_publicacao||''));
  else if(_licOrdem==='data_asc')arr.sort((a,b)=>(a.data_publicacao||'').localeCompare(b.data_publicacao||''));
  else if(_licOrdem==='valor_desc')arr.sort((a,b)=>_parseValor(b.valor_estimado)-_parseValor(a.valor_estimado));
  else if(_licOrdem==='valor_asc')arr.sort((a,b)=>_parseValor(a.valor_estimado)-_parseValor(b.valor_estimado));
  return arr;
}

function _parseValorBR(v){
  if(!v||typeof v!=='string')return 0;
  const m=v.replace(/[R$\s.]/g,'').replace(',','.');
  const n=parseFloat(m);
  return isNaN(n)?0:n;
}
function atualizarSomaLic(){
  let somaEst=0,countEst=0,somaCt=0,countCt=0,somaAd=0,countAd=0;
  _licFiltrados().forEach(ed=>{
    const ve=_parseValorBR(ed.valor_estimado);
    if(ve>0){somaEst+=ve;countEst++;}
    const vc=_parseValorBR(ed.valor_contratado);
    if(vc>0){somaCt+=vc;countCt++;}
    const va=_parseValorBR(ed.valor_aditivos);
    if(va>0){somaAd+=va;countAd++;}
  });
  const el=document.getElementById('lic-soma');
  const fmt=v=>v.toLocaleString('pt-BR',{minimumFractionDigits:2});
  let h='';
  if(countEst>0)h+='Estimado ('+countEst+'): <span style="color:#e2b340">R$ '+fmt(somaEst)+'</span>';
  if(countCt>0){
    if(h)h+=' &nbsp;|&nbsp; ';
    h+='Contratado ('+countCt+'): <span style="color:#3d9a6e">R$ '+fmt(somaCt)+'</span>';
    if(countAd>0){
      h+=' <span class="dim">+ aditivos ('+countAd+'):</span> <span style="color:#e2b340">R$ '+fmt(somaAd)+'</span>';
      h+=' <span class="dim">=</span> <span style="color:#3d9a6e;font-weight:500">R$ '+fmt(somaCt+somaAd)+'</span>';
    }
  }
  el.innerHTML=h;
}

function exibirTodosLic(){
  const st=document.getElementById('lic-status');
  if(_licEditaisTodos.length>0){
    _licEditais=_licEditaisTodos;
    _licFiltroBusca=false;
    st.innerHTML='<span class="grn">'+_licEditais.length+' editais (todos)</span>';
    _licFiltroAtivo='todos';_licFiltroSetor='todos';
    montarFiltrosLic();renderLicitacoes();
  }else{
    // Recarrega do cache
    st.innerHTML='<span class="dim">Carregando todos...</span>';
    fetch('/api/licitacoes/index').then(r=>r.json()).then(d=>{
      if(d.ok&&d.editais){
        _licEditaisTodos=d.editais;
        _licEditais=d.editais;
        _licFiltroBusca=false;
        st.innerHTML='<span class="grn">'+d.total+' editais (todos)</span>';
        _licFiltroAtivo='todos';_licFiltroSetor='todos';
        montarFiltrosLic();renderLicitacoes();
      }
    });
  }
}

function atualizarAcoesLoteLic(){
  const filtrados=_licFiltrados();
  const semDetalhes=filtrados.filter(e=>!e.valor_estimado&&!e.valor_contratado&&!e._sem_valor);
  const semValorIA=filtrados.filter(e=>e._sem_valor&&!e.valor_estimado&&!e.valor_contratado);
  const div=document.getElementById('lic-acoes-lote');
  let h='';
  if(_licFiltroBusca){
    h+='<button class="btn" style="font-size:11px;padding:4px 12px;border-color:#5b9bd5;color:#5b9bd5" onclick="exibirTodosLic()">Exibir todos do index</button> ';
  }
  if(semDetalhes.length>0){
    h+='<button class="btn" style="font-size:11px;padding:4px 12px;border-color:#e2b340;color:#e2b340" onclick="obterDetalhesLote(this)">Obter detalhes — '+semDetalhes.length+' editais</button> ';
  }
  if(semValorIA.length>0){
    h+='<button class="btn" style="font-size:11px;padding:4px 12px;border-color:#9b8ce8;color:#9b8ce8" onclick="extrairValorIALote(this)">Extrair via IA — '+semValorIA.length+' editais (custo adicional)</button>';
  }
  div.innerHTML=h;
}

async function obterDetalhesLote(btn){
  if(_licOperando)return;
  const filtrados=_licFiltrados();
  const pendentes=filtrados.filter(e=>!e.valor_estimado&&!e.valor_contratado&&!e._sem_valor);
  if(!pendentes.length)return;
  _licLock(true);btn.dataset.licActive='1';btn.disabled=false;btn.disabled=true;
  const total=pendentes.length;
  for(let i=0;i<total;i++){
    btn.textContent='Obtendo '+(i+1)+'/'+total+'...';
    try{
      const r=await fetch('/api/licitacoes/detalhes/'+pendentes[i].id,{method:'POST'});
      const d=await r.json();
      if(d.ok&&d.edital){
        const idx=_licEditais.findIndex(e=>e.id===pendentes[i].id);
        if(idx>=0){
          _licEditais[idx]=d.edital;
          if(!d.edital.valor_estimado&&!d.edital.valor_contratado&&!(d.edital.contratos&&d.edital.contratos.length))_licEditais[idx]._sem_valor=true;
        }
      }
    }catch(e){}
  }
  delete btn.dataset.licActive;_licLock(false);
  btn.textContent='Concluido';
  renderLicitacoes();atualizarSomaLic();atualizarAcoesLoteLic();
}

async function extrairValorIALote(btn){
  if(_licOperando)return;
  const filtrados=_licFiltrados();
  const pendentes=filtrados.filter(e=>e._sem_valor&&!e.valor_estimado&&!e.valor_contratado);
  if(!pendentes.length)return;
  _licLock(true);btn.dataset.licActive='1';btn.disabled=false;btn.disabled=true;
  const total=pendentes.length;
  let achados=0;
  for(let i=0;i<total;i++){
    btn.textContent='IA '+(i+1)+'/'+total+'...';
    try{
      const r=await fetch('/api/licitacoes/extrair-valor-ia/'+pendentes[i].id,{method:'POST'});
      const d=await r.json();
      if(d.ok&&d.edital){
        const idx=_licEditais.findIndex(e=>e.id===pendentes[i].id);
        if(idx>=0)_licEditais[idx]=d.edital;
        if(d.edital.valor_estimado)achados++;
      }
    }catch(e){}
  }
  delete btn.dataset.licActive;_licLock(false);
  btn.textContent='Concluido ('+achados+'/'+total+' valores)';
  renderLicitacoes();atualizarSomaLic();atualizarAcoesLoteLic();
}

function renderLicitacoes(){
  const el=document.getElementById('lic-lista');
  const editais=_licFiltrados();
  if(!editais.length){el.innerHTML='<span class="dim">Nenhum edital encontrado.</span>';return;}
  let h='';
  editais.forEach((ed,idx)=>{
    const sit=ed.situacao||'?';
    const sitCor=sit==='Aberto'?'#3d9a6e':sit==='Homologado'?'#5b9bd5':sit.includes('Revog')||sit.includes('Anulad')?'#e24b4a':'#e2b340';
    const modAbrev=ed.modalidade_abrev||ed.modalidade||'';
    const docsId='lic-docs-'+ed.id;
    const nDocs=(ed.documentos||[]).length;
    const valor=ed.valor_estimado||'';
    const tipo=ed.tipo_objeto||'';
    const subtipo=ed.subtipo_objeto||'';
    const desc=ed.descricao||'';
    h+='<div class="sec" style="padding:10px 14px;cursor:pointer" onclick="var el=document.getElementById(\''+docsId+'\');el.style.display=el.style.display===\'none\'?\'block\':\'none\'">';
    // Header: [STATUS] PE 018/2026                    data | N docs
    h+='<div style="display:flex;justify-content:space-between;align-items:center">';
    h+='<div><span style="color:'+sitCor+';font-size:10px;border:1px solid '+sitCor+';padding:0 4px">'+sit+'</span> ';
    h+='<span style="color:#9b8ce8;font-weight:bold">'+modAbrev+'</span> ';
    h+='<span style="color:#c2c8d0">'+ed.titulo+'</span></div>';
    h+='<span class="dim" style="font-size:10px;white-space:nowrap">'+ed.data_publicacao+' | '+nDocs+' docs</span></div>';
    // Descrição + tipo + valor
    if(desc){
      h+='<div style="color:#9aa0a8;font-size:12px;margin-top:4px;line-height:1.5">'+desc+'</div>';
    }
    h+='<div style="margin-top:4px;display:flex;gap:12px;font-size:11px;flex-wrap:wrap">';
    const _tm=ed._tag_manual||{};
    if(tipo){
      const _tipoStyle=_tm.tipo_objeto?'color:#5b9bd5;border-bottom:1px dotted #5b9bd5':'color:#5b9bd5';
      h+='<span><span class="dim">Tipo:</span> <span style="'+_tipoStyle+';cursor:pointer" onclick="event.stopPropagation();abrirCorrecaoTag(\''+ed.id+'\',\'tipo_objeto\',\''+tipo+'\',event)">'+tipo+(_tm.tipo_objeto?' <span style="font-size:9px;color:#5f6b7a">&#9998;</span>':'')+'</span>';
      if(subtipo&&subtipo!=='geral'){
        const _subStyle=_tm.subtipo_objeto?'color:#5b9bd5;border-bottom:1px dotted #5b9bd5':'color:#5b9bd5';
        h+=' / <span data-subtipo-trigger="'+ed.id+'" style="'+_subStyle+';cursor:pointer" onclick="event.stopPropagation();abrirCorrecaoTag(\''+ed.id+'\',\'subtipo_objeto\',\''+subtipo+'\',event)">'+subtipo+(_tm.subtipo_objeto?' <span style="font-size:9px;color:#5f6b7a">&#9998;</span>':'')+'</span>';
      }else{
        h+=' / <span data-subtipo-trigger="'+ed.id+'" style="color:#5f6b7a;cursor:pointer;font-style:italic" onclick="event.stopPropagation();abrirCorrecaoTag(\''+ed.id+'\',\'subtipo_objeto\',\'\',event)">subtipo</span>';
      }
      h+='</span>';
    }
    const setor=ed.setor?(_setorNomes[ed.setor]||ed.setor):'';
    if(setor){
      const _setStyle=_tm.setor?'color:#9b8ce8;border-bottom:1px dotted #9b8ce8':'color:#9b8ce8';
      h+='<span><span class="dim">Setor:</span> <span style="'+_setStyle+';cursor:pointer" onclick="event.stopPropagation();abrirCorrecaoTag(\''+ed.id+'\',\'setor\',\''+ed.setor+'\',event)">'+setor+(_tm.setor?' <span style="font-size:9px;color:#5f6b7a">&#9998;</span>':'')+'</span></span>';
    }
    if(ed.julgamento)h+='<span><span class="dim">Julg:</span> '+ed.julgamento+'</span>';
    // Valores: Estimado / Contratado
    const vc=ed.valor_contratado||'';
    const _vf=ed.valor_fonte||'';
    if(valor||vc){
      h+='<span>';
      if(valor){
        h+='<span class="dim" style="cursor:pointer;text-decoration:underline dotted;text-underline-offset:2px" onclick="event.stopPropagation();reclassificarValor(\''+ed.id+'\',\'estimado\')" title="Clique para mudar para Contratado">Estimado:</span> <span style="color:#e2b340">'+valor+'</span>';
        if(_vf==='humano')h+=' <span style="color:#3d9a6e;font-size:9px" title="Valor apontado por usuario">(humano &#9998;)</span>';
        else if(ed.valor_llm)h+=' <span style="color:#9b8ce8;font-size:9px">(IA)</span>';
      }
      if(valor&&vc)h+=' <span class="dim">|</span> ';
      if(vc){
        h+='<span class="dim" style="cursor:pointer;text-decoration:underline dotted;text-underline-offset:2px" onclick="event.stopPropagation();reclassificarValor(\''+ed.id+'\',\'contratado\')" title="Clique para mudar para Estimado">Contratado:</span> <span style="color:#3d9a6e">'+vc+'</span>';
        if(ed.valor_aditivos)h+=' <span class="dim">+ aditivos</span> <span style="color:#e2b340">'+ed.valor_aditivos+'</span>';
        if(ed.valor_total_contratos)h+=' <span class="dim">= </span><span style="color:#e2b340;font-weight:500">'+ed.valor_total_contratos+'</span>';
      }
      h+=' <span style="color:#5f6b7a;cursor:pointer;font-size:9px;margin-left:4px" onclick="event.stopPropagation();abrirApontarValor(\''+ed.id+'\')" title="Corrigir valor">&#9998;</span>';
      h+='</span>';
    }else if(ed._sem_valor){
      h+='<span><span class="dim">Valor:</span> <span style="color:#e24b4a;font-size:11px">nao localizado</span> ';
      h+='<span style="color:#3d9a6e;cursor:pointer;text-decoration:underline;font-size:11px" onclick="event.stopPropagation();abrirApontarValor(\''+ed.id+'\')">Apontar valor</span> ';
      h+='<span style="color:#9b8ce8;cursor:pointer;text-decoration:underline;font-size:11px" onclick="event.stopPropagation();extrairValorIA(\''+ed.id+'\',this)">Extrair via LLM</span>';
      h+=' <a href="'+ed.url+'" target="_blank" style="color:#5f6b7a;font-size:10px;margin-left:4px">ver original</a></span>';
    }else{
      h+='<span><span class="dim">Valor:</span> <span style="color:#e2b340;cursor:pointer;text-decoration:underline" onclick="event.stopPropagation();obterDetalhesLic(\''+ed.id+'\',this)">obter detalhes</span>';
      h+=' <span style="color:#3d9a6e;cursor:pointer;text-decoration:underline;font-size:11px;margin-left:6px" onclick="event.stopPropagation();abrirApontarValor(\''+ed.id+'\')">Apontar valor</span></span>';
    }
    const secs=ed.secretarias||[];
    if(secs.length>1){
      const _secsId='secs-'+ed.id;
      h+='<span><span class="dim">Secret:</span> '+secs[0]+' <span style="color:#9b8ce8;cursor:pointer;font-size:10px" onclick="event.stopPropagation();var el=document.getElementById(\''+_secsId+'\');if(el.style.display===\'none\'){el.style.display=\'inline\';this.textContent=\'[-]\'}else{el.style.display=\'none\';this.textContent=\'+'+( secs.length-1)+'\'}">'+'+'+(secs.length-1)+'</span>'
        +'<span id="'+_secsId+'" style="display:none">, '+secs.slice(1).join(', ')+'</span></span>';
    }else if(secs.length===1)h+='<span><span class="dim">Secret:</span> '+secs[0]+'</span>';
    else if(ed.secretaria)h+='<span><span class="dim">Secret:</span> '+ed.secretaria+'</span>';
    // Contratos + Aditivos
    const cts=ed.contratos||[];
    if(cts.length>0){
      const ctsId='lic-cts-'+ed.id;
      const totalAd=cts.reduce((n,c)=>(c.aditivos||[]).length+n,0);
      h+='<br><span style="font-size:10px">';
      // Resumo
      h+='<span class="dim">Contratos:</span> <span style="color:#3d9a6e">'+cts.length+'</span>';
      if(ed.valor_contratado)h+=' <span class="dim">|</span> <span style="color:#3d9a6e">'+ed.valor_contratado+'</span>';
      if(totalAd>0){
        h+=' <span class="dim">|</span> <span style="color:#e2b340">'+totalAd+' aditivo'+(totalAd>1?'s':'')+'</span>';
        if(ed.valor_aditivos)h+=' (<span style="color:#e2b340">'+ed.valor_aditivos+'</span>)';
        if(ed.valor_total_contratos)h+=' <span class="dim">| Total:</span> <span style="color:#e2b340;font-weight:500">'+ed.valor_total_contratos+'</span>';
      }
      if(cts.length<=3){
        // Mostra inline se poucos
        cts.forEach(ct=>{
          h+='<br><span class="dim" style="margin-left:8px">'+( ct.numero||'?')+'</span> <span style="color:#3d9a6e">'+(ct.valor||'')+'</span>';
          if(ct.situacao)h+=' <span class="dim">'+ct.situacao+'</span>';
          if(ct.empresa)h+=' — <span style="color:#c2c8d0">'+ct.empresa.substring(0,40)+'</span>';
          if(ct.pdf_url)h+=' <a href="'+ct.pdf_url+'" target="_blank" style="color:#5f6b7a;font-size:9px">[PDF]</a>';
          (ct.aditivos||[]).forEach(ad=>{
            h+='<br><span style="margin-left:16px;color:#e2b340">↳ Aditivo '+(ad.numero||'')+(ad.ano?' ('+ad.ano+')':'')+'</span>';
            if(ad.valor)h+=' <span style="color:#e2b340">'+ad.valor+'</span>';
            else h+=' <span class="dim">sem valor</span>';
            if(ad.justificativa)h+=' <span class="dim">— '+ad.justificativa.substring(0,60)+'</span>';
            if(ad.pdf_url)h+=' <a href="'+ad.pdf_url+'" target="_blank" style="color:#5f6b7a;font-size:9px">[PDF]</a>';
          });
        });
      }else{
        // Expandível se muitos
        h+=' <span style="color:#9b8ce8;cursor:pointer;text-decoration:underline" onclick="event.stopPropagation();var el=document.getElementById(\''+ctsId+'\');el.style.display=el.style.display===\'none\'?\'block\':\'none\'">ver detalhes</span>';
        h+='<div id="'+ctsId+'" style="display:none;margin-top:4px;margin-left:8px;border-left:1px solid #1e2730;padding-left:8px">';
        cts.forEach(ct=>{
          h+='<div style="padding:2px 0"><span class="dim">'+(ct.numero||'?')+'</span> <span style="color:#3d9a6e">'+(ct.valor||'')+'</span>';
          if(ct.situacao)h+=' <span class="dim">'+ct.situacao+'</span>';
          if(ct.empresa)h+=' — <span style="color:#c2c8d0">'+ct.empresa.substring(0,40)+'</span>';
          if(ct.pdf_url)h+=' <a href="'+ct.pdf_url+'" target="_blank" style="color:#5f6b7a;font-size:9px">[PDF]</a>';
          (ct.aditivos||[]).forEach(ad=>{
            h+='<div style="margin-left:8px;color:#e2b340">↳ Aditivo '+(ad.numero||'')+(ad.ano?' ('+ad.ano+')':'');
            if(ad.valor)h+=' '+ad.valor;
            if(ad.justificativa)h+=' <span class="dim">— '+ad.justificativa.substring(0,60)+'</span>';
            if(ad.pdf_url)h+=' <a href="'+ad.pdf_url+'" target="_blank" style="color:#5f6b7a;font-size:9px">[PDF]</a>';
            h+='</div>';
          });
          h+='</div>';
        });
        h+='</div>';
      }
      h+='</span>';
    }
    h+='</div>';
    // Docs expandível
    h+='<div id="'+docsId+'" style="display:none;margin-top:8px;padding-top:8px;border-top:1px solid #1e2730">';
    (ed.documentos||[]).forEach(doc=>{
      const tp=doc.tipo==='edital'?'<span class="grn">[EDITAL]</span>':doc.tipo==='ata'?'<span class="blu">[ATA]</span>':'<span class="dim">['+doc.tipo.toUpperCase()+']</span>';
      h+='<div style="padding:3px 0;font-size:12px">'+tp+' <a href="'+doc.url+'" target="_blank" style="color:#5b9bd5;text-decoration:none">'+doc.nome.substring(0,60)+'</a>';
      if(doc.tamanho)h+=' <span class="dim">('+doc.tamanho+')</span>';
      h+='</div>';
    });
    h+='<div style="margin-top:6px;display:flex;gap:8px;flex-wrap:wrap">';
    h+='<a href="'+ed.url+'" target="_blank" class="btn" style="font-size:10px;padding:3px 10px;text-decoration:none">Ver no site</a>';
    h+='<button class="btn btn-grn" style="font-size:10px;padding:3px 10px" onclick="event.stopPropagation();offlineLic(\''+ed.id+'\',this)">Disponibilizar Offline</button>';
    h+='</div></div></div>';
  });
  el.innerHTML=h;
}

function obterDetalhesLic(id,btn){
  if(btn.tagName==='SPAN')btn.textContent='extraindo...';
  else{btn.disabled=true;btn.textContent='Extraindo...';}
  fetch('/api/licitacoes/detalhes/'+id,{method:'POST'}).then(r=>r.json()).then(d=>{
    if(d.ok&&d.edital){
      const ed=d.edital;
      const idx=_licEditais.findIndex(e=>e.id===id);
      if(idx>=0)_licEditais[idx]=ed;
      // Se não achou valor, marca pra mostrar alerta
      if(!ed.valor_estimado&&!ed.valor_contratado){
        if(idx>=0)_licEditais[idx]._sem_valor=true;
      }
      renderLicitacoes();
      atualizarSomaLic(_licFiltroAtivo);
    }else{
      if(btn.tagName==='SPAN')btn.innerHTML='<a href="javascript:void(0)" style="color:#e24b4a">erro — ver original</a>';
      else{btn.disabled=false;btn.textContent='Erro';}
    }
  }).catch(()=>{
    if(btn.tagName==='SPAN')btn.textContent='erro';
    else{btn.disabled=false;btn.textContent='Erro';}
  });
}

function extrairValorIA(id,btn){
  btn.textContent='extraindo via IA...';btn.style.color='#e2b340';
  fetch('/api/licitacoes/extrair-valor-ia/'+id,{method:'POST'}).then(r=>r.json()).then(d=>{
    if(d.ok&&d.edital){
      const ed=d.edital;
      const idx=_licEditais.findIndex(e=>e.id===id);
      if(idx>=0)_licEditais[idx]=ed;
      renderLicitacoes();
      atualizarSomaLic(_licFiltroAtivo);
    }else{
      btn.textContent='erro — '+((d||{}).error||'tente novamente');btn.style.color='#e24b4a';
    }
  }).catch(()=>{btn.textContent='erro de conexao';btn.style.color='#e24b4a';});
}

function offlineLic(id,btn){
  btn.disabled=true;btn.textContent='Baixando...';
  fetch('/api/licitacoes/offline/'+id,{method:'POST'}).then(r=>r.json()).then(d=>{
    btn.disabled=false;
    if(d.ok){btn.textContent='Offline OK';btn.style.borderColor='#3d9a6e';}
    else{btn.textContent='Erro';btn.style.borderColor='#e24b4a';}
  }).catch(()=>{btn.disabled=false;btn.textContent='Erro';});
}
// === CORRECAO DE TAGS ===
const _tagOpcoes={
  tipo_objeto:['ALIENACAO','CREDENCIAMENTO','LOCACAO','OBRA','AQUISICAO','SERVICO'],
  subtipo_objeto:{
    OBRA:['pavimentacao','reforma','construcao','drenagem','iluminacao','saneamento'],
    AQUISICAO:['medicamento','equipamento','veiculo','uniforme','material','alimento'],
    SERVICO:['manutencao','consultoria','limpeza','vigilancia','transporte','alimentacao','tecnologia','cache_artistico'],
    LOCACAO:['veiculo','imovel','equipamento']
  },
  setor:['saude','educacao','meio_ambiente','infraestrutura','administracao','assistencia_social','cultura_turismo','seguranca']
};

function abrirCorrecaoTag(editalId,campo,valorAtual,ev){
  ev.stopPropagation();
  // Remove dropdown anterior se existir
  const old=document.getElementById('tag-dropdown');
  if(old)old.remove();

  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  let opcoes=[];
  if(campo==='tipo_objeto')opcoes=_tagOpcoes.tipo_objeto;
  else if(campo==='subtipo_objeto'){
    const tipo=ed?ed.tipo_objeto:'';
    opcoes=(_tagOpcoes.subtipo_objeto[tipo]||[]).slice();
    // Adiciona subtipos de outros tipos tambem
    Object.values(_tagOpcoes.subtipo_objeto).forEach(arr=>{
      arr.forEach(s=>{if(!opcoes.includes(s))opcoes.push(s);});
    });
  }else if(campo==='setor')opcoes=_tagOpcoes.setor;

  // Coleta tags customizados existentes no dataset
  _licEditaisTodos.forEach(e=>{
    const v=e[campo]||'';
    if(v&&!opcoes.includes(v))opcoes.push(v);
  });

  const rect=ev.target.getBoundingClientRect();
  const div=document.createElement('div');
  div.id='tag-dropdown';
  div.style.cssText='position:fixed;z-index:999;background:#131920;border:1px solid #9b8ce8;padding:6px;font-size:12px;font-family:inherit;max-height:280px;overflow-y:auto;min-width:180px;'
    +'left:'+Math.min(rect.left,window.innerWidth-200)+'px;top:'+Math.min(rect.bottom+2,window.innerHeight-290)+'px';

  let html='<div style="color:#9b8ce8;font-size:10px;margin-bottom:4px;letter-spacing:1px">'+campo.toUpperCase().replace('_',' ')+'</div>';
  opcoes.forEach(op=>{
    const ativo=op===valorAtual;
    const cor=ativo?'color:#e2b340;font-weight:bold':'color:#c2c8d0';
    html+='<div style="padding:3px 6px;cursor:pointer;'+cor+'" '
      +'onmouseover="this.style.background=\'#1e2730\'" onmouseout="this.style.background=\'transparent\'" '
      +'onclick="salvarTag(\''+editalId+'\',\''+campo+'\',\''+op+'\')">'
      +(ativo?'> ':'')+(_setorNomes[op]||op)+'</div>';
  });
  html+='<div style="border-top:1px solid #1e2730;margin-top:4px;padding-top:4px">';
  html+='<input id="tag-custom-input" type="text" placeholder="novo tag..." '
    +'style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:3px 6px;font-family:inherit;font-size:11px;width:calc(100% - 16px)" '
    +'onclick="event.stopPropagation()" onkeydown="if(event.key===\'Enter\'){salvarTag(\''+editalId+'\',\''+campo+'\',this.value)}">';
  html+='</div>';

  div.innerHTML=html;
  div.onclick=function(e){e.stopPropagation();};
  document.body.appendChild(div);

  // Fechar ao clicar fora
  setTimeout(()=>{
    document.addEventListener('click',function _fechar(){
      const el=document.getElementById('tag-dropdown');
      if(el)el.remove();
      document.removeEventListener('click',_fechar);
    });
  },50);
}

let _pendingSubtipo=null; // {editalId} - abre subtipo depois de fechar ensinar
function salvarTag(editalId,campo,valor){
  if(!valor||!valor.trim())return;
  valor=valor.trim();
  const old=document.getElementById('tag-dropdown');
  if(old)old.remove();

  // Se mudou tipo_objeto, agendar abertura do subtipo depois
  if(campo==='tipo_objeto')_pendingSubtipo={editalId:editalId};
  else _pendingSubtipo=null;

  // Salva a correção no index
  fetch('/api/licitacoes/corrigir-tag/'+editalId,{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({campo:campo,valor:valor})
  }).then(r=>r.json()).then(d=>{
    if(d.ok&&d.edital){
      [_licEditais,_licEditaisTodos].forEach(arr=>{
        const idx=arr.findIndex(e=>e.id===editalId);
        if(idx>=0){
          arr[idx][campo]=valor;
          arr[idx]._tag_manual=d.edital._tag_manual||{};
        }
      });
      renderLicitacoes();
      montarFiltrosLic();
      // Abre segundo passo: ensinar o sistema
      abrirEnsinarTag(editalId,campo,valor);
    }
  });
}

function _abrirSubtipoPendente(){
  if(!_pendingSubtipo)return;
  const ps=_pendingSubtipo;
  _pendingSubtipo=null;
  // Encontra o span de subtipo renderizado para este edital e simula click
  setTimeout(()=>{
    const el=document.querySelector('[data-subtipo-trigger="'+ps.editalId+'"]');
    if(el)el.click();
  },100);
}
function abrirEnsinarTag(editalId,campo,valor){
  const old=document.getElementById('tag-ensinar');
  if(old)old.remove();

  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  const textoEdital=(ed?(ed.titulo||'')+' '+(ed.descricao||''):'').substring(0,200);
  const campoLabel=campo==='tipo_objeto'?'Tipo':campo==='subtipo_objeto'?'Subtipo':'Setor';

  const div=document.createElement('div');
  div.id='tag-ensinar';
  div.style.cssText='position:fixed;z-index:1000;top:50%;left:50%;transform:translate(-50%,-50%);background:#131920;border:1px solid #9b8ce8;padding:16px;font-size:12px;font-family:inherit;width:420px;max-width:90vw';

  div.innerHTML=
    '<div style="color:#9b8ce8;font-size:11px;letter-spacing:1px;margin-bottom:8px">ENSINAR O SISTEMA</div>'
    +'<div style="color:#5f6b7a;font-size:11px;margin-bottom:10px">Voce corrigiu <span style="color:#e2b340">'+campoLabel+'</span> para <span style="color:#3d9a6e">'+valor+'</span>. Como o sistema deveria saber disso no futuro?</div>'
    +'<div style="color:#7a8290;font-size:10px;margin-bottom:8px;padding:6px;background:#0a0e14;border:1px solid #1e2730">'+textoEdital+'</div>'

    +'<div style="margin-bottom:8px">'
    +'<label style="display:block;cursor:pointer;padding:4px 0;color:#c2c8d0" onclick="document.getElementById(\'ensinar-kw-sec\').style.display=\'block\';document.getElementById(\'ensinar-ctx-sec\').style.display=\'none\'">'
    +'<input type="radio" name="ensinar-tipo" value="keyword" checked style="accent-color:#9b8ce8"> '
    +'<span style="color:#5b9bd5">Palavra-chave</span> <span class="dim">— sempre que aparecer esta palavra, usar este tag (regex)</span></label>'
    +'<label style="display:block;cursor:pointer;padding:4px 0;color:#c2c8d0" onclick="document.getElementById(\'ensinar-ctx-sec\').style.display=\'block\';document.getElementById(\'ensinar-kw-sec\').style.display=\'none\'">'
    +'<input type="radio" name="ensinar-tipo" value="contexto" style="accent-color:#9b8ce8"> '
    +'<span style="color:#9b8ce8">Contexto</span> <span class="dim">— precisa entender o contexto, nao basta uma palavra (LLM)</span></label>'
    +'</div>'

    +'<div id="ensinar-kw-sec">'
    +'<input id="ensinar-kw" type="text" placeholder="ex: cache artistico, show, espetaculo..." '
    +'style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:5px 8px;font-family:inherit;font-size:12px;width:calc(100% - 20px)">'
    +'</div>'

    +'<div id="ensinar-ctx-sec" style="display:none">'
    +'<textarea id="ensinar-ctx" rows="3" placeholder="ex: sonorizacao e iluminacao neste caso e para evento, nao obra de infraestrutura..." '
    +'style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:5px 8px;font-family:inherit;font-size:12px;width:calc(100% - 20px);resize:vertical"></textarea>'
    +'</div>'

    +'<div style="margin-top:10px;display:flex;gap:8px;justify-content:flex-end">'
    +'<button class="btn" style="font-size:11px;padding:4px 12px;color:#5f6b7a;border-color:#1e2730" onclick="document.getElementById(\'tag-ensinar\').remove();_abrirSubtipoPendente()">Pular</button>'
    +'<button class="btn btn-grn" style="font-size:11px;padding:4px 12px" onclick="enviarRegraAprendida(\''+editalId+'\',\''+campo+'\',\''+valor+'\')">Salvar regra</button>'
    +'</div>';

  div.onclick=function(e){e.stopPropagation();};
  document.body.appendChild(div);

  // Fechar com Escape
  const _esc=function(e){if(e.key==='Escape'){const el=document.getElementById('tag-ensinar');if(el)el.remove();document.removeEventListener('keydown',_esc);_abrirSubtipoPendente();}};
  document.addEventListener('keydown',_esc);
}

function enviarRegraAprendida(editalId,campo,valor){
  const tipo=document.querySelector('input[name="ensinar-tipo"]:checked').value;
  let conteudo='';
  if(tipo==='keyword'){
    conteudo=document.getElementById('ensinar-kw').value.trim();
  }else{
    conteudo=document.getElementById('ensinar-ctx').value.trim();
  }
  if(!conteudo){
    // Destaca o campo vazio
    const el=tipo==='keyword'?document.getElementById('ensinar-kw'):document.getElementById('ensinar-ctx');
    el.style.borderColor='#e24b4a';
    el.focus();
    setTimeout(()=>{el.style.borderColor='#1e2730';},1500);
    return;
  }

  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  const textoEdital=ed?(ed.titulo||'')+' '+(ed.descricao||''):'';

  fetch('/api/licitacoes/regra-aprendida',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({tipo:tipo,campo:campo,valor:valor,conteudo:conteudo,edital_id:editalId,edital_texto:textoEdital})
  }).then(r=>r.json()).then(d=>{
    const el=document.getElementById('tag-ensinar');
    if(d.ok){
      if(el)el.innerHTML='<div style="color:#3d9a6e;padding:20px;text-align:center">'
        +(tipo==='keyword'?'Regra salva — o sistema vai usar esta palavra-chave nas proximas classificacoes.'
        :'Contexto registrado — disponivel no admin para derivar regras futuras.')
        +'</div>';
      setTimeout(()=>{if(el)el.remove();_abrirSubtipoPendente();},2500);
    }else{
      if(el)el.innerHTML='<div style="color:#e24b4a;padding:20px">Erro: '+(d.error||'?')+'</div>';
    }
  });
}

// === APONTAR VALOR ===
function abrirApontarValor(editalId){
  const old=document.getElementById('modal-apontar-valor');
  if(old)old.remove();

  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  if(!ed)return;

  const docs=ed.documentos||[];
  const valorAtual=ed.valor_estimado||'';
  const titulo=ed.titulo||'';

  const div=document.createElement('div');
  div.id='modal-apontar-valor';
  div.style.cssText='position:fixed;z-index:1000;top:50%;left:50%;transform:translate(-50%,-50%);background:#131920;border:1px solid #e2b340;padding:16px;font-size:12px;font-family:inherit;width:450px;max-width:92vw';

  let html='<div style="color:#e2b340;font-size:11px;letter-spacing:1px;margin-bottom:8px">APONTAR VALOR</div>';
  html+='<div style="color:#7a8290;font-size:11px;margin-bottom:10px">'+titulo+'</div>';

  // Tipo de valor
  const temContrato=!!(ed.valor_contratado||ed.contratos&&ed.contratos.length);
  const tipoDefault=temContrato?'contratado':'estimado';
  html+='<div style="margin-bottom:8px">';
  html+='<label style="color:#5f6b7a;font-size:10px;display:block;margin-bottom:3px">TIPO DO VALOR</label>';
  html+='<div style="display:flex;gap:8px">';
  html+='<label style="cursor:pointer;color:#e2b340"><input type="radio" name="av-tipo" value="estimado" '+(tipoDefault==='estimado'?'checked':'')+' style="accent-color:#e2b340"> Estimado</label>';
  html+='<label style="cursor:pointer;color:#3d9a6e"><input type="radio" name="av-tipo" value="contratado" '+(tipoDefault==='contratado'?'checked':'')+' style="accent-color:#3d9a6e"> Contratado</label>';
  html+='</div></div>';

  // Campo valor
  html+='<div style="margin-bottom:8px">';
  html+='<label style="color:#5f6b7a;font-size:10px;display:block;margin-bottom:3px">VALOR (ex: R$ 110.000,00)</label>';
  html+='<input id="av-valor" type="text" value="'+valorAtual+'" placeholder="R$ ..." '
    +'style="background:#0a0e14;border:1px solid #1e2730;color:#e2b340;padding:5px 8px;font-family:inherit;font-size:13px;width:calc(100% - 20px)" '
    +'onclick="event.stopPropagation()">';
  html+='</div>';

  // Checkboxes dos documentos fonte
  if(docs.length>0){
    html+='<div style="margin-bottom:8px">';
    html+='<label style="color:#5f6b7a;font-size:10px;display:block;margin-bottom:3px">DOCUMENTO FONTE (de onde tirou o valor)</label>';
    docs.forEach((doc,i)=>{
      const nome=(doc.nome||doc.tipo||'doc').substring(0,55);
      const tipo_tag=doc.tipo==='edital'?'EDITAL':doc.tipo==='ata'?'ATA':doc.tipo.toUpperCase();
      html+='<label style="display:block;padding:2px 0;cursor:pointer;color:#c2c8d0">'
        +'<input type="checkbox" name="av-doc" value="'+i+'" style="accent-color:#e2b340"> '
        +'<span style="color:'+(doc.tipo==='edital'?'#3d9a6e':'#5b9bd5')+';font-size:10px">['+tipo_tag+']</span> '
        +nome+'</label>';
    });
    html+='</div>';
  }

  // Trecho onde encontrou
  html+='<div style="margin-bottom:8px">';
  html+='<label style="color:#5f6b7a;font-size:10px;display:block;margin-bottom:3px">TRECHO ONDE APARECE (copie do documento)</label>';
  html+='<textarea id="av-trecho" rows="3" placeholder="ex: ...autoriza a contratacao no valor de R$ 110.000,00 (cento e dez mil reais)..." '
    +'style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:5px 8px;font-family:inherit;font-size:11px;width:calc(100% - 20px);resize:vertical" '
    +'onclick="event.stopPropagation()"></textarea>';
  html+='<div style="color:#5f6b7a;font-size:9px;margin-top:2px">O trecho ajuda o sistema a aprender onde encontrar valores em documentos similares</div>';
  html+='</div>';

  // Problemas técnicos
  html+='<div style="margin-bottom:8px">';
  html+='<label style="color:#5f6b7a;font-size:10px;display:block;margin-bottom:3px">PROBLEMAS ENCONTRADOS <span style="color:#3a3a3a">(opcional)</span></label>';
  const _problemas=[
    ['pdf_imagem','PDF com imagem ruim / escaneado'],
    ['ilegivel','Documento ilegível ou parcialmente ilegível'],
    ['doc_faltando','Documento faltando no portal'],
    ['valor_divergente','Valor diverge entre documentos'],
    ['classificacao_errada','Classificação automática incorreta'],
  ];
  _problemas.forEach(([val,label])=>{
    html+='<label style="display:block;padding:2px 0;cursor:pointer;color:#9aa0a8;font-size:11px">'
      +'<input type="checkbox" name="av-problema" value="'+val+'" style="accent-color:#e24b4a"> '
      +label+'</label>';
  });
  html+='</div>';

  // Botões
  html+='<div style="display:flex;gap:8px;justify-content:flex-end">';
  html+='<button class="btn" style="font-size:11px;padding:4px 12px;color:#5f6b7a;border-color:#1e2730" onclick="document.getElementById(\'modal-apontar-valor\').remove()">Cancelar</button>';
  html+='<button class="btn" style="font-size:11px;padding:4px 12px;color:#e2b340;border-color:#5a4a1e" onclick="enviarValorApontado(\''+editalId+'\')">Salvar valor</button>';
  html+='</div>';

  div.innerHTML=html;
  div.onclick=function(e){e.stopPropagation();};
  document.body.appendChild(div);

  // Focus no campo valor
  setTimeout(()=>{document.getElementById('av-valor').focus();},100);

  // Fechar com Escape
  const _esc=function(e){if(e.key==='Escape'){const el=document.getElementById('modal-apontar-valor');if(el)el.remove();document.removeEventListener('keydown',_esc);}};
  document.addEventListener('keydown',_esc);
}

function enviarValorApontado(editalId){
  const valor=document.getElementById('av-valor').value.trim();
  if(!valor){
    document.getElementById('av-valor').style.borderColor='#e24b4a';
    setTimeout(()=>{document.getElementById('av-valor').style.borderColor='#1e2730';},1500);
    return;
  }

  const tipoValor=document.querySelector('input[name="av-tipo"]:checked');
  const tipo=tipoValor?tipoValor.value:'estimado';

  const trecho=document.getElementById('av-trecho').value.trim();
  const docCheckboxes=document.querySelectorAll('input[name="av-doc"]:checked');
  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  const docs=ed?ed.documentos||[]:[];
  const documentos_fonte=[];
  docCheckboxes.forEach(cb=>{
    const i=parseInt(cb.value);
    if(docs[i])documentos_fonte.push(docs[i].nome||docs[i].tipo||'doc '+i);
  });

  const probCheckboxes=document.querySelectorAll('input[name="av-problema"]:checked');
  const problemas=[];probCheckboxes.forEach(cb=>problemas.push(cb.value));

  fetch('/api/licitacoes/apontar-valor/'+editalId,{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({valor:valor,tipo:tipo,trecho:trecho,documentos_fonte:documentos_fonte,problemas:problemas})
  }).then(r=>r.json()).then(d=>{
    const modal=document.getElementById('modal-apontar-valor');
    if(d.ok&&d.edital){
      [_licEditais,_licEditaisTodos].forEach(arr=>{
        const idx=arr.findIndex(e=>e.id===editalId);
        if(idx>=0){
          if(tipo==='contratado'){
            arr[idx].valor_contratado=valor;
          }else{
            arr[idx].valor_estimado=valor;
          }
          arr[idx].valor_fonte=d.edital.valor_fonte;
          arr[idx].valor_llm=false;
          arr[idx]._sem_valor=false;
          arr[idx]._valor_rastreio=d.edital._valor_rastreio;
        }
      });
      const tipoLabel=tipo==='contratado'?'Contratado':'Estimado';
      if(modal)modal.innerHTML='<div style="color:#3d9a6e;padding:20px;text-align:center">'+tipoLabel+' salvo'+(trecho?' — padrao registrado para aprendizado':'')+' &#10003;</div>';
      setTimeout(()=>{if(modal)modal.remove();renderLicitacoes();atualizarSomaLic();},1500);
    }else{
      if(modal)modal.innerHTML='<div style="color:#e24b4a;padding:20px">Erro: '+(d.error||'?')+'</div>';
    }
  });
}

function reclassificarValor(editalId,tipoAtual){
  const novoTipo=tipoAtual==='estimado'?'contratado':'estimado';
  const label=novoTipo==='contratado'?'Contratado':'Estimado';
  const ed=_licEditais.find(e=>e.id===editalId)||_licEditaisTodos.find(e=>e.id===editalId);
  if(!ed)return;
  const valor=tipoAtual==='estimado'?ed.valor_estimado:ed.valor_contratado;
  if(!valor)return;
  fetch('/api/licitacoes/reclassificar-valor/'+editalId,{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({de:tipoAtual,para:novoTipo})
  }).then(r=>r.json()).then(d=>{
    if(d.ok){
      [_licEditais,_licEditaisTodos].forEach(arr=>{
        const idx=arr.findIndex(e=>e.id===editalId);
        if(idx>=0){
          if(novoTipo==='contratado'){
            arr[idx].valor_contratado=valor;
            arr[idx].valor_estimado='';
          }else{
            arr[idx].valor_estimado=valor;
            arr[idx].valor_contratado='';
          }
          arr[idx].valor_fonte='humano';
        }
      });
      renderLicitacoes();atualizarSomaLic();
    }
  });
}

function toggleVarreduraCustom(){
  const el=document.getElementById('varredura-custom');
  el.style.display=el.style.display==='none'?'block':'none';
  if(el.style.display==='block'){
    const hoje=new Date().toISOString().split('T')[0];
    const sem=new Date(Date.now()-7*86400000).toISOString().split('T')[0];
    document.getElementById('vc-data-ini').value=sem;
    document.getElementById('vc-data-fim').value=hoje;
  }
}
function runVarreduraCustom(){
  const ini=document.getElementById('vc-data-ini').value;
  const fim=document.getElementById('vc-data-fim').value;
  const useDo=document.getElementById('vc-do').checked;
  const useCam=document.getElementById('vc-cam').checked;
  if(!useDo&&!useCam){alert('Selecione ao menos uma fonte');return;}
  setButtons(true);
  document.getElementById('varredura-custom').style.display='none';
  fetch('/api/varredura-custom',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({data_ini:ini,data_fim:fim,diario:useDo,camara:useCam})
  }).then(r=>r.json()).then(d=>{
    if(d.error){setButtons(false);alert(d.error);}
  });
}
function analisarConselho(sigla,btn){
  btn.disabled=true;btn.textContent='Baixando...';
  var st=document.getElementById('con-status-'+sigla);
  if(st)st.textContent='Processando...';
  fetch('/api/conselhos/'+sigla+'/analisar',{method:'POST'}).then(r=>r.json()).then(d=>{
    if(d.error){btn.disabled=false;btn.textContent='Baixar 3 ultimas ATAs';if(st)st.innerHTML='<span class="red">'+d.error+'</span>';}
  }).catch(()=>{btn.disabled=false;btn.textContent='Baixar 3 ultimas ATAs';});
}

function runLocalDialog(){
  // Conta PDFs e JSONs pra mostrar no modal
  fetch('/api/dados').then(r=>r.json()).then(d=>{
    const rpts=d.n_relatorios||0;
    document.getElementById('modal-rpts').textContent=rpts;
    document.getElementById('modal-count').textContent='5 DOs + 3 atas (últimos)';
    const m=document.getElementById('modal-local');
    m.style.display='flex';
  });
}

function fecharModal(){document.getElementById('modal-local').style.display='none'}

function runLocal(zerar){
  fecharModal();
  setButtons(true);
  fetch(zerar?'/api/local-zerar':'/api/local');
}

function xabu(){
  fetch('/api/xabu');
  statusEl.className='status-line abort';
  statusEl.innerHTML='<span class="red">>>> XABU — cancelando na proxima oportunidade...</span>';
  // Também cancela operações DO em andamento
  _doAbortado=true;
}

function reanalisarDoc(jsonNome, btn){
  if(!confirm('Re-analisar este documento? O relatório atual será substituído.')) return;
  btn.disabled=true;
  btn.textContent='⟳';
  setButtons(true);
  fetch('/api/reanalisar/'+jsonNome)
    .then(r=>r.json())
    .then(d=>{
      if(d.error){alert('Erro: '+d.error);btn.disabled=false;btn.textContent='↻';setButtons(false);}
    })
    .catch(()=>{btn.disabled=false;btn.textContent='↻';setButtons(false);});
}

function loadDados(){
  fetch('/api/dados').then(r=>r.json()).then(d=>{
    // === ALERTAS com labels, citações e data-fonte ===
    const list=document.getElementById('alertas-list');
    if(d.alertas&&d.alertas.length>0){
      let h='';
      d.alertas.slice(0,15).forEach(al=>{
        const nv=al.nivel||'\u{1f7e0}';const tp=al.tipo||'ATENCAO';const ti=al.titulo||'';const ds=al.descricao||'';
        const url=al._url_original||'';const rpt=al._relatorio||'';
        const lbl=al._label||rpt||'';
        const fonte=al._fonte||'';
        const fonteClass=fonte==='diario_oficial'?'diario_oficial':fonte.startsWith('camara')?'camara':fonte==='conselhos'?'conselhos':'outro';
        const isDet=al.origem==='deterministico';
        let c='amb';if(nv.includes('\u{1f534}')||tp==='critico')c='red';if(nv.includes('\u{1f535}'))c='blu';
        h+='<div class="al-item" data-fonte="'+fonteClass+'">';
        h+='<div class="al-row"><span class="'+c+'">[!] '+tp+'</span> '+ti+(isDet?' <span style="color:#9b8ce8;font-size:9px;border:1px solid #4a3d8f;padding:0 3px">AUTO</span>':'')+'</div>';
        if(ds)h+='<div class="al-detail">'+ds+'</div>';
        let cit=url?'<a href="'+url+'" target="_blank" class="al-cit" title="Abrir documento original">📎 '+lbl+'</a>':'<span class="al-cit-plain">📎 '+lbl+'</span>';
        let links=[cit];
        if(rpt)links.push('<a href="/api/report/'+rpt+'" target="_blank">ver relatório</a>');
        h+='<div class="al-links">'+links.join(' | ')+'</div>';
        h+='</div>';
      });
      list.innerHTML=h;
    }else{list.innerHTML='<span class="dim">Nenhum alerta. Rode uma varredura.</span>'}

    // === CÂMARA — índice, proposições, vereadores ===
    const sc=d.stats_camara||{};
    const fiscEl=document.getElementById('fisc-content');
    if(sc.sessoes>0){
      const tot=sc.total_req||0;
      const pct=tot>0?Math.round((sc.req_fisc/tot)*100):0;
      let h='';

      // Linha de resumo
      h+='<div style="display:flex;gap:16px;flex-wrap:wrap;margin-bottom:8px;font-size:12px">';
      h+='<span><span class="dim">sessões:</span> <span class="grn">'+sc.sessoes+'</span></span>';
      h+='<span><span class="dim">requerimentos:</span> <span>'+tot+'</span></span>';
      h+='<span><span class="dim">acompanhamento:</span> <span class="'+(sc.req_fisc>0?'grn':'red')+'">'+sc.req_fisc+' ('+pct+'%)</span></span>';
      h+='</div>';
      // Barra de acompanhamento
      h+='<div style="height:3px;background:#1e2730;margin-bottom:12px"><div style="height:100%;width:'+Math.max(1,pct)+'%;background:'+(pct===0?'#e24b4a':'#3d9a6e')+'"></div></div>';

      // Proposições acumuladas
      const prop=sc.proposicoes||{};
      const propKeys=Object.entries(prop).filter(([k,v])=>v>0).sort((a,b)=>b[1]-a[1]);
      if(propKeys.length>0){
        h+='<div class="dim" style="font-size:11px;margin-bottom:4px;letter-spacing:.5px">PROPOSIÇÕES ACUMULADAS</div>';
        h+='<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">';
        propKeys.forEach(([k,v])=>{
          const label=k.replace(/_/g,' ');
          h+='<div style="background:#131920;border:1px solid #1e2730;padding:4px 8px;font-size:11px"><span class="dim">'+label+'</span> <span class="grn">'+v+'</span></div>';
        });
        h+='</div>';
      }

      // Vereadores
      const vers=Object.entries(sc.vereadores||{}).sort((a,b)=>(b[1].req+b[1].pls)-(a[1].req+a[1].pls));
      if(vers.length>0){
        h+='<div class="dim" style="font-size:11px;margin-bottom:4px;letter-spacing:.5px">VEREADORES</div>';
        vers.forEach(([nome,v])=>{
          const it=[];
          if(v.pls)it.push(v.pls+' PL');
          if(v.ind)it.push(v.ind+' ind');
          if(v.req)it.push(v.req+' req');
          const fb=v.fisc>0?'<span class="grn"> ['+v.fisc+' acomp]</span>':'';
          h+='<div style="padding:3px 0;border-bottom:1px solid #131920;font-size:12px"><span style="color:#c2c8d0">'+nome+'</span><span class="dim"> — '+it.join(', ')+'</span>'+fb+'</div>';
        });
      }
      fiscEl.innerHTML=h;
    }else{
      fiscEl.innerHTML='<span class="dim">Nenhuma ata analisada ainda.</span>';
    }

    // === CONSELHOS MUNICIPAIS ===
    const scon=d.stats_conselhos||{};
    const conEl=document.getElementById('con-content');
    const conselhos=scon.conselhos||{};
    const conKeys=Object.entries(conselhos).sort((a,b)=>b[1].docs-a[1].docs);
    if(conKeys.length>0){
      let h='';
      h+='<div style="display:flex;gap:16px;flex-wrap:wrap;margin-bottom:8px;font-size:12px">';
      h+='<span><span class="dim">documentos:</span> <span class="grn">'+(scon.total_docs||0)+'</span></span>';
      h+='<span><span class="dim">deliberacoes:</span> <span>'+(scon.total_deliberacoes||0)+'</span></span>';
      h+='<span><span class="dim">com fundo:</span> <span class="'+(scon.deliberacoes_com_fundo>0?'amb':'dim')+'">'+(scon.deliberacoes_com_fundo||0)+'</span></span>';
      h+='<span><span class="dim">divergencias SC\u00d7Exec:</span> <span class="'+(scon.divergencias>0?'red':'dim')+'">'+(scon.divergencias||0)+'</span></span>';
      if(scon.conflitos_normativos>0)h+='<span><span class="dim">conflitos normativos:</span> <span class="red">'+scon.conflitos_normativos+'</span></span>';
      if(scon.processos_eleitorais>0)h+='<span><span class="dim">proc. eleitorais:</span> <span class="amb">'+scon.processos_eleitorais+'</span></span>';
      h+='</div>';
      h+='<div style="margin-top:8px">';
      conKeys.forEach(([sigla,info],idx)=>{
        const ultimo=info.ultimo_doc||'?';
        const hoje=new Date();
        const semAta=!ultimo||ultimo<'2026-01-01';
        const statusCor=semAta?'#e2b340':'#3d9a6e';
        const statusTxt=semAta?'ATA FALTANTE':'ativo';
        const delib=info.deliberacoes||0;
        const div=info.divergencias||0;
        const fundos=info.fundos||0;
        const conf=info.conflitos||0;
        const eleit=info.proc_eleitorais||0;
        const isCC=sigla==='CC';
        let tags=[];
        if(delib)tags.push(delib+' delib');
        if(fundos)tags.push('<span class="amb">'+fundos+' fundo</span>');
        if(div)tags.push('<span class="red">'+div+' diverg</span>');
        if(conf)tags.push('<span class="red">'+conf+' conflito</span>');
        if(eleit)tags.push(eleit+' eleitoral');
        const sigCor=isCC?'#e2b340':'#5b9bd5';
        const ccTag=isCC?' <span style="color:#e2b340;font-size:10px;border:1px solid #5a4a1e;padding:0 4px">SUPERVISORA</span>':'';
        const docsId='con-docs-'+idx;
        // Linha do conselho (clicável)
        h+='<div style="padding:5px 0;border-bottom:1px solid #131920;font-size:12px;cursor:pointer" onclick="var el=document.getElementById(\''+docsId+'\');el.style.display=el.style.display===\'none\'?\'block\':\'none\'">';
        h+='<div style="display:flex;justify-content:space-between;align-items:center">';
        h+='<span><span style="color:'+sigCor+';font-weight:bold">\u25B6 '+sigla+'</span>'+ccTag+' <span class="dim">'+info.nome+'</span></span>';
        h+='<span style="text-align:right;font-size:11px">';
        if(tags.length)h+=tags.join(' | ')+' <span class="dim">|</span> ';
        h+='<span style="color:'+statusCor+'">'+statusTxt+'</span>';
        h+=' <span class="dim">'+ultimo+'</span>';
        h+='</span></div>';
        // Lista de documentos (oculta por padrão)
        const docList=info.lista_docs||[];
        h+='<div id="'+docsId+'" style="display:none;margin:6px 0 4px 16px;font-size:11px">';
        if(docList.length>0){
          docList.forEach(dc=>{
            const tp=dc.tipo?'<span class="dim">['+dc.tipo.toUpperCase()+']</span> ':'';
            const dt=dc.data?'<span class="dim">'+dc.data+'</span> ':'';
            const lnk=dc.relatorio?'<a href="/api/report/'+dc.relatorio+'" target="_blank" style="color:#5b9bd5;text-decoration:none">'+dc.titulo+'</a>':dc.titulo;
            h+='<div style="padding:2px 0;border-bottom:1px solid #0a0e14">'+dt+tp+lnk+'</div>';
          });
        }else if(semAta){
          const ultTxt=ultimo?'Ultimo doc no portal: '+ultimo:'';
          h+='<span style="color:#e2b340">Nenhuma ATA encontrada em 2026.</span>';
          if(ultTxt)h+=' <span class="dim">'+ultTxt+'</span>';
        }else{h+='<span class="dim">Sem documentos analisados.</span>';}
        if(!isCC){
          h+='<div style="margin:6px 0 2px 0"><button class="btn btn-local" style="font-size:10px;padding:3px 10px" onclick="event.stopPropagation();analisarConselho(\''+sigla+'\',this)">Baixar 3 ultimas ATAs</button> <span id="con-status-'+sigla+'" class="dim" style="font-size:10px"></span></div>';
        }
        h+='</div></div>';
      });
      h+='</div>';
      conEl.innerHTML=h;
    }else{
      conEl.innerHTML='<span class="dim">Nenhum dado de conselho ainda. Clique em "Conselhos Municipais" para varredura.</span>';
    }

    // === AGENDA ===
    const agendaEl=document.getElementById('agenda-content');
    const agenda=d.agenda||[];
    if(agenda.length>0){
      let h='';
      agenda.forEach(ev=>{
        const ico=ev.tipo==='audiencia'?'🎤':(ev.titulo.toLowerCase().includes('conselho')?'🏛':'📅');
        const dt=ev.data?'<span class="dim" style="font-size:11px">'+ev.data+'</span> ':'';
        const link=ev.url?'<a href="'+ev.url+'" target="_blank" style="color:#5f6b7a;font-size:11px;text-decoration:none;border-bottom:1px dashed #2a3a4a" title="Documento fonte">📎 '+ev.fonte+'</a>':'<span class="dim" style="font-size:11px">'+ev.fonte+'</span>';
        h+='<div style="padding:6px 0;border-bottom:1px solid #131920">';
        h+=dt+ico+' <span style="color:#c2c8d0">'+ev.titulo+'</span>';
        if(ev.desc)h+='<br><span style="color:#9aa0a8;font-size:12px;padding-left:20px">'+ev.desc+'</span>';
        h+='<br><span style="padding-left:20px">'+link+'</span>';
        h+='</div>';
      });
      agendaEl.innerHTML=h;
    }else if(d.n_relatorios>0){
      agendaEl.innerHTML='<span class="dim">Nenhum evento identificado nos documentos analisados.</span>';
    }

    // === DO stats ===
    const doEl=document.getElementById('do-content');
    const cats=d.stats_do||{};
    const hasStats=Object.values(cats).some(v=>v>0);
    if(hasStats){
      const order=['inexigibilidade','desapropriacao','obras','licitacoes','decretos','nomeacoes','disciplinar','meioambiente','financas'];
      const colors={inexigibilidade:'red',desapropriacao:'red',obras:'amb',disciplinar:'amb'};
      let h='<div class="stat-grid">';
      order.forEach(cat=>{
        const n=cats[cat]||0;
        const cl=colors[cat]||'';
        const label=cat.charAt(0).toUpperCase()+cat.slice(1);
        h+='<div class="stat-box"><div class="stat-label">'+label+'</div><div class="stat-num '+(cl||'')+'">'+n+'</div></div>';
      });
      h+='</div>';
      doEl.innerHTML=h;
    }else if(d.n_relatorios>0){
      doEl.innerHTML='<span class="dim">Nenhum DO analisado ainda.</span>';
    }

    // === Base Legal ===
    fetch('/api/base-legal').then(r=>r.json()).then(bl=>{
      if(bl.docs&&bl.docs.length>0){
        const sec=document.getElementById('base-legal-sec');
        sec.style.display='block';
        let h='';
        bl.docs.forEach(doc=>{
          h+='<div class="rpt-item"><span class="rpt-fonte dim">[REF]</span>';
          h+='<a href="/api/base-legal/ver/'+doc.nome+'" target="_blank">'+doc.titulo+'</a>';
          h+='<span class="dim" style="font-size:11px;margin-left:auto">'+doc.tamanho+'</span></div>';
        });
        document.getElementById('base-legal-list').innerHTML=h;
      }
    }).catch(()=>{});


    // === Relatórios gerados — separa DO e CAM, deduplicado por label ===
    const rptSec=document.getElementById('reports-sec');
    const rptList=document.getElementById('reports-list');
    if(d.relatorios&&d.relatorios.length>0){
      rptSec.style.display='block';
      // Deduplica por label — mantém o mais recente (primeiro, já vem sorted desc)
      const seen=new Set();
      const uniq=d.relatorios.filter(r=>{
        const k=r.label||r.nome;
        if(seen.has(k))return false;
        seen.add(k);return true;
      });
      const dos=uniq.filter(r=>!r.fonte.startsWith('camara'));
      const cams=uniq.filter(r=>r.fonte.startsWith('camara'));
      let h='';
      const buildRptItem=(r)=>{
        const displayLabel=r.label||r.nome;
        const jsonNome=r.nome.replace('.md','_dados.json');
        let h2='<span class="rpt-fonte dim">['+( r.fonte.startsWith('camara')?'CAM':'DO')+']</span>';
        h2+='<a href="/api/report/'+r.nome+'" target="_blank" style="flex:1">'+displayLabel+'</a>';
        if(r.url_original)h2+='<a href="'+r.url_original+'" target="_blank" style="color:#5b9bd5;font-size:12px" title="Documento original">📎</a>';
        h2+=`<button class="btn-reload" title="Re-analisar este documento" onclick="reanalisarDoc('${jsonNome}',this)">↻</button>`;
        return '<div class="rpt-item">'+h2+'</div>';
      };
      if(dos.length){
        h+='<div class="dim" style="font-size:11px;margin:4px 0 2px">diario oficial</div>';
        dos.forEach(r=>{ h+=buildRptItem(r); });
      }
      if(cams.length){
        h+='<div class="dim" style="font-size:11px;margin:8px 0 2px">camara municipal</div>';
        cams.forEach(r=>{ h+=buildRptItem(r); });
      }
      rptList.innerHTML=h;
    }
  }).catch(()=>{});
}
// loadDados() é chamado ao abrir o Monitor via abrirFerramenta('monitor')

// === ÉTICA & METODOLOGIA ===
const ETICA_CONTEUDO = {
  limitacoes: `
<div class="etica-warn">
<div style="color:#e24b4a;margin-bottom:8px;font-size:13px">⚠ LIMITAÇÕES — leia antes de tudo</div>
<div class="etica-h">Técnicas</div>
<div class="dim" style="font-size:12px;line-height:1.8">
• PDFs escaneados ou de baixa qualidade podem não ter texto extraído — análises podem ficar incompletas<br>
• A IA pode classificar incorretamente, omitir algo relevante ou incluir algo sem correspondência no documento<br>
• Se o portal estiver fora do ar, o documento não é coletado<br>
• Documentos muito longos podem ser processados parcialmente
</div>
<div class="etica-h">Escopo</div>
<div class="dim" style="font-size:12px;line-height:1.8">
• O sistema analisa apenas o que está publicado — atos não publicados não aparecem<br>
• Cruzamento entre fontes é baseado em texto — referências implícitas podem não ser identificadas<br>
• O índice de acompanhamento da Câmara conta requerimentos pelo texto da ata, não pelo resultado efetivo<br>
• Conselhos sem ATA publicada aparecem como "ATA FALTANTE" — pode ser inatividade real ou falha na publicação<br>
• Páginas Amarelas: contatos são extraídos de fontes públicas e podem estar desatualizados
</div>
<div class="etica-h">Legais</div>
<div class="dim" style="font-size:12px;line-height:1.8">
• Este material <strong style="color:#c2c8d0">não constitui</strong> parecer jurídico, técnico ou contábil<br>
• Não substitui consulta a advogados, contadores ou auditores<br>
• Não deve ser base única para denúncias formais, processos ou decisões institucionais
</div>
<div style="color:#e2b340;margin-top:12px;font-size:12px">Modelos de linguagem podem "alucinar" — gerar informação plausível mas incorreta. Cada item do relatório inclui referência ao documento original. Na dúvida, vá à fonte.</div>
</div>`,

  publico: `
<div class="etica-h">O que é o P.O.V.O.</div>
<div style="color:#9aa0a8;line-height:1.8">
O Painel de Observação e Visibilidade Oficial é uma ferramenta de acompanhamento cidadão. Ele coleta, organiza e destaca atos públicos publicados pelo Executivo e Legislativo — informações que já são públicas, mas que normalmente ficam enterradas em PDFs longos, linguagem burocrática e portais de difícil navegação.
</div>
<div style="color:#3d9a6e;margin:12px 0;font-size:13px;letter-spacing:1px">
O P.O.V.O. não investiga. Não acusa. Não opina.<br>
Ele organiza as informações de forma que falem por si mesmas.
</div>
<div class="etica-h">Por que isso importa</div>
<div style="color:#9aa0a8;line-height:1.8">
Transparência só funciona quando a informação é acessível. Publicar um PDF de 40 páginas num portal que ninguém visita não é transparência real — é transparência formal. O P.O.V.O. existe para fechar essa distância entre o que é publicado e o que é efetivamente lido.
</div>
<div class="etica-h">O que significam os alertas</div>
<div style="line-height:2">
<span style="color:#e24b4a">🔴 Destaque</span> — item de alta relevância, valor significativo ou decisão de impacto<br>
<span style="color:#e2b340">🟠 Atenção</span> — mudança, repetição identificada ou ponto que merece verificação<br>
<span style="color:#5b9bd5">🔵 Registro</span> — informação contextual relevante
</div>
<div style="color:#5f6b7a;margin-top:12px;font-size:12px">Nenhum alerta constitui acusação ou conclusão jurídica.</div>
<div class="etica-brasil" style="margin-top:24px;border-top:1px solid #1e2730;padding-top:16px">
Este projeto emana do amor que sentimos por nossa terra,<br>
e pelo cuidado que ela grita.<br><br>
<span style="color:#e2b340">{{ municipio }}, {{ uf }}</span><br>
<span style="font-size:10px;color:#2d5a3e;letter-spacing:2px">B R A S I L</span>
</div>`,

  ia: `
<div class="etica-h">Princípio central (auditável)</div>
<div style="color:#9aa0a8;font-size:12px;margin-bottom:12px">Este é o conjunto de regras enviado ao modelo de IA em cada análise. Qualquer pessoa pode auditar.</div>
<div class="etica-h">Pode e deve</div>
<div class="etica-ok">Descrever informações com precisão e quantificar tudo: valores, frequências, ausências</div>
<div class="etica-ok">Registrar contexto temporal — "3ª contratação com mesmo fornecedor em 2026"</div>
<div class="etica-ok">Tornar visível o que normalmente fica enterrado em PDFs</div>
<div class="etica-ok">Quantificar ausências — zero requerimentos de acompanhamento É um dado</div>
<div class="etica-h">Não pode</div>
<div class="etica-bad">Afirmar que algo é irregular, ilegal ou suspeito</div>
<div class="etica-bad">Sugerir corrupção, fraude, superfaturamento ou desvio</div>
<div class="etica-bad">Imputar intenção a agentes públicos</div>
<div class="etica-h">Palavras proibidas</div>
<div style="color:#e24b4a;font-size:12px;line-height:2">irregular &nbsp;ilegal &nbsp;suspeito &nbsp;fraude &nbsp;indevido &nbsp;superfaturado &nbsp;escândalo &nbsp;esquema &nbsp;manobra &nbsp;desvio &nbsp;corrupção &nbsp;conluio &nbsp;favorecimento</div>
<div class="etica-h">Ordem de prioridade</div>
<table class="etica-table"><tr><th>#</th><th>Prioridade</th></tr>
<tr><td style="color:#e2b340">1</td><td>Fidelidade à informação</td></tr>
<tr><td style="color:#e2b340">2</td><td>Precisão dos dados</td></tr>
<tr><td>3</td><td>Utilidade prática</td></tr>
<tr><td>4</td><td>Neutralidade de linguagem</td></tr>
<tr><td>5</td><td>Simplicidade</td></tr>
</table>
<div style="color:#3d9a6e;font-size:12px;margin-top:8px">Se houver conflito entre omitir um dado relevante e parecer neutro: incluir o dado. Sempre.</div>`,

  metodologia: `
<div class="etica-h">Fontes de dados</div>
<table class="etica-table">
<tr><th>Fonte</th><th>O que coleta</th><th>Como acessa</th></tr>
<tr><td>Diário Oficial</td><td>Atos do Executivo</td><td>API dados abertos + scraping HTML</td></tr>
<tr><td>Câmara Municipal</td><td>Atas, pautas, PLs</td><td>Playwright (navegação automatizada)</td></tr>
<tr><td>Conselhos Municipais</td><td>ATAs, editais, eleições</td><td>Portal de arquivos da prefeitura</td></tr>
<tr><td>Páginas Amarelas</td><td>Contatos públicos</td><td>Scraping + decodificação CloudFlare</td></tr>
</table>
<div class="etica-h">Pipeline de processamento</div>
<div class="etica-pipe">1. COLETA
   └─ scraper consulta portais públicos
   └─ baixa PDFs com delay entre requests
   └─ hash SHA256 registrado para integridade

2. PRÉ-PROCESSAMENTO (regex)
   └─ filtra seções formulaicas (férias, licenças)
   └─ extrai valores, contratos, decretos, PLs
   └─ classifica requerimentos da Câmara

3. EXTRAÇÃO (3 tiers)
   └─ Tier 1: pdfplumber/PyPDF2 (texto nativo, grátis)
   └─ Tier 2: Tesseract OCR local (grátis, se instalado)
   └─ Tier 3: Claude Vision (pago, último recurso)

4. ANÁLISE
   └─ texto + metadados pré-extraídos → Claude Sonnet
   └─ prompt estruturado + código ético
   └─ prompts dedicados: DO (10 categorias),
      Câmara (legislativo), Conselhos (deliberações)

5. RELATÓRIO
   └─ Markdown + JSON preservado para auditoria
   └─ sincronizado via branch 'dados' no GitHub</div>
<div class="etica-h">Custo estimado por análise</div>
<table class="etica-table">
<tr><th>Documento</th><th>Tokens est.</th><th>Custo est. (USD)</th></tr>
<tr><td>Diário Oficial (1 edição)</td><td>8k–25k</td><td>$0,03–0,10</td></tr>
<tr><td>Ata da Câmara (1 sessão)</td><td>10k–30k</td><td>$0,04–0,12</td></tr>
<tr><td>Ata de Conselho</td><td>5k–15k</td><td>$0,02–0,06</td></tr>
<tr><td>Ata de Conselho (OCR)</td><td>10k–20k</td><td>$0,04–0,10</td></tr>
</table>
<div style="color:#5f6b7a;font-size:12px;margin-top:8px">O que não é automatizado: a leitura, a interpretação política, a decisão de agir. Isso é responsabilidade humana.</div>`,

  tagueamento: `
<div class="etica-h">Para que servem tags e valores</div>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
O sistema classifica cada edital automaticamente por <strong style="color:#5b9bd5">tipo</strong>, <strong style="color:#5b9bd5">subtipo</strong> e <strong style="color:#9b8ce8">setor</strong>, e tenta extrair o <strong style="color:#e2b340">valor estimado</strong>. Mas a classificação automática erra — e é aí que você entra.<br><br>
Cada correção humana melhora o sistema: tags corrigidas ficam protegidas contra re-varreduras, e palavras-chave ensinadas passam a classificar automaticamente editais futuros.
</div>

<div class="etica-h">Corrigir uma tag</div>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
<strong style="color:#c2c8d0">1.</strong> Clique na tag que quer corrigir — <span style="color:#5b9bd5;border-bottom:1px dotted #5b9bd5">tipo</span>, <span style="color:#5b9bd5;border-bottom:1px dotted #5b9bd5">subtipo</span> ou <span style="color:#9b8ce8;border-bottom:1px dotted #9b8ce8">setor</span><br>
<strong style="color:#c2c8d0">2.</strong> Um dropdown aparece com as opções existentes. Escolha a correta, ou digite um tag novo no campo de texto<br>
<strong style="color:#c2c8d0">3.</strong> O tag é salvo imediatamente e marcado como correção humana — re-varreduras não vão sobrescrevê-lo<br>
<strong style="color:#c2c8d0">4.</strong> Em seguida, o sistema pergunta se você quer <strong style="color:#3d9a6e">ensiná-lo</strong>
</div>

<div class="etica-h">Ensinar o Sistema</div>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
Após corrigir uma tag, aparece o modal "Ensinar o Sistema" com duas opções:
</div>
<table class="etica-table" style="margin:8px 0">
<tr><th>Opção</th><th>Quando usar</th><th>Exemplo</th></tr>
<tr><td style="color:#3d9a6e">Palavra-chave</td><td>Basta uma palavra ou trecho aparecer no objeto para o tag ser correto</td><td>objeto diz "pavimentação" → subtipo = <em>pavimentacao</em></td></tr>
<tr><td style="color:#e2b340">Contexto</td><td>Não dá pra resumir numa palavra — depende do contexto completo</td><td>"sonorização" pode ser <em>evento</em> ou <em>infraestrutura</em> dependendo do edital</td></tr>
</table>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
<strong style="color:#3d9a6e">Palavra-chave</strong> vira regra automática imediata (regex, custo zero). O sistema passa a classificar sozinho.<br>
<strong style="color:#e2b340">Contexto</strong> fica guardado para o administrador derivar keywords futuramente com ajuda de IA.<br><br>
Você também pode pular — a tag já foi corrigida de qualquer forma.
</div>

<div class="etica-h">Corrigir ou apontar valor</div>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
Há três cenários em que você pode intervir no valor:
</div>
<table class="etica-table" style="margin:8px 0">
<tr><th>Cenário</th><th>O que aparece</th><th>O que fazer</th></tr>
<tr><td style="color:#e24b4a">Valor não localizado</td><td><span style="color:#e24b4a">não localizado</span> + link "Apontar valor"</td><td>Clique em "Apontar valor"</td></tr>
<tr><td style="color:#e2b340">Sem informação</td><td><span style="color:#5f6b7a">sem informação de valor</span></td><td>Clique em "Apontar valor"</td></tr>
<tr><td style="color:#5b9bd5">Valor errado</td><td>Valor exibido + ícone ✎</td><td>Clique no ✎ para corrigir</td></tr>
</table>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
No modal de valor, preencha:<br>
<strong style="color:#c2c8d0">1.</strong> O <strong style="color:#e2b340">valor correto</strong> (ex: R$ 110.000,00)<br>
<strong style="color:#c2c8d0">2.</strong> Marque o <strong style="color:#c2c8d0">documento fonte</strong> onde o valor aparece (edital, ata, contrato...)<br>
<strong style="color:#c2c8d0">3.</strong> Cole o <strong style="color:#c2c8d0">trecho</strong> do documento onde o valor está escrito<br><br>
O trecho é importante: ele ensina o sistema a encontrar valores semelhantes em editais futuros. Valores apontados manualmente aparecem com o indicador <span style="color:#3d9a6e">(humano ✎)</span> e não são sobrescritos por re-varreduras.
</div>

<div class="etica-h">Tags disponíveis</div>
<table class="etica-table" style="margin:8px 0">
<tr><th>Campo</th><th>Opções</th></tr>
<tr><td style="color:#5b9bd5">Tipo</td><td>ALIENAÇÃO, CREDENCIAMENTO, LOCAÇÃO, OBRA, AQUISIÇÃO, SERVIÇO</td></tr>
<tr><td style="color:#5b9bd5">Subtipo</td><td>Depende do tipo — ex: OBRA → pavimentação, reforma, construção, drenagem, iluminação, demolição</td></tr>
<tr><td style="color:#9b8ce8">Setor</td><td>saúde, educação, meio ambiente, infraestrutura, administração, cultura, esporte, turismo, social, segurança, transporte, habitação, tecnologia</td></tr>
</table>
<div style="color:#5f6b7a;font-size:12px">Você pode criar tags novos digitando no campo de texto do dropdown. Prefira usar tags existentes quando possível para manter consistência.</div>

<div class="etica-h">Boas práticas</div>
<div style="color:#9aa0a8;line-height:1.8;font-size:12px">
• Antes de criar um tag novo, veja se os existentes já cobrem o caso<br>
• Ao ensinar por palavra-chave, use termos que aparecem <em>consistentemente</em> em editais do mesmo tipo<br>
• Ao apontar valor, copie o trecho exato do documento — isso ajuda o sistema a aprender o padrão<br>
• Tags e valores corrigidos por humanos têm prioridade máxima e sobrevivem a qualquer atualização automática
</div>`,

  historico: `
<div class="etica-h">Versão do software</div>
<div style="color:#3d9a6e;font-size:16px;margin-bottom:12px">v2.1α</div>

<div class="etica-h">Changelog do P.O.V.O.</div>
<table class="etica-table">
<tr><th>Versão</th><th>Data</th><th>Alterações</th></tr>
<tr><td style="color:#3d9a6e">v2.1α</td><td>31/03/2026</td><td><b>Diário Oficial — funil completo:</b> extração por colunas (PDFs 2-col), Tier 1 regex (300 itens, 15 tipos), Tier 2 LLM automático com títulos inteligentes e descrições ricas, integrado no pipeline. Seleção múltipla + análise em lote (Modos 2/3). Relatórios financeiros (RREO, Balanço Orçamentário, Demonstrativos) detectados automaticamente. Custo: ~R$0,01/item. <b>Extração inteligente:</b> detecção de 2 colunas via coordenadas de palavras, remoção de headers duplicados. <b>Títulos/descrições:</b> formato manchete técnica (ex: "Hospital Mario Covas recebe equipamentos de R$ 250 mil") com descrição factual sempre visível. Números SEI, CNPJ, contratos extraídos como indexadores para cruzamento futuro (NEXO).</td></tr>
<tr><td style="color:#3d9a6e">v2.0α</td><td>30/03/2026</td><td><b>Licitações & Contratos:</b> scraper do portal municipal (licitação, compra direta, chamamento público), classificação automática por natureza/subtipo/setor, extração de valores via regex com fallback LLM, filtros combinados, ordenação, busca por período, ações em lote, sync do índice. <b>Multi-município (em implementação):</b> seletor de cidade, sync de reports via branch 'dados'. Servidor admin (porta 9000). Hash SHA256. Arquitetura offline-first. GitHub Actions. Deploy refatorado: código único, config por município.</td></tr>
<tr><td style="color:#3d9a6e">v1.9α</td><td>29/03/2026</td><td>Plataforma multi-ferramenta. Conselhos Municipais: scraper, prompt IA dedicado, seção expandível, alerta ATA FALTANTE. Preprocessor regex. Requerimentos de informação sobre problemas = fiscalização. Removido índice de laicidade.</td></tr>
<tr><td style="color:#3d9a6e">v1.8α</td><td>28/03/2026</td><td>Rádio P.O.V.O. com 3 estações (ambient, bossa nova, metal). Pacote de instalação para Anaconda. Fix de SyntaxError no JS. Melhoria de contraste do texto. Atualização de versão e changelog.</td></tr>
<tr><td style="color:#3d9a6e">v1.5</td><td>28/03/2026</td><td>Datas legíveis nos alertas (Ed. 1790, 26/03/2026). Citações com link ao documento original. Botão "Gerar relatório detalhado". Quadro resumo acumulado da Câmara. Medidor de laicidade. Modal de ética com abas.</td></tr>
<tr><td style="color:#3d9a6e">v1.2</td><td>27/03/2026</td><td>Integração Câmara Municipal (Playwright). Análise legislativa com breakdown de proposições. Script baixar_base.py. Reporter sem PDF automático.</td></tr>
<tr><td style="color:#3d9a6e">v1.0</td><td>26/03/2026</td><td>Versão inicial. Scraper do Diário Oficial. Extração de PDF. Análise com Claude Sonnet. 13 regras éticas, vocabulário controlado, alertas em 3 níveis. Painel web Flask.</td></tr>
</table>

<div class="etica-h" style="margin-top:16px">Versões do código ético</div>
<table class="etica-table">
<tr><th>Versão</th><th>Data</th><th>Alterações</th></tr>
<tr><td style="color:#3d9a6e">1.2</td><td>28/03/2026</td><td>Medidor de laicidade adicionado. Metodologia expandida com pipeline detalhado. Abas no modal de ética.</td></tr>
<tr><td style="color:#3d9a6e">1.0</td><td>26/03/2026</td><td>Versão inicial. 13 regras, vocabulário controlado, alertas em 3 níveis, análise de Câmara</td></tr>
</table>
<div style="color:#5f6b7a;font-size:12px;margin-top:8px">Alterações no código ético são registradas aqui com data e motivo. Relatórios antigos não são retroativamente afetados.</div>
<div class="etica-h">Licença</div>
<div style="color:#9aa0a8;font-size:12px;line-height:1.8">
P.O.V.O. é distribuído sob <span style="color:#3d9a6e">AGPL-3.0</span>.<br>
Uso cidadão e não comercial: livre.<br>
Uso comercial: permitido sob AGPL-3.0 — código das modificações deve ser aberto.<br>
Ninguém é impedido de usar por falta de recursos.
</div>
<div class="etica-brasil" style="margin-top:20px;border-top:1px solid #1e2730;padding-top:16px;text-align:center">
<div style="color:#9aa0a8;font-size:12px;margin-bottom:8px">Este projeto emana do amor que sentimos por nossa terra, e pelo cuidado que ela grita.</div>
<div style="color:#e2b340;letter-spacing:2px">{{ municipio }}, {{ uf }}</div>
<pre style="color:#2d5a3e;font-size:9px;line-height:1.2;margin-top:6px">██████╗ ██████╗  █████╗ ███████╗██╗██╗
██╔══██╗██╔══██╗██╔══██╗██╔════╝██║██║
██████╔╝██████╔╝███████║███████╗██║██║
██╔══██╗██╔══██╗██╔══██║╚════██║██║██║
██████╔╝██║  ██║██║  ██║███████║██║███████╗
╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝╚══════╝╚═╝╚══════╝</pre>
<div style="color:#5f6b7a;font-size:10px;letter-spacing:3px">B R A S I L</div>
<div style="color:#2d5a3e;font-size:11px;margin-top:8px;font-style:italic">"todo o poder ao povo."</div>
</div>`
};

let abaAtual = 'limitacoes';

function abrirEtica(aba){
  aba = aba || 'limitacoes';
  document.getElementById('modal-etica').style.display='flex';
  mudarAba(aba);
}

function fecharEtica(){
  document.getElementById('modal-etica').style.display='none';
}

function mudarAba(aba){
  abaAtual = aba;
  document.querySelectorAll('.etab').forEach(b=>b.classList.remove('active'));
  const btn = document.getElementById('etab-'+aba);
  if(btn) btn.classList.add('active');
  document.getElementById('etica-content').innerHTML = ETICA_CONTEUDO[aba] || '';
}

// Fecha modal ao clicar fora
document.getElementById('modal-etica').addEventListener('click', function(e){
  if(e.target === this) fecharEtica();
});

// === RADIO P.O.V.O. ===
const vizEl=document.getElementById('viz');
for(let i=0;i<16;i++){const b=document.createElement('div');b.className='viz-bar';vizEl.appendChild(b)}
const bars=[...vizEl.children];
let currentStation=null;
let stationIdx=0;
const STATIONS=['ambient','bossa','metal'];
let synthsReady=false;

// Synths compartilhados
let aPad,aArp,aBass;
let bGuitar,bBass,bRide,bKick,bSnare;
let mRhythm,mLead,mBass2,mKick,mSnare,mHihat;
let aParts=[],bParts=[],mParts=[];

function initAll(){
  if(synthsReady)return;
  // Ambient new wave — pads longos, arpejo suave, sem bateria
  aPad=new Tone.PolySynth(Tone.Synth,{oscillator:{type:'triangle'},envelope:{attack:1.2,decay:0.4,sustain:0.7,release:2.5},volume:-14}).toDestination();
  aArp=new Tone.MonoSynth({oscillator:{type:'sine'},envelope:{attack:.08,decay:.3,sustain:.4,release:1.2},volume:-18}).toDestination();
  aBass=new Tone.MonoSynth({oscillator:{type:'sine'},envelope:{attack:.2,decay:.4,sustain:.8,release:1.5},volume:-16}).toDestination();
  // Bossa nova
  bGuitar=new Tone.PolySynth(Tone.Synth,{oscillator:{type:'triangle'},envelope:{attack:.01,decay:.3,sustain:.1,release:.4},volume:-10}).toDestination();
  bBass=new Tone.MonoSynth({oscillator:{type:'sine'},envelope:{attack:.01,decay:.2,sustain:.6,release:.3},volume:-12}).toDestination();
  bRide=new Tone.NoiseSynth({noise:{type:'white'},envelope:{attack:.001,decay:.06,sustain:0,release:.02},volume:-24}).toDestination();
  bKick=new Tone.MembraneSynth({pitchDecay:.02,octaves:4,oscillator:{type:'sine'},envelope:{attack:.002,decay:.12,sustain:0,release:.06},volume:-12}).toDestination();
  bSnare=new Tone.NoiseSynth({noise:{type:'white'},envelope:{attack:.001,decay:.08,sustain:0,release:.03},volume:-18}).toDestination();
  // Metal — distortion rhythm, screaming lead, galloping bass, drums
  mRhythm=new Tone.PolySynth(Tone.Synth,{oscillator:{type:'sawtooth'},envelope:{attack:.002,decay:.05,sustain:.2,release:.02},volume:-6}).toDestination();
  mLead=new Tone.Synth({oscillator:{type:'square'},envelope:{attack:.008,decay:.1,sustain:.2,release:.05},volume:-16}).toDestination();
  mBass2=new Tone.MonoSynth({oscillator:{type:'sawtooth'},envelope:{attack:.002,decay:.06,sustain:.4,release:.03},filterEnvelope:{attack:.01,decay:.08,sustain:.3,release:.1,baseFrequency:100,octaves:2},volume:-8}).toDestination();
  mKick=new Tone.MembraneSynth({pitchDecay:.05,octaves:9,oscillator:{type:'sine'},envelope:{attack:.001,decay:.18,sustain:0,release:.1},volume:-4}).toDestination();
  mSnare=new Tone.NoiseSynth({noise:{type:'white'},envelope:{attack:.001,decay:.15,sustain:0,release:.05},volume:-8}).toDestination();
  mHihat=new Tone.NoiseSynth({noise:{type:'white'},envelope:{attack:.001,decay:.03,sustain:0,release:.01},volume:-20}).toDestination();
  buildAmbient();buildBossa();buildMetal();
  synthsReady=true;
}

function buildAmbient(){
  // Ambient new wave — Am F C G, pads lentos, arpejo suave, sem bateria
  const h='2n',w='1n',dw='2m';
  // Pad chords: Am - F - C - G (cada um dura 2 compassos)
  const padSeq=[
    [['A3','C4','E4'],dw],
    [['F3','A3','C4'],dw],
    [['C3','E3','G3'],dw],
    [['G3','B3','D4'],dw],
  ];
  let t=0;const pe=[];
  padSeq.forEach(([n,d])=>{pe.push([t,n,d]);t+=Tone.Time(d).toSeconds()});
  const pL=t;
  const p1=new Tone.Part((time,[n,d])=>{if(currentStation==='ambient')aPad.triggerAttackRelease(n,d,time)},pe.map(([t,n,d])=>[t,[n,d]]));
  p1.loop=true;p1.loopEnd=pL;

  // Arpejo: notas das tríades em colcheias suaves
  const arpPat=[
    ['A4','2n'],['E4','4n'],['C4','4n'],['A3','2n'],
    ['F4','2n'],['C4','4n'],['A3','4n'],['F3','2n'],
    ['G4','2n'],['E4','4n'],['C4','4n'],['G3','2n'],
    ['D4','2n'],['B3','4n'],['G3','4n'],['D3','2n'],
  ];
  t=0;const ae=[];
  arpPat.forEach(([n,d])=>{ae.push([t,n,d]);t+=Tone.Time(d).toSeconds()});
  const aL=t;
  const p2=new Tone.Part((time,[n,d])=>{if(currentStation==='ambient')aArp.triggerAttackRelease(n,d,time)},ae.map(([t,n,d])=>[t,[n,d]]));
  p2.loop=true;p2.loopEnd=aL;

  // Bass lento — raiz de cada acorde
  const bassPat=[
    ['A2',dw],['F2',dw],['C2',dw],['G2',dw],
  ];
  t=0;const be2=[];
  bassPat.forEach(([n,d])=>{be2.push([t,n,d]);t+=Tone.Time(d).toSeconds()});
  const bL2=t;
  const p3=new Tone.Part((time,[n,d])=>{if(currentStation==='ambient')aBass.triggerAttackRelease(n,d,time)},be2.map(([t,n,d])=>[t,[n,d]]));
  p3.loop=true;p3.loopEnd=bL2;

  aParts=[p1,p2,p3];
}

function buildBossa(){
  const q='4n',e='8n',h='2n',w='1n';
  // Bossa nova: Dm7 - G7 - Cmaj7 - A7 (Tom Jobim vibes)
  const chords=[
    [['D3','F3','A3','C4'],e],[null,e],[['D3','F3','A3','C4'],e],[null,'16n'],[['D3','F3','A3','C4'],'16n'],[null,e],[['D3','F3','A3','C4'],e],
    [['G3','B3','D4','F4'],e],[null,e],[['G3','B3','D4','F4'],e],[null,'16n'],[['G3','B3','D4','F4'],'16n'],[null,e],[['G3','B3','D4','F4'],e],
    [['C3','E3','G3','B3'],e],[null,e],[['C3','E3','G3','B3'],e],[null,'16n'],[['C3','E3','G3','B3'],'16n'],[null,e],[['C3','E3','G3','B3'],e],
    [['A2','C#3','E3','G3'],e],[null,e],[['A2','C#3','E3','G3'],e],[null,'16n'],[['A2','C#3','E3','G3'],'16n'],[null,e],[['A2','C#3','E3','G3'],e],
  ];
  const bassLine=[
    ['D2',q],['A2',q],['D2',q],['F2',q],
    ['G2',q],['D3',q],['G2',q],['B2',q],
    ['C2',q],['G2',q],['C3',q],['E2',q],
    ['A2',q],['E2',q],['A2',q],['G2',q],
  ];
  const melody=[
    [null,q],['F4',e],['E4',e],['D4',q],['A4',q],
    [null,q],['B4',e],['A4',e],['G4',q],['F4',q],
    ['E4',q],['G4',e],['F4',e],['E4',q],['D4',q],
    ['C#4',q],['E4',q],['A4',h],
  ];

  let t=0;const ce=[];chords.forEach(([n,d])=>{if(n)ce.push([t,n,d]);t+=Tone.Time(d).toSeconds()});const cL=t;
  const p1=new Tone.Part((time,[n,d])=>{if(currentStation==='bossa')bGuitar.triggerAttackRelease(n,d,time)},ce.map(([t,n,d])=>[t,[n,d]]));p1.loop=true;p1.loopEnd=cL;

  t=0;const ble=[];bassLine.forEach(([n,d])=>{if(n)ble.push([t,n,d]);t+=Tone.Time(d).toSeconds()});const bL=t;
  const p2=new Tone.Part((time,[n,d])=>{if(currentStation==='bossa')bBass.triggerAttackRelease(n,d,time)},ble.map(([t,n,d])=>[t,[n,d]]));p2.loop=true;p2.loopEnd=bL;

  t=0;const mle=[];melody.forEach(([n,d])=>{if(n)mle.push([t,n,d]);t+=Tone.Time(d).toSeconds()});const mlL=t;
  const p3=new Tone.Part((time,[n,d])=>{if(currentStation==='bossa')bGuitar.triggerAttackRelease([n],d,time,.3)},mle.map(([t,n,d])=>[t,[n,d]]));p3.loop=true;p3.loopEnd=mlL;

  // Bossa drum: kick-hat-snare-hat pattern
  const s8=Tone.Time('8n').toSeconds();const dbe=[];
  for(let i=0;i<32;i++){const p=i*s8;if(i%8===0)dbe.push([p,'k']);if(i%8===4)dbe.push([p,'s']);if(i%2===1)dbe.push([p,'r'])}
  const p4=new Tone.Part((time,type)=>{if(currentStation!=='bossa')return;if(type==='k')bKick.triggerAttackRelease('C2','8n',time);else if(type==='s')bSnare.triggerAttackRelease('16n',time);else bRide.triggerAttackRelease('32n',time)},dbe);p4.loop=true;p4.loopEnd='4m';
  bParts=[p1,p2,p3,p4];
}

function buildMetal(){
  // Iron Maiden style — E minor, gallop triplet bass, power chords, twin guitar melody
  // Key: E minor  Tempo: 160 BPM  Feel: Somewhere in Time / Trooper era
  const t16=Tone.Time('16n').toSeconds();
  const t8=Tone.Time('8n').toSeconds();
  const t4=Tone.Time('4n').toSeconds();

  // Power chord rhythm — verse: Em G A B  (classic Maiden I-III-IV-V)
  const chordSeq=[
    [['E2','B2','E3'],'4n'],[null,'8n'],[['E2','B2','E3'],'8n'],
    [['G2','D3','G3'],'4n'],[null,'8n'],[['G2','D3','G3'],'8n'],
    [['A2','E3','A3'],'4n'],[null,'8n'],[['A2','E3','A3'],'8n'],
    [['B2','F#3','B3'],'4n'],[['A2','E3','A3'],'8n'],[['G2','D3','G3'],'8n'],
  ];
  let t=0;const ce=[];
  chordSeq.forEach(([n,d])=>{if(n)ce.push([t,n,d]);t+=Tone.Time(d).toSeconds()});
  const cL=t;
  const p1=new Tone.Part((time,[n,d])=>{if(currentStation==='metal')mRhythm.triggerAttackRelease(n,d,time)},ce.map(([t,n,d])=>[t,[n,d]]));
  p1.loop=true;p1.loopEnd=cL;

  // Galloping bass — triplet feel (the iconic Maiden gallop: 1-e-and-1-e-and)
  // Pattern per beat: short-short-long (1/16-1/16-1/8)
  const gallopUnit=t16;
  const bassNotes=[
    'E1','E1','E1', 'E1','E1','E1', 'E1','E1','E1', 'E1','E1','E1',
    'G1','G1','G1', 'G1','G1','G1', 'G1','G1','G1', 'G1','G1','G1',
    'A1','A1','A1', 'A1','A1','A1', 'A1','A1','A1', 'A1','A1','A1',
    'B1','B1','B1', 'B1','B1','B1', 'A1','A1','A1', 'G1','G1','G1',
  ];
  const gallDur=['16n','16n','8n','16n','16n','8n','16n','16n','8n','16n','16n','8n'];
  t=0;const be=[];let gi=0;
  while(t<cL){
    const dur=gallDur[gi%gallDur.length];
    const note=bassNotes[gi%bassNotes.length];
    be.push([t,note,dur]);
    t+=Tone.Time(dur).toSeconds();
    gi++;
  }
  const p2=new Tone.Part((time,[n,d])=>{if(currentStation==='metal')mBass2.triggerAttackRelease(n,d,time)},be.map(([t,n,d])=>[t,[n,d]]));
  p2.loop=true;p2.loopEnd=cL;

  // Lead guitar melody — heroic Maiden-style run over Em
  const lead=[
    ['E5','8n'],['D5','8n'],['B4','4n'],
    ['G4','8n'],['A4','8n'],['B4','4n'],
    ['C5','8n'],['B4','8n'],['A4','8n'],['G4','8n'],
    ['A4','4n'],['B4','4n'],
    ['E5','8n'],['F#5','8n'],['G5','4n'],
    ['F#5','8n'],['E5','8n'],['D5','4n'],
    ['B4','8n'],['C5','8n'],['D5','8n'],['E5','8n'],
    ['B4','2n'],
  ];
  t=0;const le=[];
  lead.forEach(([n,d])=>{le.push([t,n,d]);t+=Tone.Time(d).toSeconds()});
  const lL=t;
  const p3=new Tone.Part((time,[n,d])=>{if(currentStation==='metal')mLead.triggerAttackRelease(n,d,time)},le.map(([t,n,d])=>[t,[n,d]]));
  p3.loop=true;p3.loopEnd=lL;

  // Drums — double kick feel, snare on 2&4, 16th hihat
  const de=[];
  for(let i=0;i<64;i++){
    const p=i*t16;
    // Kick: every 8th + syncopated doubles
    if(i%8===0||i%8===3||i%8===6)de.push([p,'k']);
    // Snare: 2 and 4
    if(i%16===4||i%16===12)de.push([p,'s']);
    // Hihat: every 16th
    de.push([p,'h']);
  }
  const p4=new Tone.Part((time,type)=>{
    if(currentStation!=='metal')return;
    if(type==='k')mKick.triggerAttackRelease('E1','8n',time);
    else if(type==='s'){mSnare.triggerAttackRelease('16n',time)}
    else mHihat.triggerAttackRelease('32n',time);
  },de);
  p4.loop=true;p4.loopEnd='4m';
  mParts=[p1,p2,p3,p4];
}

function animViz(){
  const cls=currentStation==='metal'?'on-metal':(currentStation==='ambient'?'on-ambient':'on-bossa');
  bars.forEach(b=>{
    const h=currentStation?(currentStation==='metal'?Math.random()*18+4:(currentStation==='ambient'?Math.random()*6+2:Math.random()*8+2)):3;
    b.style.height=h+'px';
    b.className='viz-bar'+(currentStation?' '+cls:'');
  });
  if(currentStation)requestAnimationFrame(animViz);
}

function _stopAllParts(){
  aParts.forEach(p=>p.stop());
  bParts.forEach(p=>p.stop());
  mParts.forEach(p=>p.stop());
  Tone.Transport.stop();
}

async function selectStation(name){
  await Tone.start();
  if(!synthsReady) initAll();
  if(currentStation===name){
    // clicou na mesma — desliga
    _stopAllParts();
    currentStation=null;
    _updateBtns(null);
    bars.forEach(b=>{b.style.height='3px';b.className='viz-bar'});
    return;
  }
  _playStation(name);
}

function _updateBtns(name){
  ['ambient','bossa','metal'].forEach(s=>{
    const b=document.getElementById('rb-'+s);
    if(!b)return;
    b.className='radio-btn'+(name===s?' active'+( s==='metal'?'-metal':''):'');
  });
}

function _playStation(name){
  // Para tudo e cancela eventos agendados
  aParts.forEach(p=>p.stop(0));
  bParts.forEach(p=>p.stop(0));
  mParts.forEach(p=>p.stop(0));
  Tone.Transport.stop();
  Tone.Transport.cancel();
  currentStation=name;
  Tone.Transport.bpm.value=name==='ambient'?72:(name==='metal'?160:130);
  const parts=name==='ambient'?aParts:(name==='metal'?mParts:bParts);
  // Agenda start depois de um tick para o cancel ter efeito
  parts.forEach(p=>p.start('+0.05'));
  Tone.Transport.start('+0.05');
  _updateBtns(name);
  animViz();
}

function stopRadio(){
  _stopAllParts();
  currentStation=null;
  _updateBtns(null);
  bars.forEach(b=>{b.style.height='3px';b.className='viz-bar'});
}
// === REPORTAR ERRO ===
function abrirReportErro(){
  document.getElementById('erro-modal').style.display='flex';
  // Tenta detectar contexto
  const pagina = document.querySelector('.tab.active')?.textContent || 'tela inicial';
  document.getElementById('erro-pagina').value = pagina;
}

function fecharReportErro(){
  document.getElementById('erro-modal').style.display='none';
  document.getElementById('erro-elemento').value='';
  document.getElementById('erro-descricao').value='';
  document.getElementById('erro-correcao').value='';
  document.getElementById('erro-status').textContent='';
}

function enviarReportErro(){
  const dados = {
    cidade: '{{ municipio }}',
    pagina: document.getElementById('erro-pagina').value,
    elemento: document.getElementById('erro-elemento').value,
    descricao: document.getElementById('erro-descricao').value,
    info_correta: document.getElementById('erro-correcao').value,
    report_id: window._currentReport || '',
  };
  if(!dados.descricao){
    document.getElementById('erro-status').innerHTML='<span style="color:#e24b4a">Descreva o erro</span>';
    return;
  }
  document.getElementById('erro-status').innerHTML='<span style="color:#e2b340">Enviando...</span>';
  fetch('/api/reportar-erro',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(dados)})
  .then(r=>r.json()).then(d=>{
    if(d.ok){
      document.getElementById('erro-status').innerHTML='<span style="color:#3d9a6e">Erro reportado (#'+d.id+'). Obrigado!</span>';
      setTimeout(fecharReportErro, 2000);
    } else {
      document.getElementById('erro-status').innerHTML='<span style="color:#e24b4a">Falha ao enviar</span>';
    }
  }).catch(()=>{
    document.getElementById('erro-status').innerHTML='<span style="color:#e24b4a">Sem conexao</span>';
  });
}

// ====================================================================
// DIÁRIO OFICIAL — UI de itens, filtros, busca e correção
// ====================================================================
let _doItens=[];
let _doItensTodos=[];
let _doFiltroCat='todos';
let _doFiltroRel='todos';
let _doFiltroEd='todos';
let _doBuscaTexto='';
let _doOrdem='ed_desc';
let _doSelecionados=new Set();
let _doLoteAbort=null;

const _catNomes={
  inexigibilidade:'Inexigibilidade',desapropriacao:'Desapropriação',obras:'Obras',
  licitacoes:'Licitações',decretos:'Decretos',nomeacoes:'Nomeações',
  disciplinar:'Disciplinar',meioambiente:'Meio Ambiente',financas:'Finanças',ferias:'Férias'
};
const _catCores={
  inexigibilidade:'#e24b4a',desapropriacao:'#e24b4a',obras:'#e2b340',
  licitacoes:'#5b9bd5',decretos:'#9b8ce8',nomeacoes:'#c2c8d0',
  disciplinar:'#e24b4a',meioambiente:'#3d9a6e',financas:'#e2b340',ferias:'#5f6b7a'
};
const _relCores={critica:'#e24b4a',alta:'#e2b340',media:'#5b9bd5',baixa:'#5f6b7a'};

function carregarDOCache(){
  document.getElementById('do-status').textContent='Carregando...';
  fetch('/api/do/index').then(r=>r.json()).then(d=>{
    if(d.ok&&d.itens&&d.itens.length>0){
      _doItensTodos=d.itens;
      _doItens=d.itens;
      document.getElementById('do-status').innerHTML='<span style="color:#3d9a6e">'+d.total+' itens</span>'+(d.atualizado_em?' <span class="dim">('+d.atualizado_em+')</span>':'');
      montarFiltrosDO();
      renderDOItens();
    }else{
      document.getElementById('do-status').innerHTML='<span class="dim">Nenhum item. Clique em "Extrair/Atualizar" para gerar o indice.</span>';
      document.getElementById('do-lista').innerHTML='';
    }
  }).catch(()=>{
    document.getElementById('do-status').innerHTML='<span style="color:#e24b4a">Erro ao carregar</span>';
  });
}

let _doAbortado=false;
function gerarDOIndex(btn){
  _doAbortado=false;
  btn.disabled=true;btn.textContent='Extraindo...';
  document.getElementById('do-status').innerHTML='<span class="amb">Extraindo texto dos PDFs e classificando (Tier 1, sem IA)... pode demorar.</span> <button class="btn" style="font-size:10px;padding:2px 8px;border-color:#e24b4a;color:#e24b4a" onclick="_doAbortado=true;fetch(\'/api/xabu\');this.textContent=\'Cancelando...\'">Cancelar</button>';
  fetch('/api/do/gerar-index',{method:'POST'}).then(r=>r.json()).then(d=>{
    btn.disabled=false;btn.innerHTML='&#8635; Extrair/Atualizar (Tier 1)';
    if(d.ok){
      _doItensTodos=d.itens;_doItens=d.itens;
      document.getElementById('do-status').innerHTML='<span style="color:#3d9a6e">'+d.total+' itens extraidos</span>';
      montarFiltrosDO();renderDOItens();
    }else{
      document.getElementById('do-status').innerHTML='<span style="color:#e24b4a">Erro: '+(d.error||'?')+'</span>';
    }
  }).catch(()=>{btn.disabled=false;btn.innerHTML='&#8635; Extrair/Atualizar (Tier 1)';});
}

function enriquecerDOTodos(btn){
  const pendentes=_doItensTodos.filter(it=>!it._analisado_llm).length;
  if(!pendentes){
    document.getElementById('do-status').innerHTML='<span style="color:#3d9a6e">Todos os itens ja foram enriquecidos</span>';
    return;
  }
  if(!confirm('Enriquecer '+pendentes+' itens com IA?\\n\\nCusto estimado: ~R$ '+(pendentes*0.01).toFixed(2))){return;}
  btn.disabled=true;btn.textContent='Enriquecendo...';
  document.getElementById('do-status').innerHTML='<span class="amb">Enriquecendo '+pendentes+' itens com IA... pode demorar (~5s/item).</span>';
  fetch('/api/do/enriquecer',{method:'POST'}).then(r=>r.json()).then(d=>{
    btn.disabled=false;btn.innerHTML='&#9733; Enriquecer todos com IA';
    if(d.ok){
      _doItensTodos=d.itens||[];_doItens=_doItensTodos;
      document.getElementById('do-status').innerHTML='<span style="color:#3d9a6e">'+d.analisados+' itens enriquecidos'+(d.erros?' ('+d.erros+' erros)':'')+'</span>';
      montarFiltrosDO();renderDOItens();
    }else{
      document.getElementById('do-status').innerHTML='<span style="color:#e24b4a">Erro: '+(d.error||'?')+'</span>';
    }
  }).catch(()=>{btn.disabled=false;btn.innerHTML='&#9733; Enriquecer todos com IA';});
}

function montarFiltrosDO(){
  const cats={};const rels={};const eds={};
  _doItens.forEach(it=>{
    const c=it.categoria||'outro';cats[c]=(cats[c]||0)+1;
    const r=it.relevancia||'media';rels[r]=(rels[r]||0)+1;
    const e=it._edicao||'?';eds[e]=(eds[e]||0)+1;
  });
  // Categoria
  let hc='<button class="alert-tab'+(_doFiltroCat==='todos'?' active':'')+'" onclick="filtrarDOCat(\'todos\',this)">TODOS ('+_doItens.length+')</button>';
  Object.entries(cats).sort((a,b)=>b[1]-a[1]).forEach(([c,n])=>{
    const act=_doFiltroCat===c?' active':'';
    const nome=_catNomes[c]||c;
    hc+='<button class="alert-tab'+act+'" style="border-color:'+(_catCores[c]||'#5f6b7a')+'" onclick="filtrarDOCat(\''+c+'\',this)">'+nome+' ('+n+')</button>';
  });
  document.getElementById('do-filtro-cat').innerHTML=hc;
  // Relevância
  let hr='<button class="alert-tab'+(_doFiltroRel==='todos'?' active':'')+'" onclick="filtrarDORel(\'todos\',this)">TODOS</button>';
  ['critica','alta','media','baixa'].forEach(r=>{
    if(rels[r]){
      const act=_doFiltroRel===r?' active':'';
      hr+='<button class="alert-tab'+act+'" style="border-color:'+(_relCores[r]||'#5f6b7a')+'" onclick="filtrarDORel(\''+r+'\',this)">'+r.charAt(0).toUpperCase()+r.slice(1)+' ('+rels[r]+')</button>';
    }
  });
  document.getElementById('do-filtro-rel').innerHTML=hr;
  // Edição
  let he='<button class="alert-tab'+(_doFiltroEd==='todos'?' active':'')+'" onclick="filtrarDOEd(\'todos\',this)">TODAS</button>';
  Object.keys(eds).sort((a,b)=>parseInt(b)-parseInt(a)).slice(0,20).forEach(e=>{
    const act=_doFiltroEd===e?' active':'';
    const naoAnalisados=_doItensTodos.filter(it=>it._edicao===e&&!it._analisado_llm).length;
    const badge=naoAnalisados>0?' <span style="color:#9b8ce8;cursor:pointer;font-size:9px" onclick="event.stopPropagation();analisarEdicaoDO(\''+e+'\')" title="Analisar '+naoAnalisados+' itens desta edicao com IA">&#9733;</span>':'';
    he+='<button class="alert-tab'+act+'" onclick="filtrarDOEd(\''+e+'\',this)">'+e+' ('+eds[e]+')'+badge+'</button>';
  });
  document.getElementById('do-filtro-ed').innerHTML=he;
  // Ordenar
  let ho='';
  [['ed_desc','Edição ↓'],['ed_asc','Edição ↑'],['rel','Relevância']].forEach(([k,label])=>{
    const act=_doOrdem===k?' active':'';
    ho+='<button class="alert-tab'+act+'" onclick="ordenarDO(\''+k+'\',this)">'+label+'</button>';
  });
  document.getElementById('do-ordenar').innerHTML=ho;
  // Mostra seções
  document.getElementById('do-filtros').style.display='block';
  document.getElementById('do-busca-local').style.display='block';
  document.getElementById('do-disclaimer').style.display='block';
}

function _doFiltrados(){
  const _relPeso={critica:0,alta:1,media:2,baixa:3};
  let arr=_doItensTodos.filter(it=>{
    if(_doFiltroCat!=='todos'&&it.categoria!==_doFiltroCat)return false;
    if(_doFiltroRel!=='todos'&&it.relevancia!==_doFiltroRel)return false;
    if(_doFiltroEd!=='todos'&&it._edicao!==_doFiltroEd)return false;
    if(_doBuscaTexto){
      const q=_doBuscaTexto.toLowerCase();
      const txt=((it.titulo||'')+' '+(it.resumo||'')+' '+(it.texto_original_trecho||'')+' '+JSON.stringify(it.detalhes||{})).toLowerCase();
      if(!txt.includes(q))return false;
    }
    return true;
  });
  if(_doOrdem==='ed_desc')arr.sort((a,b)=>(b._edicao||'0').localeCompare(a._edicao||'0'));
  else if(_doOrdem==='ed_asc')arr.sort((a,b)=>(a._edicao||'0').localeCompare(b._edicao||'0'));
  else if(_doOrdem==='rel')arr.sort((a,b)=>(_relPeso[a.relevancia]||9)-(_relPeso[b.relevancia]||9));
  return arr;
}

function filtrarDOCat(cat,btn){
  _doFiltroCat=cat;
  document.querySelectorAll('#do-filtro-cat .alert-tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  _doItens=_doFiltrados();montarFiltrosDO();renderDOItens();
}
function filtrarDORel(rel,btn){
  _doFiltroRel=rel;
  document.querySelectorAll('#do-filtro-rel .alert-tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  _doItens=_doFiltrados();montarFiltrosDO();renderDOItens();
}
function filtrarDOEd(ed,btn){
  _doFiltroEd=ed;
  document.querySelectorAll('#do-filtro-ed .alert-tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  _doItens=_doFiltrados();montarFiltrosDO();renderDOItens();
}
function ordenarDO(ordem,btn){
  _doOrdem=ordem;
  document.querySelectorAll('#do-ordenar .alert-tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  _doItens=_doFiltrados();renderDOItens();
}
function filtrarDOBusca(){
  _doBuscaTexto=document.getElementById('do-busca-texto').value.trim();
  const limpar=document.getElementById('do-busca-limpar');
  limpar.style.display=_doBuscaTexto?'block':'none';
  _doItens=_doFiltrados();
  document.getElementById('do-busca-resultado').textContent=_doBuscaTexto?_doItens.length+' resultado(s)':'';
  montarFiltrosDO();renderDOItens();
}

function renderDOItens(){
  const lista=document.getElementById('do-lista');
  const itens=_doFiltrados();
  if(!itens.length){lista.innerHTML='<div class="dim" style="padding:20px">Nenhum item encontrado.</div>';return;}
  let h='';
  itens.forEach(it=>{
    const cat=it.categoria||'outro';
    const rel=it.relevancia||'media';
    const cor=_catCores[cat]||'#5f6b7a';
    const relCor=_relCores[rel]||'#5f6b7a';
    const catNome=_catNomes[cat]||cat;
    const isManual=it._correcao_manual&&it._correcao_manual.categoria;
    const catStyle=isManual?'color:'+cor+';border-bottom:1px dotted '+cor:'color:'+cor;
    const docsId='do-det-'+it.id;
    const checked=_doSelecionados.has(it.id)?'checked':'';
    const isIA=it._analisado_llm;
    const vals=(it.detalhes&&it.detalhes.valores)||[];
    const partes=(it.detalhes&&it.detalhes.partes_envolvidas)||[];
    const refs=(it.detalhes&&it.detalhes.numeros_referencia)||[];
    const desc=it.descricao||it.resumo||'';

    h+='<div class="sec" style="padding:10px 14px;cursor:pointer" onclick="var el=document.getElementById(\''+docsId+'\');el.style.display=el.style.display===\'none\'?\'block\':\'none\'">';

    // Linha 1: checkbox + relevância + título
    h+='<div style="display:flex;justify-content:space-between;align-items:flex-start">';
    h+='<div style="display:flex;align-items:flex-start;gap:8px;flex:1">';
    h+='<input type="checkbox" '+checked+' onclick="event.stopPropagation();toggleSelDO(\''+it.id+'\',this)" style="accent-color:#9b8ce8;cursor:pointer;margin-top:3px">';
    h+='<div>';
    h+='<span style="color:'+relCor+';font-size:10px;border:1px solid '+relCor+';padding:0 4px;margin-right:4px">'+rel.toUpperCase()+'</span>';
    if(isIA)h+='<span style="color:#9b8ce8;font-size:9px;border:1px solid #9b8ce8;padding:0 3px;margin-right:4px">IA</span>';
    h+='<span style="color:#c2c8d0;font-weight:500">'+it.titulo.substring(0,120)+'</span>';

    // Linha 2: descrição (sempre visível se enriquecido)
    if(desc)h+='<div style="color:#9aa0a8;font-size:12px;margin-top:3px;line-height:1.5">'+desc.substring(0,250)+(desc.length>250?'...':'')+'</div>';

    h+='</div></div>';
    h+='<span class="dim" style="font-size:10px;white-space:nowrap;margin-left:8px">Ed. '+(it._edicao||'?')+'</span>';
    h+='</div>';

    // Linha 3: metadados/indexadores
    h+='<div style="margin-top:6px;display:flex;gap:10px;font-size:11px;flex-wrap:wrap;align-items:center;margin-left:28px">';
    h+='<span style="'+catStyle+';cursor:pointer" onclick="event.stopPropagation();abrirCorrecaoCatDO(\''+it.id+'\',\''+cat+'\',event)">'+catNome+(isManual?' <span style="font-size:9px">&#9998;</span>':'')+'</span>';
    if(it.tipo_ato)h+='<span class="dim" style="font-size:10px;border:1px solid #1e2730;padding:0 4px">'+it.tipo_ato+'</span>';
    if(vals.length)h+='<span style="color:#e2b340">'+vals.join(' | ')+'</span>';
    if(partes.length&&partes[0])h+='<span class="dim">'+partes.slice(0,2).join(', ').substring(0,60)+'</span>';
    if(refs.length)h+='<span class="dim" style="font-size:10px">'+refs.slice(0,2).join(', ').substring(0,60)+'</span>';
    if(!isIA){
      const conf=it._confianca!=null?Math.round(it._confianca*100):null;
      if(conf!=null)h+='<span class="dim" style="font-size:10px">'+conf+'%</span>';
    }
    h+='</div>';

    // Detalhes expandíveis (clique)
    h+='<div id="'+docsId+'" style="display:none;margin-top:8px;padding:8px;background:#0a0e14;border:1px solid #1e2730;font-size:11px;margin-left:28px">';
    // Alertas LLM
    if(it._alertas_llm&&it._alertas_llm.length){
      it._alertas_llm.forEach(al=>{
        const nv=al.nivel||'🟠';
        let c='amb';if(nv.includes('🔴'))c='red';if(nv.includes('🔵'))c='blu';
        h+='<div style="margin-bottom:4px"><span class="'+c+'" style="font-size:10px">['+((al.tipo||'').substring(0,12))+']</span> '+(al.titulo||'')+'</div>';
        if(al.descricao)h+='<div style="color:#9aa0a8;font-size:10px;margin-bottom:4px;margin-left:12px">'+al.descricao+'</div>';
      });
    }
    // Refs e datas completas
    if(refs.length>2)h+='<div style="margin-top:4px"><span class="dim">Refs:</span> '+refs.join(', ')+'</div>';
    const datas=(it.detalhes&&it.detalhes.datas_relevantes)||[];
    if(datas.length)h+='<div><span class="dim">Datas:</span> '+datas.join(', ')+'</div>';
    if(partes.length>2)h+='<div><span class="dim">Partes:</span> '+partes.join(', ')+'</div>';
    // Texto original (referência)
    if(it.texto_original_trecho)h+='<div style="margin-top:6px;color:#5f6b7a;font-size:10px;max-height:60px;overflow:hidden">'+it.texto_original_trecho.substring(0,300)+'</div>';
    // Ações
    h+='<div style="margin-top:8px;display:flex;gap:8px;align-items:center">';
    if(isIA){
      h+='<span style="color:#3d9a6e;font-size:10px">&#10003; Analisado</span>';
      h+=' <span class="dim" style="font-size:10px">('+((it._tokens_input||0)+(it._tokens_output||0))+' tokens)</span>';
    }else{
      h+='<button class="btn" style="font-size:10px;padding:3px 10px;border-color:#9b8ce8;color:#9b8ce8" onclick="event.stopPropagation();analisarItemDO(\''+it.id+'\',this)">&#9733; Analisar com IA</button>';
    }
    h+='</div>';
    h+='</div>';
    h+='</div>';
  });
  lista.innerHTML=h;
}

// Correção de categoria DO
const _doCatOpcoes=['inexigibilidade','desapropriacao','obras','licitacoes','decretos','nomeacoes','disciplinar','meioambiente','financas','ferias'];
function abrirCorrecaoCatDO(itemId,catAtual,ev){
  ev.stopPropagation();
  const old=document.getElementById('do-cat-dropdown');
  if(old)old.remove();
  const rect=ev.target.getBoundingClientRect();
  const div=document.createElement('div');
  div.id='do-cat-dropdown';
  div.style.cssText='position:fixed;z-index:999;background:#131920;border:1px solid #3d9a6e;padding:6px;font-size:12px;font-family:inherit;max-height:280px;overflow-y:auto;min-width:180px;'
    +'left:'+Math.min(rect.left,window.innerWidth-200)+'px;top:'+Math.min(rect.bottom+2,window.innerHeight-290)+'px';
  let html='<div style="color:#3d9a6e;font-size:10px;margin-bottom:4px;letter-spacing:1px">CATEGORIA</div>';
  _doCatOpcoes.forEach(cat=>{
    const ativo=cat===catAtual;
    const cor=ativo?'color:#e2b340;font-weight:bold':'color:#c2c8d0';
    const nome=_catNomes[cat]||cat;
    html+='<div style="padding:3px 6px;cursor:pointer;'+cor+'" '
      +'onmouseover="this.style.background=\'#1e2730\'" onmouseout="this.style.background=\'transparent\'" '
      +'onclick="salvarCatDO(\''+itemId+'\',\''+cat+'\')">'
      +(ativo?'> ':'')+nome+'</div>';
  });
  div.innerHTML=html;
  div.onclick=function(e){e.stopPropagation();};
  document.body.appendChild(div);
  setTimeout(()=>{
    document.addEventListener('click',function _fechar(){
      const el=document.getElementById('do-cat-dropdown');
      if(el)el.remove();
      document.removeEventListener('click',_fechar);
    });
  },50);
}

function salvarCatDO(itemId,novaCat){
  const old=document.getElementById('do-cat-dropdown');
  if(old)old.remove();
  fetch('/api/do/corrigir-categoria/'+itemId,{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({categoria:novaCat})
  }).then(r=>r.json()).then(d=>{
    if(d.ok&&d.item){
      [_doItens,_doItensTodos].forEach(arr=>{
        const idx=arr.findIndex(i=>i.id===itemId);
        if(idx>=0){
          arr[idx].categoria=novaCat;
          arr[idx]._correcao_manual=d.item._correcao_manual||{};
        }
      });
      // Reseta filtro de categoria pra não perder o item reclassificado
      if(_doFiltroCat!=='todos'&&_doFiltroCat!==novaCat)_doFiltroCat='todos';
      _doItens=_doFiltrados();
      renderDOItens();
      montarFiltrosDO();
      abrirEnsinarDO(itemId,novaCat);
    }
  });
}

function abrirEnsinarDO(itemId,valor){
  const old=document.getElementById('do-ensinar');
  if(old)old.remove();
  const it=_doItensTodos.find(i=>i.id===itemId);
  const textoItem=(it?(it.titulo||'')+' '+(it.resumo||''):'').substring(0,200);
  const div=document.createElement('div');
  div.id='do-ensinar';
  div.style.cssText='position:fixed;z-index:1000;top:50%;left:50%;transform:translate(-50%,-50%);background:#131920;border:1px solid #3d9a6e;padding:16px;font-size:12px;font-family:inherit;width:420px;max-width:90vw';
  div.innerHTML=
    '<div style="color:#3d9a6e;font-size:11px;letter-spacing:1px;margin-bottom:8px">ENSINAR O SISTEMA</div>'
    +'<div style="color:#5f6b7a;font-size:11px;margin-bottom:10px">Voce corrigiu <span style="color:#e2b340">Categoria</span> para <span style="color:#3d9a6e">'+(_catNomes[valor]||valor)+'</span>. Como o sistema deveria saber disso no futuro?</div>'
    +'<div style="color:#7a8290;font-size:10px;margin-bottom:8px;padding:6px;background:#0a0e14;border:1px solid #1e2730">'+textoItem+'</div>'
    +'<div style="margin-bottom:8px">'
    +'<label style="display:block;cursor:pointer;padding:4px 0;color:#c2c8d0" onclick="document.getElementById(\'do-ensinar-kw-sec\').style.display=\'block\';document.getElementById(\'do-ensinar-ctx-sec\').style.display=\'none\'">'
    +'<input type="radio" name="do-ensinar-tipo" value="keyword" checked style="accent-color:#3d9a6e"> '
    +'<span style="color:#5b9bd5">Palavra-chave</span> <span class="dim">— sempre que aparecer esta palavra, usar esta categoria</span></label>'
    +'<label style="display:block;cursor:pointer;padding:4px 0;color:#c2c8d0" onclick="document.getElementById(\'do-ensinar-ctx-sec\').style.display=\'block\';document.getElementById(\'do-ensinar-kw-sec\').style.display=\'none\'">'
    +'<input type="radio" name="do-ensinar-tipo" value="contexto" style="accent-color:#3d9a6e"> '
    +'<span style="color:#9b8ce8">Contexto</span> <span class="dim">— precisa entender o contexto (LLM)</span></label>'
    +'</div>'
    +'<div id="do-ensinar-kw-sec"><input id="do-ensinar-kw" type="text" placeholder="ex: pavimentacao, sindicancia, inexigibilidade..." style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:5px 8px;font-family:inherit;font-size:12px;width:calc(100% - 20px)"></div>'
    +'<div id="do-ensinar-ctx-sec" style="display:none"><textarea id="do-ensinar-ctx" rows="3" placeholder="ex: quando o decreto altera composicao de conselho..." style="background:#0a0e14;border:1px solid #1e2730;color:#c2c8d0;padding:5px 8px;font-family:inherit;font-size:12px;width:calc(100% - 20px);resize:vertical"></textarea></div>'
    +'<div style="margin-top:10px;display:flex;gap:8px;justify-content:flex-end">'
    +'<button class="btn" style="font-size:11px;padding:4px 12px;color:#5f6b7a;border-color:#1e2730" onclick="document.getElementById(\'do-ensinar\').remove()">Pular</button>'
    +'<button class="btn btn-grn" style="font-size:11px;padding:4px 12px" onclick="enviarRegraDO(\''+itemId+'\',\'categoria\',\''+valor+'\')">Salvar regra</button>'
    +'</div>';
  div.onclick=function(e){e.stopPropagation();};
  document.body.appendChild(div);
  const _esc=function(e){if(e.key==='Escape'){const el=document.getElementById('do-ensinar');if(el)el.remove();document.removeEventListener('keydown',_esc);}};
  document.addEventListener('keydown',_esc);
}

let _doAnaliseAbort=null;
function analisarItemDO(itemId,btn){
  btn.disabled=true;
  btn.innerHTML='Analisando... <span style="color:#e24b4a;cursor:pointer;text-decoration:underline" onclick="event.stopPropagation();if(_doAnaliseAbort)_doAnaliseAbort.abort();this.parentElement.disabled=false;this.parentElement.innerHTML=\'&#9733; Analisar com IA\';this.parentElement.style.color=\'#9b8ce8\'">cancelar</span>';
  btn.style.color='#e2b340';
  _doAnaliseAbort=new AbortController();
  fetch('/api/do/analisar-item/'+itemId,{method:'POST',signal:_doAnaliseAbort.signal}).then(r=>r.json()).then(d=>{
    if(d.ok&&d.item){
      // Guarda categoria/relevância pré-análise para detectar mudança
      const itemAnt=_doItensTodos.find(i=>i.id===itemId);
      const catAnt=itemAnt?itemAnt.categoria:null;
      const relAnt=itemAnt?itemAnt.relevancia:null;
      // Atualiza nos arrays locais
      [_doItens,_doItensTodos].forEach(arr=>{
        const idx=arr.findIndex(i=>i.id===itemId);
        if(idx>=0)Object.assign(arr[idx],d.item);
      });
      // Se categoria ou relevância mudou e filtro ativo, reseta filtro pra não perder o item
      const mudouCat=catAnt&&d.item.categoria&&catAnt!==d.item.categoria&&_doFiltroCat!=='todos';
      const mudouRel=relAnt&&d.item.relevancia&&relAnt!==d.item.relevancia&&_doFiltroRel!=='todos';
      if(mudouCat)_doFiltroCat='todos';
      if(mudouRel)_doFiltroRel='todos';
      _doItens=_doFiltrados();
      renderDOItens();
      montarFiltrosDO();
      // Expande o item pra ver resultado
      const det=document.getElementById('do-det-'+itemId);
      if(det)det.style.display='block';
    }else{
      btn.disabled=false;btn.textContent='Erro - tentar de novo';btn.style.color='#e24b4a';
      btn.title=d.error||'Erro desconhecido';
    }
  }).catch(e=>{
    if(e.name==='AbortError'){
      btn.disabled=false;btn.innerHTML='&#9733; Analisar com IA';btn.style.color='#9b8ce8';
    }else{
      btn.disabled=false;btn.textContent='Erro de conexao';btn.style.color='#e24b4a';
    }
  });
}

// === MODO 2: Seleção múltipla + análise em lote ===
function toggleSelDO(itemId,cb){
  if(cb.checked)_doSelecionados.add(itemId);
  else _doSelecionados.delete(itemId);
  atualizarBarraSelDO();
}
function atualizarBarraSelDO(){
  const barra=document.getElementById('do-barra-selecao');
  const n=_doSelecionados.size;
  if(n>0){
    barra.style.display='flex';
    document.getElementById('do-sel-count').textContent=n+' selecionado'+(n>1?'s':'');
  }else{
    barra.style.display='none';
  }
}
function selecionarTodosDO(){
  const visiveis=_doFiltrados();
  const todosVis=visiveis.every(it=>_doSelecionados.has(it.id));
  if(todosVis){visiveis.forEach(it=>_doSelecionados.delete(it.id));}
  else{visiveis.forEach(it=>{if(!it._analisado_llm)_doSelecionados.add(it.id);});}
  atualizarBarraSelDO();renderDOItens();
}
function analisarLoteDO(){
  const ids=Array.from(_doSelecionados).filter(id=>{
    const it=_doItensTodos.find(i=>i.id===id);
    return it&&!it._analisado_llm;
  });
  if(!ids.length){
    document.getElementById('do-lote-status').innerHTML='<span class="dim">Todos ja analisados</span>';
    setTimeout(()=>{document.getElementById('do-lote-status').textContent='';},2000);
    return;
  }
  _doLoteAbort=new AbortController();
  const statusEl=document.getElementById('do-lote-status');
  const btnLote=document.querySelector('#do-barra-selecao .btn');
  btnLote.disabled=true;
  btnLote.textContent='Analisando...';
  let done=0;
  statusEl.innerHTML='0/'+ids.length+' <span style="color:#e24b4a;cursor:pointer;text-decoration:underline" onclick="if(_doLoteAbort)_doLoteAbort.abort()">cancelar</span>';

  async function processarLote(){
    for(const id of ids){
      if(_doLoteAbort&&_doLoteAbort.signal.aborted)break;
      try{
        const r=await fetch('/api/do/analisar-item/'+id,{method:'POST',signal:_doLoteAbort.signal});
        const d=await r.json();
        if(d.ok&&d.item){
          [_doItens,_doItensTodos].forEach(arr=>{
            const idx=arr.findIndex(i=>i.id===id);
            if(idx>=0)Object.assign(arr[idx],d.item);
          });
        }
      }catch(e){
        if(e.name==='AbortError')break;
      }
      done++;
      statusEl.innerHTML=done+'/'+ids.length+' <span style="color:#e24b4a;cursor:pointer;text-decoration:underline" onclick="if(_doLoteAbort)_doLoteAbort.abort()">cancelar</span>';
      // Re-render periodicamente (a cada 3 ou no final)
      if(done%3===0||done===ids.length){
        _doItens=_doFiltrados();renderDOItens();montarFiltrosDO();
      }
    }
    _doSelecionados.clear();
    _doItens=_doFiltrados();renderDOItens();montarFiltrosDO();atualizarBarraSelDO();
    btnLote.disabled=false;btnLote.textContent='\u2733 Analisar selecionados';
    statusEl.innerHTML='<span style="color:#3d9a6e">'+done+' analisados</span>';
    setTimeout(()=>{statusEl.textContent='';},3000);
  }
  processarLote();
}

// === MODO 3: Analisar edição completa ===
function analisarEdicaoDO(edicao){
  _doSelecionados.clear();
  _doItensTodos.filter(it=>it._edicao===edicao&&!it._analisado_llm).forEach(it=>_doSelecionados.add(it.id));
  atualizarBarraSelDO();
  if(_doSelecionados.size>0)analisarLoteDO();
  else{
    const s=document.getElementById('do-lote-status');
    if(s){s.innerHTML='<span class="dim">Edicao '+edicao+': todos ja analisados</span>';
    setTimeout(()=>{s.textContent='';},2000);}
  }
}

function enviarRegraDO(itemId,campo,valor){
  const tipo=document.querySelector('input[name="do-ensinar-tipo"]:checked').value;
  let conteudo='';
  if(tipo==='keyword')conteudo=document.getElementById('do-ensinar-kw').value.trim();
  else conteudo=document.getElementById('do-ensinar-ctx').value.trim();
  if(!conteudo){
    const el=tipo==='keyword'?document.getElementById('do-ensinar-kw'):document.getElementById('do-ensinar-ctx');
    el.style.borderColor='#e24b4a';el.focus();
    setTimeout(()=>{el.style.borderColor='#1e2730';},1500);
    return;
  }
  const it=_doItensTodos.find(i=>i.id===itemId);
  const textoItem=it?(it.titulo||'')+' '+(it.resumo||''):'';
  fetch('/api/do/regra-aprendida',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({tipo:tipo,campo:campo,valor:valor,conteudo:conteudo,item_id:itemId,item_texto:textoItem})
  }).then(r=>r.json()).then(d=>{
    const el=document.getElementById('do-ensinar');
    if(d.ok){
      if(el)el.innerHTML='<div style="color:#3d9a6e;padding:20px;text-align:center">'
        +(tipo==='keyword'?'Regra salva — o sistema vai usar esta palavra-chave nas proximas classificacoes.'
        :'Contexto registrado — disponivel no admin para derivar regras futuras.')
        +'</div>';
      setTimeout(()=>{if(el)el.remove();},2500);
    }else{
      if(el)el.innerHTML='<div style="color:#e24b4a;padding:20px">Erro: '+(d.error||'?')+'</div>';
    }
  });
}
</script>

<!-- MODAL REPORTAR ERRO -->
<div id="erro-modal" style="display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.85);z-index:9999;justify-content:center;align-items:center">
<div style="background:#0a0e14;border:2px solid #e24b4a;padding:20px;max-width:480px;width:90%;font-family:'JetBrains Mono',monospace">
<div style="color:#e24b4a;font-size:13px;letter-spacing:2px;margin-bottom:14px">[ REPORTAR ERRO ]</div>
<div style="color:#9aa0a8;font-size:11px;margin-bottom:12px;line-height:1.6">
Encontrou informacao incorreta? Descreva abaixo.<br>
Sua contribuicao ajuda a melhorar a qualidade dos dados.
</div>

<div style="margin-bottom:8px">
<label style="color:#5f6b7a;font-size:10px;letter-spacing:1px">PAGINA / SECAO</label>
<input id="erro-pagina" value="" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;padding:6px 10px;font-family:inherit;font-size:12px;width:100%">
</div>

<div style="margin-bottom:8px">
<label style="color:#5f6b7a;font-size:10px;letter-spacing:1px">QUAL ELEMENTO ESTA ERRADO</label>
<input id="erro-elemento" placeholder="ex: nome do vereador, valor do contrato, data..." style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;padding:6px 10px;font-family:inherit;font-size:12px;width:100%">
</div>

<div style="margin-bottom:8px">
<label style="color:#5f6b7a;font-size:10px;letter-spacing:1px">DESCRICAO DO ERRO *</label>
<textarea id="erro-descricao" rows="3" placeholder="O que esta errado?" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;padding:6px 10px;font-family:inherit;font-size:12px;width:100%;resize:vertical"></textarea>
</div>

<div style="margin-bottom:12px">
<label style="color:#5f6b7a;font-size:10px;letter-spacing:1px">INFORMACAO CORRETA (se souber)</label>
<textarea id="erro-correcao" rows="2" placeholder="Qual seria o correto?" style="background:#080c12;border:1px solid #1e2730;color:#c2c8d0;padding:6px 10px;font-family:inherit;font-size:12px;width:100%;resize:vertical"></textarea>
</div>

<div style="display:flex;gap:8px;align-items:center">
<button onclick="enviarReportErro()" style="background:transparent;border:1px solid #3d9a6e;color:#3d9a6e;padding:8px 16px;font-family:inherit;font-size:12px;cursor:pointer">ENVIAR</button>
<button onclick="fecharReportErro()" style="background:transparent;border:1px solid #1e2730;color:#5f6b7a;padding:8px 16px;font-family:inherit;font-size:12px;cursor:pointer">CANCELAR</button>
<span id="erro-status" style="font-size:11px;margin-left:8px"></span>
</div>
</div>
</div>

<!-- MODAL ATUALIZAÇÃO DISPONÍVEL -->
<div id="modal-update" style="display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.88);z-index:10000;justify-content:center;align-items:center">
<div style="background:#0a0e14;border:2px solid #3d9a6e;padding:24px;max-width:440px;width:90%;font-family:'JetBrains Mono',monospace">
<div style="color:#3d9a6e;font-size:13px;letter-spacing:2px;margin-bottom:14px">[ ATUALIZAÇÃO DISPONÍVEL ]</div>
<div style="color:#c2c8d0;font-size:12px;line-height:1.7;margin-bottom:16px">
Uma nova versão do P.O.V.O. está disponível.<br><br>
<span style="color:#5f6b7a">Versão atual:</span> <span id="update-local" style="color:#e2b340"></span><br>
<span style="color:#5f6b7a">Versão nova:</span> <span id="update-remota" style="color:#3d9a6e"></span>
</div>
<div id="update-status" style="display:none;color:#e2b340;font-size:11px;margin-bottom:12px;line-height:1.5"></div>
<div id="update-btns" style="display:flex;gap:10px">
<button id="btn-atualizar" onclick="executarAtualizacao()" style="background:#3d9a6e;border:none;color:#0a0e14;padding:10px 20px;font-family:inherit;font-size:12px;font-weight:bold;cursor:pointer;letter-spacing:1px">ATUALIZAR</button>
<button onclick="dispensarUpdate()" style="background:transparent;border:1px solid #1e2730;color:#5f6b7a;padding:10px 20px;font-family:inherit;font-size:12px;cursor:pointer">DEPOIS</button>
</div>
</div>
</div>

<script>
// === AUTO-UPDATE CHECK ===
(function(){
  setTimeout(function(){
    fetch('/api/verificar-atualizacao').then(r=>r.json()).then(d=>{
      if(!d.online || d.atualizado) return;
      const vr = d.versao_remota||'?';
      const key = 'povo_update_dismissed_'+vr;
      if(localStorage.getItem(key)) return;
      document.getElementById('update-local').textContent = d.versao_local||'?';
      document.getElementById('update-remota').textContent = vr;
      document.getElementById('modal-update').style.display='flex';
    }).catch(()=>{});
  }, 1500);
})();

function executarAtualizacao(){
  const btn = document.getElementById('btn-atualizar');
  const st = document.getElementById('update-status');
  btn.disabled=true; btn.textContent='ATUALIZANDO...'; btn.style.opacity='0.6';
  st.style.display='block'; st.textContent='Baixando atualização...';
  fetch('/api/atualizar',{method:'POST'}).then(r=>r.json()).then(d=>{
    if(d.ok){
      st.style.color='#3d9a6e';
      st.innerHTML='Atualizado para <b>'+d.versao_depois+'</b>.<br>Reiniciando em 3 segundos...';
      document.getElementById('update-btns').style.display='none';
      setTimeout(()=>{ window.location.reload(); }, 3000);
    } else {
      st.style.color='#e24b4a';
      st.textContent='Erro: '+d.msg;
      btn.disabled=false; btn.textContent='TENTAR NOVAMENTE'; btn.style.opacity='1';
    }
  }).catch(e=>{
    st.style.color='#e24b4a'; st.textContent='Falha de conexão: '+e;
    btn.disabled=false; btn.textContent='TENTAR NOVAMENTE'; btn.style.opacity='1';
  });
}

function dispensarUpdate(){
  const vr = document.getElementById('update-remota').textContent;
  if(vr && vr!=='?') localStorage.setItem('povo_update_dismissed_'+vr, '1');
  document.getElementById('modal-update').style.display='none';
}
</script>

</body></html>"""


def _patch_reporter():
    from reporter import ReportGenerator
    if not hasattr(ReportGenerator, 'salvar_relatorio_camara'):
        def salvar_relatorio_camara(self, analises, nome=None):
            if nome is None:
                nome = f"camara_{datetime.now().strftime('%Y-%m-%d')}"
            conteudo = self._gerar_relatorio_camara(analises)
            md_path = REPORTS_DIR / f"{nome}.md"
            md_path.write_text(conteudo, encoding="utf-8")
            return md_path
        ReportGenerator.salvar_relatorio_camara = salvar_relatorio_camara

_patch_reporter()


def _patch_reporter_conselhos():
    from reporter import ReportGenerator
    if not hasattr(ReportGenerator, 'salvar_relatorio_conselhos'):
        def salvar_relatorio_conselhos(self, analises, nome=None):
            if nome is None:
                nome = f"conselhos_{datetime.now().strftime('%Y-%m-%d')}"
            linhas = ["# Relatório — Conselhos Municipais\n"]
            for a in analises:
                sigla = a.get("conselho_sigla", a.get("_conselho_sigla", "?"))
                cnome = a.get("conselho_nome", a.get("_conselho_nome", ""))
                linhas.append(f"## {sigla} — {cnome}\n")
                linhas.append(a.get("resumo_geral", "") + "\n")
                for d in a.get("deliberacoes", []):
                    res = d.get("resultado", "")
                    val = f" | {d['valor_fundo']}" if d.get("valor_fundo") else ""
                    linhas.append(f"- **Deliberação** ({res}): {d.get('assunto','')}{val}")
                for d in a.get("discussoes", []):
                    div = " ⚡" if d.get("houve_divergencia") else ""
                    linhas.append(f"- **Discussão**{div}: {d.get('tema','')} — {d.get('resumo','')}")
                for al in a.get("alertas", []):
                    linhas.append(f"- {al.get('nivel','')} **{al.get('titulo','')}**: {al.get('descricao','')}")
                linhas.append("")
            md_path = REPORTS_DIR / f"{nome}.md"
            md_path.write_text("\n".join(linhas), encoding="utf-8")
            return md_path
        ReportGenerator.salvar_relatorio_conselhos = salvar_relatorio_conselhos

_patch_reporter_conselhos()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s", datefmt="%H:%M:%S")
    print("=" * 50)
    print("  P.O.V.O. v2.0-alpha")
    _ctx = get_ctx()
    print(f"  {_ctx.municipio}/{_ctx.uf}")
    print("  Painel de Observacao e Visibilidade Oficial")
    print("  http://localhost:5000")
    print("=" * 50)

    # Auto-update check (silencioso)
    try:
        ver = verificar_atualizacoes()
        if ver["online"] and not ver["atualizado"]:
            print(f"  >> Nova versao disponivel: {ver['versao_remota']}")
            print(f"     (atual: {ver['versao_local']})")
    except Exception:
        pass

    app.run(debug=False, host="0.0.0.0", port=5000, threaded=True)
