"""
Licitações & Contratos — Scraper de editais de licitação.

Coleta metadados e documentos de portais de licitação municipais.
Implementação inicial: Ilhabela/SP (portal próprio).
Interface genérica para expansão multi-municipal.

Uso:
    from licitacoes_scraper import LicitacoesScraper
    scraper = LicitacoesScraper(base_url, callback=emit)
    editais = scraper.listar(dias=30)
    scraper.baixar_edital(edital, offline=True)
"""
import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from config import DATA_DIR, REQUEST_TIMEOUT, USER_AGENT

logger = logging.getLogger(__name__)

LICITACOES_DIR = DATA_DIR / "licitacoes"
LICITACOES_DIR.mkdir(parents=True, exist_ok=True)
INDEX_PATH = LICITACOES_DIR / "index.json"
REGRAS_APRENDIDAS_PATH = LICITACOES_DIR / "regras_aprendidas.json"


# ======================================================================
# REGRAS APRENDIDAS (feedback humano)
# ======================================================================

def _carregar_regras_aprendidas() -> dict:
    """Carrega regras aprendidas por correção humana."""
    if REGRAS_APRENDIDAS_PATH.exists():
        try:
            return json.loads(REGRAS_APRENDIDAS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"keywords": [], "contextos": []}


def _aplicar_regras_aprendidas(texto: str) -> dict:
    """
    Aplica regras de keyword aprendidas ao texto.
    Retorna dict com campos que devem sobrescrever a classificação automática.
    Ex: {"setor": "cultura_turismo"} ou {"tipo_objeto": "SERVICO", "subtipo_objeto": "cache_artistico"}
    """
    regras = _carregar_regras_aprendidas()
    resultado = {}
    texto_lower = texto.lower()
    for regra in regras.get("keywords", []):
        kw = regra.get("keyword", "").lower()
        if kw and kw in texto_lower:
            resultado[regra["campo"]] = regra["valor"]
    return resultado


# ======================================================================
# CLASSIFICAÇÃO: NATUREZA → SUBTIPO → SETOR
# ======================================================================

# Passo 1: detectar NATUREZA da contratação (o que está sendo feito)
# Ordem importa — mais específico primeiro
_NATUREZA_RULES = [
    # Alienação/Leilão (antes de tudo)
    ("ALIENACAO", ["alienação", "alienacao", "leilão", "leilao"]),
    # Credenciamento/Chamamento
    ("CREDENCIAMENTO", ["credenciamento", "chamamento público", "chamamento publico"]),
    # Locação (frases compostas — antes de aquisição/serviço)
    ("LOCACAO", ["locação", "locacao", "aluguel de"]),
    # Obra (palavras inequívocas de obra/engenharia)
    ("OBRA", [
        "obra", "pavimenta", "asfalto", "recapeamento",
        "constru", "edifica", "amplia", "reforma",
        "revitaliza", "restaura", "drenagem", "bueiro",
        "galeria", "saneamento", "esgoto", "ilumina",
        "luminaria", "poste", "terraplanagem", "demolição",
        "demolicao", "impermeabiliza",
    ]),
    # Aquisição (frases que indicam compra de bens)
    ("AQUISICAO", [
        "aquisição", "aquisicao", "compra de", "fornecimento de",
    ]),
    # Serviço (o que sobra — prestação, contratação de serviço)
    ("SERVICO", [
        "prestação de serviço", "prestacao de servico",
        "contratação de serviço", "contratacao de servico",
        "contratação de empresa", "contratacao de empresa",
        "serviços de", "servicos de",
        "manuten", "conserva", "reparo",
        "consultoria", "assessoria", "auditoria",
        "limpeza", "coleta", "varrição", "varricao",
        "vigilância", "vigilancia", "segurança", "seguranca",
        "transporte", "frete", "logística", "logistica",
        "capacitação", "capacitacao", "treinamento",
    ]),
]

# Passo 2: detectar SUBTIPO do objeto (o que exatamente)
_SUBTIPO_RULES = {
    "OBRA": [
        ("pavimentacao", ["pavimenta", "asfalto", "recapeamento"]),
        ("reforma", ["reforma", "revitaliza", "restaura"]),
        ("construcao", ["constru", "edifica", "amplia"]),
        ("drenagem", ["drenagem", "bueiro", "galeria"]),
        ("iluminacao", ["ilumina", "luminaria", "poste"]),
        ("saneamento", ["saneamento", "esgoto", "rede de água", "rede de agua"]),
    ],
    "AQUISICAO": [
        ("medicamento", ["medicamento", "insumo", "farmac", "hemodiálise", "hemodialise"]),
        ("equipamento", ["equipamento", "mobiliário", "mobiliario", "máquina", "maquina", "aparelho"]),
        ("veiculo", ["veículo", "veiculo", "automóvel", "automovel", "caminhão", "caminhao"]),
        ("uniforme", ["uniforme", "vestimenta", "fardamento"]),
        ("material", ["material", "didático", "didatico"]),
        ("alimento", ["alimenta", "merenda", "refeição", "refeicao", "gás", "gas de cozinha"]),
    ],
    "SERVICO": [
        ("manutencao", ["manuten", "conserva", "reparo"]),
        ("consultoria", ["consultoria", "assessoria", "auditoria"]),
        ("limpeza", ["limpeza", "coleta", "resíduo", "residuo", "varrição", "varricao", "capina", "roçada", "rocada"]),
        ("vigilancia", ["vigilância", "vigilancia", "segurança", "seguranca", "monitoramento"]),
        ("transporte", ["transporte", "frete", "logística", "logistica"]),
        ("alimentacao", ["alimenta", "merenda", "refeição", "refeicao"]),
        ("tecnologia", ["tecnologia", "informática", "informatica", "software", "sistema"]),
    ],
    "LOCACAO": [
        ("veiculo", ["veículo", "veiculo"]),
        ("imovel", ["imóvel", "imovel", "sala", "galpão", "galpao"]),
        ("equipamento", ["equip", "máquina", "maquina"]),
    ],
}

