"""
P.O.V.O. — Painel de Observação e Visibilidade Oficial — Script Principal.

v3 - Duas fontes: Diário Oficial (Executivo) + Câmara Municipal (Legislativo)

Pipeline:
1. Coleta PDFs do Diário Oficial e da Câmara
2. Extrai texto dos PDFs
3. Analisa conteúdo com IA (Claude)
4. Gera relatório consolidado com cruzamento de fontes
"""
import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from config import REPORTS_DIR
from scraper import DiarioScraper
from extractor import PDFExtractor
from analyzer import DiarioAnalyzer
from reporter import ReportGenerator
from cidade_ctx import get_ctx

# Configuração de logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("main")


def coletar_diario(dias: int = 7, edicao: str = None, force: bool = False) -> list:
    """Coleta edições do Diário Oficial."""
    logger.info("📥 FONTE 1: Diário Oficial")
    scraper = DiarioScraper()

    try:
        edicoes = scraper.coletar(
            dias=dias,
            edicao_especifica=edicao,
            force=force,
        )
        logger.info(f"✅ Diário Oficial: {len(edicoes)} edições coletadas")
        return edicoes
    except Exception as e:
        logger.error(f"Erro na coleta do Diário Oficial: {e}")
        return []


def coletar_camara(ano: int = None, tipos: list = None, limite: int = 1) -> list:
    """Coleta documentos da Câmara Municipal."""
    logger.info("📥 FONTE 2: Câmara Municipal")

    try:
        from camara_scraper import CamaraScraper
        scraper = CamaraScraper()
        docs = scraper.coletar(ano=ano, tipos=tipos, limite=limite)
        logger.info(f"✅ Câmara: {len(docs)} documentos coletados")
        return docs
    except ImportError as e:
        logger.warning(
            f"⚠️  Câmara: Playwright não instalado. "
            f"Pulando coleta da Câmara.\n"
            f"Para habilitar, execute:\n"
            f"  pip install playwright\n"
            f"  playwright install chromium"
        )
        return []
    except Exception as e:
        logger.error(f"Erro na coleta da Câmara: {e}")
        return []


