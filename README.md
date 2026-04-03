# P.O.V.O. -- Painel de Observacao e Visibilidade Oficial

### v2.1 pre-alpha

Plataforma terminal web de cidadania que coleta, extrai e analisa documentos publicos municipais usando IA (Claude Sonnet). Transforma PDFs e dados enterrados em informacao acessivel.

## Novidades na v2.1

- **OCR em 3 tiers** -- PDFs escaneados agora passam por pipeline de custo otimizado: (1) pdfplumber/PyPDF2 texto nativo, (2) Tesseract OCR local gratuito, (3) Claude Vision apenas como ultimo recurso. Reduz drasticamente o custo de analise em lote.
- **Correcao de tags em licitacoes** -- clique no tipo, subtipo ou setor de qualquer edital para corrigir a classificacao automatica. Ensina o sistema via palavra-chave (regex) ou contexto (LLM). Correcoes manuais sao preservadas entre varreduras.
- **Apontar valor manualmente** -- quando o extrator nao acha o valor, o usuario pode informar com rastreabilidade (documento fonte + trecho). Padroes ficam registrados para aprendizado.
- **Filtro por tipo de edital** -- Licitacao, Compra Direta, Chamamento Publico.
- **Suporte multimunicipal (em implementacao)** -- seletor de cidade na tela inicial, variavel `POVO_MUNICIPIO`, configuracao por `deploy/{slug}/config.py`. Codigo unico, dados por municipio.
- **Licitacoes & Contratos** (`licitacoes_scraper.py`) -- scraper do portal de licitacoes com classificacao automatica por natureza (Obra, Aquisicao, Servico, Locacao, Credenciamento), subtipo e setor. Extracao de valores estimados via regex nos PDFs, com fallback LLM (Claude) para editais complexos. Filtros combinados, soma de valores, busca local por texto (inclusive empresa contratada), filtros salvos em localStorage, acoes em lote.
- **Contratos e aditivos** -- extrai contratos vinculados a cada edital via HTML estruturado do portal: empresa, valor, vigencia, situacao, movimentacoes. Aditivos com tipo de termo, valor de adicao, justificativa e PDF. Soma separada: Estimado | Contratado + Aditivos = Total. Visualizacao rica com contratos expandiveis e links diretos aos PDFs.
- **Reclassificar valores** -- labels "Estimado" e "Contratado" clicaveis para trocar com 1 clique. Modal de apontar valor com radio Estimado/Contratado e feedback de problemas tecnicos (PDF ilegivel, doc faltando, valor divergente).
- **Subtipo encadeado** -- ao mudar o tipo de um edital, o dropdown de subtipo abre automaticamente para completar a classificacao.
- **Sincronizacao de dados** (`sync.py`) -- puxa relatorios e indice de licitacoes da branch `dados` do GitHub. Offline-first: consulta funciona sem internet apos sync.
- **Painel administrativo** (`admin.py`) -- porta 9000, protegido por `POVO_ADMIN_KEY`, gerencia municipios e notificacoes
- **Hash SHA256** -- verificacao de integridade dos PDFs baixados
- **Notificacoes** -- sistema de avisos do admin para usuarios (manutencao, novidades, correcoes)
- **GitHub Actions** -- publica relatorios na branch `dados` diariamente

### Mantido da v1.9

- **Plataforma multi-ferramenta** -- menu inicial: Monitor, Paginas Amarelas, Licitacoes, Financeiro (em breve)
- **Conselhos Municipais** -- scraper, prompt IA dedicado, 7 conselhos prioritarios, alerta "ATA FALTANTE"
- **Preprocessor regex** -- filtra ferias/licencas, extrai valores, contratos, decretos, PLs, processos SEI
- **Requerimentos de informacao que cobram problemas = fiscalizacao**
- **Agenda filtrada** -- so eventos futuros com data concreta
- **Progresso detalhado** na varredura ([1/5], KB baixados, paginas, chars)

## O que faz

**Tres fontes de dados publicos (por municipio):**
- **Diario Oficial** -- atos do Executivo: contratos, licitacoes, decretos, nomeacoes, obras
- **Camara Municipal** -- atas de sessao, projetos de lei, requerimentos, votacoes
- **Conselhos Municipais** -- atas, editais, eleicoes, impugnacoes, deliberacoes sobre fundos