# Passo 3: detectar SETOR (área temática — independente da natureza)
_SETOR_RULES = [
    ("saude", [
        "saúde", "saude", "médic", "medic", "hospitalar",
        "odontológic", "odontologic", "hemodiálise", "hemodialise",
        "farmac", "medicamento", "insumo hospitalar", "UBS",
        "pronto-socorro", "pronto socorro", "UPA", "hospital",
    ]),
    ("educacao", [
        "educação", "educacao", "escolar", "didático", "didatico",
        "pedagógic", "pedagogic", "ensino", "creche", "escola",
    ]),
    ("meio_ambiente", [
        "meio ambiente", "ambiental", "sustentab", "resíduo", "residuo",
    ]),
    ("infraestrutura", [
        "infraestrutura", "saneamento", "drenagem", "pavimenta",
        "ilumina", "esgoto", "obra",
    ]),
    ("administracao", [
        "administra", "gestão", "gestao", "gabinete",
    ]),
    ("assistencia_social", [
        "assistência social", "assistencia social", "CRAS", "CREAS",
        "social", "vulnerab",
    ]),
    ("cultura_turismo", [
        "cultura", "turismo", "esporte", "lazer", "evento",
    ]),
    ("seguranca", [
        "guarda municipal", "defesa civil", "vigilância", "vigilancia",
    ]),
]


def classificar_objeto(texto: str) -> tuple[str, str]:
    """Classifica natureza e subtipo do objeto. Regras humanas têm prioridade."""
    texto_lower = texto.lower()

    # 0. Regras aprendidas (humano > automático)
    aprendidas = _aplicar_regras_aprendidas(texto)
    natureza_aprendida = aprendidas.get("tipo_objeto")
    subtipo_aprendido = aprendidas.get("subtipo_objeto")

    # 1. Natureza
    natureza = natureza_aprendida or "OUTRO"
    if not natureza_aprendida:
        for nat, keywords in _NATUREZA_RULES:
            for kw in keywords:
                if kw in texto_lower:
                    natureza = nat
                    break
            if natureza != "OUTRO":
                break

        # Fallback
        if natureza == "OUTRO":
            if "registro de preços" in texto_lower or "registro de precos" in texto_lower:
                natureza = "AQUISICAO"
            elif "pregão" in texto_lower or "pregao" in texto_lower:
                natureza = "AQUISICAO"
            elif "concorrência" in texto_lower or "concorrencia" in texto_lower:
                natureza = "OBRA"

    # 2. Subtipo
    subtipo = subtipo_aprendido or "geral"
    if not subtipo_aprendido:
        regras_subtipo = _SUBTIPO_RULES.get(natureza, [])
        for sub, keywords in regras_subtipo:
            for kw in keywords:
                if kw in texto_lower:
                    subtipo = sub
                    break
            if subtipo != "geral":
                break

    return natureza, subtipo


def classificar_setor(texto: str) -> str:
    """Classifica o setor/área temática do objeto. Regras humanas têm prioridade."""
    # Regras aprendidas primeiro
    aprendidas = _aplicar_regras_aprendidas(texto)
    if "setor" in aprendidas:
        return aprendidas["setor"]

    texto_lower = texto.lower()
    for setor, keywords in _SETOR_RULES:
        for kw in keywords:
            if kw in texto_lower:
                return setor
    return ""


# Abreviações de modalidade
_MODALIDADE_ABREV = {
    "pregão eletrônico": "PE",
    "pregao eletronico": "PE",
    "pregão presencial": "PP",
    "pregao presencial": "PP",
    "concorrência eletrônica": "CE",
    "concorrencia eletronica": "CE",
    "concorrência": "CC",
    "concorrencia": "CC",
    "tomada de preço": "TP",
    "tomada de preco": "TP",
    "carta convite": "CV",
    "chamamento público": "CH",
    "chamamento publico": "CH",
    "credenciamento": "CR",
    "leilão": "LE",
    "leilao": "LE",
    "dispensa": "DL",
    "inexigibilidade": "IN",
}


def abreviar_modalidade(modalidade: str) -> str:
    """Abrevia nome da modalidade."""
    m_lower = modalidade.lower().strip()
    for chave, abrev in _MODALIDADE_ABREV.items():
        if chave in m_lower:
            return abrev
    return modalidade[:3].upper()


