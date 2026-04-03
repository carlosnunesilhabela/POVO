"""
Gerador de relatórios do Diário Oficial de Ilhabela.

Transforma as análises em relatórios em Markdown e PDF.
Aplica camada ética: linguagem neutra, factual e informativa.
"""
import logging
from datetime import datetime
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import HexColor
from reportlab.lib.units import cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, HRFlowable,
)

from config import CATEGORIAS, REPORTS_DIR, BASE_URL
from cidade_ctx import get_ctx
from analyzer import DISCLAIMER, ETHICS_VERSION

logger = logging.getLogger(__name__)


class ReportGenerator:
    """Gera relatórios a partir das análises."""

    def __init__(self, cidade_slug: str = None):
        self.ctx = get_ctx(cidade_slug)

    # ==================================================================
    # MARKDOWN
    # ==================================================================
    def gerar_relatorio(self, analises: list[dict]) -> str:
        """Gera relatório consolidado em Markdown."""
        if not analises:
            return "# Sem dados para reportar\n\nNenhuma edição analisada."

        data_geracao = datetime.now().strftime("%d/%m/%Y às %H:%M")
        datas_edicoes = [a.get("data", "?") for a in analises]
        edicoes_nums = [a.get("edicao", "?") for a in analises]

        linhas = [
            f"# P.O.V.O. — Diário Oficial de {self.ctx.municipio}",
            "",
            f"**Relatório gerado em:** {data_geracao}",
            f"**Edições analisadas:** {', '.join(edicoes_nums)}",
            f"**Período:** {min(datas_edicoes)[:10]} a {max(datas_edicoes)[:10]}",
            "",
            "---",
            "",
        ]

        # Alertas (suporta formato novo estruturado e antigo string)
        todos_alertas = []
        for a in analises:
            edicao = a.get("edicao", "?")
            for alerta in a.get("alertas", []):
                if isinstance(alerta, dict):
                    alerta["_edicao"] = edicao
                    todos_alertas.append(alerta)
                else:
                    # Formato antigo (string) → converte
                    todos_alertas.append({
                        "nivel": "🟠",
                        "tipo": "ATENÇÃO",
                        "titulo": alerta[:60],
                        "descricao": alerta,
                        "_edicao": edicao,
                    })

        if todos_alertas:
            # Ordena: 🔴 primeiro, depois 🟠, depois 🔵
            ordem_nivel = {"🔴": 0, "🟠": 1, "🔵": 2}
            todos_alertas.sort(key=lambda x: ordem_nivel.get(x.get("nivel", "🟠"), 1))

            linhas.append("## 🚨 ALERTAS")
            linhas.append("")
            for al in todos_alertas:
                nivel = al.get("nivel", "🟠")
                tipo = al.get("tipo", "ATENÇÃO")
                titulo = al.get("titulo", "")
                desc = al.get("descricao", "")
                ed = al.get("_edicao", "?")
                dados = al.get("dados", {})
                cruzada = al.get("fonte_cruzada", "")

                linhas.append(f"**{nivel} [{tipo}]** {titulo} *(Ed. {ed})*")
                if desc:
                    linhas.append(f"  {desc}")

                # Dados estruturados
                dados_parts = []
                if dados.get("valor"):
                    dados_parts.append(f"Valor: {dados['valor']}")
                if dados.get("percentual"):
                    dados_parts.append(f"{dados['percentual']}")
                if dados.get("referencia"):
                    dados_parts.append(f"Ref: {dados['referencia']}")
                if dados.get("partes"):
                    dados_parts.append(f"Partes: {', '.join(dados['partes'])}")
                if dados_parts:
                    linhas.append(f"  *{' | '.join(dados_parts)}*")

                if cruzada:
                    linhas.append(f"  🔗 {cruzada}")

                linhas.append("")

            linhas.append("---")
            linhas.append("")

        # Resumo Executivo
        linhas.append("## 📊 Resumo Executivo")
        linhas.append("")
        for a in analises:
            linhas.append(f"**Edição {a['edicao']}** ({a.get('data', '?')[:10]}):")
            linhas.append(f"{a.get('resumo_executivo', 'Sem resumo.')}")
            linhas.append("")

        linhas.append("---")
        linhas.append("")

        # Itens por categoria
        itens_por_cat = {cat: [] for cat in CATEGORIAS}
        for a in analises:
            for item in a.get("itens", []):
                cat = item.get("categoria", "outros")
                if cat not in itens_por_cat:
                    cat = "outros"
                item["_edicao"] = a["edicao"]
                itens_por_cat[cat].append(item)

        ordem = [
            "inexigibilidade", "desapropriacao", "obras", "licitacoes",
            "decretos", "nomeacoes", "disciplinar", "meioambiente",
            "financas", "ferias",
        ]

        for cat in ordem:
            itens = itens_por_cat.get(cat, [])
            config = CATEGORIAS.get(cat, {})
            emoji = config.get("emoji", "📌")
            nome = config.get("nome", cat.title())

            if not itens and cat == "ferias":
                resumos_ferias = [
                    a.get("resumo_ferias", "")
                    for a in analises
                    if a.get("resumo_ferias")
                ]
                if resumos_ferias:
                    linhas.append(f"## {emoji} {nome}")
                    linhas.append("")
                    for rf in resumos_ferias:
                        linhas.append(f"- {rf}")
                    linhas.append("")
                    linhas.append("---")
                    linhas.append("")
                continue

            if not itens:
                continue

            linhas.append(f"## {emoji} {nome} ({len(itens)} itens)")
            linhas.append("")

            for item in itens:
                relevancia_badge = self._badge_relevancia(item.get("relevancia", "media"))
                linhas.append(
                    f"### {relevancia_badge} {item.get('titulo', 'Sem título')} "
                    f"*(Ed. {item.get('_edicao', '?')})*"
                )
                linhas.append("")
                linhas.append(item.get("resumo", ""))
                linhas.append("")

                detalhes = item.get("detalhes", {})
                if detalhes:
                    partes = detalhes.get("partes_envolvidas", [])
                    valores = detalhes.get("valores", [])
                    datas = detalhes.get("datas_relevantes", [])
                    refs = detalhes.get("numeros_referencia", [])

                    if partes:
                        linhas.append(f"- **Partes:** {', '.join(partes)}")
                    if valores:
                        linhas.append(f"- **Valores:** {', '.join(valores)}")
                    if datas:
                        linhas.append(f"- **Datas:** {', '.join(datas)}")
                    if refs:
                        linhas.append(f"- **Referências:** {', '.join(refs)}")
                    linhas.append("")

            linhas.append("---")
            linhas.append("")

        # Estatísticas
        linhas.append("## 📈 Estatísticas")
        linhas.append("")
        total_itens = sum(
            a.get("estatisticas", {}).get("total_itens", 0) for a in analises
        )
        linhas.append(f"**Total de itens identificados:** {total_itens}")
        linhas.append("")

        totais_cat = {cat: 0 for cat in CATEGORIAS}
        for a in analises:
            por_cat = a.get("estatisticas", {}).get("por_categoria", {})
            for cat, n in por_cat.items():
                if cat in totais_cat:
                    totais_cat[cat] += n

        linhas.append("| Categoria | Qtd |")
        linhas.append("|-----------|-----|")
        for cat in ordem:
            config = CATEGORIAS.get(cat, {})
            nome = config.get("nome", cat)
            emoji = config.get("emoji", "")
            linhas.append(f"| {emoji} {nome} | {totais_cat.get(cat, 0)} |")
        linhas.append("")

        # Rodapé
        linhas.append("---")
        linhas.append("")
        linhas.append(f"*{DISCLAIMER}*")
        linhas.append("")
        linhas.append(
            f"*Gerado pelo P.O.V.O. — "
            f"Código ético v{ETHICS_VERSION}*  "
        )
        linhas.append(
            f"*Fonte: [{BASE_URL}/portal/diario-oficial]"
            f"({BASE_URL}/portal/diario-oficial)*"
        )

        return "\n".join(linhas)

    # ==================================================================
    # PDF
    # ==================================================================
    def gerar_pdf(self, analises: list[dict], filepath: Path) -> Path:
        """Gera relatório em PDF formatado e profissional."""
        if not analises:
            return None

        doc = SimpleDocTemplate(
            str(filepath),
            pagesize=A4,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
            leftMargin=2.5 * cm,
            rightMargin=2.5 * cm,
        )

        # ----- Estilos -----
        styles = getSampleStyleSheet()

        s_titulo = ParagraphStyle(
            "Titulo",
            parent=styles["Title"],
            fontSize=20,
            spaceAfter=6,
            textColor=HexColor("#1a5276"),
        )
        s_subtitulo = ParagraphStyle(
            "Subtitulo",
            parent=styles["Normal"],
            fontSize=10,
            textColor=HexColor("#666666"),
            spaceAfter=12,
        )
        s_secao = ParagraphStyle(
            "Secao",
            parent=styles["Heading1"],
            fontSize=14,
            spaceBefore=18,
            spaceAfter=8,
            textColor=HexColor("#1a5276"),
            borderWidth=1,
            borderColor=HexColor("#1a5276"),
            borderPadding=4,
        )
        s_subsecao = ParagraphStyle(
            "Subsecao",
            parent=styles["Heading2"],
            fontSize=11,
            spaceBefore=10,
            spaceAfter=4,
            textColor=HexColor("#2c3e50"),
        )
        s_corpo = ParagraphStyle(
            "Corpo",
            parent=styles["Normal"],
            fontSize=9.5,
            leading=13,
            spaceAfter=6,
        )
        s_alerta = ParagraphStyle(
            "Alerta",
            parent=styles["Normal"],
            fontSize=10,
            textColor=HexColor("#c0392b"),
            backColor=HexColor("#fdf2f2"),
            borderWidth=1,
            borderColor=HexColor("#e74c3c"),
            borderPadding=6,
            spaceBefore=4,
            spaceAfter=4,
        )
        s_detalhe = ParagraphStyle(
            "Detalhe",
            parent=styles["Normal"],
            fontSize=9,
            leftIndent=20,
            textColor=HexColor("#555555"),
            spaceAfter=2,
        )
        s_rodape = ParagraphStyle(
            "Rodape",
            parent=styles["Normal"],
            fontSize=8,
            textColor=HexColor("#999999"),
            alignment=1,  # center
        )

        story = []

        # ----- Cabeçalho -----
        data_geracao = datetime.now().strftime("%d/%m/%Y as %H:%M")
        edicoes_nums = [a.get("edicao", "?") for a in analises]
        datas_edicoes = [a.get("data", "?") for a in analises]

        story.append(Paragraph(f"P.O.V.O. — Diario Oficial de {self.ctx.municipio}", s_titulo))
        story.append(Paragraph(
            f"Relatorio gerado em: {data_geracao}<br/>"
            f"Edicoes analisadas: {', '.join(edicoes_nums)}<br/>"
            f"Periodo: {min(datas_edicoes)[:10]} a {max(datas_edicoes)[:10]}",
            s_subtitulo,
        ))
        story.append(HRFlowable(width="100%", color=HexColor("#1a5276"), thickness=2))
        story.append(Spacer(1, 12))

        # ----- Alertas -----
        todos_alertas = []
        for a in analises:
            edicao = a.get("edicao", "?")
            for alerta in a.get("alertas", []):
                if isinstance(alerta, dict):
                    nivel = alerta.get("nivel", "🟠")
                    tipo = alerta.get("tipo", "ATENÇÃO")
                    titulo = alerta.get("titulo", "")
                    desc = alerta.get("descricao", "")
                    texto = f"[Ed. {edicao}] {nivel} [{tipo}] {titulo}"
                    if desc:
                        texto += f" — {desc}"
                    todos_alertas.append((nivel, texto))
                else:
                    todos_alertas.append(("🟠", f"[Ed. {edicao}] {alerta}"))

        if todos_alertas:
            # Ordena por nível
            ordem = {"🔴": 0, "🟠": 1, "🔵": 2}
            todos_alertas.sort(key=lambda x: ordem.get(x[0], 1))

            story.append(Paragraph("ALERTAS", s_secao))
            for _, texto in todos_alertas:
                story.append(Paragraph(f"<b>{texto}</b>", s_alerta))
            story.append(Spacer(1, 8))

        # ----- Resumo Executivo -----
        story.append(Paragraph("Resumo Executivo", s_secao))
        for a in analises:
            story.append(Paragraph(
                f"<b>Edicao {a['edicao']}</b> ({a.get('data', '?')[:10]}):",
                s_subsecao,
            ))
            resumo = a.get("resumo_executivo", "Sem resumo.")
            story.append(Paragraph(resumo, s_corpo))
        story.append(Spacer(1, 8))

        # ----- Itens por categoria -----
        itens_por_cat = {cat: [] for cat in CATEGORIAS}
        for a in analises:
            for item in a.get("itens", []):
                cat = item.get("categoria", "outros")
                if cat not in itens_por_cat:
                    cat = "outros"
                item["_edicao"] = a["edicao"]
                itens_por_cat[cat].append(item)

        ordem = [
            "inexigibilidade", "desapropriacao", "obras", "licitacoes",
            "decretos", "nomeacoes", "disciplinar", "meioambiente",
            "financas", "ferias",
        ]

        for cat in ordem:
            itens = itens_por_cat.get(cat, [])
            config = CATEGORIAS.get(cat, {})
            nome = config.get("nome", cat.title())

            # Ferias: resumo breve
            if not itens and cat == "ferias":
                resumos = [
                    a.get("resumo_ferias", "")
                    for a in analises if a.get("resumo_ferias")
                ]
                if resumos:
                    story.append(Paragraph(f"Ferias de Servidores", s_secao))
                    for rf in resumos:
                        story.append(Paragraph(rf, s_corpo))
                continue

            if not itens:
                continue

            story.append(Paragraph(f"{nome} ({len(itens)} itens)", s_secao))

            for item in itens:
                rel = item.get("relevancia", "media")
                cor_rel = {"critica": "#e74c3c", "alta": "#e67e22", "media": "#f1c40f", "baixa": "#27ae60"}.get(rel, "#999")
                badge = f'<font color="{cor_rel}"><b>[{rel.upper()}]</b></font>'

                titulo = item.get("titulo", "Sem titulo")
                ed = item.get("_edicao", "?")
                story.append(Paragraph(
                    f'{badge} {titulo} <font color="#999999">(Ed. {ed})</font>',
                    s_subsecao,
                ))
                story.append(Paragraph(item.get("resumo", ""), s_corpo))

                detalhes = item.get("detalhes", {})
                if detalhes:
                    partes = detalhes.get("partes_envolvidas", [])
                    valores = detalhes.get("valores", [])
                    datas = detalhes.get("datas_relevantes", [])
                    refs = detalhes.get("numeros_referencia", [])

                    if partes:
                        story.append(Paragraph(f"<b>Partes:</b> {', '.join(partes)}", s_detalhe))
                    if valores:
                        story.append(Paragraph(f"<b>Valores:</b> {', '.join(valores)}", s_detalhe))
                    if datas:
                        story.append(Paragraph(f"<b>Datas:</b> {', '.join(datas)}", s_detalhe))
                    if refs:
                        story.append(Paragraph(f"<b>Referencias:</b> {', '.join(refs)}", s_detalhe))

                story.append(Spacer(1, 4))

        # ----- Estatísticas -----
        story.append(Paragraph("Estatisticas", s_secao))

        total_itens = sum(
            a.get("estatisticas", {}).get("total_itens", 0) for a in analises
        )
        story.append(Paragraph(f"<b>Total de itens identificados:</b> {total_itens}", s_corpo))

        totais_cat = {cat: 0 for cat in CATEGORIAS}
        for a in analises:
            por_cat = a.get("estatisticas", {}).get("por_categoria", {})
            for cat, n in por_cat.items():
                if cat in totais_cat:
                    totais_cat[cat] += n

        # Tabela de estatísticas
        dados_tabela = [["Categoria", "Quantidade"]]
        for cat in ordem:
            config = CATEGORIAS.get(cat, {})
            nome = config.get("nome", cat)
            dados_tabela.append([nome, str(totais_cat.get(cat, 0))])

        tabela = Table(dados_tabela, colWidths=[12 * cm, 4 * cm])
        tabela.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HexColor("#1a5276")),
            ("TEXTCOLOR", (0, 0), (-1, 0), HexColor("#ffffff")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ALIGN", (1, 0), (1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, HexColor("#cccccc")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#f8f9fa"), HexColor("#ffffff")]),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(Spacer(1, 8))
        story.append(tabela)

        # ----- Rodapé -----
        story.append(Spacer(1, 20))
        story.append(HRFlowable(width="100%", color=HexColor("#cccccc"), thickness=1))
        story.append(Spacer(1, 8))
        story.append(Paragraph(
            f"Gerado automaticamente pelo P.O.V.O. — Diario Oficial de {self.ctx.municipio}",
            s_rodape,
        ))
        story.append(Paragraph(
            f"Fonte: {BASE_URL}/portal/diario-oficial",
            s_rodape,
        ))

        # Gera o PDF
        doc.build(story)
        logger.info(f"PDF gerado: {filepath}")
        return filepath

    # ==================================================================
    # SALVAR (Markdown + PDF)
    # ==================================================================
    def salvar_relatorio(self, analises: list[dict], nome: str = None) -> Path:
        """Gera e salva o relatório em Markdown e PDF."""
        if nome is None:
            data = datetime.now().strftime("%Y-%m-%d")
            nome = f"relatorio_{data}"

        # Separa análises por fonte
        analises_do = [a for a in analises if a.get("_fonte") == "diario_oficial"]
        analises_cam = [a for a in analises if a.get("_fonte", "").startswith("camara")]

        # Gera Markdown
        partes = []

        if analises_do:
            partes.append(self.gerar_relatorio(analises_do))

        if analises_cam:
            partes.append(self._gerar_relatorio_camara(analises_cam))

        conteudo_md = "\n\n".join(partes) if partes else "# Sem dados para reportar"
        md_path = REPORTS_DIR / f"{nome}.md"
        md_path.write_text(conteudo_md, encoding="utf-8")
        logger.info(f"Markdown salvo: {md_path}")

        # PDF gerado sob demanda pelo botão 🖨 no viewer — não automaticamente
        return md_path

    # ==================================================================
    # CÂMARA — Relatório Legislativo em Markdown
    # ==================================================================
    def _gerar_relatorio_camara(self, analises: list[dict]) -> str:
        """Gera relatório da Câmara Municipal em Markdown."""
        linhas = [
            f"# P.O.V.O. — Câmara Municipal de {self.ctx.municipio}",
            "",
            f"**Gerado em:** {datetime.now().strftime('%d/%m/%Y às %H:%M')}",
            f"**Documentos analisados:** {len(analises)}",
            "",
            "---",
            "",
        ]

        for analise in analises:
            tipo = analise.get("tipo_documento", analise.get("_tipo", "?"))
            data = analise.get("data_sessao", analise.get("_data", "?"))
            tipo_sessao = analise.get("tipo_sessao", "")

            linhas.append(f"## 📋 {tipo.title()} — {data} {tipo_sessao}")
            linhas.append("")
            linhas.append(analise.get("resumo_geral", "Sem resumo."))
            linhas.append("")

            # Presença
            presentes = analise.get("vereadores_presentes", [])
            ausentes = analise.get("vereadores_ausentes", [])
            if presentes or ausentes:
                linhas.append(f"**Presentes:** {len(presentes)} | **Ausentes:** {len(ausentes)}")
                if ausentes:
                    linhas.append(f"Ausentes: {', '.join(ausentes)}")
                linhas.append("")

            # Alertas (formato estruturado)
            alertas = analise.get("alertas", [])
            if alertas:
                linhas.append("### 🚨 Alertas")
                linhas.append("")

                # Normaliza: suporta dict (novo) e string (fallback)
                alertas_norm = []
                for a in alertas:
                    if isinstance(a, dict):
                        alertas_norm.append(a)
                    else:
                        alertas_norm.append({
                            "nivel": "🟠", "tipo": "ATENÇÃO",
                            "titulo": str(a)[:60], "descricao": str(a),
                        })

                # Ordena por nível
                ordem = {"🔴": 0, "🟠": 1, "🔵": 2}
                alertas_norm.sort(key=lambda x: ordem.get(x.get("nivel", "🟠"), 1))

                for al in alertas_norm:
                    nivel = al.get("nivel", "🟠")
                    tipo = al.get("tipo", "ATENÇÃO")
                    titulo = al.get("titulo", "")
                    desc = al.get("descricao", "")
                    dados = al.get("dados", {})
                    cruzada = al.get("fonte_cruzada", "")

                    linhas.append(f"**{nivel} [{tipo}]** {titulo}")
                    if desc:
                        linhas.append(f"  {desc}")

                    dados_parts = []
                    if dados.get("valor"):
                        dados_parts.append(f"Valor: {dados['valor']}")
                    if dados.get("percentual"):
                        dados_parts.append(f"{dados['percentual']}")
                    if dados.get("referencia"):
                        dados_parts.append(f"Ref: {dados['referencia']}")
                    if dados.get("partes"):
                        partes = dados["partes"]
                        if isinstance(partes, list):
                            partes = ", ".join(partes)
                        dados_parts.append(f"Partes: {partes}")
                    if dados_parts:
                        linhas.append(f"  *{' | '.join(dados_parts)}*")

                    if cruzada:
                        linhas.append(f"  🔗 {cruzada}")

                    linhas.append("")

            # Projetos de lei votados
            pls = analise.get("projetos_lei_votados", [])
            if pls:
                linhas.append(f"### 📜 Projetos de Lei Votados ({len(pls)})")
                linhas.append("")
                for pl in pls:
                    resultado = pl.get("resultado", "?").upper()
                    badge = {"APROVADO": "✅", "REJEITADO": "❌", "ADIADO": "⏳", "RETIRADO": "↩️"}.get(resultado, "❓")
                    urgencia = " ⚡ URGÊNCIA" if pl.get("regime_urgencia") else ""
                    origem = "Executivo" if pl.get("origem") == "executivo" else "Legislativo"

                    linhas.append(f"**{pl.get('numero', '?')}** {badge} {resultado}{urgencia}")
                    linhas.append(f"- Ementa: {pl.get('ementa', '?')}")
                    linhas.append(f"- Autor: {pl.get('autor', '?')} ({origem})")
                    if pl.get("votacao") == "nominal" or pl.get("votos_contra", 0) > 0:
                        linhas.append(
                            f"- Votação: {pl.get('votos_favor', '?')} a favor, "
                            f"{pl.get('votos_contra', '?')} contra, "
                            f"{pl.get('abstencoes', 0)} abstenções"
                        )
                    elif pl.get("votacao") == "unanime":
                        linhas.append("- Votação: **Unânime**")
                    linhas.append(f"- Tema: {pl.get('tema', '?')}")
                    linhas.append("")

            # Projetos na pauta (ainda não votados)
            pls_pauta = analise.get("projetos_lei_pauta", [])
            if pls_pauta:
                linhas.append(f"### 📌 Projetos na Pauta ({len(pls_pauta)})")
                linhas.append("")
                for pl in pls_pauta:
                    urgencia = " ⚡" if pl.get("regime_urgencia") else ""
                    linhas.append(f"- **{pl.get('numero', '?')}**{urgencia}: {pl.get('ementa', '?')} — Autor: {pl.get('autor', '?')}")
                linhas.append("")

            # Requerimentos
            reqs = analise.get("requerimentos", [])
            if reqs:
                linhas.append(f"### 📝 Requerimentos ({len(reqs)})")
                linhas.append("")
                for r in reqs:
                    tipo_badge = {
                        "fiscalizacao": "🔍 FISCALIZAÇÃO",
                        "obra": "🏗️ Obra",
                        "informacao": "ℹ️ Informação",
                        "homenagem": "🏅 Homenagem",
                        "outro": "📌 Outro",
                    }.get(r.get("tipo", "outro"), "📌")
                    linhas.append(f"- **{r.get('numero', '?')}** [{tipo_badge}] — {r.get('vereador', '?')}: {r.get('resumo', '?')}")
                linhas.append("")

            # Indicações
            inds = analise.get("indicacoes", [])
            if inds:
                linhas.append(f"### 👉 Indicações ({len(inds)})")
                linhas.append("")
                for ind in inds:
                    bairro = f" ({ind['bairro']})" if ind.get("bairro") else ""
                    linhas.append(f"- **{ind.get('numero', '?')}** — {ind.get('vereador', '?')}: {ind.get('pedido', '?')}{bairro}")
                linhas.append("")

            # Vetos
            vetos = analise.get("vetos_prefeito", [])
            if vetos:
                linhas.append(f"### ⛔ Vetos do Prefeito ({len(vetos)})")
                linhas.append("")
                for v in vetos:
                    resultado_veto = "MANTIDO" if v.get("resultado") == "mantido" else "DERRUBADO"
                    linhas.append(f"- **{v.get('numero_pl', '?')}** — Veto {resultado_veto}: {v.get('motivo_veto', '?')}")
                linhas.append("")

            # Debates
            debates = analise.get("debates", [])
            if debates:
                linhas.append(f"### 💬 Debates ({len(debates)})")
                linhas.append("")
                for d in debates:
                    polemica = " 🔥" if d.get("houve_polemica") else ""
                    vereadores = ", ".join(d.get("vereadores", []))
                    linhas.append(f"- [{d.get('tema', '?')}]{polemica} {vereadores}: {d.get('resumo', '?')}")
                linhas.append("")

            # Audiências públicas
            auds = analise.get("audiencias_publicas", [])
            if auds:
                linhas.append(f"### 🎤 Audiências Públicas ({len(auds)})")
                linhas.append("")
                for a in auds:
                    obrig = " (obrigatória)" if a.get("obrigatoria") else ""
                    linhas.append(f"- {a.get('tema', '?')} — {a.get('data', '?')}{obrig}")
                linhas.append("")

            # ------ ÍNDICE DE FISCALIZAÇÃO ------
            fisc = analise.get("indice_fiscalizacao", {})
            linhas.append("### 📊 Estatísticas da Sessão")
            linhas.append("")
            total_req = fisc.get("total_requerimentos", 0)
            req_fisc = fisc.get("requerimentos_fiscalizacao", 0)
            req_obra = fisc.get("requerimentos_obra", 0)
            req_hom = fisc.get("requerimentos_homenagem", 0)

            if total_req > 0:
                pct = (req_fisc / total_req) * 100
                linhas.append(f"| Tipo | Qtd | % |")
                linhas.append(f"|------|-----|---|")
                linhas.append(f"| 🔍 Fiscalização | {req_fisc} | {pct:.0f}% |")
                linhas.append(f"| 🏗️ Obras | {req_obra} | {(req_obra/total_req)*100:.0f}% |")
                linhas.append(f"| 🏅 Homenagens | {req_hom} | {(req_hom/total_req)*100:.0f}% |")
                linhas.append(f"| Outros | {fisc.get('requerimentos_outros', 0)} | — |")
                linhas.append(f"| **TOTAL** | **{total_req}** | |")
            else:
                linhas.append("Nenhum requerimento registrado nesta sessão.")

            linhas.append("")

            if fisc.get("houve_cpi"):
                linhas.append("- ✅ Houve CPI ativa")
            if fisc.get("houve_convocacao_secretario"):
                linhas.append("- ✅ Houve convocação de secretário")

            avaliacao = fisc.get("avaliacao", "")
            if avaliacao:
                linhas.append(f"\n> **{avaliacao}**")
            linhas.append("")

            # ------ CATÁLOGO TEMÁTICO ------
            catalogo = analise.get("catalogo_tematico", {})
            temas_com_valor = {k: v for k, v in catalogo.items() if v > 0}
            if temas_com_valor:
                linhas.append("### 🏷️ Temas Abordados")
                linhas.append("")
                linhas.append("| Tema | Menções |")
                linhas.append("|------|---------|")
                for tema, n in sorted(temas_com_valor.items(), key=lambda x: -x[1]):
                    nome_tema = tema.replace("_", " ").title()
                    destaque = " 🔍" if tema == "fiscalizacao_executivo" else ""
                    linhas.append(f"| {nome_tema}{destaque} | {n} |")
                linhas.append("")

                if "fiscalizacao_executivo" not in temas_com_valor:
                    linhas.append("> ⚠️ **ZERO menções a fiscalização do Executivo nesta sessão.**")
                    linhas.append("")

            # ------ PERFIL POR VEREADOR ------
            perfis = analise.get("perfil_vereadores", [])
            if perfis:
                linhas.append("### 👥 Perfil dos Vereadores nesta Sessão")
                linhas.append("")
                for p in perfis:
                    nome = p.get("nome", "?")
                    n_pls = p.get("pls_apresentados", 0)
                    n_ind = p.get("indicacoes", 0)
                    n_req = p.get("requerimentos", 0)
                    n_fisc = p.get("requerimentos_fiscalizacao", 0)
                    temas = ", ".join(p.get("temas_abordados", []))

                    linhas.append(f"**{nome}**")
                    atividades = []
                    if n_pls:
                        atividades.append(f"{n_pls} PL(s)")
                    if n_ind:
                        atividades.append(f"{n_ind} indicação(ões)")
                    if n_req:
                        atividades.append(f"{n_req} requerimento(s)")
                    if n_fisc:
                        atividades.append(f"**{n_fisc} de fiscalização**")

                    if atividades:
                        linhas.append(f"- Atividade: {', '.join(atividades)}")
                    if temas:
                        linhas.append(f"- Temas: {temas}")

                    votos = p.get("posicoes_votacao", [])
                    if votos:
                        for v in votos:
                            emoji = {"favor": "✅", "contra": "❌", "abstencao": "⚪"}.get(v.get("voto", ""), "❓")
                            linhas.append(f"- {emoji} {v.get('pl', '?')}: {v.get('voto', '?')}")
                    linhas.append("")

            linhas.append("---")
            linhas.append("")

        # Rodapé
        linhas.append(f"*{DISCLAIMER}*")
        linhas.append("")
        linhas.append(
            f"*Gerado pelo P.O.V.O. — "
            f"Código ético v{ETHICS_VERSION}*  "
        )
        linhas.append(
            f"*Fonte: Câmara Municipal de {self.ctx.municipio}*"
        )

        return "\n".join(linhas)

    @staticmethod
    def _badge_relevancia(nivel: str) -> str:
        badges = {
            "critica": "🔴",
            "alta": "🟠",
            "media": "🟡",
            "baixa": "🟢",
        }
        return badges.get(nivel, "⚪")
