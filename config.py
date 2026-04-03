"""
Configurações do P.O.V.O. — Painel de Observação e Visibilidade Oficial.
v2 - 10 categorias de monitoramento

Carrega config municipal de deploy/{slug}/config.py.
Default: Ilhabela (deploy/ilhabela/).
Para rodar outro município: altere POVO_MUNICIPIO env var ou deploy/ilhabela -> deploy/{outro}.
"""
import os
import importlib.util
from pathlib import Path
from dotenv import load_dotenv

# Carrega .env APENAS da pasta do projeto (evita .env com encoding errado em dirs-pai)
_env_path = Path(__file__).parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path)

# === Diretórios ===
BASE_DIR = Path(__file__).parent
DEPLOY_DIR = BASE_DIR / "deploy"

# === Carregar config municipal ===
_slug = os.getenv("POVO_MUNICIPIO", "ilhabela")
_municipal_config = DEPLOY_DIR / _slug / "config.py"

if _municipal_config.exists():
    _spec = importlib.util.spec_from_file_location(
        f"deploy.{_slug}.config", _municipal_config
    )
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
else:
    # Fallback: importa deploy/ilhabela/config.py
    _fallback = DEPLOY_DIR / "ilhabela" / "config.py"
    _spec = importlib.util.spec_from_file_location(
        "deploy.ilhabela.config", _fallback
    )
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    _slug = "ilhabela"

# Exportar variáveis municipais
MUNICIPIO = getattr(_mod, "MUNICIPIO", "Ilhabela")
UF = getattr(_mod, "UF", "SP")
SLUG = getattr(_mod, "SLUG", _slug)
MUNICIPIO_DESCRICAO = getattr(_mod, "MUNICIPIO_DESCRICAO", "")

# URLs (do config municipal)
BASE_URL = getattr(_mod, "BASE_URL", "https://www.ilhabela.sp.gov.br")
DIARIO_LISTAGEM_URL = getattr(_mod, "DIARIO_LISTAGEM_URL", f"{BASE_URL}/portal/diario-oficial")
DIARIO_DADOS_ABERTOS_URL = getattr(_mod, "DIARIO_DADOS_ABERTOS_URL", f"{BASE_URL}/portal/dados-abertos/diario-oficial")
DIARIO_VER_URL = getattr(_mod, "DIARIO_VER_URL", f"{BASE_URL}/portal/diario-oficial/ver")
TIPO_ESTRUTURA_DO = getattr(_mod, "TIPO_ESTRUTURA_DO", "api_dados_abertos")

# Variáveis opcionais de scraping universal
PAGINACAO_TIPO = getattr(_mod, "PAGINACAO_TIPO", None)
PAGINACAO_PARAM = getattr(_mod, "PAGINACAO_PARAM", None)
VIEWER_TIPO = getattr(_mod, "VIEWER_TIPO", None)

# === Diretórios de dados (local, por instância) ===
DATA_DIR = BASE_DIR / "data"
PDF_DIR = DATA_DIR / "pdfs"
REPORTS_DIR = DATA_DIR / "reports"

PDF_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# === API Anthropic ===
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = "claude-sonnet-4-20250514"

# === Scraping ===
REQUEST_TIMEOUT = 30
REQUEST_DELAY = 2
MAX_RETRIES = 3
USER_AGENT = (
    f"Mozilla/5.0 (compatible; POVOMonitor/2.0; {MUNICIPIO}-{UF}; "
    "+https://github.com/povo-ilhabela)"
)

