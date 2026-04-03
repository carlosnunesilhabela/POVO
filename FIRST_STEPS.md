# PRIMEIROS PASSOS — P.O.V.O.
### Painel de Observacao e Visibilidade Oficial
**v2.1 pre-alpha**

---

## Rodando pela primeira vez

### Via PowerShell (metodo principal)

```powershell
cd caminho\para\ilhabela-monitor
.\.venv\Scripts\Activate.ps1
python povo.py
```

### Via Anaconda Prompt (metodo alternativo)

```
cd caminho\para\ilhabela-monitor
conda activate povo
python povo.py
```

Acesse **http://localhost:5000** no navegador. Na primeira execucao, voce vera a tela de selecao de municipio.

Se preferir pular a selecao, defina `POVO_MUNICIPIO=ilhabela` no arquivo `.env`.

---

## Cenario 1 — Relatorios ja disponiveis

Se o repositorio ja possui relatorios publicados para o municipio selecionado:

1. Selecione o municipio na tela inicial
2. Execute a sincronizacao:
   ```
   python sync.py
   ```
   O sync baixa os relatorios da branch `dados` do repositorio GitHub.
3. Abra o painel e navegue pelos destaques, alertas e relatorios

**Nenhuma chave de API e necessaria para navegar pelos relatorios existentes.**

O painel exibe:
- **Destaques recentes** — alertas classificados por relevancia
- **Camara** — estatisticas de acompanhamento legislativo
- **Conselhos Municipais** — status dos conselhos, deliberacoes, quorum
- **Diario Oficial** — contagem acumulada por categoria
- **Relatorios gerados** — lista completa

Voce tambem pode usar a ferramenta **Licitacoes** sem API key:
- Buscar editais por periodo (licitacao, compra direta, chamamento publico)
- Filtrar por natureza (Obra, Aquisicao, Servico) e setor (Saude, Educacao...)
- Obter detalhes (valor estimado, julgamento) via regex — sem custo
- Ordenar por data ou valor
- A extracao de valor via IA (LLM) requer API key

---

## Cenario 2 — Instalacao limpa, do zero

Voce precisara de uma chave da API Anthropic (Claude).

### Passo 1 — Configure a API key

1. Crie uma conta em [console.anthropic.com](https://console.anthropic.com)
2. Gere uma API key
3. Edite o arquivo `.env`:
   ```
   ANTHROPIC_API_KEY=sua-chave-aqui
   ```

### Passo 2 — Baixe a base de documentos

```
python baixar_base.py
```

Este script baixa automaticamente os documentos iniciais: edicoes do Diario Oficial, atas da Camara e base legal de referencia (Lei Organica, Plano Diretor, etc.).

### Passo 3 — Analise os documentos

No painel, clique em **Atualizar Local**. O P.O.V.O. processa os PDFs em disco, envia o texto para a IA e gera os relatorios.

| Tipo | Tempo estimado | Custo estimado (API) |
|------|---------------|---------------------|
| Diario Oficial (1 edicao) | 1-3 min | ~R$ 0,15-0,35 |
| Ata da Camara (1 sessao) | 2-4 min | ~R$ 0,20-0,40 |
| Licitacoes — busca + detalhes (regex) | 1-2 min | R$ 0 (sem IA) |
| Licitacoes — extracao de valor via LLM (por edital) | ~10s | ~R$ 0,01-0,03 |

Os PDFs baixados incluem hash SHA256 para verificacao de integridade.

### Passo 4 — Explore

Clique em qualquer relatorio para ver a analise completa. Use o botao **Detalhar** para aprofundar pontos de atencao.

---

## Reportando erros

O painel possui um botao de reporte de erros na interface. Use-o para sinalizar problemas encontrados durante a navegacao — analises incorretas, falhas de extracao, dados faltantes ou qualquer comportamento inesperado. Os reportes ajudam a melhorar o sistema.

---

## Adaptando para outro municipio

O P.O.V.O. suporta multiplos municipios sem duplicar codigo.

1. Defina o municipio desejado:
   ```
   POVO_MUNICIPIO=nome-do-municipio
   ```
   Ou selecione na tela inicial ao executar `python povo.py`.

2. A configuracao especifica de cada municipio fica em `deploy/{slug}/config.py`. Para adicionar um novo municipio, crie a pasta correspondente com seu arquivo de configuracao. Use o assistente de implantacao para facilitar:
   ```
   python implantacao.py
   ```
   Acesse em **http://localhost:5001** e siga as instrucoes.

Nao e necessario copiar ou duplicar arquivos `.py` — o codigo e unico, e cada municipio tem apenas sua configuracao e dados em `deploy/{slug}/`.

---

## Painel administrativo

Para funcoes de administracao (gestao de municipios, configuracoes avancadas):

```
python admin.py
```

Acesse em **http://localhost:9000**. Requer autenticacao via `POVO_ADMIN_KEY` no `.env`.

---

## Precisa de ajuda?

Consulte `LEIA-ME.md` para instrucoes de instalacao.
Leia `ETHICS.md` para entender como as analises sao geradas.

---

*P.O.V.O. v2.1 pre-alpha | AGPL-3.0*
