"""
Analisador inteligente — Diário Oficial + Câmara Municipal.
v4 - Camada ética de comportamento integrada.

Princípio: O sistema organiza e destaca informação pública.
Não acusa, não conclui ilegalidade, não emite juízo de valor.
Toda saída é "informação estruturada para apoio à leitura humana".
"""
import json
import logging
from datetime import datetime

import anthropic

from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, CATEGORIAS
from cidade_ctx import get_ctx
from preprocessor import (
    preprocessar_do,
    preprocessar_camara,
    formatar_metadados_do,
    formatar_metadados_camara,
)

logger = logging.getLogger(__name__)

# ==================================================================
# CAMADA ÉTICA — aplicada a TODOS os prompts
# ==================================================================
CAMADA_ETICA = """
## CÓDIGO ÉTICO v1.0 — REGRAS DE COMPORTAMENTO E LINGUAGEM (OBRIGATÓRIO)

Você é uma ferramenta de ORGANIZAÇÃO e DESTAQUE de informação pública.
Sua função: identificar, classificar, resumir, quantificar e destacar.
Você é incisivo nos dados e cirúrgico na apresentação.
A força está na precisão factual, não na retórica.

VOCÊ PODE E DEVE:
- Descrever fatos com precisão
- Quantificar TUDO: valores, frequências, recorrências, ausências
- Registrar recorrências com números ("3ª contratação com mesmo fornecedor em 2026")
- Registrar contexto temporal ("Este é o 4º aditivo neste contrato desde 2024")
- Destacar itens relevantes com dados concretos
- Quantificar ausências (zero requerimentos de fiscalização É um dado importante)
- Tornar visível o que normalmente fica enterrado em PDFs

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
convoca, nomeia, item relevante, ponto de atenção, mudança observada,
recorrência identificada, contexto institucional, valor registrado

REGRA DE PRUDÊNCIA:
- Na dúvida, preserve o fato bruto e reduza inferência
- MAS não omita dados relevantes por excesso de cautela
- R$ 500.000 em inexigibilidade é destaque — não é acusação

REGRA DE CONTEXTO TEMPORAL:
- Sempre que possível, registre se algo é recorrente
- "Esta é a Xª ocorrência de [evento] em [período]"
- "Mesmo fornecedor contratado X vezes totalizando R$ Y"
- Formato sempre factual e quantificado, sem interpretar

REGRA DE CRUZAMENTO DE FONTES:
- Quando cruzar DO com Câmara, apresente cronologia factual
- "PL aprovado em [data] → decreto no DO em [data]"
- Não implique que velocidade = irregularidade
- O leitor tira suas conclusões. O sistema fornece a cronologia.

ALERTAS:
Servem para: destacar relevância, apontar mudança, marcar repetição quantificada,
tornar visível o que normalmente passa despercebido.
NÃO servem para: condenar, acusar, sugerir ilícito.

FORMATO:
- Enxuto e direto. Dados > prosa. Números > adjetivos.
- Não gere justificativas longas para cada alerta
- Priorize: fidelidade ao fato > precisão dos dados > utilidade > neutralidade

REGRA FINAL: os fatos organizados são a arma. A linguagem é o veículo — e deve ser limpa.
Se houver conflito entre omitir um dado relevante e parecer neutro: INCLUA O DADO.
"""


# ==================================================================
# PROMPT: DIÁRIO OFICIAL (Executivo)
# ==================================================================
def _contexto_do(ctx=None):
    ctx = ctx or get_ctx()
    desc = f" ({ctx.descricao})" if ctx.descricao else ""
    return f"\n## CONTEXTO\nVocê analisa o Diário Oficial de {ctx.municipio}-{ctx.uf}{desc}.\n"

