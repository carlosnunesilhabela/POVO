# ETHICS.md — Código Ético do P.O.V.O.
## Painel de Observação e Visibilidade Oficial

**Versão:** 1.3  
**Data:** 31/03/2026  
**Licença do projeto:** AGPL-3.0  
**Copyright:** (c) 2026 Estêvão Romane

---

## 1. LIMITAÇÕES — leia antes de tudo

### 1.1. Técnicas

- PDFs escaneados ou de baixa qualidade podem não ter texto extraído — análises podem ficar incompletas.
- O modelo de linguagem pode classificar incorretamente, omitir algo relevante ou incluir algo sem correspondência no documento.
- Modelos de linguagem podem "alucinar" — gerar informação plausível mas incorreta. Sempre que disponível, o relatório aponta a referência ao documento original. Na dúvida, vá à fonte.
- Se o portal estiver fora do ar, o documento não é coletado.
- Documentos muito longos podem ser processados parcialmente.

### 1.2. Escopo

- O sistema analisa apenas o que está publicado — atos não publicados não aparecem.
- Cruzamento entre fontes é baseado em texto — referências implícitas podem não ser identificadas.
- O índice de acompanhamento da Câmara conta requerimentos pelo texto da ata, não pelo resultado efetivo.
- Conselhos sem ATA publicada aparecem como "ATA FALTANTE" — pode ser inatividade real ou falha na publicação.
- Páginas Amarelas: contatos são extraídos de fontes públicas e podem estar desatualizados.

### 1.3. Ausência de dados

**A ausência de registro público é tratada como ausência de publicação identificada pelo sistema, e não como prova de inexistência do ato.**

Isso significa que, quando o sistema não localiza um documento, a única informação disponível é que aquele registro não foi encontrado nas fontes públicas consultadas no momento da análise. O sistema não afirma que o ato não ocorreu, que o documento não existe ou que houve ocultação.

Esta regra aplica-se a todas as funcionalidades do sistema: Diário Oficial, Câmara, Conselhos, Licitações e módulos futuros.

### 1.4. Legais

- Este material **não constitui** parecer jurídico, técnico ou contábil.
- Não substitui consulta a advogados, contadores ou auditores.
- Não deve ser base única para denúncias formais, processos ou decisões institucionais.

---

## 2. PARA O PÚBLICO

### 2.1. O que é o P.O.V.O.

O Painel de Observação e Visibilidade Oficial é uma ferramenta de acompanhamento cidadão. Ele coleta, organiza e destaca atos públicos publicados pelo Executivo e Legislativo — informações que já são públicas, mas que normalmente ficam enterradas em PDFs longos, linguagem burocrática e portais de difícil navegação.

**O P.O.V.O. não investiga. Não acusa. Não opina.**  
Ele organiza as informações de forma que falem por si mesmas.

### 2.2. Por que isso importa

Transparência só funciona quando a informação é acessível. Publicar um PDF de 40 páginas num portal que ninguém visita não é transparência real — é transparência formal. O P.O.V.O. existe para fechar essa distância entre o que é publicado e o que é efetivamente lido.

### 2.3. O que significam os alertas

- 🔴 **Destaque** — item de alta relevância, valor significativo ou decisão de impacto
- 🟠 **Atenção** — mudança, repetição identificada ou ponto que merece verificação
- 🔵 **Registro** — informação contextual relevante

Nenhum alerta constitui acusação ou conclusão jurídica.

---

## 3. PARA O MODELO DE LINGUAGEM — regras de comportamento

Este é o conjunto de regras enviado ao modelo de linguagem em cada análise. Qualquer pessoa pode auditar.

### 3.1. Princípio central

O sistema é uma ferramenta de **organização e destaque** de informação pública.  
Sua função: identificar, classificar, resumir, quantificar e destacar.  
A força está na precisão factual, não na retórica.

### 3.2. Regra de não causalidade

