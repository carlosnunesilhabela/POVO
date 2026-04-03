# INSTALAÇÃO — P.O.V.O.
### Painel de Observação e Visibilidade Oficial
**v2.1 pre-alpha**

---

## Requisitos do sistema

| Item | Mínimo | Recomendado |
|------|--------|-------------|
| Sistema operacional | Windows 10 / macOS 12 / Ubuntu 20.04 | Windows 11 / Ubuntu 22.04 |
| Python | 3.11 | 3.12 |
| RAM | 4 GB | 8 GB |
| Disco | 500 MB livres | 2 GB (para PDFs acumulados) |
| Internet | Necessária para busca de editais | — |

---

## Opção A — pip + venv (recomendado)

### 1. Crie o ambiente virtual
```
python -m venv .venv
```

### 2. Ative o ambiente
```
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Windows CMD
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate
```

### 3. Instale as dependências
```
pip install -r requirements.txt
```

### 4. Instale o Tesseract OCR (recomendado)

O Tesseract permite ler PDFs escaneados sem usar a API paga do Claude. Sem ele, PDFs de imagem vao direto pro Claude Vision (mais caro).

**Windows:** Baixe e instale de https://github.com/UB-Mannheim/tesseract/wiki — marque "Add to PATH" durante a instalacao. Inclua o pacote de idioma portugues.

**macOS:** `brew install tesseract tesseract-lang`

**Ubuntu/Debian:** `sudo apt install tesseract-ocr tesseract-ocr-por`

Para verificar: `tesseract --version`

### 5. Instale o navegador do Playwright
```
playwright install chromium
```
Necessário apenas para buscar atas da Câmara e vereadores. O painel funciona sem ele.

### 6. Configure o ambiente
```
copy .env.example .env       # Windows
cp .env.example .env         # macOS/Linux
```
Edite o `.env`:
- `ANTHROPIC_API_KEY` — **obrigatória para análise com IA**. Obtenha em https://console.anthropic.com
- Sem a key: busca de licitações, detalhes via regex, navegação e sync funcionam normalmente.

---

## Opção B — Anaconda (alternativa)

### 1. Instale o Anaconda
Baixe em: https://www.anaconda.com/download

### 2. Pelo Anaconda Prompt
```
cd caminho\para\ilhabela-monitor
conda env create -f environment.yml
conda activate povo
playwright install chromium
```

### 3. Configure o .env (mesmo passo da Opção A)

### Instalador automático (Windows, Anaconda)
```
instalar.bat
```
Faz todos os passos acima automaticamente.

---

## Verificação da instalação

Com o ambiente ativo:
```
python -c "import flask, anthropic, requests, pdfplumber; print('OK')"
```
Se imprimir `OK`, tudo instalado corretamente.

---

## Estrutura de pastas

```
ilhabela-monitor/
├── povo.py                 ← Interface web principal (porta 5000)
├── admin.py                ← Painel administrativo (porta 9000)
├── sync.py                 ← Sincroniza dados do repositório
├── analyzer.py             ← Análise com IA (Claude Sonnet)
├── licitacoes_scraper.py   ← Scraper de licitações (regex + LLM)
├── camara_scraper.py       ← Scraper da Câmara (Playwright)
├── conselhos_scraper.py    ← Scraper dos Conselhos Municipais
├── paginas_amarelas.py     ← Scraper de contatos públicos
├── scraper.py              ← Scraper do Diário Oficial
├── extractor.py            ← Extração de texto de PDFs
├── config.py               ← Configuração centralizada
├── deploy/
│   └── {slug}/             ← Config por município (config.py + deteccao.json)
├── data/                   ← Dados locais (criados automaticamente)
│   ├── pdfs/               ← PDFs baixados
│   ├── reports/            ← Relatórios gerados
│   └── licitacoes/         ← Índice de licitações
├── .env                    ← Suas chaves (não incluído no repo)
├── .env.example            ← Modelo do .env
├── requirements.txt
├── environment.yml
├── ETHICS.md
├── LICENSE
└── FIRST_STEPS.md
```

As pastas `data/` são criadas automaticamente na primeira execução.

---

## Problemas comuns

**`playwright install` falha no Windows**
Execute o terminal como Administrador.

**`ModuleNotFoundError` ao rodar povo.py**
Certifique-se de que o ambiente está ativo (`.venv\Scripts\activate` ou `conda activate povo`).

**PDF baixado mas aparece vazio no relatório**
O PDF pode ser escaneado (imagem). O P.O.V.O. usa um pipeline de 3 tiers:
1. Texto nativo (pdfplumber/PyPDF2) — gratis
2. OCR local (Tesseract) — gratis, se instalado
3. Claude Vision (API) — pago, ultimo recurso
Se o Tesseract nao estiver instalado, pula direto pro tier 3. Instalar o Tesseract reduz muito o custo.

**Erro de crédito na API**
Verifique o saldo em https://console.anthropic.com. Cada análise consome tokens — veja os custos estimados em FIRST_STEPS.md.

**Site da Câmara retorna erro**
Normal — o site bloqueia requests diretos. O P.O.V.O. usa Playwright para contornar. Certifique-se de que o Playwright está instalado.

**`conda env create` falha com "environment already exists"**
```
conda env update -f environment.yml --prune
```

---

## Desinstalação

```
# pip/venv
deactivate
rm -rf .venv     # ou apague a pasta .venv manualmente

# Anaconda
conda deactivate
conda env remove -n povo
```

---

*P.O.V.O. v2.1 pre-alpha — AGPL-3.0*
