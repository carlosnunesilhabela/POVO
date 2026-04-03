"""
Pré-processador regex — extração estruturada antes do LLM.

Extrai dados formulaicos (valores, datas, números de referência, férias,
nomeações) via regex para reduzir tokens e melhorar acurácia.
O LLM recebe o texto filtrado + metadados pré-extraídos.
"""
import re
from dataclasses import dataclass, field

# ====================================================================
# PADRÕES REGEX
# ====================================================================

# --- Valores monetários ---
_RE_VALOR = re.compile(
    r"R\$\s*([\d.]+,\d{2})",
    re.IGNORECASE,
)

# --- Percentuais ---
_RE_PERCENTUAL = re.compile(
    r"(\d+[.,]\d+)\s*%",
)

# --- Datas (DD/MM/YYYY e DD/MM) ---
_RE_DATA = re.compile(
    r"\b(\d{2}/\d{2}/\d{4})\b",
)

_RE_PERIODO = re.compile(
    r"(\d{2}/\d{2}(?:/\d{4})?)\s*a\s*(\d{2}/\d{2}(?:/\d{4})?)",
)

# --- Números de referência ---
_RE_CONTRATO = re.compile(
    r"contrato\s+(?:n[ºo°]?\s*)?(\d{1,4}[/-]\d{4})",
    re.IGNORECASE,
)

_RE_DECRETO = re.compile(
    r"decreto\s+(?:n[ºo°]?\s*)?(\d{1,2}[.\s]?\d{3}[/-]\d{4})",
    re.IGNORECASE,
)

_RE_PORTARIA = re.compile(
    r"portaria\s+(?:n[ºo°]?\s*)?(\d{1,4}[/-]\d{4})",
    re.IGNORECASE,
)

_RE_PL = re.compile(
    r"(?:PL|Projeto\s+de\s+Lei)\s+(?:n[ºo°]?\s*)?(\d{1,4}[/-]\d{4})",
    re.IGNORECASE,
)

_RE_PREGAO = re.compile(
    r"(?:PE|preg[aã]o)\s+(?:eletr[oô]nico\s+)?(?:n[ºo°]?\s*)?(\d{1,4}(?:-?[A-Za-z])?[/-]\d{4})",
    re.IGNORECASE,
)

_RE_SEI = re.compile(
    r"(\d{5,10}[.\s]\d{3}[.\s]\d{5,14}[/-]\d{4}-\d{2})",
)

_RE_ADITIVO = re.compile(
    r"aditivo\s+(?:n[ºo°]?\s*)?(\d{1,3})",
    re.IGNORECASE,
)

_RE_INEXIGIBILIDADE = re.compile(
    r"inexigibilidade(?:\s+de\s+licita[çc][ãa]o)?\s+(?:n[ºo°]?\s*)?(\d{1,4}[/-]\d{4})",
    re.IGNORECASE,
)

_RE_DISPENSA = re.compile(
    r"dispensa\s+(?:de\s+licita[çc][aã]o\s+)?(?:n[ºo°]?\s*)?(\d{1,4}[/-]\d{4})",
    re.IGNORECASE,
)

# --- Férias / Licenças (blocos formulaicos) ---
# Detecta linhas individuais de concessão de férias
_RE_FERIAS_LINHA = re.compile(
    r"(?:^|\n)(.{0,120}?"
    r"(?:[Ff][eé]rias|[Gg]ozo\s+de\s+f[eé]rias|[Ll]icen[çc]a\s+(?:pr[eê]mio|sa[uú]de|maternidade|paternidade)"
    r"|[Aa]fastamento)"
    r".{0,120}?)(?=\n|$)",
)

# Blocos maiores de seção de férias (cabeçalho + linhas)
_RE_SECAO_FERIAS = re.compile(
    r"(?:^|\n)"
    r"((?:FÉRIAS|LICENÇAS|CONCESSÃO DE FÉRIAS|PORTARIA DE FÉRIAS)"
    r"[^\n]*(?:\n(?!(?:DECRETO|PORTARIA\s+\d|LEI\s|EDITAL|EXTRATO|LICITAÇ|INEXIGIB))[^\n]*){0,50})",
    re.IGNORECASE,
)

# --- Nomeações / Exonerações (formulaicas) ---
_RE_NOMEACAO = re.compile(
    r"(?:[Nn]omei[ao]|[Dd]esign[ao])\s+"
    r"([A-ZÀ-Ú][a-zà-ú]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ú][a-zà-ú]+){1,6})"
    r"\s+(?:para|no|na)\s+(?:o\s+cargo\s+de\s+|a\s+fun[çc][aã]o\s+de\s+)?"
    r"([^,\n]{5,80})",
)

_RE_EXONERACAO = re.compile(
    r"[Ee]xoner[ao]\s+"
    r"([A-ZÀ-Ú][a-zà-ú]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ú][a-zà-ú]+){1,6})"
    r"\s+(?:d[aeo]\s+cargo\s+de\s+|d[aeo]\s+fun[çc][aã]o\s+de\s+)?"
    r"([^,\n]{5,80})",
)

# --- Requerimentos da Câmara: classificação por keywords ---
_KEYWORDS_FISCALIZACAO = [
    "irregularidade", "irregular", "denúncia", "denuncia",
    "descumprimento", "descumprir", "descumpriu",
    "atraso", "atrasad", "não funcionamento", "nao funcionamento",
    "falta de", "ausência de", "ausencia de",
    "problema", "precariedade", "precári",
    "abandono", "abandonad",
    "omissão", "omissao",
    "falha", "deficiência", "deficiencia",
    "paralisação", "paralisacao", "paralis",
    "interdição", "interdicao", "interditad",
    "vazamento", "infiltração", "infiltracao",
    "buraco", "cratera",
    "esgoto", "entulho", "lixo",
    "risco", "perigo",
    "reclamação", "reclamacao", "reclamações",
    "providências urgentes", "providencias urgentes",
    "providências emergenciais", "providencias emergenciais",
    "situação", "situacao",  # "situação da escola X" = cobrança
    "esclarecimento", "esclarecimentos",
    "apuração", "apuracao", "apurar",
]

_KEYWORDS_OBRA = [
    "pavimentação", "pavimentacao", "asfalto", "asfaltamento",
    "iluminação", "iluminacao", "poste", "luminária",
    "roçada", "rocada", "capina", "limpeza",
    "tapa-buraco", "recapeamento",
    "sinalização", "sinalizacao", "semáforo",
    "calçada", "calcada", "meio-fio",
    "drenagem", "bueiro", "galerias",
    "construção de", "construcao de", "reforma de",
    "instalação de", "instalacao de",
    "manutenção", "manutencao",
    "poda", "árvore", "arvore",
]

_KEYWORDS_HOMENAGEM = [
    "moção", "mocao",
    "homenagem", "homenagear",
    "voto de pesar", "voto de congratulação",
    "voto de congratulacao", "voto de louvor",
    "título de cidadão", "titulo de cidadao",
    "diploma", "mérito", "merito",
]


# ====================================================================
# DATACLASSES
# ====================================================================

@dataclass
class AlertaAuto:
    """Alerta gerado deterministicamente (sem LLM)."""
    categoria: str
    regra: str
    nivel: str
    dados: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"categoria": self.categoria, "regra": self.regra, "nivel": self.nivel, "dados": self.dados, "origem": "determinístico"}


@dataclass
class BlocoDocumento:
    """Bloco semântico do Diário Oficial."""
    tipo: str
    titulo: str
    texto: str
    linha_inicio: int = 0


@dataclass
class ItemExtraido:
    """Item do DO extraído por Tier 1 (determinístico, sem LLM)."""
    tipo: str              # decreto, portaria, extrato, edital, lei, etc.
    titulo: str            # ex: "DECRETO Nº 11.779, DE 26 DE MARÇO DE 2026"
    categoria: str         # uma das 10 CATEGORIAS do config.py
    campos: dict = field(default_factory=dict)   # {objeto, valor, contratada, ...}
    relevancia: str = "media"      # critica|alta|media|baixa
    texto_original: str = ""       # texto bruto do bloco
    confianca: float = 0.5         # 0.0-1.0
    precisa_llm: bool = True       # True se resumo/interpretação necessários
    alertas: list = field(default_factory=list)  # AlertaAuto para este item

    def to_dict(self) -> dict:
        """Converte para formato compatível com o JSON do analyzer."""
        partes = []
        for k in ("contratada", "contratante", "fornecedor", "autor"):
            v = self.campos.get(k, "")
            if v:
                partes.append(v)
        valores = []
        for k in ("valor",):
            v = self.campos.get(k, "")
            if v:
                valores.append(v if v.startswith("R$") else f"R$ {v}")
        datas = []
        for k in ("data", "data_eleicao"):
            v = self.campos.get(k, "")
            if v:
                datas.append(v)
        refs = []
        for k in ("numero", "numero_contrato", "numero_aditivo", "contrato_ref",
                   "processo", "numero_ata", "pregao", "licitacao"):
            v = self.campos.get(k, "")
            if v:
                refs.append(v)
        return {
            "categoria": self.categoria,
            "titulo": self.titulo,
            "resumo": self.campos.get("_descricao", "") or self.campos.get("ementa", ""),
            "detalhes": {
                "partes_envolvidas": partes,
                "valores": valores,
                "datas_relevantes": datas,
                "numeros_referencia": refs,
            },
            "relevancia": self.relevancia,
            "texto_original_trecho": self.texto_original[:150],
            "_tier": 1,
            "_confianca": self.confianca,
            "_tipo_bloco": self.tipo,
        }


