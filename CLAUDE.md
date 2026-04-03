# CLAUDE.md

Este arquivo orienta o Claude Code (claude.ai/code) ao trabalhar com o código deste repositório.

## Visão Geral

**P.O.V.O.** (Painel de Observação e Visibilidade Oficial) — sistema de monitoramento cívico que coleta documentos públicos de municípios brasileiros, extrai texto de PDFs, analisa com Claude Sonnet e gera relatórios estruturados. Atualmente implantado em Ilhabela/SP, com framework para expansão multimunicipal.

Três fontes de dados: Diário Oficial, Câmara Municipal, Casa dos Conselhos.

Todo conteúdo voltado ao usuário e prompts de IA são em português brasileiro.

## Comandos

```bash
# Interface web (localhost:5000)
python povo.py

# Pipeline via CLI
python main.py --dias 7              # varredura dos últimos 7 dias
python main.py --edicao 1790         # edição específica
python main.py --dias 7 --force      # forçar re-download

# Scrapers individuais
python scraper.py                    # listar edições do Diário Oficial
python camara_scraper.py             # listar documentos da Câmara
python conselhos_scraper.py --baixar 10  # baixar docs dos conselhos
python paginas_amarelas.py               # compilar diretório de contatos
python paginas_amarelas.py --sem-playwright  # sem scraping dinâmico da Câmara
python baixar_base.py                # bootstrap da base inicial

# Assistente de implantação (localhost:5001)
python implantacao.py

# Gestão multimunicipal
python scraper_factory.py --listar          # listar implantações
python scraper_factory.py --ativar <slug>   # ativar município
python scraper_factory.py --teste           # testar scraper ativo
```

Não há suíte de testes nem configuração de linter.

## Arquitetura

### Fluxo do pipeline

```
Coleta (scraping) → Pré-processamento (regex) → Extração de texto (PDF/OCR) → Análise IA → Relatório → Web UI
```

### Mapa de módulos

- **povo.py** — Interface web Flask com SSE em tempo real. Ponto de entrada principal. Orquestra o pipeline completo em thread separada via `run_pipeline()`.
- **main.py** — Orquestrador CLI. Executa as mesmas etapas do pipeline sem a interface web.
- **config.py** — Configuração centralizada. Carrega config municipal de `deploy/{slug}/config.py` (default: Ilhabela). Exporta `MUNICIPIO`, `UF`, `SLUG`, `MUNICIPIO_DESCRICAO`, URLs, caminhos e o dict `CATEGORIAS`. Município selecionado via env var `POVO_MUNICIPIO`.
- **scraper_factory.py** — Padrão Factory: retorna `DiarioScraper` (específico Ilhabela) ou `ScraperAdaptavel` (wrapper do `scraper_universal.py`) conforme existência de config em `deploy/{slug}/`.
- **scraper.py** — Scraper do Diário Oficial de Ilhabela. Duas estratégias: API de Dados Abertos (principal) e scraping de listagem HTML (fallback).
- **scraper_universal.py** — Scraper multimunicipal com 4 estratégias de listagem (`EstrategiaAPI`, `EstrategiaListagemHTML`, `EstrategiaPlataforma`, `EstrategiaGenericaCrawl`) e 8 estratégias de extração de PDF em cadeia de responsabilidade.
- **camara_scraper.py** — Scraper da Câmara Municipal via Playwright (automação de navegador, necessário porque o site bloqueia HTTP direto). Coleta pautas, atas e projetos de lei.
- **conselhos_scraper.py** — Scraper de documentos dos conselhos municipais via portal de arquivos da prefeitura. Conselhos prioritários: CMMA, CONFIRO, CMPDSAI, COMTUR, CMH, COMPCI, COMUS. Reclassifica automaticamente docs da CC para o conselho-alvo.
- **extractor.py** — PDF para texto em 3 tiers: pdfplumber/PyPDF2 (texto nativo), Tesseract OCR local (gratuito, se instalado), Claude Vision (último recurso, pago). Métrica de confiança do OCR local decide se escala pro Vision.
- **paginas_amarelas.py** — Scraper de contatos públicos: secretarias da prefeitura (com decodificação de emails CloudFlare), vereadores da Câmara (via Playwright), MP, Defensoria, TCE, serviços públicos.
- **analyzer.py** — Integração com Claude Sonnet. Contém a camada ética (`CAMADA_ETICA`) e três analisadores: `DiarioAnalyzer` (10 categorias), `CamaraAnalyzer` (13 temas legislativos) e `analisar_conselhos()` (deliberações, fundos, quórum, divergências SC vs poder público). Todos os prompts embutem as 13 regras éticas.
- **preprocessor.py** — Camada de pré-processamento regex que atua antes do LLM: filtra férias/licenças do texto, extrai valores monetários, números de referência (contratos, decretos, PLs, SEI), nomeações/exonerações, e classifica requerimentos da Câmara por keywords.
- **reporter.py** — Gera relatórios em Markdown e PDF (via ReportLab). Alertas ordenados por nível (🔴🟠🔵), itens agrupados por categoria.
- **implantacao.py** — GUI Flask (porta 5001) para implantação em novos municípios. Detecta automaticamente a estrutura do diário, testa scraping e gera `deploy/{slug}/` com config.py + deteccao.json (não copia .py — código é único).
- **baixar_base.py** — Script de bootstrap inicial: baixa edições do diário, atas da câmara e documentos legais de referência.
- **sync.py** — Sincronização com branch `dados` do GitHub via git. Offline-first. Lista cidades, sincroniza reports, verifica versão, hash SHA256 de PDFs, busca notificações. Stub `upload_report()` para modelo híbrido futuro.
- **admin.py** — Painel de administração Flask (porta 9000). Auth via `POVO_ADMIN_KEY`. Dashboard de status/métricas, gerenciar reports (listar/deletar com dupla confirmação), erros reportados, notificações (commit na branch dados), logs, custos.