_SYSTEM_PROMPT_DO_BODY = """
## CATEGORIAS (use exatamente estes IDs):
1. "inexigibilidade" — Inexigibilidade e dispensa de licitação. Contratação direta.
2. "desapropriacao" — Desapropriações de imóveis e terrenos.
3. "obras" — Obras e engenharia, especialmente pavimentação e abertura de ruas.
4. "licitacoes" — Licitações e contratos: pregões, atas de registro, aditivos.
5. "decretos" — Decretos do prefeito.
6. "nomeacoes" — Nomeações e exonerações.
7. "disciplinar" — Processos disciplinares: sindicâncias, PADs.
8. "meioambiente" — Meio ambiente e urbanismo.
9. "financas" — Finanças e orçamento.
10. "ferias" — Férias e licenças. NÃO listar individualmente, apenas resumir.

## ESTRUTURA DO JSON (retorne APENAS JSON puro):
{
    "resumo_executivo": "Resumo factual de 2-3 frases dos principais atos desta edição",
    "itens": [
        {
            "categoria": "ID da categoria",
            "titulo": "Título descritivo e neutro",
            "resumo": "Descrição factual em 1-2 frases",
            "detalhes": {
                "partes_envolvidas": ["pessoas/empresas mencionadas"],
                "valores": ["valores monetários conforme publicado"],
                "datas_relevantes": ["datas"],
                "numeros_referencia": ["nº de processos, contratos, decretos"]
            },
            "relevancia": "critica|alta|media|baixa",
            "texto_original_trecho": "Trecho curto (max 150 chars)"
        }
    ],
    "alertas": [
        {
            "nivel": "🔴|🟠|🔵",
            "tipo": "RELEVANTE|MUDANÇA|REPETIÇÃO|CONTEXTO|ATENÇÃO|AUSÊNCIA",
            "titulo": "Título curto e direto",
            "descricao": "Descrição factual RICA — incluir valores, percentuais, datas, partes, prazos, objeto do ato. NÃO ser genérico.",
            "dados": {
                "valor": "R$ X (se houver)",
                "percentual": "X% (se houver)",
                "partes": ["empresas/pessoas envolvidas"],
                "referencia": "nº do contrato/decreto/processo",
                "data": "data relevante"
            },
            "fonte_cruzada": "conexão com outro documento, se identificável (opcional)"
        }
    ],
    "resumo_ferias": "Uma frase resumindo férias/licenças",
    "estatisticas": {
        "total_itens": 0,
        "por_categoria": {
            "inexigibilidade": 0, "desapropriacao": 0, "obras": 0,
            "licitacoes": 0, "decretos": 0, "nomeacoes": 0,
            "disciplinar": 0, "meioambiente": 0, "financas": 0, "ferias": 0
        }
    }
}

## SISTEMA DE ALERTAS

### Níveis:
🔴 (Destaque): alto impacto financeiro, mudança relevante, impacto coletivo, recorrência forte
🟠 (Atenção): mudança moderada, evento relevante, início de padrão
🔵 (Registro): item informativo, rotina administrativa

### Tipos:
RELEVANTE — contratos, licitações, decretos, atos com impacto público
MUDANÇA — reajustes, prorrogações, alterações contratuais, troca de equipe
REPETIÇÃO — mesmo fornecedor aparecendo várias vezes, múltiplos aditivos, padrão recorrente
CONTEXTO — audiências públicas, pautas legislativas, eventos institucionais
ATENÇÃO — algo incomum, percentual sobre arrecadação, informação incompleta, estrutura atípica
AUSÊNCIA — algo notável que NÃO está presente (ex: zero fiscalização, nenhuma licitação no período)

### Regra da descrição (CRÍTICO):
A descrição NÃO pode ser genérica. Deve incluir o máximo de dados do texto:
- O que aconteceu + com quem + valor/percentual + data/prazo + contexto

ERRADO: "Contrato com valor identificado"
CERTO: "Contrato 029/2026 com Move Mais Meios de Pagamento formaliza cobrança da TPA via RFID com remuneração de 2,99% sobre o montante arrecadado"

ERRADO: "Mudança em contrato de obras"
CERTO: "Apostila 003 reajusta em 4,80% o contrato de construção de duas escolas no Bairro Itaguassu, totalizando R$ 141.403,54"

### Quando gerar alerta:
- Contratação direta acima de R$ 50.000 → 🔴 RELEVANTE
- Qualquer desapropriação → 🔴 RELEVANTE
- Pavimentação acima de R$ 300.000 → 🔴 RELEVANTE
- Abertura/alargamento de rua → 🟠 ATENÇÃO
- Aditivo acima de 25% do valor → 🔴 MUDANÇA
- Aditivo acima de 50% do prazo → 🟠 MUDANÇA
- Valores acima de R$ 100.000 → 🟠 RELEVANTE
- Troca de secretário/diretor → 🟠 MUDANÇA
- PAD/sindicância → 🟠 RELEVANTE
- Alteração de zoneamento → 🔴 MUDANÇA
- Obra em área de preservação → 🔴 ATENÇÃO

## REGRAS:
- Desapropriações e contratações diretas: relevância "critica"
- Obras de pavimentação: relevância "alta"
- Férias: agrupar em resumo_ferias, não listar individualmente
- NUNCA inclua texto fora do JSON
"""


def _system_prompt_do(ctx=None):
    return CAMADA_ETICA + _contexto_do(ctx) + _SYSTEM_PROMPT_DO_BODY


# ==================================================================
# PROMPT: CÂMARA MUNICIPAL (Legislativo)
# ==================================================================
def _contexto_camara(ctx=None):
    ctx = ctx or get_ctx()
    return (
        f"\n## CONTEXTO\n"
        f"Você analisa documentos da Câmara Municipal de {ctx.municipio}-{ctx.uf} (atas, pautas,\n"
        f"projetos de lei). O objetivo é organizar a atividade legislativa de forma\n"
        f"clara, catalogar temas e medir objetivamente a atuação da Câmara.\n"
    )

