"""
Comunicador — módulo de comunicação pública do P.O.V.O.
Gera rascunhos de carrossel Instagram e texto WhatsApp
a partir dos dados do Diário Oficial e Licitações.

O conteúdo gerado é RASCUNHO — requer aprovação humana antes de publicação.
"""
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import anthropic

from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, DATA_DIR
from cidade_ctx import get_ctx

logger = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════════════════════
# CAMINHOS
# ══════════════════════════════════════════════════════════════════════════════

PESOS_PATH = DATA_DIR / "comunicador_pesos.json"
RASCUNHOS_PATH = DATA_DIR / "comunicador_rascunhos.json"
DO_INDEX_PATH = DATA_DIR / "do_index.json"
LICIT_INDEX_PATH = DATA_DIR / "licitacoes" / "index.json"

# ══════════════════════════════════════════════════════════════════════════════
# CAMADA ÉTICA — COMUNICAÇÃO PÚBLICA
# ══════════════════════════════════════════════════════════════════════════════

CAMADA_ETICA_COMUNICADOR = """
## CÓDIGO ÉTICO — COMUNICAÇÃO PÚBLICA (OBRIGATÓRIO)

Você é uma ferramenta de ORGANIZAÇÃO e DESTAQUE de informação pública.
O conteúdo que você gera será publicado em redes sociais para o público geral.
Isso exige RIGOR EXTRA em neutralidade e precisão.

=== REGRAS BASE (herdadas) ===

VOCÊ PODE E DEVE:
- Descrever fatos com precisão
- Quantificar: valores, frequências, recorrências
- Registrar contexto temporal ("3º aditivo neste contrato desde 2024")
- Destacar itens relevantes com dados concretos

VOCÊ NÃO PODE:
- Afirmar que algo é irregular, ilegal ou suspeito
- Sugerir corrupção, fraude, superfaturamento ou desvio
- Usar linguagem acusatória ou sensacionalista
- Emitir conclusão jurídica ou parecer
- Imputar intenção a agentes públicos

PALAVRAS PROIBIDAS (NUNCA use):
irregular, ilegal, suspeito, fraude, indevido, superfaturado, escândalo,
esquema, manobra, desvio, corrupção, ilícito, abuso, conluio, favorecimento

LINGUAGEM PREFERIDA:
identificado, observado, registrado, formaliza, prevê, reajusta, prorroga,
convoca, item relevante, ponto de atenção, mudança observada

=== REGRAS ADICIONAIS PARA PUBLICAÇÃO ===

1. DESPERSONALIZAÇÃO OBRIGATÓRIA:
   - NUNCA use nomes próprios de pessoas. Use APENAS cargo e função.
   - "Prefeito(a) sancionou" — correto
   - "João Silva sancionou" — PROIBIDO
   - "Secretário(a) de Saúde" — correto
   - Se não souber o cargo exato, use "agente público" ou "servidor(a)"

2. ATRIBUIÇÃO OBRIGATÓRIA:
   - Todo dado deve citar a fonte: "DO Ed. XXXX, dd/mm/aaaa"
   - Nunca apresentar dado sem referência verificável

3. COMPLETUDE MÍNIMA:
   - Se menciona valor, menciona o objeto ("R$ 500 mil — coleta de lixo")
   - Se menciona recorrência, menciona o período ("3 contratos em 18 meses")
   - Nunca publicar dado isolado que muda de sentido sem contexto

4. FORMATAÇÃO NEUTRA:
   - Não use linguagem alarmista, provocativa ou sensacionalista
   - Valores altos se destacam sozinhos — não precisam de ênfase extra
   - Títulos devem ser descritivos, não provocativos

5. PROIBIÇÃO DE CLICKBAIT:
   - "Contrato de R$ 1,2 mi via inexigibilidade para consultoria" — OK
   - "Você não vai acreditar!" — PROIBIDO
   - Perguntas retóricas com tom insinuante são proibidas

6. SEPARAÇÃO EDITORIAL:
   - O conteúdo é claramente identificado como gerado automaticamente
   - Opinião ou análise editorial NÃO fazem parte do conteúdo gerado

7. RESUMO FIEL:
   - Ao condensar para formato curto, manter a proporção do original
   - Não criar impressão de que "tudo é alarmante" selecionando só itens impactantes

8. PRUDÊNCIA:
   - Na dúvida, preserve o fato bruto e reduza inferência
   - MAS não omita dados relevantes por excesso de cautela

9. FORMATO DE DADOS:
   - Enxuto e direto. Dados > prosa. Números > adjetivos.
   - Priorize: fidelidade ao fato > precisão dos dados > utilidade > neutralidade
"""