# ======================================================================
# INTERFACE GENÉRICA
# ======================================================================

class LicitacoesScraper:
    """Scraper de editais de licitação — interface genérica."""

    def __init__(self, base_url: str, callback=None):
        self.base_url = base_url.rstrip("/")
        self.callback = callback
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def emit(self, msg, level="info"):
        if self.callback:
            self.callback(msg, level)
        logger.info(msg)

    def listar(self, data_inicio: str = "", data_fim: str = "", max_paginas: int = 10) -> list[dict]:
        """Lista editais. data_inicio/data_fim no formato YYYY-MM-DD."""
        raise NotImplementedError

    def detalhar(self, edital: dict) -> dict:
        """Acessa página do edital e extrai documentos/metadados completos."""
        raise NotImplementedError

    def baixar_edital(self, edital: dict, offline: bool = False) -> dict:
        """Baixa o PDF principal do edital. Se offline=True, baixa todos."""
        raise NotImplementedError

    def salvar_index(self, editais: list[dict]):
        """Salva índice local."""
        dados = {
            "atualizado_em": datetime.now().isoformat(),
            "total": len(editais),
            "editais": editais,
        }
        INDEX_PATH.write_text(
            json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def carregar_index(self) -> list[dict]:
        """Carrega índice local."""
        if INDEX_PATH.exists():
            try:
                dados = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
                return dados.get("editais", [])
            except Exception:
                pass
        return []


# ======================================================================
# IMPLEMENTAÇÃO ILHABELA
# ======================================================================

class IlhabelaLicitacoes(LicitacoesScraper):
    """Scraper para o portal de licitações de Ilhabela."""

    DETALHE_URL = "/portal/editais/0/1"
    DOWNLOAD_URL = "/portal/download"

    # Tipos de edital no portal (URL /portal/editais/{tipo})
    TIPOS_EDITAL = {
        "1": "Licitação",
        "4": "Compra Direta",
        "5": "Chamamento Público",
    }

    SITUACOES = {
        "0": "Todas",
        "1": "Aberto",
        "2": "Suspenso",
        "3": "Anulado",
        "4": "Revogado",
        "5": "Em Julgamento",
        "6": "Concluído",
        "7": "Homologado",
        "8": "Deserto",
        "9": "Fracassado",
    }

    def listar(self, data_inicio: str = "", data_fim: str = "", max_paginas: int = 50) -> list[dict]:
        """Lista editais do portal de Ilhabela com paginação completa."""
        editais = []
        ids_vistos = set()

        for tipo_id, tipo_nome in self.TIPOS_EDITAL.items():
            self.emit(f">> {tipo_nome}...")
            novos_tipo = 0

            for pag in range(1, max_paginas + 1):
                url = f"{self.base_url}/portal/editais/{pag}/{tipo_id}/0/0/0/0/0/0/0/data-realizacao-decrescente/0"

                try:
                    r = self.session.get(url, timeout=REQUEST_TIMEOUT)
                    r.raise_for_status()
                except Exception as e:
                    self.emit(f">> Erro pagina {pag} de {tipo_nome}: {e}", "error")
                    break

                soup = BeautifulSoup(r.text, "lxml")
                blocos = soup.find_all("div", class_="ed_edital")
                if not blocos:
                    blocos = soup.find_all("a", href=re.compile(r"/portal/editais/0/\d+/\d+"))

                if not blocos:
                    break  # Sem mais resultados

                for bloco in blocos:
                    ed = self._parse_edital_listagem(bloco)
                    if ed and ed["id"] not in ids_vistos:
                        ed["tipo_edital"] = tipo_nome
                        editais.append(ed)
                        ids_vistos.add(ed["id"])
                        novos_tipo += 1

                # Detecta total de páginas no input de paginação
                campo_pag = soup.find("input", id="campoPaginacao")
                total_pags = int(campo_pag.get("data-total-paginas", "1")) if campo_pag else 1
                if pag >= total_pags:
                    break

                if pag % 5 == 0:
                    self.emit(f">> {tipo_nome}: pagina {pag}/{total_pags} ({novos_tipo} editais)")
                time.sleep(1)

            self.emit(f">> {tipo_nome}: {novos_tipo} editais")
            time.sleep(1)

        # Filtro local por período
        antes = len(editais)
        if data_inicio:
            editais = [e for e in editais if e.get("data_publicacao", "9999") >= data_inicio]
        if data_fim:
            editais = [e for e in editais if e.get("data_publicacao", "0000") <= data_fim]
        if len(editais) < antes:
            self.emit(f">> Filtro de periodo: {antes} -> {len(editais)}")

        self.emit(f">> Total: {len(editais)} editais encontrados", "ok")
        return editais

    def _parse_edital_listagem(self, bloco) -> dict | None:
        """Extrai metadados de um bloco de edital na listagem."""
        # Busca link
        link = bloco if bloco.name == "a" else bloco.find("a", href=True)
        if not link:
            return None

        href = link.get("href", "")
        # Aceita /portal/editais/0/{tipo}/{id}/ — tipo 1=licitação, 4=compra direta, 5=chamamento
        m = re.search(r"/portal/editais/0/(\d+)/(\d+)", href)
        if not m:
            return None
        edital_id = m.group(2)

        # Título — geralmente "Modalidade NNN/AAAA" + descrição concatenada
        raw_text = link.get_text("\n", strip=True)
        first_line = raw_text.split("\n")[0] if raw_text else ""
        # Separa: "Pregão Eletrônico 018/2026Registro de preços..."
        m_titulo = re.match(r"(.+?\d{1,4}/\d{4})(.*)", first_line)
        if m_titulo:
            titulo = m_titulo.group(1).strip()
            descricao = m_titulo.group(2).strip().rstrip(".")
        else:
            titulo = first_line[:80]
            descricao = ""
        # Pega descrição de linhas seguintes se a primeira não teve
        if not descricao:
            linhas = raw_text.split("\n")
            for ln in linhas[1:]:
                if not any(k in ln for k in ["Licitação:", "Edital:", "Processo:", "Postagem:", "Realização:", "Modalidade:", "Situação:"]):
                    descricao = ln.strip()
                    break

        # Metadados dos spans
        texto_completo = link.get_text("\n", strip=True)
        meta = {}

        # Nº Licitação
        m_lic = re.search(r"Licita[çc][ãa]o[:\s]*(\S+)", texto_completo)
        if m_lic:
            meta["num_licitacao"] = m_lic.group(1)

        # Nº Edital
        m_ed = re.search(r"Edital[:\s]*(\S+)", texto_completo)
        if m_ed:
            meta["num_edital"] = m_ed.group(1)

        # Nº Processo
        m_proc = re.search(r"Processo[:\s]*(\S+)", texto_completo)
        if m_proc:
            meta["num_processo"] = m_proc.group(1)

        # Postagem
        m_data = re.search(r"Postagem[:\s]*([\d/]+)", texto_completo)
        data_pub = ""
        if m_data:
            data_pub = m_data.group(1)
            # Converte DD/MM/YYYY para YYYY-MM-DD
            try:
                dt = datetime.strptime(data_pub, "%d/%m/%Y")
                data_pub = dt.strftime("%Y-%m-%d")
            except ValueError:
                pass

        # Realização
        m_real = re.search(r"Realiza[çc][ãa]o[:\s]*([\d/]+)", texto_completo)
        data_real = m_real.group(1) if m_real else ""

        # Modalidade
        m_mod = re.search(r"Modalidade[:\s]*(.+?)(?:\n|Situa)", texto_completo)
        modalidade = m_mod.group(1).strip() if m_mod else ""

        # Situação
        m_sit = re.search(r"Situa[çc][ãa]o[:\s]*(.+?)(?:\n|$)", texto_completo)
        situacao = m_sit.group(1).strip() if m_sit else ""

        url_completa = urljoin(self.base_url, href)

        # Classificação natureza/subtipo/setor
        texto_classif = f"{titulo} {descricao}"
        tipo_obj, subtipo_obj = classificar_objeto(texto_classif)
        setor = classificar_setor(texto_classif)
        mod_abrev = abreviar_modalidade(modalidade)

        return {
            "id": edital_id,
            "titulo": titulo,
            "descricao": descricao,
            "modalidade": modalidade,
            "modalidade_abrev": mod_abrev,
            "situacao": situacao,
            "tipo_objeto": tipo_obj,
            "subtipo_objeto": subtipo_obj,
            "setor": setor,
            "data_publicacao": data_pub,
            "data_realizacao": data_real,
            "url": url_completa,
            **meta,
        }

    def detalhar(self, edital: dict) -> dict:
        """Acessa página do edital e extrai documentos e metadados completos."""
        url = edital.get("url", "")
        if not url:
            url = f"{self.base_url}{self.DETALHE_URL}/{edital['id']}/"

        try:
            r = self.session.get(url, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()
        except Exception as e:
            self.emit(f">> Erro ao acessar edital {edital.get('id','?')}: {e}", "error")
            return edital

        soup = BeautifulSoup(r.text, "lxml")
        texto = soup.get_text("\n", strip=True)

        # Extrai documentos/anexos
        documentos = []
        vistos_href = set()
        for link in soup.find_all("a", href=re.compile(r"/portal/download/")):
            href = link.get("href", "")
            if href in vistos_href:
                continue
            vistos_href.add(href)

            # Busca contexto no container pai
            container = link.parent
            while container and container.name not in ("div", "tr", "li", "td"):
                container = container.parent
            ctx_text = container.get_text(" ", strip=True) if container else ""

            # Nome do documento
            link_text = link.get_text(strip=True)
            # Limpa textos concatenados — pega a parte relevante
            nome_doc = link_text
            if "Baixar" in nome_doc:
                nome_doc = nome_doc.split("Baixar")[0].strip()
            if "PDF" in nome_doc:
                parts = nome_doc.split("PDF")
                nome_doc = parts[0].strip()
            # Remove datas no início
            nome_doc = re.sub(r"^\d{2}/\d{2}/\d{4}\s*\d{2}h\d{2}\s*", "", nome_doc).strip()

            if not nome_doc or nome_doc.startswith("Download") or len(nome_doc) < 3:
                # Tenta extrair nome do contexto
                m_nome = re.search(r"(EDITAL|ATA|COMUNICADO|CONTRATO|RESULTADO|TERMO|ANEXO)[^<\n]*", ctx_text, re.I)
                nome_doc = m_nome.group(0).strip()[:80] if m_nome else f"Documento"

            # Tamanho
            m_size = re.search(r"([\d,.]+\s*(?:KB|MB|GB))", ctx_text)
            tamanho = m_size.group(1) if m_size else ""

            # Data do documento
            m_date = re.search(r"(\d{2}/\d{2}/\d{4})", ctx_text)
            data_doc = m_date.group(1) if m_date else ""

            # Tipo
            nome_lower = (nome_doc + " " + ctx_text).lower()
            if "edital" in nome_lower:
                tipo = "edital"
            elif "ata" in nome_lower:
                tipo = "ata"
            elif "comunicado" in nome_lower or "retifica" in nome_lower:
                tipo = "comunicado"
            elif "contrato" in nome_lower or "termo aditivo" in nome_lower:
                tipo = "contrato"
            elif "resultado" in nome_lower or "homologa" in nome_lower:
                tipo = "resultado"
            else:
                tipo = "anexo"

            documentos.append({
                "nome": nome_doc[:100],
                "tipo": tipo,
                "url": urljoin(self.base_url, href),
                "tamanho": tamanho,
                "data": data_doc,
            })

        edital["documentos"] = documentos

        # TODAS as secretarias
        secretarias = []
        for m_sec in re.finditer(
            r"Secretaria\s+Municipal\s+(?:de\s+|d[aeo]\s+)?([A-ZÀ-Ú][^\n(]{3,60})",
            texto,
        ):
            nome = m_sec.group(1).strip().rstrip(" -–")
            if nome and nome not in secretarias:
                secretarias.append(nome)
        if secretarias:
            edital["secretarias"] = secretarias
            edital["secretaria"] = ", ".join(secretarias)

        # Objeto completo
        if not edital.get("descricao"):
            m_obj = re.search(r"Objeto[:\s]+(.+?)(?:\n\n|Nº|Modalidade)", texto, re.DOTALL)
            if m_obj:
                edital["descricao"] = m_obj.group(1).strip()

        # Amparo legal
        m_amparo = re.search(r"Amparo\s+Legal[:\s]+(.+?)(?:\n|$)", texto)
        if m_amparo:
            edital["amparo_legal"] = m_amparo.group(1).strip()[:100]

        # Contratos (extraídos via HTML estruturado — sem PDF)
        contratos = []
        area_contratos = soup.find("div", class_="ed_area_contratos")
        if area_contratos:
            for ct_div in area_contratos.find_all("div", class_="ed_contrato_edital"):
                ct = {}
                # Empresa
                emp_el = ct_div.find("div", class_="ed_nome_contratada")
                if emp_el:
                    ct["empresa"] = emp_el.get_text(strip=True)
                # Detalhes (Nº, Nº Processo, Valor, Situação, Vigência, etc.)
                for det in ct_div.find_all("div", class_="ed_detalhe_contrato"):
                    titulo_el = det.find("div", class_="ed_titulo_detalhe_contrato")
                    desc_el = det.find("div", class_="ed_descricao_detalhe_contrato")
                    if titulo_el and desc_el:
                        chave = titulo_el.get_text(strip=True).rstrip(":").strip()
                        valor_det = desc_el.get_text(strip=True)
                        chave_lower = chave.lower().replace("º", "o")
                        if "no" == chave_lower or chave_lower.startswith("no:"):
                            ct["numero"] = valor_det
                        elif "processo" in chave_lower:
                            ct["processo"] = valor_det
                        elif "valor" in chave_lower:
                            ct["valor"] = valor_det
                        elif "situa" in chave_lower:
                            ct["situacao"] = valor_det
                        elif "vig" in chave_lower and "inicio" in chave_lower:
                            ct["vigencia_inicio"] = valor_det
                        elif "vig" in chave_lower and "fim" in chave_lower:
                            ct["vigencia_fim"] = valor_det
                        elif "objeto" in chave_lower:
                            ct["objeto"] = valor_det
                # PDF do contrato
                dl = ct_div.find("a", href=re.compile(r"/portal/download/contratos/"))
                if dl:
                    ct["pdf_url"] = urljoin(self.base_url, dl.get("href", ""))
                # Aditivos do contrato
                aditivos = []
                for ad_div in ct_div.find_all("div", class_="ed_aditivo_contrato"):
                    ad = {}
                    for info in ad_div.find_all("div", class_="ed_info_atidivo"):
                        tit_el = info.find("div", class_="ed_titulo_info_aditivo")
                        desc_el = info.find("div", class_="ed_descricao_info_aditivo")
                        if tit_el and desc_el:
                            k = tit_el.get_text(strip=True).rstrip(":").strip()
                            v = desc_el.get_text(strip=True)
                            k_lower = k.lower()
                            if "tipo" in k_lower and "termo" in k_lower:
                                ad["tipo"] = v
                            elif "termo" in k_lower:
                                ad["numero"] = v
                            elif "ano" in k_lower:
                                ad["ano"] = v
                            elif "assinatura" in k_lower:
                                ad["data_assinatura"] = v
                            elif "adi" in k_lower and "valor" in k_lower:
                                ad["valor"] = v
                            elif "supres" in k_lower and "valor" in k_lower:
                                ad["valor_supressao"] = v
                            elif "justificativa" in k_lower:
                                ad["justificativa"] = v
                            elif "observa" in k_lower:
                                ad["observacoes"] = v
                    dl_ad = ad_div.find("a", href=re.compile(r"/portal/download/contratos-aditivos/"))
                    if dl_ad:
                        ad["pdf_url"] = urljoin(self.base_url, dl_ad.get("href", ""))
                    if ad:
                        aditivos.append(ad)
                if aditivos:
                    ct["aditivos"] = aditivos
                if ct.get("numero") or ct.get("empresa"):
                    contratos.append(ct)
        if contratos:
            edital["contratos"] = contratos
            # Valor contratado = soma de todos os contratos
            soma_contratos = 0
            soma_aditivos = 0
            for ct in contratos:
                v = ct.get("valor", "")
                m_v = re.search(r"[\d.,]+", v.replace(".", "").replace(",", ".")) if v else None
                if m_v:
                    try:
                        soma_contratos += float(v.replace("R$", "").replace(" ", "").replace(".", "").replace(",", "."))
                    except ValueError:
                        pass
                for ad in ct.get("aditivos", []):
                    v_ad = ad.get("valor", "")
                    if v_ad:
                        try:
                            soma_aditivos += float(v_ad.replace("R$", "").replace(" ", "").replace(".", "").replace(",", "."))
                        except ValueError:
                            pass
            edital["valor_contratado"] = f"R$ {soma_contratos:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if soma_contratos else ""
            if soma_aditivos:
                edital["valor_aditivos"] = f"R$ {soma_aditivos:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                edital["valor_total_contratos"] = f"R$ {(soma_contratos + soma_aditivos):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        # Movimentações (timeline — sem PDF)
        area_movs = soup.find("div", class_="ed_area_movimentacoes")
        if area_movs:
            movs = []
            for item in area_movs.find_all("div", class_="ed_item_timeline"):
                mov_texto = item.get_text(" ", strip=True)
                # Extrair data e descrição
                m_mov = re.match(r".*?(\d{2}\s+\w+\s+\d{4})\s+(\d{2}h\d{2})\s+(.*?)(?:\s+(?:Download|Link)\s+\d+)?$", mov_texto)
                if m_mov:
                    movs.append({
                        "data": m_mov.group(1),
                        "hora": m_mov.group(2),
                        "descricao": m_mov.group(3).strip().rstrip("."),
                    })
            if movs:
                edital["movimentacoes"] = movs

        # Itens/Resultados — link da lista de vencedores
        area_venc = soup.find("div", class_="ed_area_vencedores")
        if area_venc:
            dl_venc = area_venc.find("a", href=re.compile(r"/portal/download/"))
            if dl_venc:
                edital["itens_resultado_url"] = urljoin(self.base_url, dl_venc.get("href", ""))

        # Reclassifica natureza/subtipo/setor
        texto_classif = f"{edital.get('titulo','')} {edital.get('descricao','')}"
        tipo_obj, subtipo_obj = classificar_objeto(texto_classif)
        edital["tipo_objeto"] = tipo_obj
        edital["subtipo_objeto"] = subtipo_obj
        edital["setor"] = classificar_setor(texto_classif)

        return edital

    def obter_detalhes(self, edital: dict) -> dict:
        """Nível 2: baixa PDF do edital e extrai valor estimado via regex."""
        if edital.get("valor_estimado"):
            return edital

        doc_edital = next(
            (d for d in edital.get("documentos", []) if d["tipo"] == "edital"), None
        )
        if not doc_edital:
            return edital

        self.emit(f">> Extraindo valor de {edital.get('titulo','?')[:40]}...")

        try:
            r = self.session.get(doc_edital["url"], timeout=REQUEST_TIMEOUT)
            if b"<meta" in r.content[:200] and len(r.content) < 5000:
                m_redir = re.search(r'url=([^"\'>\s]+)', r.content.decode("utf-8", errors="ignore"))
                if m_redir:
                    r = self.session.get(urljoin(doc_edital["url"], m_redir.group(1)), timeout=REQUEST_TIMEOUT)

            if r.content[:4] != b"%PDF":
                return edital

            import io, pdfplumber
            with pdfplumber.open(io.BytesIO(r.content)) as pdf:
                texto_completo = ""
                for bloco_ini in range(0, min(len(pdf.pages), 50), 5):
                    texto_bloco = ""
                    for page in pdf.pages[bloco_ini:bloco_ini + 5]:
                        texto_bloco += (page.extract_text() or "") + "\n"
                    texto_completo += texto_bloco

                    # Busca valor estimado/total
                    if not edital.get("valor_estimado"):
                        for pat in [
                            r"TOTAL\s+ESTIMADO\s*R\$\s*([\d.,]+)",
                            r"VALOR\s+TOTAL\s+ESTIMADO[^\d]*R\$\s*([\d.,]+)",
                            r"TOTAL\s+D[OA]\s+LOTE\s*R\$\s*([\d.,]+)",
                            r"VALOR\s+GLOBAL[^\d]*R\$\s*([\d.,]+)",
                            r"VALOR\s+M[AÁ]XIMO[^\d]*R\$\s*([\d.,]+)",
                            r"PRE[CÇ]O\s+TOTAL[^\d]*R\$\s*([\d.,]+)",
                            r"VALOR\s+TOTAL[^\d]*R\$\s*([\d.,]+)",
                            r"(?:valor\s+(?:máximo|maximo|total|estimado|global|referência|referencia))[^\d]*R\$\s*([\d.,]+)",
                            # "TOTAL" sozinho ao final de tabela (Termo de Referência)
                            r"TOTAL\s+R\$\s*([\d.,]+)",
                            r"(?:^|\n)\s*TOTAL\s*[\d\s]*R\$\s*([\d.,]+)",
                        ]:
                            m = re.search(pat, texto_bloco, re.I)
                            if m:
                                edital["valor_estimado"] = f"R$ {m.group(1)}"
                                edital["valor_fonte"] = "pdf_edital"
                                self.emit(f">> Valor estimado: R$ {m.group(1)}")
                                break

                # Julgamento (critério) — busca frases específicas primeiro
                for pat_julg in [
                    r"(MENOR\s+PRE[ÇC]O\s+POR\s+(?:LOTE|ITEM|GRUPO))",
                    r"(MENOR\s+PRE[ÇC]O\s+GLOBAL)",
                    r"(MENOR\s+PRE[ÇC]O)",
                    r"(MAIOR\s+DESCONTO)",
                    r"(MELHOR\s+T[ÉE]CNICA)",
                    r"(T[ÉE]CNICA\s+E\s+PRE[ÇC]O)",
                    r"[Cc]rit[ée]rio\s+de\s+[Jj]ulgamento[:\s]+((?:menor|maior|melhor)[^.\n]{5,50})",
                ]:
                    m_julg = re.search(pat_julg, texto_completo, re.I)
                    if m_julg:
                        edital["julgamento"] = m_julg.group(1).strip().title()[:60]
                        break

                if edital.get("valor_estimado"):
                    return edital
        except Exception as e:
            logger.debug(f"Erro ao extrair valor do PDF: {e}")

        return edital

    def extrair_valor_llm(self, edital: dict) -> dict:
        """Fallback LLM: extrai valor estimado via Claude, lendo só seção relevante."""
        doc_edital = next(
            (d for d in edital.get("documentos", []) if d["tipo"] == "edital"), None
        )
        if not doc_edital:
            self.emit(">> Nenhum documento tipo 'edital' encontrado", "warn")
            return edital

        self.emit(f">> Extraindo valor via IA de {edital.get('titulo','?')[:40]}...")

        try:
            r = self.session.get(doc_edital["url"], timeout=REQUEST_TIMEOUT)
            if b"<meta" in r.content[:200] and len(r.content) < 5000:
                m_redir = re.search(r'url=([^"\'>\s]+)', r.content.decode("utf-8", errors="ignore"))
                if m_redir:
                    r = self.session.get(urljoin(doc_edital["url"], m_redir.group(1)), timeout=REQUEST_TIMEOUT)

            if r.content[:4] != b"%PDF":
                self.emit(">> Documento não é PDF", "warn")
                return edital

            import io, pdfplumber
            with pdfplumber.open(io.BytesIO(r.content)) as pdf:
                # Estratégia: coletar páginas que contêm valores monetários (R$)
                # Essas são as páginas com tabelas de preço/planilha orçamentária
                paginas_com_valor = []
                for i, page in enumerate(pdf.pages[:50]):
                    txt = page.extract_text() or ""
                    # Página tem R$ com número = provável tabela de preço
                    if re.search(r"R\$\s*[\d.,]+", txt):
                        paginas_com_valor.append((i, txt))

                texto_relevante = ""
                if paginas_com_valor:
                    # Prioriza páginas com "TOTAL" + R$
                    com_total = [(i, t) for i, t in paginas_com_valor
                                 if re.search(r"TOTAL.*R\$|R\$.*TOTAL", t, re.I)]
                    fontes = com_total if com_total else paginas_com_valor
                    for _, txt in fontes:
                        texto_relevante += txt + "\n"
                        if len(texto_relevante) > 5000:
                            break

                # Fallback: primeiras 3 páginas
                if not texto_relevante:
                    for page in pdf.pages[:3]:
                        texto_relevante += (page.extract_text() or "") + "\n"

            if not texto_relevante.strip():
                self.emit(">> Texto vazio no PDF", "warn")
                return edital

            # Chamada ao Claude — prompt cirúrgico
            from anthropic import Anthropic
            from config import CLAUDE_MODEL
            import os as _os

            client = Anthropic(api_key=_os.getenv("ANTHROPIC_API_KEY"))
            resp = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=300,
                messages=[{
                    "role": "user",
                    "content": f"""Extraia os valores monetários deste trecho de edital de licitação.

Retorne APENAS um JSON com estes campos (omita se não encontrado):
- "valor_estimado": valor total estimado/referência (ex: "R$ 1.234.567,89")
- "valor_maximo": valor máximo aceitável, se diferente do estimado
- "num_itens": quantidade de itens/lotes
- "julgamento": critério de julgamento (ex: "Menor Preço Por Item")

TRECHO:
{texto_relevante[:5000]}"""
                }],
            )

            # Parse resposta
            resp_text = resp.content[0].text.strip()
            tokens_in = resp.usage.input_tokens
            tokens_out = resp.usage.output_tokens
            self.emit(f">> Tokens: {tokens_in} in + {tokens_out} out")

            # Extrai JSON da resposta
            m_json = re.search(r'\{[^{}]*\}', resp_text, re.DOTALL)
            if m_json:
                dados_llm = json.loads(m_json.group(0))
                if dados_llm.get("valor_estimado"):
                    edital["valor_estimado"] = dados_llm["valor_estimado"]
                    edital["valor_fonte"] = "llm"
                    edital["valor_llm"] = True
                    self.emit(f">> IA encontrou: {dados_llm['valor_estimado']}", "ok")
                else:
                    self.emit(f">> IA retornou JSON sem valor: {resp_text[:150]}", "warn")
                if dados_llm.get("julgamento") and not edital.get("julgamento"):
                    edital["julgamento"] = dados_llm["julgamento"]
                if dados_llm.get("num_itens"):
                    edital["num_itens_llm"] = dados_llm["num_itens"]
            else:
                self.emit(f">> IA não retornou JSON: {resp_text[:150]}", "warn")

        except Exception as e:
            self.emit(f">> Erro na extração via IA: {e}", "error")
            logger.debug(f"Erro LLM licitações: {e}")

        return edital

    def baixar_edital(self, edital: dict, offline: bool = False) -> dict:
        """Baixa documento(s) do edital para pasta local."""
        eid = edital.get("id", "unknown")
        num = edital.get("num_licitacao", edital.get("num_edital", eid))
        # Slug da pasta: PE-001-2026 ou similar
        slug = re.sub(r"[^\w\-]", "_", f"{edital.get('modalidade','')[:3]}_{num}").strip("_")
        if not slug:
            slug = f"edital_{eid}"

        pasta = LICITACOES_DIR / slug
        pasta.mkdir(parents=True, exist_ok=True)

        # Salva metadados
        meta_path = pasta / "meta.json"
        meta_path.write_text(
            json.dumps(edital, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        docs = edital.get("documentos", [])
        if not docs:
            return edital

        # Se offline=True, baixa todos. Senão, só o edital principal.
        if offline:
            para_baixar = docs
        else:
            # Prioridade: edital > resultado > comunicado > ata > anexo
            principal = next((d for d in docs if d["tipo"] == "edital"), None)
            if not principal:
                principal = docs[0]
            para_baixar = [principal]

        baixados = []
        for doc in para_baixar:
            nome_arquivo = re.sub(r"[^\w\-. ]", "_", doc["nome"])[:80]
            if not nome_arquivo.lower().endswith(".pdf"):
                nome_arquivo += ".pdf"
            dest = pasta / nome_arquivo

            if dest.exists() and dest.stat().st_size > 500:
                baixados.append(str(dest))
                continue

            try:
                r = self.session.get(doc["url"], timeout=REQUEST_TIMEOUT, stream=True)
                r.raise_for_status()

                # Segue redirects para meta-refresh
                if b"<html" in r.content[:200] and len(r.content) < 5000:
                    m_redir = re.search(r'url=([^"\']+\.pdf)', r.content.decode("utf-8", errors="ignore"))
                    if m_redir:
                        r = self.session.get(urljoin(doc["url"], m_redir.group(1)), timeout=REQUEST_TIMEOUT)

                if r.content[:4] == b"%PDF" or len(r.content) > 5000:
                    dest.write_bytes(r.content)
                    baixados.append(str(dest))
                    self.emit(f">> Baixado: {nome_arquivo}")
                time.sleep(0.5)
            except Exception as e:
                self.emit(f">> Erro download {nome_arquivo}: {e}", "warn")

        edital["_arquivos_locais"] = baixados
        edital["_pasta"] = str(pasta)

        # Atualiza meta.json com paths
        meta_path.write_text(
            json.dumps(edital, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        return edital


# ======================================================================
# FACTORY
# ======================================================================

def criar_scraper_licitacoes(base_url: str = None, callback=None) -> LicitacoesScraper:
    """Cria scraper de licitações para a cidade ativa."""
    if not base_url:
        from cidade_ctx import get_ctx
        ctx = get_ctx()
        base_url = ctx.base_url

    # Por enquanto, usa implementação Ilhabela para todos
    # TODO: detectar plataforma (BLL, ComprasGov, etc)
    return IlhabelaLicitacoes(base_url, callback=callback)


# ======================================================================
# CLI
# ======================================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    scraper = criar_scraper_licitacoes()
    editais = scraper.listar(dias=10)

    for ed in editais[:5]:
        print(f"  [{ed.get('situacao','')}] {ed.get('modalidade','')} — {ed['titulo'][:60]}")
        ed = scraper.detalhar(ed)
        print(f"    Docs: {len(ed.get('documentos',[]))}")

    scraper.salvar_index(editais)
    print(f"\n{len(editais)} editais salvos em {INDEX_PATH}")