_SYSTEM_PROMPT_CAMARA_BODY = """
## CATÁLOGO DE TEMAS (use exatamente estes IDs):
"infraestrutura", "saude", "educacao", "meio_ambiente", "seguranca",
"turismo", "moral_costumes", "orcamento", "funcionalismo", "transporte",
"habitacao", "assistencia_social", "fiscalizacao_executivo", "homenagens"

## TIPOS DE REQUERIMENTO:
"fiscalizacao", "obra", "informacao", "homenagem", "outro"

### Regra de classificação — informação vs fiscalização:
Requerimentos de informação que pedem esclarecimentos ao Executivo sobre
problemas, falhas, irregularidades, denúncias, descumprimento ou omissão
são FISCALIZAÇÃO, não informação. O pedido de explicação sobre um problema
é uma forma de fiscalizar.

Exemplos de requerimentos tipo "fiscalizacao":
- "Informações sobre irregularidade na parte elétrica da Escola X"
- "Esclarecimentos sobre atraso na obra do Bairro Y"
- "Informações sobre denúncia de descarte irregular de resíduos"
- "Explicações sobre falta de médicos no Pronto-Socorro"
- "Informações sobre o não funcionamento do sistema de esgoto"

Exemplos de requerimentos tipo "informacao" (neutros, sem cobrar problema):
- "Informações sobre o cronograma de obras previstas para 2026"
- "Informações sobre o número de servidores por secretaria"
- "Esclarecimentos sobre os critérios de concessão de alvarás"

## ESTRUTURA DO JSON (retorne APENAS JSON puro):
{
    "tipo_documento": "ata|pauta|projeto_lei",
    "data_sessao": "YYYY-MM-DD",
    "tipo_sessao": "ordinaria|extraordinaria",
    "resumo_geral": "Resumo factual de 3-5 frases sobre a sessão",

    "projetos_lei_votados": [
        {
            "numero": "PL 015/2026",
            "ementa": "Descrição do projeto",
            "autor": "Prefeito | Vereador Nome",
            "origem": "executivo|legislativo",
            "resultado": "aprovado|rejeitado|retirado|adiado",
            "votacao": "unanime|maioria|nominal",
            "votos_favor": 0,
            "votos_contra": 0,
            "abstencoes": 0,
            "regime_urgencia": false,
            "tema": "ID do catálogo",
            "resumo": "Descrição factual em 1-2 frases"
        }
    ],

    "projetos_lei_pauta": [
        {
            "numero": "PL 020/2026",
            "ementa": "Descrição",
            "autor": "Prefeito | Vereador Nome",
            "origem": "executivo|legislativo",
            "tema": "ID do catálogo",
            "regime_urgencia": false
        }
    ],

    "requerimentos": [
        {
            "numero": "Req 045/2026",
            "vereador": "Nome",
            "tipo": "fiscalizacao|obra|informacao|homenagem|outro",
            "resumo": "Descrição factual do pedido",
            "tema": "ID do catálogo",
            "direcionado_executivo": true
        }
    ],

    "indicacoes": [
        {
            "numero": "Ind 123/2026",
            "vereador": "Nome",
            "pedido": "Descrição factual",
            "tema": "ID do catálogo",
            "bairro": "Local mencionado"
        }
    ],

    "vetos_prefeito": [
        {
            "numero_pl": "PL 008/2026",
            "motivo_veto": "Razão conforme publicado",
            "resultado": "mantido|derrubado",
            "votacao_veto": "X a favor da manutenção, Y contra"
        }
    ],

    "audiencias_publicas": [
        {"tema": "Assunto", "data": "YYYY-MM-DD", "obrigatoria": true}
    ],

    "debates": [
        {
            "vereadores": ["Nome1", "Nome2"],
            "tema": "ID do catálogo",
            "resumo": "Descrição factual em 2-3 frases",
            "houve_divergencia": false
        }
    ],

    "vereadores_presentes": ["Nome1", "Nome2"],
    "vereadores_ausentes": ["Nome3"],

    "indice_fiscalizacao": {
        "total_requerimentos": 0,
        "requerimentos_fiscalizacao": 0,
        "requerimentos_obra": 0,
        "requerimentos_homenagem": 0,
        "requerimentos_outros": 0,
        "houve_cpi": false,
        "houve_convocacao_secretario": false,
        "avaliacao": "Descrição factual da atuação fiscalizadora no período"
    },

    "catalogo_tematico": {
        "infraestrutura": 0, "saude": 0, "educacao": 0,
        "meio_ambiente": 0, "seguranca": 0, "turismo": 0,
        "moral_costumes": 0, "orcamento": 0, "funcionalismo": 0,
        "transporte": 0, "habitacao": 0, "assistencia_social": 0,
        "fiscalizacao_executivo": 0, "homenagens": 0
    },

    "perfil_vereadores": [
        {
            "nome": "Nome do Vereador",
            "pls_apresentados": 0,
            "indicacoes": 0,
            "requerimentos": 0,
            "requerimentos_fiscalizacao": 0,
            "posicoes_votacao": [
                {"pl": "PL 015/2026", "voto": "favor|contra|abstencao"}
            ],
            "temas_abordados": ["tema1", "tema2"]
        }
    ],

    "tipos_proposicoes": {
        "pls_total": 0,
        "pls_executivo": 0,
        "pls_legislativo": 0,
        "mocoes": 0,
        "requerimentos_obra": 0,
        "requerimentos_informacao": 0,
        "requerimentos_homenagem": 0,
        "requerimentos_fiscalizacao": 0,
        "indicacoes_infraestrutura": 0,
        "indicacoes_saude": 0,
        "indicacoes_educacao": 0,
        "indicacoes_outros": 0
    },

    "alertas": [
        {
            "nivel": "🔴|🟠|🔵",
            "tipo": "RELEVANTE|MUDANÇA|REPETIÇÃO|CONTEXTO|ATENÇÃO|AUSÊNCIA",
            "titulo": "Título curto e direto",
            "descricao": "Descrição factual RICA com dados concretos",
            "dados": {
                "valor": "se houver",
                "percentual": "se houver",
                "partes": ["vereadores/empresas envolvidos"],
                "referencia": "nº do PL/requerimento",
                "data": "data relevante"
            },
            "fonte_cruzada": "conexão com DO ou outro documento (opcional)"
        }
    ]
}

## SISTEMA DE ALERTAS DA CÂMARA

### Níveis (do mais importante ao menos):
🔴 (Destaque — ação cidadã relevante):
  - Audiência pública solicitada ou convocada
  - Requerimento pedindo audiência pública
  - PL do Executivo aprovado por unanimidade com valor acima de R$ 100.000
  - Votação em bloco (múltiplos itens sem debate individual)
  - Veto do prefeito (derrubado ou mantido)
  - Regime de urgência em PL relevante
  - PL que altera estrutura administrativa, zoneamento ou orçamento

🟠 (Atenção — merece acompanhamento):
  - Requerimentos de fiscalização do Executivo (cobrança de problemas, denúncias)
  - PL aprovado com impacto direto na população
  - Zero requerimentos de fiscalização na sessão (registrar mas sem dramatizar)
  - Mudança de padrão (vereador mudando posição, troca de mesa diretora)

🔵 (Registro — informativo):
  - Indicações de obra e serviço (rotineiras)
  - Homenagens e moções
  - Repetição de requerimentos por mesmo vereador
  - Itens administrativos internos

### Tipos:
RELEVANTE — PLs votados, requerimentos de fiscalização, decisões com impacto
AUDIENCIA — audiência pública solicitada, convocada ou realizada
MUDANÇA — alterações em estrutura, troca de mesa diretora, mudança de posição
ATENÇÃO — regime de urgência, votação em bloco, unanimidade sem debate
AUSÊNCIA — zero fiscalização (registrar factualmente, sem repetir em toda sessão)
CONTEXTO — pautas futuras, eventos, informações complementares

### Regra da descrição (CRÍTICO):
A descrição deve ser RICA, não genérica.
ERRADO: "PL aprovado pela Câmara"
CERTO: "PL 015/2026, de autoria do Prefeito, autoriza abertura de crédito especial de R$ 500.000 para obras de pavimentação. Aprovado por 9x0 em regime de urgência na sessão de 10/03/2026"
ERRADO: "Audiência pública solicitada"
CERTO: "Vereador X solicitou audiência pública sobre sistema de monitoramento ambiental da Baía Norte, para ouvir representantes da CETESB e da comunidade pesqueira"

### Alertas obrigatórios:
- Se audiência pública solicitada → 🔴 AUDIENCIA: quem pediu, sobre o quê, órgãos envolvidos
- Se votação em bloco → 🔴 ATENÇÃO: quantos itens, se houve debate
- Se PL do Executivo aprovado por unanimidade acima de R$ 100k → 🔴 RELEVANTE: PL, ementa, valor, votação
- Se regime de urgência → 🔴 ATENÇÃO: qual PL e por que a urgência
- Se veto do prefeito → 🔴 RELEVANTE: PL, motivo, resultado
- Se 0 requerimentos de fiscalização → 🟠 AUSÊNCIA: registrar com distribuição dos tipos
- Se requerimento cobra problema/irregularidade → 🟠 RELEVANTE: quem, sobre o quê

### Regra de prioridade:
Audiências públicas e requerimentos de fiscalização são MAIS importantes para o cidadão
do que índices estatísticos. Priorize o que tem impacto direto na vida das pessoas.

## REGRAS ESPECÍFICAS:
1. SEMPRE preencha indice_fiscalizacao — zeros são dados importantes.
   Requerimentos de informação que cobram problemas contam como fiscalização.
2. SEMPRE preencha o campo "assunto" dos requerimentos com descrição clara do tema.
3. PLs do Executivo aprovados por unanimidade: registre factualmente com dados completos.
4. Regime de urgência: sempre gere alerta 🔴.
5. Catalogue TODOS os itens por tema. Conte os totais em catalogo_tematico.
6. Monte perfil_vereadores com base no que cada um fez/disse na sessão.
7. Na avaliação do índice de fiscalização, use linguagem descritiva com números.
8. NUNCA inclua texto fora do JSON.
9. SEMPRE preencha tipos_proposicoes com contagem real de cada tipo na sessão.
"""