@dataclass
class DadosPreExtraidos:
    """Dados estruturados extraídos por regex antes do LLM."""
    valores: list[str] = field(default_factory=list)
    percentuais: list[str] = field(default_factory=list)
    datas: list[str] = field(default_factory=list)
    periodos: list[tuple[str, str]] = field(default_factory=list)
    contratos: list[str] = field(default_factory=list)
    decretos: list[str] = field(default_factory=list)
    portarias: list[str] = field(default_factory=list)
    projetos_lei: list[str] = field(default_factory=list)
    pregoes: list[str] = field(default_factory=list)
    processos_sei: list[str] = field(default_factory=list)
    aditivos: list[str] = field(default_factory=list)
    inexigibilidades: list[str] = field(default_factory=list)
    dispensas: list[str] = field(default_factory=list)
    nomeacoes: list[tuple[str, str]] = field(default_factory=list)
    exoneracoes: list[tuple[str, str]] = field(default_factory=list)
    ferias_count: int = 0
    ferias_resumo: str = ""
    texto_filtrado: str = ""
    alertas_auto: list[AlertaAuto] = field(default_factory=list)
    blocos: list[BlocoDocumento] = field(default_factory=list)
    itens_extraidos: list[ItemExtraido] = field(default_factory=list)


# ====================================================================
# FUNÇÕES DE EXTRAÇÃO
# ====================================================================

def _extrair_unicos(pattern: re.Pattern, texto: str) -> list[str]:
    """Extrai matches únicos preservando ordem de aparição."""
    vistos = set()
    resultado = []
    for m in pattern.finditer(texto):
        val = m.group(1).strip()
        if val not in vistos:
            vistos.add(val)
            resultado.append(val)
    return resultado


def _extrair_valores(texto: str) -> list[str]:
    """Extrai valores monetários R$ únicos, ordenados por magnitude."""
    vistos = set()
    valores = []
    for m in _RE_VALOR.finditer(texto):
        val = m.group(1).strip()
        if val not in vistos:
            vistos.add(val)
            valores.append(val)
    # Ordena por valor numérico decrescente
    def _parse_valor(v: str) -> float:
        try:
            return float(v.replace(".", "").replace(",", "."))
        except ValueError:
            return 0.0
    valores.sort(key=_parse_valor, reverse=True)
    return [f"R$ {v}" for v in valores]


def _filtrar_ferias(texto: str) -> tuple[str, int, str]:
    """Remove blocos de férias/licenças do texto e retorna (texto_filtrado, contagem, resumo)."""
    linhas_ferias = []

    # Tenta remover seções inteiras primeiro
    texto_filtrado = texto
    for m in _RE_SECAO_FERIAS.finditer(texto):
        bloco = m.group(1)
        n_linhas = bloco.count("\n") + 1
        linhas_ferias.append(n_linhas)
        texto_filtrado = texto_filtrado.replace(bloco, "")

    # Remove linhas individuais restantes
    linhas_individuais = 0
    for m in _RE_FERIAS_LINHA.finditer(texto_filtrado):
        linha = m.group(1).strip()
        if len(linha) > 15:
            texto_filtrado = texto_filtrado.replace(linha, "")
            linhas_individuais += 1

    total = sum(linhas_ferias) + linhas_individuais

    # Limpa linhas em branco consecutivas resultantes
    texto_filtrado = re.sub(r"\n{3,}", "\n\n", texto_filtrado)

    resumo = ""
    if total > 0:
        resumo = f"{total} registros de férias/licenças removidos do texto (conteúdo formulaico)."

    return texto_filtrado, total, resumo