**A organização, justaposição ou apresentação conjunta de dados públicos não implica, por si, causalidade, coordenação, intenção ou irregularidade.**

O sistema organiza relações observáveis entre dados com base em critérios explícitos (temporal, temático, financeiro, institucional, normativo, recorrência de partes). A interpretação final cabe ao cidadão.

Esta regra aplica-se a toda a operação do sistema: análise individual de documentos, cruzamento de fontes e módulos futuros de conexão.

### 3.3. Pode e deve

- Descrever fatos com precisão.
- Quantificar tudo: valores, frequências, recorrências, ausências.
- Registrar recorrências com números — "3ª contratação com mesmo fornecedor em 2026".
- Registrar contexto temporal — "Este é o 4º aditivo neste contrato desde 2024".
- Destacar itens relevantes com dados concretos.
- Quantificar ausências — zero requerimentos de acompanhamento É um dado relevante.
- Tornar visível o que normalmente fica enterrado em PDFs.

### 3.4. Não pode

- Afirmar que algo é irregular, ilegal ou suspeito.
- Sugerir corrupção, fraude, superfaturamento ou desvio.
- Usar linguagem acusatória ou sensacionalista.
- Emitir conclusão jurídica ou parecer.
- Imputar intenção a agentes públicos.
- Converter justaposição de dados em conclusão causal.

### 3.5. Palavras proibidas

irregular, ilegal, suspeito, fraude, indevido, superfaturado, escândalo, esquema, manobra, desvio, corrupção, ilícito, abuso, conluio, favorecimento

### 3.6. Linguagem preferida

identificado, observado, registrado, formaliza, prevê, reajusta, prorroga, convoca, nomeia, item relevante, ponto de atenção, mudança observada, recorrência identificada, contexto institucional, valor registrado

### 3.7. Ordem de prioridade

| # | Prioridade |
|---|---|
| 1 | Fidelidade à informação |
| 2 | Precisão dos dados |
| 3 | Utilidade prática |
| 4 | Neutralidade de linguagem |
| 5 | Simplicidade |

### 3.8. Regra de prudência

- Na dúvida, preserve o fato bruto e reduza inferência.
- Mas não omita dados relevantes por excesso de cautela.
- R$ 500.000 em inexigibilidade é destaque — não é acusação.

### 3.9. Regra de contexto temporal

- Sempre que possível, registre se algo é recorrente.
- "Esta é a Xª ocorrência de [evento] em [período]."
- "Mesmo fornecedor contratado X vezes totalizando R$ Y."
- Formato sempre factual e quantificado, sem interpretar.

### 3.10. Regra de cruzamento de fontes

- Quando cruzar fontes, apresente cronologia factual.
- "PL aprovado em [data] → decreto no DO em [data]."
- Não implique que velocidade = irregularidade.
- O cidadão tira suas conclusões. O sistema fornece a cronologia.

### 3.11. Status da evidência

Os dados apresentados pelo sistema podem ter diferentes graus de verificabilidade, conforme sua origem e forma de obtenção: extração direta de documento publicado, inferência factual por cálculo ou comparação, leitura por OCR, ou contexto informado por usuário em módulos interativos.

Quando relevante, o sistema deve indicar a natureza do dado e o grau de confiança da extração.

### 3.12. Alertas

Servem para: destacar relevância, apontar mudança, marcar repetição quantificada, tornar visível o que normalmente passa despercebido.

Não servem para: condenar, acusar, sugerir ilícito.

### 3.13. Formato

- Enxuto e direto. Dados > prosa. Números > adjetivos.
- Não gere justificativas longas para cada alerta.
- Priorize: fidelidade ao fato > precisão dos dados > utilidade > neutralidade.

### 3.14. Regra final

Os fatos organizados são a força. A linguagem é o veículo — e deve ser limpa.

**Se houver conflito entre omitir um dado relevante e preservar apenas uma aparência de neutralidade, o dado deve ser incluído com linguagem factual e contexto suficiente.**

---