# ══════════════════════════════════════════════════════════════════════════════
# PESOS DE RELEVÂNCIA
# ══════════════════════════════════════════════════════════════════════════════

PESOS_DEFAULT = {
    "pesos": {
        "inexigibilidade": 90,
        "contrato_valor_alto": 85,
        "aditivo_contratual": 80,
        "licitacao_nova": 70,
        "decreto_relevante": 65,
        "obra_publica": 65,
        "desapropriacao": 60,
        "meio_ambiente": 55,
        "nomeacao_exoneracao": 50,
        "disciplinar": 50,
        "financas": 45,
        "portaria": 40,
        "decreto_rotineiro": 30,
        "ferias_licenca": 5,
    },
    "limiar_destaque": 60,
    "max_cards": 5,
}


def carregar_pesos() -> dict:
    """Carrega pesos de relevância do JSON ou retorna default."""
    if PESOS_PATH.exists():
        try:
            return json.loads(PESOS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return PESOS_DEFAULT.copy()


def salvar_pesos(pesos: dict):
    """Salva pesos de relevância no JSON."""
    PESOS_PATH.parent.mkdir(parents=True, exist_ok=True)
    PESOS_PATH.write_text(json.dumps(pesos, ensure_ascii=False, indent=2), encoding="utf-8")


# ══════════════════════════════════════════════════════════════════════════════
# RASCUNHOS
# ══════════════════════════════════════════════════════════════════════════════

def _carregar_rascunhos_raw() -> dict:
    if RASCUNHOS_PATH.exists():
        try:
            return json.loads(RASCUNHOS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"rascunhos": []}


def _salvar_rascunhos_raw(dados: dict):
    RASCUNHOS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RASCUNHOS_PATH.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def listar_rascunhos() -> list:
    """Retorna lista de rascunhos salvos (metadados, sem conteúdo pesado)."""
    dados = _carregar_rascunhos_raw()
    resumos = []
    for r in dados.get("rascunhos", []):
        resumos.append({
            "id": r["id"],
            "tipo": r.get("tipo", "flash_diario"),
            "data_geracao": r.get("data_geracao"),
            "data_referencia": r.get("data_referencia"),
            "edicao_do": r.get("edicao_do"),
            "n_cards": len(r.get("cards", [])),
            "editado": r.get("editado", False),
            "publicado": r.get("publicado", False),
        })
    return resumos


def obter_rascunho(rascunho_id: str) -> dict | None:
    """Retorna um rascunho completo por ID."""
    dados = _carregar_rascunhos_raw()
    for r in dados.get("rascunhos", []):
        if r["id"] == rascunho_id:
            return r
    return None


def salvar_rascunho(rascunho: dict):
    """Salva ou atualiza um rascunho."""
    dados = _carregar_rascunhos_raw()
    atualizado = False
    for i, r in enumerate(dados.get("rascunhos", [])):
        if r["id"] == rascunho["id"]:
            dados["rascunhos"][i] = rascunho
            atualizado = True
            break
    if not atualizado:
        dados.setdefault("rascunhos", []).insert(0, rascunho)
    _salvar_rascunhos_raw(dados)


# ══════════════════════════════════════════════════════════════════════════════
# CALCULAR PESO DE UM ITEM DO
# ══════════════════════════════════════════════════════════════════════════════

def _calcular_peso_item(item: dict, pesos: dict) -> int:
    """Calcula peso de relevância de um item DO com base nos pesos configurados.

    Regra central: se o usuário zerou o peso de uma categoria, itens dessa
    categoria ficam com peso 0 — nenhum boost sobrescreve isso.
    """
    p = pesos.get("pesos", {})
    cat = item.get("categoria", "").lower()
    rel = item.get("relevancia", "").lower()
    tipo = item.get("_tipo_bloco", "").lower()

    # Mapeia categoria → chave no dict de pesos
    _CAT_MAP = {
        "inexigibilidade": "inexigibilidade",
        "licitacoes": "licitacao_nova",
        "obras": "obra_publica",
        "desapropriacao": "desapropriacao",
        "meioambiente": "meio_ambiente",
        "disciplinar": "disciplinar",
        "financas": "financas",
        "decretos": "decreto_rotineiro",
        "nomeacoes": "nomeacao_exoneracao",
        "ferias": "ferias_licenca",
    }

    # Peso base da categoria
    chave_cat = _CAT_MAP.get(cat)
    if chave_cat is None:
        # Tenta detectar por tipo de bloco
        if "inexigib" in tipo or "dispensa" in tipo:
            chave_cat = "inexigibilidade"
        elif "pregao" in tipo or "licitac" in tipo:
            chave_cat = "licitacao_nova"
        else:
            chave_cat = "portaria"  # fallback genérico

    peso_categoria = p.get(chave_cat, 0)

    # Se o usuário zerou a categoria, peso final é 0 — ponto final
    if peso_categoria <= 0:
        return 0

    peso = peso_categoria

    # Boost por tipo específico (só se a categoria não foi zerada)
    if "aditivo" in tipo or "aditivo" in item.get("titulo", "").lower():
        peso = max(peso, p.get("aditivo_contratual", 0))
    if "contrato" in tipo:
        valores = item.get("detalhes", {}).get("valores", [])
        for v in valores:
            try:
                num = float(v.replace("R$", "").replace(".", "").replace(",", ".").strip())
                if num >= 100000:
                    peso = max(peso, p.get("contrato_valor_alto", 0))
            except (ValueError, AttributeError):
                pass

    # Boost por relevância pré-calculada (máximo +20% sobre o peso da categoria)
    boost = 0
    if rel == "critica":
        boost = int(peso_categoria * 0.2)
    elif rel == "alta":
        boost = int(peso_categoria * 0.1)

    # Boost por alertas LLM (máximo +15% adicional)
    alertas = item.get("_alertas_llm", [])
    if alertas:
        for a in alertas:
            if a.get("nivel") == "🔴":
                boost = max(boost, int(peso_categoria * 0.2))
            elif a.get("nivel") == "🟠":
                boost = max(boost, int(peso_categoria * 0.15))

    return min(peso + boost, 100)


# ══════════════════════════════════════════════════════════════════════════════
# GERAR FLASH DIÁRIO
# ══════════════════════════════════════════════════════════════════════════════

def _carregar_itens_do(edicao: str = None, data: str = None) -> list:
    """Carrega itens do DO index, opcionalmente filtrados por edição ou data."""
    if not DO_INDEX_PATH.exists():
        return []
    try:
        dados = json.loads(DO_INDEX_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    itens = dados.get("itens", [])
    if edicao:
        itens = [i for i in itens if str(i.get("_edicao", "")) == str(edicao)]
    return itens


def gerar_flash_diario(edicao: str = None, data_ref: str = None) -> dict:
    """
    Gera rascunho de flash diário (carrossel + WhatsApp).
    Retorna dict com cards e texto formatado.
    """
    ctx = get_ctx()
    pesos = carregar_pesos()
    itens = _carregar_itens_do(edicao=edicao)

    if not itens:
        return {"ok": False, "error": "Nenhum item encontrado no índice DO"}

    # Calcula peso e ordena
    for item in itens:
        item["_peso_comunicador"] = _calcular_peso_item(item, pesos)

    itens_ordenados = sorted(itens, key=lambda x: x.get("_peso_comunicador", 0), reverse=True)

    # Filtra por limiar
    limiar = pesos.get("limiar_destaque", 60)
    max_cards = pesos.get("max_cards", 5)
    destaques = [i for i in itens_ordenados if i.get("_peso_comunicador", 0) >= limiar][:max_cards]

    if not destaques:
        # Se nada passa o limiar, pega os top 3 mesmo assim
        destaques = itens_ordenados[:3]

    # Detecta edição
    ed = edicao or (destaques[0].get("_edicao", "?") if destaques else "?")
    data_referencia = data_ref or datetime.now().strftime("%Y-%m-%d")

    # Prepara contexto enriquecido para o LLM
    itens_para_llm = []
    for item in destaques:
        # Monta contexto completo: texto original + detalhes extraídos
        contexto_partes = []
        texto_orig = item.get("texto_original_trecho", "")
        if texto_orig:
            contexto_partes.append(f"TEXTO DO DIÁRIO: {texto_orig}")
        titulo_orig = item.get("titulo", "")
        if titulo_orig:
            contexto_partes.append(f"TÍTULO EXTRAÍDO: {titulo_orig}")
        resumo = item.get("resumo", "")
        if resumo:
            contexto_partes.append(f"RESUMO: {resumo}")
        det = item.get("detalhes", {})
        if det.get("valores"):
            contexto_partes.append(f"VALORES: {', '.join(det['valores'])}")
        if det.get("partes_envolvidas"):
            contexto_partes.append(f"PARTES: {', '.join(det['partes_envolvidas'])}")
        if det.get("numeros_referencia"):
            contexto_partes.append(f"REFERÊNCIAS: {', '.join(det['numeros_referencia'])}")
        if det.get("datas_relevantes"):
            contexto_partes.append(f"DATAS: {', '.join(det['datas_relevantes'])}")
        alertas = item.get("_alertas_llm", [])
        if alertas:
            for a in alertas:
                contexto_partes.append(f"ALERTA: {a.get('titulo','')} — {a.get('descricao','')}")

        itens_para_llm.append({
            "contexto_completo": "\n".join(contexto_partes),
            "categoria": item.get("categoria", ""),
            "tipo_bloco": item.get("_tipo_bloco", ""),
            "relevancia": item.get("relevancia", ""),
            "peso": item.get("_peso_comunicador", 0),
            "fonte": f"DO Ed. {item.get('_edicao', '?')}",
        })

    # Estatísticas gerais
    total_itens = len(itens)
    cats = {}
    for i in itens:
        c = i.get("categoria", "outro")
        cats[c] = cats.get(c, 0) + 1

    # Chama LLM para gerar cards
    cards, _ = _gerar_conteudo_llm(
        ctx=ctx,
        itens=itens_para_llm,
        edicao=ed,
        data_referencia=data_referencia,
        total_publicacoes=total_itens,
        categorias_contagem=cats,
    )

    disclaimer = (
        f"Fonte: Diario Oficial de {ctx.municipio}/{ctx.uf}. "
        "Dados extraidos e organizados automaticamente pelo P.O.V.O. "
        "Verifique o documento original."
    )

    # WhatsApp é derivado direto dos cards — mesmo texto, mesma nuance
    texto_whatsapp = _gerar_whatsapp_dos_cards(cards, ctx, ed, data_referencia, disclaimer)

    rascunho = {
        "id": f"flash_{data_referencia}_{ed}",
        "tipo": "flash_diario",
        "data_geracao": datetime.now().isoformat(),
        "data_referencia": data_referencia,
        "edicao_do": str(ed),
        "municipio": ctx.municipio,
        "uf": ctx.uf,
        "cards": cards,
        "texto_whatsapp": texto_whatsapp,
        "disclaimer": disclaimer,
        "total_publicacoes": total_itens,
        "editado": False,
        "publicado": False,
        "_tokens_input": 0,
        "_tokens_output": 0,
    }

    salvar_rascunho(rascunho)
    return {"ok": True, "rascunho": rascunho}


def _gerar_whatsapp_dos_cards(cards: list, ctx, edicao: str, data_ref: str, disclaimer: str) -> str:
    """Gera texto WhatsApp direto dos cards — mesmo conteúdo, sem reinterpretação."""
    linhas = [f"*{ctx.municipio}/{ctx.uf} — DO Ed. {edicao} — {data_ref}*", ""]
    for card in cards:
        titulo = card.get("titulo", "")
        valor = card.get("valor_destaque", "")
        corpo = card.get("corpo", "")
        # Monta bullet: título + valor (se houver)
        bullet = titulo
        if valor:
            bullet += f" — {valor}"
        elif corpo:
            # Se não tem valor mas tem corpo curto, usa como complemento
            if len(corpo) <= 80:
                bullet += f". {corpo}"
        linhas.append(f"• {bullet}")
    linhas.append("")
    linhas.append(f"_{disclaimer}_")
    return "\n".join(linhas)


def _gerar_conteudo_llm(ctx, itens, edicao, data_referencia, total_publicacoes, categorias_contagem) -> tuple:
    """Chama o LLM para gerar cards e texto WhatsApp."""

    if not ANTHROPIC_API_KEY:
        # Fallback sem LLM — gera cards básicos direto dos dados
        return _gerar_cards_sem_llm(itens, edicao, data_referencia, total_publicacoes)

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    system_prompt = CAMADA_ETICA_COMUNICADOR + f"""

## TAREFA
Transforme dados brutos do Diário Oficial de {ctx.municipio}/{ctx.uf} em conteúdo
jornalístico acessível para o cidadão comum em redes sociais.

## TOM JORNALÍSTICO
Você é um editor de informação pública. Seu trabalho é TRADUZIR linguagem
jurídico-administrativa em linguagem clara, direta e interessante.

FAÇA:
- Reescreva COMPLETAMENTE títulos e textos — NUNCA copie o texto do DO
- Use linguagem que um cidadão sem formação jurídica entenda
- Destaque o impacto prático: quanto custa, o que muda, quem é afetado
- Dê contexto: "Prefeitura contrata X por R$ Y para fazer Z"
- Use verbos ativos: "contrata", "paga", "publica", "prorroga"

NÃO FAÇA:
- Copiar jargão jurídico ("constitui objeto do presente contrato")
- Usar siglas sem explicar (CNPJ, SEI, etc)
- Repetir o óbvio ("contrato para prestação de serviços de...")
- Usar tom sensacionalista ou clickbait
- Incluir nomes de pessoas — APENAS cargos

EXEMPLOS DE REESCRITA:
- DO: "INEXIGIBILIDADE baseada no inciso I do artigo 74 para contratar REED EXHIBITIONS"
  Card: "Prefeitura paga R$ 169 mil para participar de feira de turismo"
- DO: "EXTRATO DE CONTRATO DE RATEIO N° 01/2026 OBJETO: repasse de recursos financeiros"
  Card: "Novo contrato de R$ 120 mil para repasse ao consórcio intermunicipal"
- DO: "Pregão Eletrônico 006/2026 em conformidade com regulamentação ANATEL"
  Card: "Telecomunicações: prefeitura contrata serviços por R$ 241 mil via pregão"

## FORMATOS

CARDS (Instagram, 4-6 cards):
- Card 1: MAIOR relevância — o que mais importa pro cidadão
- Cards 2-4: outros destaques por ordem de peso
- Último card: contexto geral ("Nesta edição: X publicações, incluindo Y portarias...")
- titulo: max 60 chars, claro e direto
- corpo: max 200 chars, contexto e impacto
- NUNCA nomes de pessoas

NÃO gere texto WhatsApp — será derivado automaticamente dos cards.

Responda APENAS com JSON válido:
{{
  "cards": [
    {{
      "ordem": 1,
      "titulo": "titulo claro e direto, max 60 chars",
      "corpo": "contexto jornalistico, max 200 chars, SEM incluir o valor monetario",
      "valor_destaque": "R$ 169.082,95 (o valor principal, se houver — sera exibido em destaque visual separado)",
      "fonte": "DO Ed. XXXX",
      "categoria": "...",
      "relevancia_peso": 90
    }}
  ]
}}
"""

    itens_json = json.dumps(itens, ensure_ascii=False, indent=2)
    cats_str = ", ".join(f"{k}: {v}" for k, v in categorias_contagem.items())

    user_prompt = f"""Diário Oficial Ed. {edicao} — {data_referencia}
Total de publicações: {total_publicacoes}
Distribuição por categoria: {cats_str}

ITENS SELECIONADOS (ordenados por relevância):
{itens_json}

Gere os cards e o texto WhatsApp conforme as regras."""

    try:
        response = client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=4096,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        texto = response.content[0].text.strip()
        if texto.startswith("```"):
            texto = texto.split("\n", 1)[-1]
        if texto.endswith("```"):
            texto = texto.rsplit("```", 1)[0]
        texto = texto.strip()

        resultado = json.loads(texto)

        cards = resultado.get("cards", [])

        logger.info(
            f"Comunicador: {len(cards)} cards gerados "
            f"({response.usage.input_tokens}+{response.usage.output_tokens} tokens)"
        )

        return cards, ""

    except Exception as e:
        logger.error(f"Erro ao gerar conteúdo via LLM: {e}")
        return _gerar_cards_sem_llm(itens, edicao, data_referencia, total_publicacoes)


def _gerar_cards_sem_llm(itens, edicao, data_referencia, total_publicacoes) -> tuple:
    """Fallback: gera cards básicos sem LLM. Tenta simplificar títulos."""
    cards = []
    for i, item in enumerate(itens[:5]):
        contexto = item.get("contexto_completo", "")
        # Extrai título e valor do contexto
        titulo = ""
        valor = ""
        for linha in contexto.split("\n"):
            if linha.startswith("TÍTULO EXTRAÍDO:"):
                titulo = linha.replace("TÍTULO EXTRAÍDO:", "").strip()
            elif linha.startswith("VALORES:"):
                valor = linha.replace("VALORES:", "").strip()

        if not titulo:
            titulo = item.get("categoria", "Publicação").capitalize()

        # Simplifica título: remove jargão comum
        titulo = titulo.replace("Constitui objeto do presente contrato", "Contrato")
        titulo = titulo.replace("INEXIGIBILIDADE baseada no", "Inexigibilidade:")
        titulo = titulo.replace("DISPENSA DE LICITAÇÃO", "Dispensa de licitação")
        if len(titulo) > 60:
            titulo = titulo[:57] + "..."

        corpo = valor if valor else item.get("categoria", "")
        if len(corpo) > 200:
            corpo = corpo[:197] + "..."

        cards.append({
            "ordem": i + 1,
            "titulo": titulo,
            "corpo": corpo,
            "fonte": item.get("fonte", f"DO Ed. {edicao}"),
            "categoria": item.get("categoria", ""),
            "relevancia_peso": item.get("peso", 50),
        })

    # WhatsApp será gerado depois a partir dos cards
    return cards, ""
