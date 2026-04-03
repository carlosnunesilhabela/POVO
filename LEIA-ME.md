# P.O.V.O.
### Painel de Observacao e Visibilidade Oficial
**Monitoramento civico de atos publicos municipais — v2.1 pre-alpha**

---

## O que e o P.O.V.O.

Sistema que coleta documentos publicos de municipios brasileiros (Diario Oficial, Camara Municipal, Conselhos), extrai texto de PDFs, analisa com IA e gera relatorios estruturados. Neutro na linguagem, incisivo nos dados.

---

## Instalacao

### Metodo 1 — PowerShell + pip (recomendado)

1. Instale o [Python 3.12](https://www.python.org/downloads/) (marque "Add to PATH")
2. Abra o PowerShell e navegue ate a pasta do projeto:
   ```powershell
   cd caminho\para\ilhabela-monitor
   ```
3. Crie e ative o ambiente virtual:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
4. Instale as dependencias:
   ```powershell
   pip install -r requirements.txt
   playwright install chromium
   ```

### Metodo 2 — Anaconda (alternativa)

1. Instale o [Anaconda](https://www.anaconda.com/download)
2. Abra o **Anaconda Prompt** e navegue ate a pasta do projeto:
   ```
   cd caminho\para\ilhabela-monitor
   ```
3. Crie e ative o ambiente:
   ```
   conda env create -f environment.yml
   conda activate povo
   playwright install chromium
   ```

---

## Configuracao

Copie `.env.example` para `.env` e edite:

```
ANTHROPIC_API_KEY=sua-chave-aqui
```

Opcional — definir o municipio padrao (evita a tela de selecao):

```
POVO_MUNICIPIO=ilhabela
```

A chave de API so e necessaria para gerar novos relatorios. Para navegar relatorios ja existentes, nao precisa de chave.

---

## Como rodar

```
python povo.py
```

Na primeira execucao, selecione o municipio na tela inicial. O painel abre em **http://localhost:5000**.

Para sincronizar relatorios ja publicados no repositorio (sem precisar de API key):

```
python sync.py
```

---

## Para administradores

O painel administrativo roda na porta 9000:

```
python admin.py
```

Requer a variavel `POVO_ADMIN_KEY` configurada no `.env`. Acesse em **http://localhost:9000**.

---

## Estrutura das pastas

```
povo/
├── data/
│   ├── pdfs/               -- PDFs baixados (com hash SHA256 de integridade)
│   │   ├── camara/         -- Atas da Camara
│   │   ├── conselhos/      -- Documentos dos Conselhos Municipais
│   │   └── base_legal/     -- Leis de referencia
│   └── reports/            -- Relatorios gerados (JSON + Markdown)
├── deploy/
│   └── {slug}/             -- Configuracao por municipio (config.py + dados)
├── povo.py                 -- Interface web principal (porta 5000)
├── admin.py                -- Painel administrativo (porta 9000)
├── sync.py                 -- Sincroniza relatorios e licitacoes do repositorio
├── analyzer.py             -- Analise com IA (Claude Sonnet)
├── licitacoes_scraper.py   -- Scraper de licitacoes (regex + fallback LLM)
├── paginas_amarelas.py     -- Scraper de contatos publicos
├── config.py               -- Configuracao centralizada
├── ETHICS.md               -- Codigo etico
└── .env                    -- Chaves de API (nao compartilhe)
```

---

## Proximos passos

Consulte `FIRST_STEPS.md` para um guia detalhado da primeira execucao.

Leia `ETHICS.md` para entender os principios que guiam as analises geradas pela IA.

---

*P.O.V.O. v2.1 pre-alpha | AGPL-3.0*