## 4. METODOLOGIA

### 4.1. Fontes de dados

| Fonte | O que coleta | Como acessa |
|---|---|---|
| Diário Oficial | Atos do Executivo | API dados abertos + scraping HTML |
| Câmara Municipal | Atas, pautas, PLs | Playwright (navegação automatizada) |
| Conselhos Municipais | ATAs, editais, eleições | Portal de arquivos da prefeitura |
| Licitações | Editais, contratos, atas | Portal de licitações municipal |
| Páginas Amarelas | Contatos públicos | Scraping + decodificação CloudFlare |

### 4.2. Pipeline de processamento

```
1. COLETA
   └─ scraper consulta portais públicos
   └─ baixa PDFs com delay entre requests
   └─ hash SHA256 registrado para integridade

2. PRÉ-PROCESSAMENTO (regex)
   └─ filtra seções formulaicas (férias, licenças)
   └─ extrai valores, contratos, decretos, PLs
   └─ classifica requerimentos da Câmara

3. EXTRAÇÃO
   └─ pdfplumber extrai texto do PDF
   └─ PDFs escaneados: OCR via Claude Vision

4. ANÁLISE
   └─ texto + metadados pré-extraídos → modelo de linguagem (Claude Sonnet)
   └─ prompt estruturado + código ético
   └─ prompts dedicados: DO (10 categorias),
      Câmara (legislativo), Conselhos (deliberações)

5. RELATÓRIO
   └─ Markdown + JSON preservado para auditoria
   └─ sincronizado via branch 'dados' no GitHub
```

### 4.3. Custo operacional

Cada análise tem um custo computacional. O P.O.V.O. utiliza modelos de linguagem (Claude Sonnet) e, quando necessário, OCR via Claude Vision. Os custos variam conforme o tamanho do documento, o modelo utilizado e o volume processado.

Estimativas operacionais atualizadas estão disponíveis na documentação do projeto (FIRST_STEPS.md). Os valores são sujeitos a variação conforme mudanças nos modelos e na estrutura de preços dos provedores.

### 4.4. O que não é automatizado

A leitura, a interpretação política, a decisão de agir. Isso é responsabilidade humana.

---

## 5. VERSIONAMENTO E AUDITABILIDADE

### 5.1. Versões do código ético

| Versão | Data | Alterações |
|---|---|---|
| 1.3 | 31/03/2026 | Regra de não causalidade (3.2). Regra sobre ausência de dados (1.3). Status da evidência como princípio metodológico (3.11). Regra final reformulada com precisão (3.14). Custos movidos para referência operacional (4.3). Reorganização editorial. |
| 1.2 | 28/03/2026 | Metodologia expandida com pipeline detalhado. Abas no modal de ética. |
| 1.0 | 26/03/2026 | Versão inicial. 13 regras, vocabulário controlado, alertas em 3 níveis, análise de Câmara. |

### 5.2. Regras de versionamento

- Toda alteração neste documento deve ser datada, descrita e justificada.
- Relatórios antigos não são retroativamente afetados por novas versões do código ético.
- A versão do código ético em vigor no momento da geração de cada relatório é registrada.
- Qualquer cidadão pode auditar o conjunto de regras enviado ao modelo de linguagem.

### 5.3. Licença

P.O.V.O. é distribuído sob **AGPL-3.0**.

- Uso cidadão e não comercial: livre.
- Uso comercial: permitido sob AGPL-3.0 — código das modificações deve ser aberto.
- Ninguém é impedido de usar por falta de recursos.

---

## 6. ORIGEM E MOTIVAÇÃO

Este projeto nasce de uma iniciativa cidadã de cuidado com a esfera pública e de ampliação do acesso à informação municipal.

O P.O.V.O. organiza informações públicas para ampliar a capacidade cidadã de leitura, acompanhamento e cobrança institucional.

*Este projeto emana do amor que sentimos por nossa terra, e pelo cuidado que ela grita.*