# === 10 Categorias de Monitoramento ===
CATEGORIAS = {
    "inexigibilidade": {
        "nome": "Inexigibilidade e Dispensa de Licitação",
        "emoji": "🔴",
        "prioridade": "critica",
        "keywords": [
            "inexigibilidade", "inexigível", "inexigivel",
            "dispensa de licitação", "dispensa de licitacao",
            "contratação direta", "contratacao direta",
            "art. 74", "art. 75", "artigo 74", "artigo 75",
            "fornecedor exclusivo", "exclusividade",
            "notória especialização", "notoria especializacao",
            "caput do art.",
        ],
        "alertas_regras": [
            "Qualquer inexigibilidade acima de R$ 50.000",
            "Dispensa fracionada (várias pequenas para mesmo objeto)",
            "Contratação direta sem justificativa publicada",
            "Shows/eventos com valores altos",
            "Mesmo fornecedor contratado repetidamente por dispensa",
        ],
    },
    "desapropriacao": {
        "nome": "Desapropriações",
        "emoji": "🏚️",
        "prioridade": "critica",
        "keywords": [
            "desapropriação", "desapropriacao", "desapropriar",
            "utilidade pública", "utilidade publica",
            "interesse social",
            "decreto expropriatório", "decreto expropriatorio",
            "indenização", "indenizacao",
            "imissão na posse", "imissao na posse",
            "avaliação de imóvel", "avaliacao de imovel",
            "laudo de avaliação", "laudo de avaliacao",
        ],
        "alertas_regras": [
            "Qualquer decreto de desapropriação",
            "Indenização acima de R$ 200.000",
            "Desapropriação em área nobre/valorizada",
            "Acordo extrajudicial (sem processo judicial)",
            "Avaliação feita por empresa sem licitação",
            "Desapropriação seguida de mudança de zoneamento",
        ],
    },
    "obras": {
        "nome": "Obras e Serviços de Engenharia",
        "emoji": "🏗️",
        "prioridade": "alta",
        "keywords": [
            "obra", "obras", "engenharia",
            "pavimentação", "pavimentacao", "asfalto", "asfaltamento",
            "abertura de rua", "alargamento de rua",
            "abertura de estrada", "alargamento de estrada",
            "drenagem", "terraplenagem",
            "construção", "construcao", "reforma",
            "projeto executivo", "projeto básico", "projeto basico",
            "medição", "medicao", "ordem de serviço", "ordem de servico",
            "recapeamento", "infraestrutura viária",
        ],
        "alertas_regras": [
            "Pavimentação acima de R$ 300.000",
            "Abertura ou alargamento de rua/estrada",
            "Aditivo de prazo acima de 50% do original",
            "Aditivo de valor acima de 25%",
            "Obra sem projeto executivo publicado",
            "Mesma empresa vencendo múltiplas licitações de obras",
            "Obra parada (sem medição por mais de 60 dias)",
            "Pavimentação em área de preservação ou encosta",
        ],
    },
    "licitacoes": {
        "nome": "Licitações e Contratos",
        "emoji": "📋",
        "prioridade": "alta",
        "keywords": [
            "licitação", "licitacao", "pregão", "pregao",
            "concorrência", "concorrencia",
            "tomada de preço", "tomada de preco",
            "contrato", "aditivo", "aditamento",
            "ata de registro", "registro de preço", "registro de preco",
            "homologação", "homologacao",
            "adjudicação", "adjudicacao",
            "edital", "convite",
        ],
        "alertas_regras": [
            "Aditivo acima de 25% do valor original",
            "Prorrogação repetida do mesmo contrato",
            "Licitação deserta ou fracassada repetidamente",
            "Mesma empresa vencendo licitações seguidas",
            "Contrato sem licitação prévia publicada",
        ],
    },
    "decretos": {
        "nome": "Decretos do Prefeito",
        "emoji": "📜",
        "prioridade": "alta",
        "keywords": [
            "decreto", "decreta",
            "regulamenta", "regulamentação",
            "fica instituído", "fica instituido",
            "fica criado", "fica extinto",
            "declara",
        ],
        "alertas_regras": [
            "Decreto que altera estrutura de secretarias",
            "Decreto de emergência ou calamidade",
            "Decreto sobre uso do solo ou meio ambiente",
            "Decreto que cria ou extingue cargos comissionados",
        ],
    },
    "nomeacoes": {
        "nome": "Nomeações e Exonerações",
        "emoji": "👤",
        "prioridade": "alta",
        "keywords": [
            "nomeação", "nomeacao", "nomear",
            "exoneração", "exoneracao", "exonerar",
            "designação", "designacao",
            "posse",
            "cargo em comissão", "cargo em comissao",
            "comissionado",
            "função gratificada", "funcao gratificada",
            "cessão", "cessao",
            "contratação temporária", "contratacao temporaria",
        ],
        "alertas_regras": [
            "Troca de secretários ou diretores",
            "Grande volume de nomeações/exonerações em um dia",
            "Nomeação de mesmo sobrenome de agentes políticos",
            "Contratações temporárias em massa",
        ],
    },
    "disciplinar": {
        "nome": "Processos Disciplinares",
        "emoji": "⚖️",
        "prioridade": "alta",
        "keywords": [
            "sindicância", "sindicancia",
            "PAD", "processo administrativo disciplinar",
            "comissão processante", "comissao processante",
            "penalidade", "advertência", "advertencia",
            "suspensão", "suspensao",
            "demissão", "demissao",
            "inquérito", "inquerito",
            "falta grave",
            "procedimento disciplinar",
        ],
        "alertas_regras": [
            "PAD contra ocupante de cargo de chefia",
            "Demissão de servidor efetivo",
            "Arquivamento de processo sem penalidade",
            "Grande volume de sindicâncias em um setor",
            "PAD instaurado e arquivado rapidamente",
            "Mudança de membros de comissão processante durante processo",
        ],
    },
    "meioambiente": {
        "nome": "Meio Ambiente e Urbanismo",
        "emoji": "🌿",
        "prioridade": "media",
        "keywords": [
            "licença ambiental", "licenca ambiental",
            "auto de infração", "auto de infracao",
            "zoneamento", "plano diretor",
            "área de preservação", "area de preservacao",
            "mata atlântica", "mata atlantica",
            "APA", "unidade de conservação",
            "EIA", "RIMA", "estudo de impacto",
            "impacto ambiental",
            "supressão de vegetação", "supressao de vegetacao",
            "desmatamento",
            "loteamento", "parcelamento do solo",
        ],
        "alertas_regras": [
            "Licença ambiental para empreendimento grande",
            "Alteração de zoneamento ou uso do solo",
            "Desmatamento autorizado",
            "Empreendimento em área de preservação",
        ],
    },
    "financas": {
        "nome": "Finanças e Orçamento",
        "emoji": "💰",
        "prioridade": "media",
        "keywords": [
            "crédito suplementar", "credito suplementar",
            "crédito especial", "credito especial",
            "remanejamento", "transposição",
            "dotação", "dotacao",
            "empenho", "liquidação", "liquidacao",
            "LOA", "LDO", "PPA",
            "dívida pública", "divida publica",
            "operação de crédito", "operacao de credito",
        ],
        "alertas_regras": [
            "Crédito suplementar acima de R$ 500.000",
            "Remanejamento entre secretarias",
            "Abertura de crédito especial (gasto não previsto)",
        ],
    },
    "ferias": {
        "nome": "Férias e Licenças (resumo)",
        "emoji": "🏖️",
        "prioridade": "baixa",
        "keywords": [
            "férias", "ferias", "gozo de férias",
            "período de férias", "periodo de ferias",
            "licença", "licenca", "afastamento",
        ],
        "alertas_regras": [
            "Número atípico de licenças (esvaziamento de setor)",
            "Férias de secretários em período crítico",
        ],
    },
}

# === Relatório ===
RELATORIO_FORMATO = "markdown"
