"""
Configuracao municipal — Ilhabela/SP
"""

MUNICIPIO = "Ilhabela"
UF = "SP"
SLUG = "ilhabela"

MUNICIPIO_DESCRICAO = (
    "municipio turistico, ilha no litoral norte de SP com 85% de Mata Atlantica "
    "preservada, economia baseada em turismo e pesca, populacao ~37 mil habitantes"
)

# === URLs do site ===
BASE_URL = "https://www.ilhabela.sp.gov.br"
DIARIO_LISTAGEM_URL = f"{BASE_URL}/portal/diario-oficial"
DIARIO_DADOS_ABERTOS_URL = f"{BASE_URL}/portal/dados-abertos/diario-oficial"
DIARIO_VER_URL = f"{BASE_URL}/portal/diario-oficial/ver"

# === Estrutura do Diario Oficial ===
TIPO_ESTRUTURA_DO = "api_dados_abertos"