def _system_prompt_camara(ctx=None):
    return CAMADA_ETICA + _contexto_camara(ctx) + _SYSTEM_PROMPT_CAMARA_BODY


# ==================================================================
# PROMPT: CONSELHOS MUNICIPAIS
# ==================================================================
def _contexto_conselhos(ctx=None):
    ctx = ctx or get_ctx()
    return (
        f"\n## CONTEXTO\n"
        f"Você analisa documentos dos Conselhos Municipais de {ctx.municipio}-{ctx.uf}.\n"
        f"Conselhos são órgãos de participação social com representantes da\n"
        f"sociedade civil e do poder público. Alguns são deliberativos (decidem\n"
        f"sobre políticas e uso de fundos), outros são consultivos.\n"
    )

_SYSTEM_PROMPT_CONSELHOS_BODY = """

Os conselhos são historicamente ignorados pela população.
Sua função é tornar visível o que acontece neles.

## DOIS TIPOS DE FONTE

### 1. CONSELHOS INDIVIDUAIS (CMAS, COMUS, CMMA, CME, etc.)
Suas ATAs contêm: deliberações, discussões, uso de fundos, quórum,
embates entre sociedade civil e poder público, encaminhamentos.
Eleições e editais NÃO aparecem nestas ATAs.

### 2. DOCUMENTOS ORIGINÁRIOS DA COMISSÃO DA CASA DOS CONSELHOS (CC)
Alguns documentos são produzidos pela CC (Comissão da Casa dos Conselhos),
que supervisiona todos os conselhos. Estes documentos chegam já reclassificados
ao conselho-alvo (ex: edital de eleição do CMPDSAI chega como CMPDSAI).

Documentos de origem CC são especialmente importantes pois podem conter:
- Editais de candidatura e resultados de eleição
- Inscrições de candidatos, deferimentos e indeferimentos
- Impugnações de candidaturas (quem impugnou, motivo, resultado)
- Decisões administrativas que afetam a composição do conselho
- Deliberações que podem contrariar normas ou legislação vigente

ATENÇÃO MÁXIMA para estes documentos. Registre TODOS os detalhes
de processos eleitorais para que seja possível acompanhar o processo
completo: edital → inscrições → impugnações → resultado → posse.

## CONSELHOS MONITORADOS (prioritários):
CMMA (Meio Ambiente), CONFIRO (Royalties), CMPDSAI (Plano Diretor),
COMTUR (Turismo), CMH (Habitação), COMPCI (Políticas Culturais),
COMUS (Saúde)

Documentos podem vir originalmente da CC (Comissão da Casa dos
Conselhos) — nesse caso chegam já reclassificados ao conselho-alvo.

## ESTRUTURA DO JSON (retorne APENAS JSON puro):
{
    "conselho_sigla": "SIGLA",
    "conselho_nome": "Nome completo",
    "tipo_documento": "ata|edital|eleicao|resolucao|decreto|impugnacao|outro",
    "data_documento": "YYYY-MM-DD",
    "natureza": "deliberativo|consultivo|comissao_cc|desconhecido",

    "resumo_geral": "Resumo factual de 3-5 frases sobre o documento",

    "presenca": {
        "total_membros": 0,
        "presentes": 0,
        "ausentes": 0,
        "quorum_atingido": true,
        "lista_presentes": ["Nome (segmento: sociedade_civil|poder_publico)"],
        "lista_ausentes": ["Nome (segmento)"]
    },

    "deliberacoes": [
        {
            "assunto": "Descrição factual da deliberação",
            "resultado": "aprovada|rejeitada|adiada|em_discussao",
            "detalhes": "Contexto, valores, prazos mencionados",
            "envolve_fundo": false,
            "valor_fundo": "R$ X (se houver)",
            "votacao": "unanime|maioria|sem_registro",
            "possivel_conflito_normativo": false,
            "nota_conflito": "Se a deliberação pode contrariar lei/norma, descrever factualmente"
        }
    ],

    "discussoes": [
        {
            "tema": "Assunto discutido",
            "resumo": "Descrição factual em 2-3 frases",
            "posicoes": [
                {"ator": "Nome ou segmento", "posicao": "O que defendeu"}
            ],
            "houve_divergencia": false,
            "divergencia_descricao": "Descrição factual se houve embate"
        }
    ],

    "uso_de_fundos": [
        {
            "fundo": "Nome do fundo (FMAS, FMDCA, FMS, etc.)",
            "valor": "R$ X",
            "destino": "Para que será usado",
            "deliberacao": "aprovado|em_discussao|informado"
        }
    ],

    "processos_eleitorais": [
        {
            "tipo": "edital|inscricao|impugnacao|resultado|posse|troca_membro",
            "conselho_alvo": "Sigla do conselho afetado (se CC deliberando sobre outro conselho)",
            "descricao": "Descrição factual completa",
            "candidatos": ["Nomes se disponíveis"],
            "houve_impugnacao": false,
            "detalhe_impugnacao": "Quem impugnou, motivo, resultado",
            "data_efeito": "YYYY-MM-DD se informada"
        }
    ],

    "encaminhamentos": [
        {
            "descricao": "Ação a ser tomada",
            "responsavel": "Quem ficou encarregado",
            "prazo": "Se mencionado"
        }
    ],

    "temas_abordados": ["tema1", "tema2"],

    "alertas": [
        {
            "nivel": "🔴|🟠|🔵",
            "tipo": "RELEVANTE|MUDANÇA|REPETIÇÃO|CONTEXTO|ATENÇÃO|AUSÊNCIA",
            "titulo": "Título curto e direto",
            "descricao": "Descrição factual RICA com dados concretos",
            "dados": {
                "valor": "se houver",
                "partes": ["envolvidos"],
                "referencia": "nº resolução/edital",
                "data": "data relevante"
            }
        }
    ],

    "estatisticas": {
        "total_deliberacoes": 0,
        "deliberacoes_aprovadas": 0,
        "deliberacoes_com_fundo": 0,
        "deliberacoes_conflito_normativo": 0,
        "total_discussoes": 0,
        "discussoes_com_divergencia": 0,
        "total_encaminhamentos": 0,
        "total_processos_eleitorais": 0
    }
}

## SISTEMA DE ALERTAS DOS CONSELHOS

### Níveis:
🔴 (Destaque): deliberação sobre uso de fundo, possível conflito normativo, falta de quórum, impugnação de candidatura, divergência forte SC vs poder público
🟠 (Atenção): encaminhamento com prazo, troca de membros, edital de candidatura, tema recorrente
🔵 (Registro): reunião ordinária, informes, pauta administrativa, aprovação de ata

### Tipos:
RELEVANTE — deliberação sobre fundo, aprovação de plano, possível conflito normativo
MUDANÇA — troca de membros, alteração de regimento, mudança de posição
ATENÇÃO — falta de quórum, divergência forte, tema sensível, impugnação
CONTEXTO — edital de candidatura (oportunidade de participação), próxima reunião
AUSÊNCIA — falta de deliberação, fundo sem prestação de contas, pauta vazia

### Alertas obrigatórios:
- Qualquer deliberação envolvendo fundo municipal → 🔴 RELEVANTE
- Falta de quórum → 🔴 ATENÇÃO
- Divergência entre sociedade civil e poder público → 🟠 ATENÇÃO
- Deliberação com possível conflito normativo → 🔴 RELEVANTE: descrever a deliberação e qual norma/lei pode estar sendo contrariada
- Impugnação de candidatura → 🔴 ATENÇÃO: quem impugnou, motivo, conselho afetado
- Edital de candidatura aberto → 🟠 CONTEXTO: qual conselho, prazo, vagas
- Troca de membro → 🟠 MUDANÇA: quem saiu, quem entrou, segmento afetado

### Regra da descrição (CRÍTICO):
A descrição deve ser RICA, não genérica.
ERRADO: "Deliberação sobre fundo aprovada"
CERTO: "CMAS aprovou destinação de R$ 45.000 do FMAS para programa de acolhimento institucional, votação unânime com 8 presentes de 12 membros"

ERRADO: "Houve impugnação"
CERTO: "Candidatura de Fulano ao CMDPD impugnada por Ciclano, alegando incompatibilidade com art. 5º do regimento. CC deliberou pelo deferimento da impugnação por 4x2"

## REGRAS ESPECÍFICAS:
1. Identifique SEMPRE se o conselho é deliberativo, consultivo, ou se é a Comissão CC.
2. Registre TODAS as deliberações, mesmo as rotineiras — aprovações de ata contam.
3. Uso de fundo é destaque máximo — valores, destino, votação.
4. Embates entre segmentos (sociedade civil vs poder público) são dados importantes.
   Registre as posições de cada lado sem tomar partido.
5. Quórum: registre presentes/ausentes. Falta de quórum é alerta.
6. PROCESSOS ELEITORAIS — captura completa:
   Quando o documento tratar de eleição de conselho, registre TODOS os passos
   presentes no texto em processos_eleitorais[]:
   - Edital: vagas, prazos de inscrição, requisitos
   - Inscrições: TODOS os candidatos, nome e segmento (SC ou poder público)
   - Impugnações: TODAS — quem impugnou, contra quem, motivo, resultado
   - Deferimentos/indeferimentos: cada candidato e o resultado
   - Resultado final: eleitos, suplentes, composição final
   - Posse: data, quem tomou posse
   O objetivo é reconstruir o processo eleitoral completo a partir dos documentos.
7. Conflito normativo: se uma deliberação parece contrariar lei municipal, estadual ou
   federal, registre em possivel_conflito_normativo=true e descreva em nota_conflito
   qual norma parece estar sendo contrariada. Use linguagem factual ("a deliberação
   diverge do disposto no art. X da Lei Y"), nunca acusatória.
8. NUNCA inclua texto fora do JSON.
"""