### Padrões de projeto

- **Factory** (`scraper_factory.py`): `criar_scraper_do()` seleciona a implementação do scraper
- **Strategy** (`scraper_universal.py`): 4 estratégias de listagem + 8 de extração de PDF, escolhidas pela estrutura detectada do site
- **Adapter** (`ScraperAdaptavel`): encapsula o scraper universal para manter a interface do `DiarioScraper`
- **Observer** (simplificado): atualizações de status fluem via callbacks (`emit()`) e filas thread-safe para endpoints SSE

### Estrutura do diretório de dados

```
deploy/
├── ilhabela/                # Config Ilhabela (default)
│   ├── config.py            # MUNICIPIO, URLs, MUNICIPIO_DESCRICAO
│   └── deteccao.json        # Estrutura do diário
├── caraguatatuba/           # Config Caraguatatuba
│   ├── config.py
│   └── deteccao.json
data/                        # Dados locais (por instância)
├── pdfs/                    # PDFs baixados (do_*.pdf, camara/, conselhos/, base_legal/)
├── reports/                 # Relatórios gerados (.json e .md)
├── paginas_amarelas.json    # Diretório de contatos públicos
├── conselhos_docs.json      # Metadados dos documentos de conselhos
└── camara_historico.json    # Histórico de downloads da Câmara
```

### Deploy multimunicipal

Código é único. Cada município = uma instância (processo/container) com seu próprio `data/`.

Para rodar outro município: `POVO_MUNICIPIO=caraguatatuba` no `.env` (ou env var).
Sem `POVO_MUNICIPIO`, usa Ilhabela como default.

## Camada Ética da IA (Crítico)

Todo prompt de IA embute 13 regras comportamentais (`CAMADA_ETICA` em `analyzer.py`). Esta é uma restrição de design central, não opcional:

- **Deve**: descrever fatos com precisão, quantificar valores/frequências/recorrências, registrar contexto temporal, destacar com dados concretos
- **Não deve**: afirmar ilegalidade, sugerir corrupção/fraude, usar linguagem acusatória, emitir conclusões jurídicas, imputar intenção a agentes públicos
- **Palavras proibidas**: `irregular, ilegal, suspeito, fraude, indevido, superfaturado, escândalo, esquema, manobra, desvio, corrupção, ilícito, conluio, favorecimento`
- **Palavras preferidas**: `identificado, observado, registrado, formaliza, prevê, reajusta`

Ao modificar prompts do analyzer ou adicionar novas funcionalidades de análise, estas regras devem ser preservadas.

## Ambiente

- Python 3.12
- Chave de API: `ANTHROPIC_API_KEY` em `.env` (ver `.env.example`)
- Município: `POVO_MUNICIPIO` em `.env` (default: `ilhabela`)
- Modelo: `claude-sonnet-4-20250514` (configurado em `config.py`)
- Playwright chromium necessário para `camara_scraper.py` e `paginas_amarelas.py` (vereadores)
- GitHub Actions (`.github/workflows/daily.yml`): executa dias úteis às 19h BRT

## Licença

AGPL-3.0. Copyright Estevão Romane.
