"""
Configurações do P.O.V.O. — caraguatatuba/SP
Gerado automaticamente em 2026-03-29 10:24
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# === Município ===
MUNICIPIO = "caraguatatuba"
UF = "SP"
SLUG = "caraguatatuba"

# === Diretórios ===
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
PDF_DIR = DATA_DIR / "pdfs"
REPORTS_DIR = DATA_DIR / "reports"

PDF_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# === API Anthropic ===
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = "claude-sonnet-4-20250514"

# === URLs do site de caraguatatuba ===
BASE_URL = "http://www.caraguatatuba.sp.gov.br/pmc"
DIARIO_LISTAGEM_URL = "https://www.caraguatatuba.sp.gov.br/pmc/category/diario-oficial/"

# === Scraping ===
REQUEST_TIMEOUT = 30
REQUEST_DELAY = 2
MAX_RETRIES = 3
USER_AGENT = (
    "Mozilla/5.0 (compatible; caraguatatubaMonitor/1.0; "
    "+https://github.com/povo-caraguatatuba)"
)

# === Estrutura detectada ===
TIPO_ESTRUTURA_DO = "listagem_html"
PAGINACAO_TIPO = "path_param"
PAGINACAO_PARAM = "/page/"
VIEWER_TIPO = "None"

# === 10 Categorias de Monitoramento ===
# Categorias universais — mesmas para qualquer município.
# Importadas do config base do P.O.V.O. se disponível.
try:
    from config import CATEGORIAS
except ImportError:
    CATEGORIAS = {
        "inexigibilidade": {
            "nome": "Inexigibilidade e Dispensa de Licitacao",
            "prioridade": "critica",
            "keywords": ["inexigibilidade", "dispensa de licitacao", "contratacao direta",
                         "art. 74", "art. 75", "fornecedor exclusivo"],
            "alertas_regras": ["Inexigibilidade acima de R$ 50.000"],
        },
        "desapropriacao": {
            "nome": "Desapropriacoes",
            "prioridade": "critica",
            "keywords": ["desapropriacao", "utilidade publica", "decreto expropriatorio"],
            "alertas_regras": ["Qualquer decreto de desapropriacao"],
        },
        "obras": {
            "nome": "Obras e Servicos de Engenharia",
            "prioridade": "alta",
            "keywords": ["obra", "engenharia", "pavimentacao", "construcao", "reforma"],
            "alertas_regras": ["Pavimentacao acima de R$ 300.000"],
        },
        "licitacoes": {
            "nome": "Licitacoes e Contratos",
            "prioridade": "alta",
            "keywords": ["licitacao", "pregao", "contrato", "aditivo", "edital"],
            "alertas_regras": ["Aditivo acima de 25% do valor original"],
        },
        "decretos": {
            "nome": "Decretos do Prefeito",
            "prioridade": "alta",
            "keywords": ["decreto", "decreta", "regulamenta"],
            "alertas_regras": ["Decreto que altera estrutura de secretarias"],
        },
        "nomeacoes": {
            "nome": "Nomeacoes e Exoneracoes",
            "prioridade": "alta",
            "keywords": ["nomeacao", "exoneracao", "cargo em comissao"],
            "alertas_regras": ["Troca de secretarios ou diretores"],
        },
        "disciplinar": {
            "nome": "Processos Disciplinares",
            "prioridade": "alta",
            "keywords": ["sindicancia", "PAD", "processo administrativo disciplinar"],
            "alertas_regras": ["PAD contra ocupante de cargo de chefia"],
        },
        "meioambiente": {
            "nome": "Meio Ambiente e Urbanismo",
            "prioridade": "media",
            "keywords": ["licenca ambiental", "zoneamento", "plano diretor", "impacto ambiental"],
            "alertas_regras": ["Alteracao de zoneamento"],
        },
        "financas": {
            "nome": "Financas e Orcamento",
            "prioridade": "media",
            "keywords": ["credito suplementar", "empenho", "liquidacao", "LOA", "LDO", "PPA"],
            "alertas_regras": ["Credito suplementar acima de R$ 500.000"],
        },
        "ferias": {
            "nome": "Ferias e Licencas (resumo)",
            "prioridade": "baixa",
            "keywords": ["ferias", "licenca", "afastamento"],
            "alertas_regras": [],
        },
    }

# === Relatorio ===
RELATORIO_FORMATO = "markdown"
