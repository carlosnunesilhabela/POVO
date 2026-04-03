"""
P.O.V.O. — GUIA DE INTEGRAÇÃO
================================
Como conectar o scraper universal ao pipeline existente.

ARQUITETURA DO SISTEMA DE IMPLANTAÇÃO:
======================================

  ┌─────────────────────────────────────────────────────────┐
  │                   IMPLANTAÇÃO (GUI)                     │
  │  implantacao.py → localhost:5001                        │
  │                                                         │
  │  [Município] + [UF] + [URL?]                           │
  │       │                                                 │
  │       ▼                                                 │
  │  PrefeituraBuscador → acha URL do site                 │
  │       │                                                 │
  │       ▼                                                 │
  │  DiarioDetector → analisa estrutura                    │
  │    ├── Link DO na página principal                     │
  │    ├── URLs padrão (/diario-oficial, /dom, etc.)       │
  │    ├── Subdomínios                                      │
  │    ├── API de dados abertos                            │
  │    ├── Plataformas terceirizadas                        │
  │    └── PDFs, paginação, viewer                         │
  │       │                                                 │
  │       ▼                                                 │
  │  ConfigGenerator → gera config.py                      │
  │       │                                                 │
  │       ▼                                                 │
  │  Salva em deploy/{slug}/                               │
  │    ├── deteccao.json (mapa completo)                   │
  │    └── config.py (configuração do município)           │
  │       │                                                 │
  │       ▼                                                 │
  │  [Botão: Testar Scraper] → scraper_universal.py        │
  └─────────────────────────────────────────────────────────┘
                         │
                         ▼
  ┌─────────────────────────────────────────────────────────┐
  │               SCRAPER UNIVERSAL                         │
  │  scraper_universal.py                                   │
  │                                                         │
  │  ConfigMunicipio (lê deteccao.json)                    │
  │       │                                                 │
  │       ▼                                                 │
  │  DiarioUniversal (orquestrador)                        │
  │       │ seleciona estratégia                            │
  │       ├── EstrategiaAPI        (tem API JSON)          │
  │       ├── EstrategiaListagemHTML (tem página HTML)     │
  │       ├── EstrategiaPlataforma  (1DOC, e-Diário...)   │
  │       └── EstrategiaGenericaCrawl (fallback)           │
  │       │                                                 │
  │       ▼                                                 │
  │  ExtratorPDF (8 estratégias)                           │
  │    ├── PDF.js viewer (file=xxx.pdf)                    │
  │    ├── embed/iframe/object                             │
  │    ├── /uploads/ path                                   │
  │    ├── URL absoluta .pdf                                │
  │    ├── Path relativo .pdf                               │
  │    ├── Link de download                                 │
  │    ├── data-* attributes                                │
  │    └── onclick JS                                       │
  │       │                                                 │
  │       ▼                                                 │
  │  Retorna: [{edicao, data, pdf_path, url_original}]     │
  └─────────────────────────────────────────────────────────┘
                         │
                         ▼
  ┌─────────────────────────────────────────────────────────┐
  │               SCRAPER FACTORY (ponte)                   │
  │  scraper_factory.py                                     │
  │                                                         │
  │  criar_scraper_do() →                                  │
  │    ├── deploy/ existe?                                  │
  │    │     SIM → ScraperAdaptavel (universal)            │
  │    │     NÃO ↓                                         │
  │    ├── config.py é Ilhabela?                            │
  │    │     SIM → DiarioScraper (original)                │
  │    │     NÃO ↓                                         │
  │    └── config.py tem MUNICIPIO?                         │
  │          SIM → ScraperAdaptavel (universal)            │
  │          NÃO → DiarioScraper (fallback)               │
  │                                                         │
  │  CLI:                                                   │
  │    python scraper_factory.py --listar                   │
  │    python scraper_factory.py --ativar ubatuba           │
  │    python scraper_factory.py --desativar                │
  │    python scraper_factory.py --teste                    │
  └─────────────────────────────────────────────────────────┘
                         │
                         ▼
  ┌─────────────────────────────────────────────────────────┐
  │              P.O.V.O. PIPELINE (existente)              │
  │  povo.py → localhost:5000                               │
  │                                                         │
  │  run_pipeline()                                         │
  │    ├── scraper.coletar(dias=7) ← MESMA INTERFACE       │
  │    ├── extractor.extrair_texto(pdf_path)                │
  │    ├── analyzer.analisar(texto, edicao, data)           │
  │    └── reporter.salvar_relatorio([analise])             │
  └─────────────────────────────────────────────────────────┘


MUDANÇAS NECESSÁRIAS NO povo.py:
=================================
Apenas 2 linhas mudam no run_pipeline():

  ANTES (linha ~126-127):
      from scraper import DiarioScraper
      scraper = DiarioScraper()
  
  DEPOIS:
      from scraper_factory import criar_scraper_do
      scraper = criar_scraper_do(callback=emit)

Tudo o resto (extractor, analyzer, reporter) funciona igual
porque o formato de retorno é o mesmo.


FLUXO COMPLETO DE IMPLANTAÇÃO:
===============================

  1. python implantacao.py
     → Abre GUI em localhost:5001
     → Digita "Ubatuba" / "SP"
     → Clica "Detectar Diário Oficial"
     → Sistema encontra site, detecta estrutura
     → Mostra confiança (ex: 75%)
     → Clica "Testar Scraper" 
     → Baixa 2 PDFs de teste
     → Clica "Salvar Config"
     → Grava em deploy/ubatuba/deteccao.json
  
  2. python scraper_factory.py --ativar ubatuba
     → Marca Ubatuba como município ativo
  
  3. python povo.py
     → Abre GUI em localhost:5000
     → Clica "Varredura"
     → scraper_factory detecta deploy de Ubatuba
     → Usa scraper universal com estratégia correta
     → Pipeline normal: extração → análise → relatório


ARQUIVOS DO SISTEMA:
====================

  Existentes (não mudam):
    config.py            ← config Ilhabela (mantém como fallback)
    scraper.py           ← scraper Ilhabela (mantém como fallback)
    camara_scraper.py    ← scraper Câmara
    conselhos_scraper.py ← scraper Conselhos
    analyzer.py          ← análise com IA
    reporter.py          ← gerador de relatórios
    povo.py              ← GUI principal (muda 2 linhas)
    main.py              ← CLI
  
  Novos:
    implantacao.py       ← GUI de implantação (localhost:5001)
    scraper_universal.py ← scraper adaptável a qualquer município
    scraper_factory.py   ← ponte/factory entre pipeline e scrapers
  
  Gerados pelo implantação:
    deploy/
      municipio_ativo.json     ← qual município está ativo
      ubatuba/
        deteccao.json          ← resultado da detecção
        config.py              ← config gerado
      caraguatatuba/
        deteccao.json
        config.py
      ...


PRÓXIMOS PASSOS (roadmap):
===========================

  [x] Fase 1: Diário Oficial
      - implantacao.py (detecção + GUI)
      - scraper_universal.py (4 estratégias)
      - scraper_factory.py (ponte)
      - ExtratorPDF (8 estratégias de encontrar PDF)
  
  [ ] Fase 2: Câmara Municipal
      - Detector de site da Câmara (mais variado que DO)
      - Estratégias: Playwright, SAPL, Portal Modelo, etc.
      - Muitas câmaras usam SAPL (sistema padronizado)
  
  [ ] Fase 3: Conselhos Municipais
      - Geralmente no próprio site da prefeitura
      - Menos padronizado, mais artesanal
  
  [ ] Fase 4: GUI unificada
      - Integrar implantação dentro do povo.py
      - Selector de município no painel principal
      - Multi-município simultâneo
"""

# Este arquivo é documentação. Não executa nada.
# Coloque junto com os demais arquivos do P.O.V.O.