**O painel apresenta:**
- Alertas classificados por relevancia (vermelho = destaque, laranja = atencao, azul = registro)
- Estatisticas acumuladas por fonte
- Perfil de atuacao dos vereadores (PLs, requerimentos, indicacoes)
- Conselhos municipais com status (ativo / ATA faltante) e documentos expansiveis
- Licitacoes com contratos vinculados, aditivos, empresas contratadas, valores estimados e contratados
- Correcao manual de tags e valores com aprendizado (regras aprendidas aplicadas automaticamente)
- Agenda de eventos futuros (audiencias publicas, convocacoes)
- Relatorios detalhados com citacao ao documento original
- Radio P.O.V.O. integrada (ambient, bossa nova, metal)
- Seletor de municipio (multi-cidade)
- Sincronizacao offline de relatorios via GitHub

**Principio:** neutro na linguagem, incisivo nos dados. Nao acusa, nao conclui: organiza.

---

## Instalacao

### Opcao A -- PowerShell / pip (principal)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
playwright install chromium      # para Camara Municipal
copy .env.example .env
```

**Tesseract OCR (recomendado):** reduz custo ao ler PDFs escaneados localmente.
- Windows: https://github.com/UB-Mannheim/tesseract/wiki (marque "Add to PATH")
- macOS: `brew install tesseract tesseract-lang`
- Linux: `sudo apt install tesseract-ocr tesseract-ocr-por`

### Opcao B -- Anaconda (alternativa)

```
instalar.bat
```
No Anaconda Prompt. Cria ambiente, instala tudo.

### Configuracao

Edite `.env` com sua chave da API Anthropic:
```
ANTHROPIC_API_KEY=sk-ant-...
```
Obtenha em: https://console.anthropic.com

**A API key so e necessaria para analise com IA.** Busca de licitacoes, detalhes via regex, navegacao e sync funcionam sem key.

Para selecionar o municipio padrao:
```
POVO_MUNICIPIO=ilhabela
```

Para habilitar o painel admin:
```
POVO_ADMIN_KEY=sua-chave-secreta
```

---

## Uso

```bash
python povo.py
```

Acesse **http://localhost:5000** -- o painel abre no navegador.

**Na tela inicial, selecione o municipio e escolha a ferramenta:**
- **Monitor** -- painel principal (DO + Camara + Conselhos)
  - **Varredura** -- coleta novas edicoes do DO e atas da Camara, analisa com IA
  - **Conselhos Municipais** -- varredura dedicada dos conselhos prioritarios
  - **Atualizar Local** -- analisa PDFs ja baixados sem buscar novos
  - **XABU** -- cancela operacao em andamento
- **Paginas Amarelas** -- diretorio de contatos publicos
- **Licitacoes** -- consulta de editais, contratos e aditivos do portal municipal, com filtros por natureza/setor/tipo de edital, busca por texto, extracao de valores (regex + LLM), correcao de tags com aprendizado e soma de valores
- **Financeiro** -- em breve

**Sincronizar relatorios (offline):**
```bash
python sync.py
```
Puxa os relatorios mais recentes da branch `dados` do GitHub. Apos o sync, o painel funciona sem internet.

**CLI dos scrapers:**
```bash
python conselhos_scraper.py                    # lista docs da Casa dos Conselhos
python conselhos_scraper.py --baixar 10        # baixa os 10 mais recentes
python baixar_base.py                          # baixa base legal + atas historicas
python main.py --dias 7                        # pipeline CLI completo
```

---

## Painel administrativo

```bash
python admin.py
```

Acesse **http://localhost:9000** -- requer `POVO_ADMIN_KEY` configurada no `.env`.

Funcionalidades:
- Gerenciar municipios ativos
- Enviar notificacoes para usuarios
- Visualizar status dos scrapers
- Monitorar erros reportados pelo botao "ERRO"

---

## Arquivos

| Arquivo | Funcao |
|---------|--------|
| `povo.py` | Painel web (Flask) -- interface principal |
| `admin.py` | Painel administrativo (porta 9000) |
| `sync.py` | Sincroniza relatorios e licitacoes da branch `dados` do GitHub |
| `analyzer.py` | Analise com IA + camada etica (13 regras) |
| `preprocessor.py` | Pre-processamento regex (ferias, valores, contratos, requerimentos) |
| `reporter.py` | Gera relatorios em Markdown |
| `scraper.py` | Coleta PDFs do Diario Oficial |
| `scraper_universal.py` | Scraper multimunicipal (4 estrategias de listagem + 8 de extracao) |
| `scraper_factory.py` | Factory: seleciona scraper por municipio |
| `camara_scraper.py` | Coleta atas/pautas da Camara (Playwright) |
| `conselhos_scraper.py` | Coleta docs dos Conselhos Municipais (portal de arquivos) |
| `licitacoes_scraper.py` | Scraper de licitacoes: listagem, detalhamento, download, classificacao, extracao de valores (regex + LLM) |
| `paginas_amarelas.py` | Scraper de contatos publicos: secretarias, vereadores, MP, Defensoria |
| `baixar_base.py` | Download da base legal e atas historicas |
| `extractor.py` | Extrai texto dos PDFs (3 tiers: nativo, Tesseract, Claude Vision) |
| `config.py` | Carrega configuracao de `deploy/{slug}/config.py` por municipio |
| `implantacao.py` | GUI para implantar novos municipios (salva config em `deploy/{slug}/`) |
| `main.py` | Pipeline CLI (coleta -> extracao -> analise -> relatorio) |
| `instalar.bat` | Instalador Windows (Anaconda) |

---

## Custo estimado

| Operacao | Custo |
|----------|-------|
| 1 edicao do DO | ~R$ 0,15--0,55 |
| 1 ata da Camara | ~R$ 0,20--0,65 |
| Varredura completa (7 dias) | ~R$ 2--5 |
| Licitacoes -- busca + detalhes + contratos (regex) | R$ 0 (sem IA) |
| Licitacoes -- extracao de valor via LLM (por edital) | ~R$ 0,01--0,03 |
| Licitacoes -- correcao de tags e aprendizado | R$ 0 (local) |
| PDF escaneado com Tesseract (OCR local) | R$ 0 |
| PDF escaneado sem Tesseract (Claude Vision) | ~R$ 0,05--0,15 |

**Dica:** instalar o Tesseract OCR reduz muito o custo ao processar PDFs escaneados localmente em vez de enviar ao Claude Vision.

---

## Codigo etico (v1.3)

O P.O.V.O. opera sob 13 regras de comportamento aplicadas a cada analise de IA. O sistema nao investiga, nao acusa, nao opina. Organiza as informacoes de forma que falem por si mesmas. Dados acima de retorica.

Detalhes completos no botao **etica & metodologia** dentro do painel.

---

## Avisos importantes

### Sobre a IA

Todo o conteudo analitico deste painel e **100% gerado por inteligencia artificial** (Claude Sonnet, Anthropic). O sistema automatiza coleta, extracao e analise de documentos publicos sem intervencao humana na etapa de interpretacao. Isso significa que:

- A IA pode cometer erros de leitura, classificacao ou interpretacao
- Valores, nomes, datas e referencias podem conter imprecisoes
- A qualidade da analise depende da qualidade do PDF fonte (documentos escaneados podem falhar)
- Atualizacoes no modelo de IA podem alterar resultados para os mesmos documentos
- O sistema nao tem capacidade de verificar informacoes em fontes externas

### Isencao de responsabilidade legal

**Este software e fornecido "como esta" (as-is), sem garantias de qualquer natureza.**

- O P.O.V.O. **nao constitui** ferramenta de investigacao, auditoria, fiscalizacao ou parecer juridico, tecnico ou contabil
- Os relatorios gerados **nao devem** ser utilizados como base unica para decisoes administrativas, juridicas, financeiras ou de qualquer natureza
- O conteudo gerado **nao substitui** consulta a profissionais qualificados (advogados, contadores, auditores)
- O autor e contribuidores **nao se responsabilizam** por decisoes tomadas com base nas informacoes geradas pelo sistema
- Qualquer uso dos dados gerados e de **inteira responsabilidade do usuario**
- **Sempre consulte o documento original** antes de qualquer uso formal das informacoes

### Sobre os dados

- Os documentos analisados sao de **acesso publico**, disponibilizados pelos portais oficiais das prefeituras e camaras municipais
- O P.O.V.O. nao acessa sistemas restritos, nao utiliza credenciais de terceiros e nao viola nenhuma protecao de acesso
- O sistema respeita delays entre requisicoes para nao sobrecarregar os servidores publicos

---

## Licenca

Copyright (c) 2026 Estevao Romane.
AGPL-3.0 -- codigo aberto, modificacoes devem ser abertas.
Uso cidadao e nao comercial: livre.
Ninguem e impedido de usar por falta de recursos.

---

*Este projeto emana do amor que sentimos por nossa terra, e pelo cuidado que ela grita.*

```
 ██████╗ ██████╗  █████╗ ███████╗██╗██╗
 ██╔══██╗██╔══██╗██╔══██╗██╔════╝██║██║
 ██████╔╝██████╔╝███████║███████╗██║██║
 ██╔══██╗██╔══██╗██╔══██║╚════██║██║██║
 ██████╔╝██║  ██║██║  ██║███████║██║███████╗
 ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝╚══════╝╚═╝╚══════╝
```

**ILHABELA, SP**

*"TODO PODER AO POVO."*
"# POVO" 