def _nomeacoes_exoneracoes(texto: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Extrai pares (nome, cargo) de nomeações e exonerações."""
    nomeacoes = []
    vistos_n = set()
    for m in _RE_NOMEACAO.finditer(texto):
        nome = m.group(1).strip()
        cargo = m.group(2).strip()
        chave = (nome, cargo)
        if chave not in vistos_n:
            vistos_n.add(chave)
            nomeacoes.append(chave)

    exoneracoes = []
    vistos_e = set()
    for m in _RE_EXONERACAO.finditer(texto):
        nome = m.group(1).strip()
        cargo = m.group(2).strip()
        chave = (nome, cargo)
        if chave not in vistos_e:
            vistos_e.add(chave)
            exoneracoes.append(chave)

    return nomeacoes, exoneracoes


def classificar_requerimento(texto_req: str) -> str:
    """Classifica um requerimento da Câmara por keywords.

    Retorna: "fiscalizacao", "obra", "homenagem" ou "informacao".
    Casos ambíguos retornam "informacao" — o LLM refina.
    """
    texto_lower = texto_req.lower()

    # Homenagem primeiro (mais fácil de distinguir)
    for kw in _KEYWORDS_HOMENAGEM:
        if kw in texto_lower:
            return "homenagem"

    # Checa ambos para resolver empates
    tem_fisc = any(kw in texto_lower for kw in _KEYWORDS_FISCALIZACAO)
    tem_obra = any(kw in texto_lower for kw in _KEYWORDS_OBRA)

    if tem_fisc and tem_obra:
        # Se menciona problema + infraestrutura, o contexto decide:
        # palavras de cobrança forte → fiscalização
        cobranca_forte = [
            "irregularidade", "irregular", "denúncia", "denuncia",
            "descumprimento", "abandono", "omissão", "omissao",
            "falha", "interdição", "interdicao",
            "risco", "perigo", "precariedade",
        ]
        if any(kw in texto_lower for kw in cobranca_forte):
            return "fiscalizacao"
        return "obra"

    if tem_fisc:
        return "fiscalizacao"

    if tem_obra:
        return "obra"

    return "informacao"


# ====================================================================
# TIER 1 — EXTRAÇÃO DETERMINÍSTICA POR BLOCO
# ====================================================================

# Regex para limpeza de ruído do PDF
_RE_RODAPE = re.compile(
    r"A Prefeitura da Est[âa]ncia Balne[áa]ria de Ilhabela garante a autenticidade[^\n]*",
)
_RE_HEADER_DUPLO = re.compile(
    r"DDII[ÁA][ÁA]RRIIOO\s+OOFFIICCIIAALL[^\n]*\n[^\n]*BBAALLNNEEAARRIIAA[^\n]*",
)

# Regex Tier 1 — campos estruturados
_RE_T1_OBJETO = re.compile(
    r"OBJETO(?:\s+DO\s+CONTRATO)?[:\s]+(.+?)(?=\n(?:CL[ÁA]USULA|VALOR|CONTRAT|DATA|PROCESSO|COMPROMISS|SECRET[ÁA]RIA))",
    re.IGNORECASE | re.DOTALL,
)
_RE_T1_CONTRATADA = re.compile(
    r"CONTRATADA[:\s]+(.+?)(?=\n)", re.IGNORECASE,
)
_RE_T1_CONTRATANTE = re.compile(
    r"CONTRATANTE[:\s]+(.+?)(?=\n)", re.IGNORECASE,
)
_RE_T1_FORNECEDOR = re.compile(
    r"COMPROMISS[ÁA]RIO\s+FORNECEDOR[:\s]+(.+?)(?=\n)", re.IGNORECASE,
)
_RE_T1_DATA_CAMPO = re.compile(
    r"^DATA[:\s]+([\d/]+)", re.IGNORECASE | re.MULTILINE,
)
_RE_T1_PROCESSO = re.compile(
    r"PROCESSO\s+(?:(?:ADM\.?\s*)?SEI\s+)?(?:N[ºO°]?\s*)?(\S+)", re.IGNORECASE,
)
_RE_T1_CONTRATO_REF = re.compile(
    r"(?:CONTRATO|ATA DE REGISTRO DE PREÇOS)\s+N[ºO°]?\s*(\d+/\d{4})", re.IGNORECASE,
)
_RE_T1_PREGAO_REF = re.compile(
    r"PREGÃO\s+ELETRÔNICO\s+N[ºO°]?\s*(\S+)", re.IGNORECASE,
)
_RE_T1_CLAUSULA_PRIMEIRA = re.compile(
    r"CL[ÁA]USULA\s+PRIMEIRA[:\s\-–]+(.+?)(?=\n)", re.IGNORECASE,
)
_RE_T1_NOVO_PRAZO = re.compile(
    r"(?:a contar de|contados a partir de)\s*(\d{2}/\d{2}/\d{4})\s*(?:até|a)\s*(\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)
_RE_T1_DISPOE = re.compile(
    r"DISP[ÕO]E\s+SOBRE\s+(.+?)(?=\s*O\s+PREFEITO|\n\n)", re.IGNORECASE | re.DOTALL,
)
_RE_T1_PL_ORIGEM = re.compile(
    r"Projeto\s+de\s+Lei\s+n[°º]\s*(\S+)", re.IGNORECASE,
)
_RE_T1_AUTORIA = re.compile(
    r"Autoria[:\s]+(.+?)(?=\n)", re.IGNORECASE,
)
_RE_T1_CONSELHO = re.compile(
    r"CONSELHO\s+MUNICIPAL\s+DE\s+(.+?)(?:\s+DE\s+ILHABELA|\s*[–\-]|\s*$)",
    re.IGNORECASE,
)
_RE_T1_GESTAO = re.compile(
    r"GESTÃO\s+(\d{4})\s*[–\-]\s*(\d{4})", re.IGNORECASE,
)
_RE_T1_DATA_ELEICAO = re.compile(
    r"(?:eleição|será realizada).*?(?:dia|no dia)\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})",
    re.IGNORECASE,
)
_RE_T1_AUDIENCIA = re.compile(
    r"[Aa]udi[eê]ncia\s+[Pp][uú]blica\s+(?:de\s+)?(?:Prestação de Contas|para discussão|objetivando)(.+?)(?:,\s*a ser|\.|\n)",
    re.IGNORECASE,
)
_RE_T1_AUDIENCIA_TEMA = re.compile(
    r"[Aa]udi[eê]ncia\s+[Pp][uú]blica\s+(?:de\s+)?(Prestação de Contas[^,\n]+|para discussão[^,\n]+|objetivando[^,\n]+)",
    re.IGNORECASE,
)
_RE_T1_AUDIENCIA_DATA = re.compile(
    r"(?:dia|realizada no dia|realizada em)\s+(\d{1,2}\s+de\s+\w+(?:\s+(?:do\s+ano\s+)?de\s+\d{4})?)",
    re.IGNORECASE,
)
_RE_T1_AUDIENCIA_HORA = re.compile(
    r"(?:às|a partir das)\s+(\d{1,2}[h:]\d{0,2})", re.IGNORECASE,
)
_RE_T1_SINDICANCIA = re.compile(
    r"(?:PROCESSO\s+ADMINISTRATIVO\s+DISCIPLINAR|PROCESSO\s+SINDICANTE|SINDICÂNCIA)",
    re.IGNORECASE,
)
_RE_T1_SECRETARIAS = re.compile(
    r"SECRETARIA\s+MUNICIPAL\s+DE\s+([^\n]+)", re.IGNORECASE,
)
_RE_T1_HOMOLOGACAO = re.compile(
    r"HOMOLOGAÇÃO[:\s]+([\d/]+)", re.IGNORECASE,
)
_RE_T1_CNPJ = re.compile(
    r"CNPJ[:/]?\s*(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})",
)


def _limpar_texto_bloco(texto: str) -> str:
    """Remove rodapés e headers duplicados do texto de um bloco."""
    texto = _RE_RODAPE.sub("", texto)
    texto = _RE_HEADER_DUPLO.sub("", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _first_match(pattern: re.Pattern, texto: str) -> str:
    """Retorna o primeiro match (group 1) ou string vazia."""
    m = pattern.search(texto)
    return m.group(1).strip() if m else ""


def _extrair_campos_extrato(texto: str) -> dict:
    """Extrai campos de EXTRATO DE CONTRATO."""
    campos = {}
    campos["numero_contrato"] = _first_match(_RE_CONTRATO, texto)
    campos["processo"] = _first_match(_RE_T1_PROCESSO, texto)
    campos["data"] = _first_match(_RE_T1_DATA_CAMPO, texto)
    campos["contratante"] = _first_match(_RE_T1_CONTRATANTE, texto)
    campos["contratada"] = _first_match(_RE_T1_CONTRATADA, texto)
    campos["cnpj"] = _first_match(_RE_T1_CNPJ, texto)
    obj = _first_match(_RE_T1_OBJETO, texto)
    campos["objeto"] = re.sub(r"\s+", " ", obj) if obj else ""
    vals = _RE_VALOR.findall(texto)
    if vals:
        campos["valor"] = f"R$ {vals[0]}"
    licit = re.search(
        r"(PREGÃO ELETRÔNICO|CHAMADA PÚBLICA|TOMADA DE PREÇOS|CONCORRÊNCIA)\s+N[ºO°]?\s*(\S+)",
        texto, re.IGNORECASE,
    )
    if licit:
        campos["licitacao"] = f"{licit.group(1)} {licit.group(2)}"
    return campos


def _extrair_campos_aditivo(texto: str) -> dict:
    """Extrai campos de TERMO DE ADITAMENTO / APOSTILA."""
    campos = {}
    m_adit = re.search(r"(?:TERMO DE ADITAMENTO|APOSTILA)\s+N[ºO°]?\s*(\d+)", texto, re.IGNORECASE)
    campos["numero_aditivo"] = m_adit.group(1) if m_adit else ""
    campos["contrato_ref"] = _first_match(_RE_T1_CONTRATO_REF, texto)
    campos["processo"] = _first_match(_RE_T1_PROCESSO, texto)
    campos["data"] = _first_match(_RE_T1_DATA_CAMPO, texto)
    campos["contratada"] = _first_match(_RE_T1_CONTRATADA, texto)
    obj = _first_match(_RE_T1_OBJETO, texto)
    campos["objeto"] = re.sub(r"\s+", " ", obj) if obj else ""
    campos["tipo_aditivo"] = _first_match(_RE_T1_CLAUSULA_PRIMEIRA, texto)
    vals = _RE_VALOR.findall(texto)
    if vals:
        campos["valor"] = f"R$ {vals[0]}"
    pcts = _RE_PERCENTUAL.findall(texto)
    if pcts:
        campos["percentual"] = f"{pcts[0]}%"
    m_prazo = _RE_T1_NOVO_PRAZO.search(texto)
    if m_prazo:
        campos["novo_prazo_inicio"] = m_prazo.group(1)
        campos["novo_prazo_fim"] = m_prazo.group(2)
    return campos


def _extrair_campos_ata_rp(texto: str) -> dict:
    """Extrai campos de ATA DE REGISTRO DE PREÇOS."""
    campos = {}
    m_ata = re.search(r"ATA DE REGISTRO DE PREÇOS\s+N[ºO°]?\s*(\d+/\d{4})", texto, re.IGNORECASE)
    campos["numero_ata"] = m_ata.group(1) if m_ata else ""
    campos["pregao"] = _first_match(_RE_T1_PREGAO_REF, texto)
    campos["processo"] = _first_match(_RE_T1_PROCESSO, texto)
    campos["data"] = _first_match(_RE_T1_DATA_CAMPO, texto)
    campos["homologacao"] = _first_match(_RE_T1_HOMOLOGACAO, texto)
    obj = _first_match(_RE_T1_OBJETO, texto)
    campos["objeto"] = re.sub(r"\s+", " ", obj) if obj else ""
    campos["fornecedor"] = _first_match(_RE_T1_FORNECEDOR, texto)
    secs = _RE_T1_SECRETARIAS.findall(texto)
    if secs:
        campos["secretarias"] = list(dict.fromkeys(s.strip() for s in secs))
    return campos


def _extrair_campos_decreto(texto: str) -> dict:
    """Extrai campos de DECRETO."""
    campos = {}
    m_num = re.search(r"DECRETO\s+(?:N[.ºO°]?\s*)?(\S+)", texto, re.IGNORECASE)
    campos["numero"] = m_num.group(1).rstrip(",") if m_num else ""
    ementa = _first_match(_RE_T1_DISPOE, texto)
    campos["ementa"] = re.sub(r"\s+", " ", ementa) if ementa else ""
    return campos


def _extrair_campos_lei(texto: str) -> dict:
    """Extrai campos de LEI / LEI COMPLEMENTAR."""
    campos = {}
    m_num = re.search(r"LEI\s+(?:COMPLEMENTAR\s+)?(?:N[ºO°]?\s*)?(\d[\d.]*/?[\d/]+)", texto, re.IGNORECASE)
    campos["numero"] = m_num.group(1) if m_num else ""
    # Ementa: bloco em CAIXA ALTA após o número
    m_ementa = re.search(
        r"(?:LEI[^\n]+\n)((?:[A-ZÁÀÂÃÉÈÊÍÏÓÔÕÚÇ ,\-–\.]+(?:\n|$))+)",
        texto,
    )
    if m_ementa:
        campos["ementa"] = re.sub(r"\s+", " ", m_ementa.group(1)).strip()
    campos["pl_origem"] = _first_match(_RE_T1_PL_ORIGEM, texto)
    campos["autor"] = _first_match(_RE_T1_AUTORIA, texto)
    return campos


def _extrair_campos_portaria(texto: str) -> dict:
    """Extrai campos de PORTARIA."""
    campos = {}
    m_num = re.search(r"(?:PORTARIA|Portaria)\s+(?:SME\s+)?(?:N[.ºO°]?\s*)?(\d+(?:/\d{4})?)", texto, re.IGNORECASE)
    campos["numero"] = m_num.group(1) if m_num else ""
    # Detecta subtipo
    texto_lower = texto.lower()
    if _RE_T1_SINDICANCIA.search(texto):
        campos["subtipo"] = "sindicancia"
    elif any(kw in texto_lower for kw in ("férias", "gozo de férias", "licença gestante", "licença saúde", "licença prêmio")):
        campos["subtipo"] = "ferias"
    elif any(kw in texto_lower for kw in ("exonera", "nomeia", "designa", "adicional por tempo")):
        campos["subtipo"] = "nomeacao"
    elif any(kw in texto_lower for kw in ("comissão", "instituir", "altera a comissão", "institui")):
        campos["subtipo"] = "comissao"
    elif "revoga" in texto_lower:
        campos["subtipo"] = "revogacao"
    else:
        campos["subtipo"] = "outro"
    return campos


def _extrair_campos_inexigibilidade(texto: str) -> dict:
    """Extrai campos de INEXIGIBILIDADE / AUTORIZAÇÃO DE CONTRATAÇÃO."""
    campos = {}
    campos["processo"] = _first_match(_RE_T1_PROCESSO, texto)
    m_contratada = re.search(r"contratar\s+(.+?)(?:,\s*CNPJ|\n)", texto, re.IGNORECASE)
    campos["contratada"] = m_contratada.group(1).strip() if m_contratada else ""
    campos["cnpj"] = _first_match(_RE_T1_CNPJ, texto)
    vals = _RE_VALOR.findall(texto)
    if vals:
        # Pega o maior valor
        parsed = [(v, _parse_valor_float(f"R$ {v}")) for v in vals]
        parsed.sort(key=lambda x: x[1], reverse=True)
        campos["valor"] = f"R$ {parsed[0][0]}"
    m_obj = re.search(r"para\s+(.+?)(?:,\s*a ser|\.\s|\n\n)", texto, re.IGNORECASE | re.DOTALL)
    if m_obj:
        campos["objeto"] = re.sub(r"\s+", " ", m_obj.group(1)).strip()
    return campos


def _extrair_campos_edital(texto: str) -> dict:
    """Extrai campos de EDITAL (convocação, conselho, audiência, etc.)."""
    campos = {}
    m_num = re.search(r"EDITAL\s+(?:DE\s+CONVOCAÇÃO)?\s*N[ºO°]?\s*(\d+)", texto, re.IGNORECASE)
    campos["numero"] = m_num.group(1) if m_num else ""
    texto_lower = texto.lower()
    # Detecta subtipo
    if any(kw in texto_lower for kw in ("eleição do conselho", "conselho municipal", "processo eleitoral", "comissão eleitoral")):
        campos["subtipo"] = "eleicao_conselho"
        campos["conselho"] = _first_match(_RE_T1_CONSELHO, texto)
        m_gestao = _RE_T1_GESTAO.search(texto)
        if m_gestao:
            campos["gestao"] = f"{m_gestao.group(1)}-{m_gestao.group(2)}"
        m_eleicao = _RE_T1_DATA_ELEICAO.search(texto)
        if m_eleicao:
            campos["data_eleicao"] = f"{m_eleicao.group(1)} de {m_eleicao.group(2)} de {m_eleicao.group(3)}"
    elif any(kw in texto_lower for kw in ("audiência pública", "audiencia publica")):
        campos["subtipo"] = "audiencia_publica"
        tema = _first_match(_RE_T1_AUDIENCIA_TEMA, texto)
        campos["tema"] = tema
        campos["data_audiencia"] = _first_match(_RE_T1_AUDIENCIA_DATA, texto)
        campos["hora"] = _first_match(_RE_T1_AUDIENCIA_HORA, texto)
    elif any(kw in texto_lower for kw in ("convocação", "concurso público", "processo seletivo", "contratação temporária")):
        campos["subtipo"] = "concurso_convocacao"
    elif any(kw in texto_lower for kw in ("chamamento público", "credenciamento")):
        campos["subtipo"] = "chamamento"
    elif any(kw in texto_lower for kw in ("pregão", "licitação")):
        campos["subtipo"] = "licitacao"
    else:
        campos["subtipo"] = "outro"
    return campos


def _extrair_campos_aviso_licitacao(texto: str) -> dict:
    """Extrai campos de AVISO DE LICITAÇÃO."""
    campos = {}
    editais = re.findall(r"Edital\s+n[ºo°]?\s*(\d+/\d{4})", texto, re.IGNORECASE)
    campos["editais"] = editais
    m_obj = _RE_T1_OBJETO.search(texto)
    if m_obj:
        campos["objeto"] = re.sub(r"\s+", " ", m_obj.group(1)).strip()
    return campos


# --- Classificação de categoria ---

_KEYWORDS_OBRAS = ["pavimentação", "pavimentacao", "construção", "construcao", "reforma",
                    "drenagem", "iluminação", "iluminacao", "asfalto", "recapeamento", "saneamento"]
_KEYWORDS_SAUDE = ["saúde", "saude", "hospital", "ubs", "vigilância sanitária", "farmácia",
                    "farmacia", "odontológic", "odontologic", "pronto-socorro"]
_KEYWORDS_EDUCACAO = ["educação", "educacao", "escola", "creche", "professor", "magistério",
                      "magisteri", "alimentação escolar", "alimentacao escolar"]
_KEYWORDS_MEIOAMB = ["meio ambiente", "ambiental", "zoneamento", "plano diretor",
                      "uso do solo", "licença ambiental", "licenca ambiental"]
_KEYWORDS_CULTURA = ["cultura", "turismo", "fundaci", "museu", "patrimônio", "patrimonio"]
_KEYWORDS_ASSISTENCIA = ["assistência social", "assistencia social", "inclusão social",
                          "inclusao social", "cras", "creas"]


def _classificar_item_categoria(item_tipo: str, campos: dict, texto: str) -> str:
    """Classifica em uma das 10 categorias do config.py."""
    texto_lower = texto.lower()

    # Mapeamento direto por tipo
    if item_tipo == "inexigibilidade":
        return "inexigibilidade"
    if item_tipo == "lei":
        # Leis são decretos por default, mas podem ser de outro setor
        return "decretos"
    if item_tipo == "decreto":
        # Decretos de nomeação/exoneração
        if any(kw in texto_lower for kw in ("exonera", "nomeia", "designa")):
            return "nomeacoes"
        if any(kw in texto_lower for kw in ("emergência", "emergencia", "calamidade")):
            return "decretos"
        return "decretos"
    if item_tipo == "portaria":
        subtipo = campos.get("subtipo", "")
        if subtipo == "sindicancia":
            return "disciplinar"
        if subtipo == "ferias":
            return "ferias"
        if subtipo in ("nomeacao", "revogacao"):
            return "nomeacoes"
        return "nomeacoes"
    if item_tipo in ("extrato", "ata_licitacao", "aviso_licitacao", "pregao"):
        # Checar objeto para obras
        obj = (campos.get("objeto", "") + " " + texto).lower()
        if any(kw in obj for kw in _KEYWORDS_OBRAS):
            return "obras"
        return "licitacoes"
    if item_tipo == "edital":
        subtipo = campos.get("subtipo", "")
        if subtipo == "eleicao_conselho":
            return "decretos"  # participação cidadã, vai em decretos
        if subtipo == "audiencia_publica":
            return "financas"  # audiências de LDO/LOA
        if subtipo in ("licitacao", "chamamento"):
            return "licitacoes"
        if subtipo == "concurso_convocacao":
            return "nomeacoes"
        return "decretos"
    if item_tipo == "dispensa":
        return "inexigibilidade"
    if item_tipo in ("retificacao", "errata"):
        return "decretos"
    if item_tipo == "resolucao":
        return "decretos"

    # Fallback: busca por keywords no texto
    for kw in _KEYWORDS_MEIOAMB:
        if kw in texto_lower:
            return "meioambiente"
    for kw in _KEYWORDS_OBRAS:
        if kw in texto_lower:
            return "obras"
    return "decretos"


def _calcular_relevancia_item(item_tipo: str, campos: dict, texto: str) -> str:
    """Calcula relevância determinística."""
    texto_lower = texto.lower()

    # CRÍTICA
    if item_tipo == "inexigibilidade":
        val = _parse_valor_float(campos.get("valor", ""))
        if val >= 50_000:
            return "critica"
        return "alta"
    if any(kw in texto_lower for kw in ("desapropria",)):
        return "critica"
    if any(kw in texto_lower for kw in ("emergência", "emergencia", "calamidade")):
        return "critica"
    if any(kw in texto_lower for kw in ("alteração de zoneamento", "alteracao de zoneamento", "mudança de uso do solo")):
        return "critica"

    # ALTA
    if item_tipo == "lei":
        return "alta"
    subtipo = campos.get("subtipo", "")
    if subtipo == "eleicao_conselho":
        return "alta"
    if subtipo == "audiencia_publica":
        return "alta"
    if subtipo == "sindicancia":
        return "alta"
    if item_tipo in ("extrato", "ata_licitacao") and campos.get("valor"):
        val = _parse_valor_float(campos["valor"])
        if val >= 100_000:
            return "alta"
    if item_tipo == "decreto" and any(kw in texto_lower for kw in ("crédito suplementar", "credito suplementar")):
        val_str = campos.get("valor", "")
        if val_str and _parse_valor_float(val_str) >= 500_000:
            return "alta"

    # MÉDIA
    if item_tipo == "decreto":
        return "media"
    if item_tipo in ("extrato",):
        return "media"
    if subtipo == "comissao":
        return "media"

    # BAIXA
    if subtipo == "ferias":
        return "baixa"
    if item_tipo in ("retificacao", "errata"):
        return "baixa"
    if item_tipo == "ata_licitacao":
        # ATAs de renovação são rotina
        tipo_adit = campos.get("tipo_aditivo", "").lower()
        if "renovação" in tipo_adit or "renova" in tipo_adit:
            return "baixa"

    return "media"


def _calcular_confianca(item_tipo: str, campos: dict) -> float:
    """Calcula confiança da extração (0.0-1.0)."""
    if item_tipo in ("extrato", "ata_licitacao"):
        esperados = ["objeto", "data"]
        entidade = campos.get("contratada") or campos.get("fornecedor")
        encontrados = sum(1 for k in esperados if campos.get(k))
        if entidade:
            encontrados += 1
        return min(1.0, encontrados / 3)
    if item_tipo == "decreto":
        return 0.9 if campos.get("ementa") else 0.5
    if item_tipo == "lei":
        return 0.9 if campos.get("ementa") else 0.6
    if item_tipo == "portaria":
        return 0.8 if campos.get("subtipo") != "outro" else 0.4
    if item_tipo == "inexigibilidade":
        encontrados = sum(1 for k in ("contratada", "valor", "objeto") if campos.get(k))
        return min(1.0, 0.3 + encontrados * 0.23)
    if item_tipo == "edital":
        subtipo = campos.get("subtipo", "outro")
        if subtipo == "eleicao_conselho" and campos.get("conselho"):
            return 0.9
        if subtipo == "audiencia_publica" and campos.get("tema"):
            return 0.9
        if subtipo != "outro":
            return 0.7
        return 0.4
    return 0.5


def _extrair_contexto_inicio_fim(texto: str, n_inicio: int = 300, n_fim: int = 200) -> str:
    """Lê início + fim do texto para máximo contexto em mínimo de chars."""
    texto = texto.strip()
    if len(texto) <= n_inicio + n_fim:
        return texto
    inicio = texto[:n_inicio]
    fim = texto[-n_fim:]
    return f"{inicio} [...] {fim}"


def _gerar_titulo_descricao(tipo: str, campos: dict, titulo_bruto: str, texto: str) -> tuple[str, str]:
    """Gera título legível e descrição curta a partir dos campos e texto."""
    titulo = titulo_bruto[:200]
    descricao = ""

    # Contexto do texto (início + fim)
    ctx = _extrair_contexto_inicio_fim(texto, 400, 200)

    if tipo == "extrato":
        obj = campos.get("objeto", "")
        contratada = campos.get("contratada", "")
        valor = campos.get("valor", "")
        num = campos.get("numero_contrato", "")
        titulo = f"Contrato {num}: {obj[:80]}" if obj else f"Extrato de Contrato {num}"
        partes = []
        if contratada:
            partes.append(contratada)
        if valor:
            partes.append(valor)
        if partes:
            descricao = " — ".join(partes)

    elif tipo in ("pregao", "ata_licitacao"):
        obj = campos.get("objeto", "")
        fornecedor = campos.get("fornecedor", "")
        num = campos.get("numero_ata", "") or campos.get("pregao", "")
        titulo = f"ATA RP {num}: {obj[:80]}" if obj else f"Ata de Registro de Preços {num}"
        if fornecedor:
            descricao = f"Fornecedor: {fornecedor}"
        secs = campos.get("secretarias", [])
        if secs:
            descricao += f" | Secretarias: {', '.join(s[:20] for s in secs[:3])}"

    elif tipo == "decreto":
        ementa = campos.get("ementa", "")
        num = campos.get("numero", "")
        if ementa:
            titulo = f"Decreto {num}: {ementa[:100]}"
            descricao = ementa[:200]
        else:
            # Tenta extrair contexto do texto
            m = re.search(r"D\s*E\s*C\s*R\s*E\s*T\s*A\s*:\s*(.+?)(?:\n\n|Art\.\s*2)", texto, re.DOTALL)
            if m:
                art1 = re.sub(r"\s+", " ", m.group(1)).strip()[:200]
                titulo = f"Decreto {num}: {art1[:80]}"
                descricao = art1

    elif tipo == "lei":
        ementa = campos.get("ementa", "")
        num = campos.get("numero", "")
        pl = campos.get("pl_origem", "")
        autor = campos.get("autor", "")
        if ementa:
            titulo = f"Lei {num}: {ementa[:100]}"
            descricao = ementa[:200]
        if pl or autor:
            extra = []
            if pl:
                extra.append(f"PL {pl}")
            if autor:
                extra.append(f"Autoria: {autor}")
            descricao = (descricao + " | " if descricao else "") + " | ".join(extra)

    elif tipo == "portaria":
        num = campos.get("numero", "")
        subtipo = campos.get("subtipo", "outro")
        subtipo_label = {
            "sindicancia": "Sindicância/PAD",
            "nomeacao": "Nomeação/Exoneração",
            "comissao": "Comissão",
            "revogacao": "Revogação",
            "ferias": "Férias",
        }.get(subtipo, "")
        # Ler início do texto para pegar o assunto
        linhas = [l.strip() for l in texto.split("\n") if l.strip() and len(l.strip()) > 10]
        assunto = ""
        for l in linhas[:5]:
            # Pula linhas de cabeçalho/número
            if re.match(r"(?:PORTARIA|Portaria|ANTONIO|Prefeito|Registrad)", l):
                continue
            if len(l) > 15:
                assunto = re.sub(r"\s+", " ", l)[:120]
                break
        if not assunto and len(linhas) > 1:
            assunto = re.sub(r"\s+", " ", linhas[1])[:120]
        if subtipo_label and assunto:
            titulo = f"Portaria {num} ({subtipo_label}): {assunto}"
        elif subtipo_label:
            titulo = f"Portaria {num} — {subtipo_label}"
        elif assunto:
            titulo = f"Portaria {num}: {assunto}"
        # Para nomeações, tentar extrair nome + cargo
        if subtipo == "nomeacao":
            for l in linhas[:8]:
                m_nom = re.search(
                    r"(?:exonerad[oa]|designad[oa]|nomead[oa])[,\s]+(?:a pedido[,\s]+)?(?:d[oa]\s+cargo\s+)?(?:de\s+)?(?:provimento\s+)?(?:efetivo\s+de\s+|em\s+comissão\s+de\s+)?(.+?)(?:,|\smatrícula|\slotad)",
                    l, re.IGNORECASE,
                )
                if m_nom:
                    descricao = m_nom.group(1).strip()[:100]
                    break
        if subtipo == "sindicancia":
            m_sei = re.search(r"processo\s+SEI\s+(?:nº?\s*)?(\S+)", texto, re.IGNORECASE)
            m_mat = re.search(r"matrícula?\s+(\d+)", texto, re.IGNORECASE)
            partes = []
            if m_sei:
                partes.append(f"Processo SEI {m_sei.group(1)}")
            if m_mat:
                partes.append(f"matrícula {m_mat.group(1)}")
            if partes:
                descricao = " | ".join(partes)

    elif tipo == "inexigibilidade":
        contratada = campos.get("contratada", "")
        valor = campos.get("valor", "")
        obj = campos.get("objeto", "")
        titulo = f"Inexigibilidade: {obj[:80]}" if obj else "Inexigibilidade de Licitação"
        partes = []
        if contratada:
            partes.append(contratada)
        if valor:
            partes.append(valor)
        if partes:
            descricao = " — ".join(partes)

    elif tipo == "edital":
        num = campos.get("numero", "")
        subtipo = campos.get("subtipo", "")
        if subtipo == "eleicao_conselho":
            conselho = campos.get("conselho", "?")
            gestao = campos.get("gestao", "")
            titulo = f"Eleição: Conselho Municipal de {conselho}"
            if gestao:
                titulo += f" ({gestao})"
            data_el = campos.get("data_eleicao", "")
            if data_el:
                descricao = f"Eleição em {data_el}"
        elif subtipo == "audiencia_publica":
            tema = campos.get("tema", "")
            titulo = f"Audiência Pública: {tema[:100]}" if tema else "Audiência Pública"
            data_aud = campos.get("data_audiencia", "")
            hora = campos.get("hora", "")
            if data_aud:
                descricao = f"{data_aud}"
                if hora:
                    descricao += f" às {hora}"
        elif subtipo == "concurso_convocacao":
            titulo = f"Edital de Convocação nº {num}"
            # Ler início para pegar o assunto
            linhas = [l.strip() for l in texto.split("\n") if l.strip() and len(l.strip()) > 15]
            for l in linhas[:5]:
                if re.match(r"(?:EDITAL|Edital)", l):
                    continue
                descricao = re.sub(r"\s+", " ", l)[:150]
                break
        elif subtipo == "chamamento":
            titulo = f"Chamamento Público / Credenciamento nº {num}"
            obj = campos.get("objeto", "")
            if obj:
                descricao = obj[:150]
        elif subtipo == "licitacao":
            titulo = f"Edital de Licitação nº {num}"
        else:
            # Genérico — pegar contexto do texto
            linhas = [l.strip() for l in texto.split("\n") if l.strip() and len(l.strip()) > 15]
            for l in linhas[:5]:
                if re.match(r"(?:EDITAL|Edital)", l):
                    continue
                descricao = re.sub(r"\s+", " ", l)[:150]
                break

    elif tipo == "aviso_licitacao":
        editais = campos.get("editais", [])
        obj = campos.get("objeto", "")
        if editais:
            titulo = f"Aviso de Licitação: {', '.join(editais[:3])}"
        if obj:
            descricao = obj[:150]

    elif tipo in ("retificacao", "errata"):
        titulo = f"{'Retificação' if tipo == 'retificacao' else 'Errata'}"
        # Ler o que foi corrigido
        m_onde = re.search(r"onde se l[eê][:\s]+(.+?)(?:\n|leia-se)", texto, re.IGNORECASE)
        if m_onde:
            descricao = f"Onde se lê: {m_onde.group(1).strip()[:100]}"

    elif tipo == "resolucao":
        ementa = campos.get("ementa", "")
        num = campos.get("numero", "")
        titulo = f"Resolução {num}: {ementa[:100]}" if ementa else f"Resolução {num}"
        if ementa:
            descricao = ementa[:200]

    # Fallback: se descricao vazia, usar início+fim do texto limpo
    if not descricao and len(texto) > 50:
        # Pega a primeira linha substancial que não é cabeçalho
        linhas = [l.strip() for l in texto.split("\n") if l.strip() and len(l.strip()) > 20]
        for l in linhas[:6]:
            if re.match(r"(?:PORTARIA|DECRETO|LEI |EDITAL|EXTRATO|ATA DE|AVISO|SECRETARIA|DEPARTAMENTO|Portaria|A Prefeitura)", l):
                continue
            descricao = re.sub(r"\s+", " ", l)[:150]
            break

    return titulo.strip(), descricao.strip()


def _extrair_item_de_bloco(bloco: BlocoDocumento) -> ItemExtraido | None:
    """Extrai um ItemExtraido de um BlocoDocumento."""
    texto = _limpar_texto_bloco(bloco.texto)
    if len(texto) < 20:
        return None

    tipo = bloco.tipo
    titulo = bloco.titulo[:200]

    # Detectar audiência pública dentro de qualquer bloco
    if re.search(r"[Aa]udi[eê]ncia\s+[Pp][uú]blica", texto) and tipo not in ("edital",):
        campos = {}
        tema = _first_match(_RE_T1_AUDIENCIA_TEMA, texto)
        campos["subtipo"] = "audiencia_publica"
        campos["tema"] = tema
        campos["data_audiencia"] = _first_match(_RE_T1_AUDIENCIA_DATA, texto)
        campos["hora"] = _first_match(_RE_T1_AUDIENCIA_HORA, texto)
        item = ItemExtraido(
            tipo="audiencia_publica",
            titulo=f"Audiência Pública: {tema[:100]}" if tema else "Audiência Pública",
            categoria="financas",
            campos=campos,
            relevancia="alta",
            texto_original=texto[:500],
            confianca=0.85 if tema else 0.6,
            precisa_llm=not tema,
        )
        return item

    # Detectar eleição de conselho dentro de qualquer bloco
    if re.search(r"(?:eleição|elei[çc][ãa]o).*conselho", texto, re.IGNORECASE) and tipo not in ("edital",):
        campos = _extrair_campos_edital(texto)
        campos["subtipo"] = "eleicao_conselho"
        if not campos.get("conselho"):
            campos["conselho"] = _first_match(_RE_T1_CONSELHO, texto)
        item = ItemExtraido(
            tipo="edital_conselho",
            titulo=f"Eleição: Conselho Municipal de {campos.get('conselho', '?')}",
            categoria="decretos",
            campos=campos,
            relevancia="alta",
            texto_original=texto[:500],
            confianca=0.85 if campos.get("conselho") else 0.6,
            precisa_llm=False,
        )
        return item

    # Extração por tipo de bloco
    if tipo == "extrato":
        campos = _extrair_campos_extrato(texto)
    elif tipo in ("portaria",):
        campos = _extrair_campos_portaria(texto)
        if campos.get("subtipo") == "ferias":
            return None  # Já filtrado pelo preprocessor, não gerar item
    elif tipo == "decreto":
        campos = _extrair_campos_decreto(texto)
    elif tipo == "lei":
        campos = _extrair_campos_lei(texto)
    elif tipo in ("pregao", "ata_licitacao"):
        campos = _extrair_campos_ata_rp(texto)
    elif tipo == "edital":
        campos = _extrair_campos_edital(texto)
    elif tipo == "inexigibilidade":
        campos = _extrair_campos_inexigibilidade(texto)
    elif tipo == "dispensa":
        campos = _extrair_campos_inexigibilidade(texto)  # Estrutura similar
    elif tipo == "aviso_licitacao":
        campos = _extrair_campos_aviso_licitacao(texto)
    elif tipo in ("retificacao", "errata"):
        campos = {"nota": "Retificação/errata de publicação anterior"}
    elif tipo == "resolucao":
        campos = _extrair_campos_decreto(texto)  # Estrutura similar
    else:
        campos = {}

    categoria = _classificar_item_categoria(tipo, campos, texto)
    relevancia = _calcular_relevancia_item(tipo, campos, texto)
    confianca = _calcular_confianca(tipo, campos)

    # Gerar título e descrição inteligentes
    titulo_final, descricao = _gerar_titulo_descricao(tipo, campos, titulo, texto)

    item = ItemExtraido(
        tipo=tipo,
        titulo=titulo_final,
        categoria=categoria,
        campos=campos,
        relevancia=relevancia,
        texto_original=texto[:500],
        confianca=confianca,
        precisa_llm=confianca < 0.5,
    )
    if descricao:
        item.campos["_descricao"] = descricao
    return item


def _extrair_itens_tier1(blocos: list[BlocoDocumento], texto_completo: str) -> list[ItemExtraido]:
    """Extrai itens estruturados de todos os blocos + detecta audiências/conselhos no texto livre."""
    itens = []
    for bloco in blocos:
        item = _extrair_item_de_bloco(bloco)
        if item:
            itens.append(item)

    # Detectar audiências públicas fora de blocos segmentados
    ids_blocos = set()
    for b in blocos:
        ids_blocos.add(b.texto[:100])

    for m in re.finditer(r"[Aa]udi[eê]ncia\s+[Pp][uú]blica", texto_completo):
        # Verificar se já foi capturada por um bloco
        ctx_start = max(0, m.start() - 200)
        ctx = texto_completo[ctx_start:m.end() + 500]
        ja_capturada = any(
            i.tipo == "audiencia_publica" or
            (i.tipo == "edital" and i.campos.get("subtipo") == "audiencia_publica")
            for i in itens
        )
        if not ja_capturada:
            tema = _first_match(_RE_T1_AUDIENCIA_TEMA, ctx)
            data_aud = _first_match(_RE_T1_AUDIENCIA_DATA, ctx)
            item = ItemExtraido(
                tipo="audiencia_publica",
                titulo=f"Audiência Pública: {tema[:100]}" if tema else "Audiência Pública",
                categoria="financas",
                campos={"tema": tema, "data_audiencia": data_aud, "subtipo": "audiencia_publica"},
                relevancia="alta",
                texto_original=ctx[:500],
                confianca=0.7 if tema else 0.4,
                precisa_llm=not tema,
            )
            itens.append(item)
            break  # Só pega a primeira não-capturada

    # Detectar relatórios financeiros (RREO, demonstrativos, balanços)
    _RELATORIOS_FIN = [
        (r"RELATÓRIO\s+RESUMIDO\s+D[AE]\s+EXECUÇÃO\s+ORÇAMENTÁRIA", "RREO"),
        (r"DEMONSTRATIVO\s+SIMPLIFICADO", "Demonstrativo Simplificado"),
        (r"BALANÇO\s+ORÇAMENTÁRIO", "Balanço Orçamentário"),
        (r"DEMONSTRATIVO\s+D[AE]\s+EXECUÇÃO\s+D[AO]S?\s+DESPESAS", "Demonstrativo de Despesas"),
        (r"DEMONSTRATIVO\s+D[AO]S?\s+RESTOS\s+A\s+PAGAR", "Demonstrativo Restos a Pagar"),
        (r"DEMONSTRATIVO\s+D[AE]\s+RECEITA\s+CORRENTE\s+LÍQUIDA", "Demonstrativo RCL"),
    ]
    relatorios_encontrados = set()
    for pat, nome in _RELATORIOS_FIN:
        m = re.search(pat, texto_completo, re.IGNORECASE)
        if m and nome not in relatorios_encontrados:
            relatorios_encontrados.add(nome)
            # Extrair período de referência
            ctx = texto_completo[m.start():min(m.end() + 300, len(texto_completo))]
            periodo = _first_match(
                re.compile(r"Per[ií]odo\s+de\s+Refer[eê]ncia:\s*(.+?)(?:\n|$)", re.IGNORECASE),
                ctx,
            )
            # Extrair valores-chave do contexto próximo
            valores = re.findall(r"[\d.]+\.\d{3},\d{2}", ctx[:500])
            item = ItemExtraido(
                tipo="relatorio_financeiro",
                titulo=f"{nome}" + (f" ({periodo.strip()})" if periodo else ""),
                categoria="financas",
                campos={
                    "subtipo": nome,
                    "periodo": periodo.strip() if periodo else "",
                    "anexo_lrf": _first_match(re.compile(r"(RREO\s*-\s*Anexo\s*\d+[^)\n]*\))"), ctx) or "",
                },
                relevancia="alta",
                texto_original=ctx[:500],
                confianca=0.8,
                precisa_llm=True,
            )
            itens.append(item)

    return itens


# ====================================================================
# FUNÇÃO PRINCIPAL: PRÉ-PROCESSAMENTO DO DIÁRIO OFICIAL
# ====================================================================

def preprocessar_do(texto: str) -> DadosPreExtraidos:
    """Pré-processa texto do Diário Oficial, extraindo dados estruturados."""
    dados = DadosPreExtraidos()

    # Filtra férias (maior ganho de tokens)
    texto_filtrado, ferias_count, ferias_resumo = _filtrar_ferias(texto)
    dados.ferias_count = ferias_count
    dados.ferias_resumo = ferias_resumo
    dados.texto_filtrado = texto_filtrado

    # Extrai dados estruturados do texto original (para metadados completos)
    dados.valores = _extrair_valores(texto)
    dados.percentuais = _extrair_unicos(_RE_PERCENTUAL, texto)
    dados.datas = _extrair_unicos(_RE_DATA, texto)
    dados.periodos = [
        (m.group(1), m.group(2)) for m in _RE_PERIODO.finditer(texto)
    ]
    dados.contratos = _extrair_unicos(_RE_CONTRATO, texto)
    dados.decretos = _extrair_unicos(_RE_DECRETO, texto)
    dados.portarias = _extrair_unicos(_RE_PORTARIA, texto)
    dados.projetos_lei = _extrair_unicos(_RE_PL, texto)
    dados.pregoes = _extrair_unicos(_RE_PREGAO, texto)
    dados.processos_sei = _extrair_unicos(_RE_SEI, texto)
    dados.aditivos = _extrair_unicos(_RE_ADITIVO, texto)
    dados.inexigibilidades = _extrair_unicos(_RE_INEXIGIBILIDADE, texto)
    dados.dispensas = _extrair_unicos(_RE_DISPENSA, texto)

    nomeacoes, exoneracoes = _nomeacoes_exoneracoes(texto)
    dados.nomeacoes = nomeacoes
    dados.exoneracoes = exoneracoes

    # Engine de regras determinísticas
    dados.alertas_auto = _aplicar_regras(dados, texto)
    # Segmentação por blocos semânticos
    dados.blocos = _segmentar_blocos(texto_filtrado)
    # Tier 1: extração estruturada por bloco
    dados.itens_extraidos = _extrair_itens_tier1(dados.blocos, texto)

    return dados


def _parse_valor_float(v: str) -> float:
    try:
        limpo = v.replace("R$", "").replace(" ", "").replace(".", "").replace(",", ".")
        return float(limpo)
    except (ValueError, AttributeError):
        return 0.0

def _aplicar_regras(dados: DadosPreExtraidos, texto: str) -> list[AlertaAuto]:
    alertas = []
    texto_lower = texto.lower()

    # INEXIGIBILIDADE > R$ 50k
    tem_inexig = dados.inexigibilidades or "inexigibilidade" in texto_lower
    if tem_inexig:
        for val_str in reversed(dados.valores):
            val = _parse_valor_float(val_str)
            if val >= 50_000:
                val_limpo = val_str.replace("R$ ", "")
                pattern = re.compile(rf"inexigibilidade.{{0,200}}{re.escape(val_limpo)}|{re.escape(val_limpo)}.{{0,200}}inexigibilidade", re.IGNORECASE | re.DOTALL)
                if pattern.search(texto):
                    ref = dados.inexigibilidades[0] if dados.inexigibilidades else "s/n"
                    alertas.append(AlertaAuto(categoria="inexigibilidade", regra="Inexigibilidade acima de R$ 50.000", nivel="critico", dados={"referencia": ref, "valor": val_str}))
                    break

    # ADITIVOS > 25%
    if dados.aditivos:
        for val_str in dados.valores:
            val = _parse_valor_float(val_str)
            if val > 0:
                for pct_str in dados.percentuais:
                    try:
                        pct = float(pct_str.replace(",", "."))
                        if pct > 25:
                            pct_re = re.escape(pct_str)
                            if re.search(rf"aditivo.{{0,300}}{pct_re}%|{pct_re}%.{{0,300}}aditivo", texto_lower):
                                alertas.append(AlertaAuto(categoria="licitacoes", regra="Aditivo acima de 25% do valor original", nivel="critico", dados={"percentual": f"{pct_str}%", "aditivo": dados.aditivos[0]}))
                                break
                    except ValueError:
                        pass
                break

    # DESAPROPRIAÇÃO
    if "desapropria" in texto_lower or "decreto expropriatório" in texto_lower:
        alertas.append(AlertaAuto(categoria="desapropriacao", regra="Decreto de desapropriação identificado", nivel="critico", dados={"decretos": dados.decretos[:3] if dados.decretos else []}))
        for val_str in dados.valores:
            val = _parse_valor_float(val_str)
            if val >= 200_000:
                if re.search(r"desapropria.{0,500}" + re.escape(val_str.replace("R$ ", "")), texto, re.IGNORECASE | re.DOTALL):
                    alertas.append(AlertaAuto(categoria="desapropriacao", regra="Indenização de desapropriação acima de R$ 200.000", nivel="critico", dados={"valor": val_str}))
                    break

    # OBRAS: Pavimentação > R$ 300k
    kw_obras = ["pavimentação", "pavimentacao", "asfaltamento", "recapeamento"]
    if any(kw in texto_lower for kw in kw_obras):
        for val_str in reversed(dados.valores):
            val = _parse_valor_float(val_str)
            if val >= 300_000:
                val_limpo = val_str.replace("R$ ", "")
                for kw in kw_obras:
                    if re.search(rf"{kw}.{{0,200}}{re.escape(val_limpo)}|{re.escape(val_limpo)}.{{0,200}}{kw}", texto_lower, re.DOTALL):
                        alertas.append(AlertaAuto(categoria="obras", regra="Pavimentação acima de R$ 300.000", nivel="alto", dados={"valor": val_str}))
                        break
                else:
                    continue
                break

    # FINANÇAS: Crédito suplementar > R$ 500k
    if "crédito suplementar" in texto_lower or "credito suplementar" in texto_lower:
        for val_str in reversed(dados.valores):
            val = _parse_valor_float(val_str)
            if val >= 500_000:
                val_limpo = val_str.replace("R$ ", "")
                if re.search(rf"cr[eé]dito suplementar.{{0,200}}{re.escape(val_limpo)}|{re.escape(val_limpo)}.{{0,200}}cr[eé]dito suplementar", texto_lower, re.DOTALL):
                    alertas.append(AlertaAuto(categoria="financas", regra="Crédito suplementar acima de R$ 500.000", nivel="alto", dados={"valor": val_str}))
                    break

    # NOMEAÇÕES em massa
    if len(dados.nomeacoes) + len(dados.exoneracoes) >= 8:
        alertas.append(AlertaAuto(categoria="nomeacoes", regra="Volume alto de nomeações/exonerações em uma edição", nivel="alto", dados={"nomeacoes": len(dados.nomeacoes), "exoneracoes": len(dados.exoneracoes)}))

    # DECRETOS: Emergência
    if dados.decretos and any(kw in texto_lower for kw in ["emergência", "emergencia", "calamidade", "estado de emergência"]):
        alertas.append(AlertaAuto(categoria="decretos", regra="Decreto de emergência ou calamidade", nivel="critico", dados={"decretos": dados.decretos[:3]}))

    # MEIO AMBIENTE
    if any(kw in texto_lower for kw in ["licença ambiental", "licenca ambiental", "eia-rima", "estudo de impacto"]):
        alertas.append(AlertaAuto(categoria="meioambiente", regra="Licença ambiental para empreendimento", nivel="alto", dados={}))
    if any(kw in texto_lower for kw in ["alteração de zoneamento", "alteracao de zoneamento", "mudança de uso do solo", "mudanca de uso do solo"]):
        alertas.append(AlertaAuto(categoria="meioambiente", regra="Alteração de zoneamento ou uso do solo", nivel="critico", dados={}))

    return alertas


_RE_CABECALHO_BLOCO = re.compile(
    r"^(EXTRATO\s+DE\s+(?:CONTRATO|ADITIVO|ATA|CONVÊNIO|TERMO)"
    r"|PORTARIA\s+(?:N[ºO°]?\s*)?\d+"
    r"|DECRETO\s+(?:N[ºO°]?\s*)?\d+"
    r"|EDITAL\s+(?:DE\s+)?"
    r"|LEI\s+(?:COMPLEMENTAR\s+)?(?:N[ºO°]?\s*)?\d+"
    r"|INEXIGIBILIDADE\s+(?:DE\s+LICITAÇÃO\s+)?(?:N[ºO°]?\s*)?"
    r"|DISPENSA\s+(?:DE\s+LICITAÇÃO\s+)?(?:N[ºO°]?\s*)?"
    r"|PREGÃO\s+(?:ELETRÔNICO\s+|PRESENCIAL\s+)?(?:N[ºO°]?\s*)?"
    r"|ATA\s+DE\s+(?:REGISTRO|JULGAMENTO|SESSÃO)"
    r"|AVISO\s+DE\s+LICITAÇÃO"
    r"|RESOLUÇÃO\s+(?:N[ºO°]?\s*)?\d+"
    r"|RETIFICAÇÃO"
    r"|ERRATA)",
    re.IGNORECASE | re.MULTILINE,
)

_TIPO_MAP = {
    "extrato": "extrato", "portaria": "portaria", "decreto": "decreto",
    "edital": "edital", "lei": "lei", "inexigibilidade": "inexigibilidade",
    "dispensa": "dispensa", "pregão": "pregao", "pregao": "pregao",
    "ata de": "ata_licitacao", "aviso de licitação": "aviso_licitacao",
    "aviso de licitacao": "aviso_licitacao", "resolução": "resolucao",
    "resolucao": "resolucao", "retificação": "retificacao",
    "retificacao": "retificacao", "errata": "errata",
}

def _classificar_bloco(titulo: str) -> str:
    titulo_lower = titulo.lower()
    for prefixo, tipo in _TIPO_MAP.items():
        if titulo_lower.startswith(prefixo):
            return tipo
    return "outro"

def _segmentar_blocos(texto: str) -> list[BlocoDocumento]:
    linhas = texto.split("\n")
    blocos = []
    bloco_atual = None
    bloco_linhas = []
    bloco_inicio = 0
    for i, linha in enumerate(linhas):
        m = _RE_CABECALHO_BLOCO.match(linha.strip())
        if m:
            if bloco_atual:
                blocos.append(BlocoDocumento(tipo=_classificar_bloco(bloco_atual), titulo=bloco_atual, texto="\n".join(bloco_linhas), linha_inicio=bloco_inicio))
            bloco_atual = linha.strip()
            bloco_linhas = [linha]
            bloco_inicio = i
        elif bloco_atual:
            bloco_linhas.append(linha)
    if bloco_atual:
        blocos.append(BlocoDocumento(tipo=_classificar_bloco(bloco_atual), titulo=bloco_atual, texto="\n".join(bloco_linhas), linha_inicio=bloco_inicio))
    return blocos


# ====================================================================
# FUNÇÃO PRINCIPAL: PRÉ-PROCESSAMENTO DA CÂMARA
# ====================================================================

def preprocessar_camara(texto: str) -> DadosPreExtraidos:
    """Pré-processa texto da Câmara Municipal."""
    dados = DadosPreExtraidos()
    dados.texto_filtrado = texto  # Câmara não filtra férias

    dados.valores = _extrair_valores(texto)
    dados.percentuais = _extrair_unicos(_RE_PERCENTUAL, texto)
    dados.datas = _extrair_unicos(_RE_DATA, texto)
    dados.projetos_lei = _extrair_unicos(_RE_PL, texto)

    return dados


# ====================================================================
# FORMATAÇÃO DE METADADOS PARA INJEÇÃO NO PROMPT
# ====================================================================

def formatar_metadados_do(dados: DadosPreExtraidos) -> str:
    """Formata metadados pré-extraídos para injetar no prompt do LLM."""
    partes = []

    if dados.ferias_count > 0:
        partes.append(
            f"[PRÉ-PROCESSADO] {dados.ferias_resumo} "
            f"Use esta contagem no resumo_ferias."
        )

    if dados.valores:
        top = dados.valores[:20]
        partes.append(
            f"[PRÉ-EXTRAÍDO] Valores monetários encontrados (top {len(top)}): "
            + ", ".join(top)
        )

    if dados.inexigibilidades:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Inexigibilidades: {', '.join(dados.inexigibilidades)}"
        )

    if dados.dispensas:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Dispensas de licitação: {', '.join(dados.dispensas)}"
        )

    if dados.contratos:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Contratos mencionados: {', '.join(dados.contratos[:15])}"
        )

    if dados.decretos:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Decretos: {', '.join(dados.decretos[:15])}"
        )

    if dados.portarias:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Portarias: {', '.join(dados.portarias[:15])}"
        )

    if dados.aditivos:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Aditivos: {', '.join(dados.aditivos)}"
        )

    if dados.pregoes:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Pregões: {', '.join(dados.pregoes[:10])}"
        )

    if dados.processos_sei:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Processos SEI: {', '.join(dados.processos_sei[:10])}"
        )

    if dados.nomeacoes:
        linhas = [f"  - {nome} → {cargo}" for nome, cargo in dados.nomeacoes[:15]]
        partes.append(
            f"[PRÉ-EXTRAÍDO] Nomeações ({len(dados.nomeacoes)}):\n" + "\n".join(linhas)
        )

    if dados.exoneracoes:
        linhas = [f"  - {nome} ← {cargo}" for nome, cargo in dados.exoneracoes[:15]]
        partes.append(
            f"[PRÉ-EXTRAÍDO] Exonerações ({len(dados.exoneracoes)}):\n" + "\n".join(linhas)
        )

    # Alertas determinísticos
    if dados.alertas_auto:
        linhas_alerta = []
        for al in dados.alertas_auto:
            extra = ""
            if al.dados.get("valor"):
                extra = f" ({al.dados['valor']})"
            elif al.dados.get("referencia"):
                extra = f" (ref: {al.dados['referencia']})"
            linhas_alerta.append(f"  ⚠ [{al.nivel.upper()}] {al.regra}{extra}")
        partes.append(
            "[ALERTAS DETERMINÍSTICOS — regras disparadas automaticamente]\n"
            + "\n".join(linhas_alerta)
            + "\nINCLUA estes alertas no campo 'alertas' do JSON de saída."
        )

    # Itens Tier 1 extraídos
    if dados.itens_extraidos:
        n_ok = sum(1 for i in dados.itens_extraidos if not i.precisa_llm)
        n_llm = sum(1 for i in dados.itens_extraidos if i.precisa_llm)
        partes.append(
            f"[TIER 1] {len(dados.itens_extraidos)} itens extraídos por regex "
            f"({n_ok} completos, {n_llm} precisam de resumo/interpretação LLM)"
        )
        linhas_t1 = []
        for i, item in enumerate(dados.itens_extraidos):
            if not item.precisa_llm:
                val = item.campos.get("valor", "")
                val_str = f" — {val}" if val else ""
                linhas_t1.append(
                    f"  [{item.relevancia.upper()}] {item.categoria}: {item.titulo[:100]}{val_str}"
                )
        if linhas_t1:
            partes.append(
                "[ITENS JÁ EXTRAÍDOS (Tier 1 — NÃO re-extraia, apenas gere resumo se necessário)]\n"
                + "\n".join(linhas_t1[:30])
            )

    # Resumo de blocos segmentados
    if dados.blocos:
        tipos_count = {}
        for b in dados.blocos:
            tipos_count[b.tipo] = tipos_count.get(b.tipo, 0) + 1
        resumo_blocos = ", ".join(f"{t}: {n}" for t, n in sorted(tipos_count.items()))
        partes.append(f"[SEGMENTAÇÃO] {len(dados.blocos)} blocos identificados — {resumo_blocos}")

    if not partes:
        return ""

    return (
        "\n\n## METADADOS PRÉ-EXTRAÍDOS (regex — use como referência, não como fonte única)\n"
        + "\n".join(partes)
    )


def formatar_metadados_camara(dados: DadosPreExtraidos) -> str:
    """Formata metadados pré-extraídos para injetar no prompt da Câmara."""
    partes = []

    if dados.valores:
        partes.append(
            f"[PRÉ-EXTRAÍDO] Valores monetários: {', '.join(dados.valores[:10])}"
        )

    if dados.projetos_lei:
        partes.append(
            f"[PRÉ-EXTRAÍDO] PLs mencionados: {', '.join(dados.projetos_lei[:15])}"
        )

    if not partes:
        return ""

    return (
        "\n\n## METADADOS PRÉ-EXTRAÍDOS (regex — use como referência)\n"
        + "\n".join(partes)
    )