def executar(
    dias: int = 7,
    edicao: str = None,
    force: bool = False,
    fontes: list = None,
    camara_tipos: list = None,
    camara_limite: int = 1,
):
    """Pipeline principal de execução."""

    inicio = datetime.now()
    logger.info("=" * 60)
    logger.info("🏝️  P.O.V.O. — Painel de Observação e Visibilidade Oficial")
    logger.info("=" * 60)

    if fontes is None:
        fontes = ["diario", "camara"]
    if camara_tipos is None:
        camara_tipos = ["pautas", "atas", "projetos"]

    # ------ 1. COLETA ------
    logger.info("\n" + "=" * 40)
    logger.info("📥 ETAPA 1: Coleta de documentos")
    logger.info("=" * 40)

    edicoes_diario = []
    docs_camara = []

    if "diario" in fontes:
        edicoes_diario = coletar_diario(dias, edicao, force)

    if "camara" in fontes:
        docs_camara = coletar_camara(
            ano=datetime.now().year,
            tipos=camara_tipos,
            limite=camara_limite,
        )

    total_docs = len(edicoes_diario) + len(docs_camara)
    if total_docs == 0:
        logger.info("Nenhum documento para processar. Encerrando.")
        return

    # ------ 2. EXTRAÇÃO DE TEXTO ------
    logger.info("\n" + "=" * 40)
    logger.info("📄 ETAPA 2: Extração de texto")
    logger.info("=" * 40)

    extractor = PDFExtractor()
    dados_para_analise = []

    # 2a. Diário Oficial
    for ed in edicoes_diario:
        try:
            resultado = extractor.extrair_texto(ed["pdf_path"])
            texto = resultado["texto_completo"]

            if len(texto.strip()) < 50:
                logger.warning(
                    f"DO Ed. {ed['edicao']}: texto muito curto ({len(texto)} chars)"
                )
                continue

            dados_para_analise.append({
                "fonte": "diario_oficial",
                "edicao": ed["edicao"],
                "data": ed["data"],
                "texto": texto,
                "num_paginas": resultado["num_paginas"],
                "pdf_path": str(ed["pdf_path"]),
                "url_original": ed.get("url_original", ""),
            })
            logger.info(
                f"  DO Ed. {ed['edicao']}: {resultado['num_paginas']} págs, "
                f"{len(texto)} chars"
            )
        except Exception as e:
            logger.error(f"Erro ao extrair DO edição {ed['edicao']}: {e}")

    # 2b. Câmara
    for doc in docs_camara:
        try:
            resultado = extractor.extrair_texto(doc["pdf_path"])
            texto = resultado["texto_completo"]

            if len(texto.strip()) < 50:
                logger.warning(
                    f"Câmara {doc['tipo']} {doc['titulo']}: texto muito curto"
                )
                continue

            dados_para_analise.append({
                "fonte": f"camara_{doc['tipo']}",
                "edicao": f"CAM-{doc['tipo'][:3].upper()}-{doc['titulo'][:30]}",
                "data": doc.get("data", datetime.now().strftime("%Y-%m-%d")),
                "texto": texto,
                "num_paginas": resultado["num_paginas"],
                "pdf_path": str(doc["pdf_path"]),
                "url_original": doc.get("url_original", ""),
                "titulo_original": doc["titulo"],
                "tipo_camara": doc["tipo"],
            })
            logger.info(
                f"  Câmara [{doc['tipo']}]: {doc['titulo'][:50]} — "
                f"{resultado['num_paginas']} págs"
            )
        except Exception as e:
            logger.error(f"Erro ao extrair Câmara {doc['titulo']}: {e}")

    if not dados_para_analise:
        logger.warning("Nenhum texto extraído com sucesso. Encerrando.")
        return

    logger.info(f"✅ {len(dados_para_analise)} documentos com texto extraído")

    # ------ 3. ANÁLISE COM IA ------
    logger.info("\n" + "=" * 40)
    logger.info("🤖 ETAPA 3: Análise com IA")
    logger.info("=" * 40)

    try:
        analyzer = DiarioAnalyzer(get_ctx().slug)
    except ValueError as e:
        logger.error(f"❌ {e}")
        logger.info("Gerando relatório sem IA (apenas pré-classificação)...")
        analises = _analise_fallback(dados_para_analise)
    else:
        analises = []
        for item in dados_para_analise:
            try:
                if item["fonte"] == "diario_oficial":
                    # Diário Oficial → prompt do Executivo
                    analise = analyzer.analisar(
                        texto=item["texto"],
                        edicao=item["edicao"],
                        data=item["data"],
                    )
                elif item["fonte"].startswith("camara_"):
                    # Câmara → prompt do Legislativo
                    analise = analyzer.analisar_camara(
                        texto=item["texto"],
                        titulo=item.get("titulo_original", item["edicao"]),
                        data=item["data"],
                        tipo=item.get("tipo_camara", "atas"),
                    )
                else:
                    continue

                analise["_url"] = item.get("url_original", "")
                analises.append(analise)
            except Exception as e:
                logger.error(f"Erro ao analisar {item['edicao']}: {e}")

    if not analises:
        logger.warning("Nenhuma análise concluída. Encerrando.")
        return

    logger.info(f"✅ {len(analises)} documentos analisados")

    # ------ 4. RELATÓRIO ------
    logger.info("\n" + "=" * 40)
    logger.info("📝 ETAPA 4: Geração de relatório")
    logger.info("=" * 40)

    reporter = ReportGenerator(get_ctx().slug)

    data_str = datetime.now().strftime("%Y-%m-%d")
    if edicao:
        nome = f"relatorio_ed{edicao}_{data_str}"
    else:
        nome = f"relatorio_{data_str}"

    filepath = reporter.salvar_relatorio(analises, nome=nome)
    logger.info(f"✅ Relatório salvo: {filepath}")

    # Salva dados brutos em JSON
    json_path = REPORTS_DIR / f"{nome}_dados.json"
    dados_json = []
    for a in analises:
        a_copy = {k: v for k, v in a.items() if not k.startswith("_")}
        a_copy["fonte"] = a.get("_fonte", "diario_oficial")
        dados_json.append(a_copy)
    json_path.write_text(
        json.dumps(dados_json, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # ------ RESUMO ------
    duracao = (datetime.now() - inicio).total_seconds()
    total_alertas = sum(len(a.get("alertas", [])) for a in analises)
    n_diario = sum(1 for a in analises if a.get("_fonte") == "diario_oficial")
    n_camara = sum(1 for a in analises if a.get("_fonte", "").startswith("camara"))

    logger.info("\n" + "=" * 60)
    logger.info("📊 RESUMO DA EXECUÇÃO")
    logger.info(f"  Diário Oficial: {n_diario} edições")
    logger.info(f"  Câmara:         {n_camara} documentos")
    logger.info(f"  Alertas:        {total_alertas}")
    logger.info(f"  Relatório:      {filepath}")
    logger.info(f"  Duração:        {duracao:.1f}s")
    logger.info("=" * 60)

    if total_alertas > 0:
        logger.info("\n🚨 ALERTAS:")
        for a in analises:
            fonte = "DO" if a.get("_fonte") == "diario_oficial" else "CAM"
            label = a.get("edicao", a.get("_titulo", "?"))
            for alerta in a.get("alertas", []):
                if isinstance(alerta, dict):
                    nivel = alerta.get("nivel", "🟠")
                    tipo = alerta.get("tipo", "")
                    titulo = alerta.get("titulo", "")
                    logger.info(f"  {nivel} [{fonte} {label}] [{tipo}] {titulo}")
                else:
                    logger.info(f"  🟠 [{fonte} {label}] {alerta}")

    return filepath


def _analise_fallback(dados: list[dict]) -> list[dict]:
    """Análise simplificada sem IA (só keywords)."""
    from analyzer import DiarioAnalyzer as DA
    from config import CATEGORIAS

    analises = []
    dummy = DA.__new__(DA)

    for item in dados:
        pre = dummy.pre_classificar(item["texto"])
        resultado = DA._resultado_vazio(item["edicao"], item["data"])
        resultado["resumo_executivo"] = (
            f"Análise por keywords (sem IA). Fonte: {item['fonte']}. "
            f"Encontrados: "
            + ", ".join(f"{cat}: {len(hits)}" for cat, hits in pre.items() if hits)
        )
        resultado["_fonte"] = item["fonte"]
        analises.append(resultado)

    return analises


def main():
    parser = argparse.ArgumentParser(
        description="P.O.V.O. — Painel de Observação e Visibilidade Oficial"
    )
    parser.add_argument(
        "--dias", type=int, default=7,
        help="Processar edições dos últimos N dias (padrão: 7)",
    )
    parser.add_argument(
        "--edicao", type=str, default=None,
        help="Processar uma edição específica do DO (ex: 1790)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Forçar reprocessamento",
    )
    parser.add_argument(
        "--fontes", nargs="+", default=["diario", "camara"],
        choices=["diario", "camara"],
        help="Fontes a processar (padrão: ambas)",
    )
    parser.add_argument(
        "--camara-tipos", nargs="+", default=["pautas", "atas", "projetos"],
        choices=["pautas", "atas", "projetos"],
        help="Tipos de documentos da Câmara (padrão: todos)",
    )
    parser.add_argument(
        "--camara-limite", type=int, default=1,
        help="Quantos docs mais recentes baixar por tipo (padrão: 1, 0=todos)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Output mais detalhado",
    )

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    executar(
        dias=args.dias,
        edicao=args.edicao,
        force=args.force,
        fontes=args.fontes,
        camara_tipos=args.camara_tipos,
        camara_limite=args.camara_limite,
    )


if __name__ == "__main__":
    main()