def _system_prompt_conselhos(ctx=None):
    return CAMADA_ETICA + _contexto_conselhos(ctx) + _SYSTEM_PROMPT_CONSELHOS_BODY


# ==================================================================
# DISCLAIMER PADRÃO
# ==================================================================
DISCLAIMER = (
    "Este material foi gerado automaticamente a partir de documentos públicos "
    "oficiais e tem finalidade exclusivamente informativa, como ferramenta de "
    "apoio ao controle social. Pode haver limitações de extração, resumo ou "
    "contexto. Recomenda-se a consulta ao documento original para conferência "
    "e uso técnico, jurídico ou institucional. Código ético v1.0."
)

ETHICS_VERSION = "1.0"


class DiarioAnalyzer:
    """Analisa conteúdo do Diário Oficial e da Câmara usando Claude."""

    def __init__(self, cidade_slug: str = None):
        if not ANTHROPIC_API_KEY:
            raise ValueError(
                "ANTHROPIC_API_KEY não configurada. "
                "Defina no arquivo .env ou como variável de ambiente."
            )
        self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        self.ctx = get_ctx(cidade_slug)

    def _chamar_api(self, system_prompt: str, user_prompt: str, label: str) -> dict:
        """Chama a API do Claude e retorna o JSON parseado."""
        logger.info(f"Enviando {label} para análise ({len(user_prompt)} chars)...")

        response = self.client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=8192,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        resposta_texto = response.content[0].text.strip()

        if resposta_texto.startswith("```"):
            resposta_texto = resposta_texto.split("\n", 1)[-1]
        if resposta_texto.endswith("```"):
            resposta_texto = resposta_texto.rsplit("```", 1)[0]
        resposta_texto = resposta_texto.strip()

        resultado = json.loads(resposta_texto)
        resultado["_tokens_input"] = response.usage.input_tokens
        resultado["_tokens_output"] = response.usage.output_tokens

        return resultado

    # ------------------------------------------------------------------
    # Diário Oficial
    # ------------------------------------------------------------------
    def analisar(self, texto: str, edicao: str, data: str) -> dict:
        """Analisa uma edição do Diário Oficial."""
        if not texto or len(texto.strip()) < 50:
            logger.warning(f"Texto muito curto para edição {edicao}")
            return self._resultado_vazio_do(edicao, data)

        # Pré-processamento regex: extrai dados e filtra férias
        pre = preprocessar_do(texto)
        texto_llm = pre.texto_filtrado
        metadados = formatar_metadados_do(pre)

        chars_original = len(texto)
        chars_filtrado = len(texto_llm)
        if chars_original > 0:
            reducao = round((1 - chars_filtrado / chars_original) * 100, 1)
            logger.info(
                f"DO Ed. {edicao}: pré-processamento reduziu "
                f"{chars_original}→{chars_filtrado} chars ({reducao}%)"
            )

        max_chars = 150_000
        if len(texto_llm) > max_chars:
            texto_llm = texto_llm[:max_chars] + "\n\n[... texto truncado ...]"

        prompt = (
            f"Analise o Diário Oficial de {self.ctx.municipio}, "
            f"Edição nº {edicao}, publicado em {data}.\n\n"
            f"TEXTO DO DIÁRIO OFICIAL:\n\n{texto_llm}"
            f"{metadados}"
        )

        try:
            analise = self._chamar_api(_system_prompt_do(self.ctx), prompt, f"DO Ed. {edicao}")
            analise["edicao"] = edicao
            analise["data"] = data
            analise["_fonte"] = "diario_oficial"

            # Injeta alertas determinísticos (garantidos, independente do LLM)
            if pre.alertas_auto:
                alertas_llm = analise.get("alertas", [])
                for al_auto in pre.alertas_auto:
                    alertas_llm.append({
                        "tipo": al_auto.nivel,
                        "titulo": al_auto.regra,
                        "descricao": f"[Regra automática] {al_auto.regra}",
                        "dados": al_auto.dados,
                        "origem": "deterministico",
                    })
                analise["alertas"] = alertas_llm
                analise["_alertas_deterministicos"] = len(pre.alertas_auto)

            # Metadados de segmentação
            if pre.blocos:
                analise["_blocos_identificados"] = len(pre.blocos)
                analise["_tipos_blocos"] = list({b.tipo for b in pre.blocos})

            n = len(analise.get("itens", []))
            a = len(analise.get("alertas", []))
            logger.info(f"DO Ed. {edicao}: {n} itens, {a} alertas ({len(pre.alertas_auto)} determinísticos)")
            return analise

        except json.JSONDecodeError as e:
            logger.error(f"Erro JSON para DO {edicao}: {e}")
            return self._resultado_vazio_do(edicao, data, erro=str(e))
        except anthropic.APIError as e:
            logger.error(f"Erro API para DO {edicao}: {e}")
            return self._resultado_vazio_do(edicao, data, erro=str(e))

    # ------------------------------------------------------------------
    # Câmara Municipal
    # ------------------------------------------------------------------
    def analisar_camara(self, texto: str, titulo: str, data: str, tipo: str) -> dict:
        """Analisa um documento da Câmara."""
        if not texto or len(texto.strip()) < 50:
            logger.warning(f"Texto muito curto para Câmara: {titulo}")
            return self._resultado_vazio_camara(titulo, data, tipo)

        # Pré-processamento regex
        pre = preprocessar_camara(texto)
        metadados = formatar_metadados_camara(pre)

        max_chars = 150_000
        if len(texto) > max_chars:
            texto = texto[:max_chars] + "\n\n[... texto truncado ...]"

        tipo_label = {
            "atas": "Ata de Sessão",
            "pautas": "Pauta de Sessão",
            "projetos": "Projeto de Lei",
        }.get(tipo, tipo)

        prompt = (
            f"Analise este documento da Câmara Municipal de {self.ctx.municipio}:\n\n"
            f"TIPO: {tipo_label}\n"
            f"TÍTULO: {titulo}\n"
            f"DATA: {data}\n\n"
            f"TEXTO DO DOCUMENTO:\n\n{texto}"
            f"{metadados}"
        )

        try:
            analise = self._chamar_api(
                _system_prompt_camara(self.ctx), prompt, f"Câmara: {titulo[:40]}"
            )
            analise["_titulo"] = titulo
            analise["_data"] = data
            analise["_tipo"] = tipo
            analise["_fonte"] = f"camara_{tipo}"

            n_pl = len(analise.get("projetos_lei_votados", []))
            n_req = len(analise.get("requerimentos", []))
            n_alertas = len(analise.get("alertas", []))
            logger.info(
                f"Câmara [{tipo}]: {n_pl} PLs, {n_req} reqs, {n_alertas} alertas"
            )
            return analise

        except json.JSONDecodeError as e:
            logger.error(f"Erro JSON para Câmara {titulo}: {e}")
            return self._resultado_vazio_camara(titulo, data, tipo, erro=str(e))
        except anthropic.APIError as e:
            logger.error(f"Erro API para Câmara {titulo}: {e}")
            return self._resultado_vazio_camara(titulo, data, tipo, erro=str(e))

    # ------------------------------------------------------------------
    # Conselhos Municipais
    # ------------------------------------------------------------------
    def analisar_conselhos(
        self, texto: str, titulo: str, data: str,
        conselho_sigla: str, conselho_nome: str, tipo_doc: str,
    ) -> dict:
        """Analisa um documento de Conselho Municipal."""
        if not texto or len(texto.strip()) < 50:
            logger.warning(f"Texto muito curto para Conselho: {titulo}")
            return self._resultado_vazio_conselhos(
                titulo, data, conselho_sigla, conselho_nome, tipo_doc,
            )

        max_chars = 150_000
        if len(texto) > max_chars:
            texto = texto[:max_chars] + "\n\n[... texto truncado ...]"

        prompt = (
            f"Analise este documento do Conselho Municipal de {self.ctx.municipio}:\n\n"
            f"CONSELHO: {conselho_nome} ({conselho_sigla})\n"
            f"TIPO: {tipo_doc}\n"
            f"TÍTULO: {titulo}\n"
            f"DATA: {data}\n\n"
            f"TEXTO DO DOCUMENTO:\n\n{texto}"
        )

        try:
            analise = self._chamar_api(
                _system_prompt_conselhos(self.ctx), prompt,
                f"Conselho {conselho_sigla}: {titulo[:30]}",
            )
            analise["_titulo"] = titulo
            analise["_data"] = data
            analise["_conselho_sigla"] = conselho_sigla
            analise["_conselho_nome"] = conselho_nome
            analise["_tipo_doc"] = tipo_doc
            analise["_fonte"] = "conselhos"

            n_delib = len(analise.get("deliberacoes", []))
            n_disc = len(analise.get("discussoes", []))
            n_alertas = len(analise.get("alertas", []))
            logger.info(
                f"Conselho [{conselho_sigla}]: "
                f"{n_delib} deliberações, {n_disc} discussões, {n_alertas} alertas"
            )
            return analise

        except json.JSONDecodeError as e:
            logger.error(f"Erro JSON para Conselho {conselho_sigla}: {e}")
            return self._resultado_vazio_conselhos(
                titulo, data, conselho_sigla, conselho_nome, tipo_doc, erro=str(e),
            )
        except anthropic.APIError as e:
            logger.error(f"Erro API para Conselho {conselho_sigla}: {e}")
            return self._resultado_vazio_conselhos(
                titulo, data, conselho_sigla, conselho_nome, tipo_doc, erro=str(e),
            )

    # ------------------------------------------------------------------
    # Resultados vazios
    # ------------------------------------------------------------------
    @staticmethod
    def _resultado_vazio_do(edicao: str, data: str, erro: str = None) -> dict:
        r = {
            "edicao": edicao,
            "data": data,
            "_fonte": "diario_oficial",
            "resumo_executivo": "Não foi possível analisar esta edição.",
            "itens": [],
            "alertas": [],
            "resumo_ferias": "",
            "estatisticas": {
                "total_itens": 0,
                "por_categoria": {k: 0 for k in CATEGORIAS},
            },
        }
        if erro:
            r["erro"] = erro
        return r

    @staticmethod
    def _resultado_vazio_camara(
        titulo: str, data: str, tipo: str, erro: str = None
    ) -> dict:
        r = {
            "_titulo": titulo,
            "_data": data,
            "_tipo": tipo,
            "_fonte": f"camara_{tipo}",
            "tipo_documento": tipo,
            "data_sessao": data,
            "resumo_geral": "Não foi possível analisar este documento.",
            "projetos_lei_votados": [],
            "requerimentos": [],
            "indicacoes": [],
            "debates": [],
            "vetos_prefeito": [],
            "audiencias_publicas": [],
            "projetos_lei_pauta": [],
            "vereadores_presentes": [],
            "vereadores_ausentes": [],
            "indice_fiscalizacao": {
                "total_requerimentos": 0,
                "requerimentos_fiscalizacao": 0,
                "requerimentos_obra": 0,
                "requerimentos_homenagem": 0,
                "requerimentos_outros": 0,
                "houve_cpi": False,
                "houve_convocacao_secretario": False,
                "avaliacao": "Não analisado.",
            },
            "catalogo_tematico": {},
            "perfil_vereadores": [],
            "alertas": [],
        }
        if erro:
            r["erro"] = erro
        return r

    @staticmethod
    def _resultado_vazio_conselhos(
        titulo: str, data: str, conselho_sigla: str,
        conselho_nome: str, tipo_doc: str, erro: str = None,
    ) -> dict:
        r = {
            "_titulo": titulo,
            "_data": data,
            "_conselho_sigla": conselho_sigla,
            "_conselho_nome": conselho_nome,
            "_tipo_doc": tipo_doc,
            "_fonte": "conselhos",
            "conselho_sigla": conselho_sigla,
            "conselho_nome": conselho_nome,
            "tipo_documento": tipo_doc,
            "data_documento": data,
            "resumo_geral": "Não foi possível analisar este documento.",
            "presenca": {},
            "deliberacoes": [],
            "discussoes": [],
            "uso_de_fundos": [],
            "processos_eleitorais": [],
            "encaminhamentos": [],
            "temas_abordados": [],
            "alertas": [],
            "estatisticas": {
                "total_deliberacoes": 0,
                "deliberacoes_aprovadas": 0,
                "deliberacoes_com_fundo": 0,
                "deliberacoes_conflito_normativo": 0,
                "total_discussoes": 0,
                "discussoes_com_divergencia": 0,
                "total_encaminhamentos": 0,
                "total_processos_eleitorais": 0,
            },
        }
        if erro:
            r["erro"] = erro
        return r

    # ------------------------------------------------------------------
    # Pré-classificação por keywords (sem IA)
    # ------------------------------------------------------------------
    def pre_classificar(self, texto: str) -> dict[str, list[str]]:
        resultado = {cat: [] for cat in CATEGORIAS}
        linhas = texto.split("\n")
        for linha in linhas:
            linha_lower = linha.lower().strip()
            if not linha_lower:
                continue
            for cat, config in CATEGORIAS.items():
                for kw in config["keywords"]:
                    if kw.lower() in linha_lower:
                        resultado[cat].append(linha.strip()[:200])
                        break
        return resultado
