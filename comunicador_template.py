"""
Template HTML do Comunicador — interface editorial para geração de conteúdo público.
Visual escuro intermediário, distinto do painel principal do P.O.V.O.
"""

COMUNICADOR_TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>P.O.V.O. Comunicador — {{ municipio }}/{{ uf }}</title>
<style>
* { margin:0; padding:0; box-sizing:border-box; }

:root {
  --bg: #1a1e2a;
  --surface: #222738;
  --surface2: #2a3045;
  --border: #353b50;
  --text: #d4d8e3;
  --text2: #9aa0b4;
  --text3: #646b80;
  --accent: #5b8af5;
  --accent-light: #2a3558;
  --green: #4ead6b;
  --green-light: #1e3a2a;
  --amber: #d4a33e;
  --amber-light: #3a3020;
  --red: #d45555;
  --red-light: #3a2020;
  --card-bg: #0f172a;
  --card-text: #e2e8f0;
  --card-accent: #38bdf8;
}

body {
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}

/* === HEADER === */
.header {
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 12px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 100;
}
.header-left { display: flex; align-items: center; gap: 12px; }
.header-logo { font-size: 14px; font-weight: 700; color: var(--accent); letter-spacing: 1px; }
.header-logo span { color: var(--text3); font-weight: 400; }
.header-city { font-size: 13px; color: var(--text2); padding: 4px 10px; background: var(--surface2); border-radius: 4px; }
a.back-link { font-size: 12px; color: var(--text3); text-decoration: none; padding: 6px 12px; border: 1px solid var(--border); border-radius: 4px; }
a.back-link:hover { background: var(--surface2); color: var(--text); }

/* === LAYOUT === */
.layout { display: grid; grid-template-columns: 280px 1fr 380px; gap: 0; height: calc(100vh - 52px); }

/* === SIDEBAR === */
.sidebar { background: var(--surface); border-right: 1px solid var(--border); padding: 16px; overflow-y: auto; }
.sidebar h3 { font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px; color: var(--text3); margin-bottom: 12px; }

.btn { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border: none; border-radius: 6px; font-size: 13px; font-weight: 500; cursor: pointer; transition: all 0.15s; font-family: inherit; }
.btn-primary { background: var(--accent); color: #fff; }
.btn-primary:hover { background: #4070d8; }
.btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
.btn-outline { background: transparent; border: 1px solid var(--border); color: var(--text2); }
.btn-outline:hover { background: var(--surface2); }
.btn-green { background: var(--green); color: #fff; }
.btn-green:hover { background: #3d9a5a; }
.btn-sm { padding: 5px 10px; font-size: 12px; }
.btn-full { width: 100%; justify-content: center; }

.gerar-section { margin-bottom: 20px; }
.gerar-section label { display: block; font-size: 12px; color: var(--text2); margin-bottom: 4px; }
.gerar-section input, .gerar-section select {
  width: 100%; padding: 7px 10px; border: 1px solid var(--border); border-radius: 4px;
  font-size: 13px; font-family: inherit; background: var(--bg); color: var(--text); margin-bottom: 8px;
}

.rascunho-lista { margin-top: 16px; }
.rascunho-item { padding: 10px; border: 1px solid var(--border); border-radius: 6px; margin-bottom: 6px; cursor: pointer; transition: all 0.15s; }
.rascunho-item:hover { background: var(--surface2); }
.rascunho-item.active { border-color: var(--accent); background: var(--accent-light); }
.rascunho-item .ri-tipo { font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; color: var(--accent); font-weight: 600; }
.rascunho-item .ri-data { font-size: 12px; color: var(--text2); }
.rascunho-item .ri-cards { font-size: 11px; color: var(--text3); }

/* Pesos */
.pesos-section { margin-top: 20px; border-top: 1px solid var(--border); padding-top: 16px; }
.peso-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.peso-row label { flex: 1; font-size: 11px; color: var(--text2); }
.peso-row input[type="range"] { width: 80px; accent-color: var(--accent); }
.peso-row .peso-val { width: 28px; text-align: right; font-size: 11px; color: var(--text3); font-family: 'JetBrains Mono', monospace; }

/* === EDITOR CENTRAL === */
.editor { padding: 20px; overflow-y: auto; background: var(--bg); }
.editor-empty { display: flex; align-items: center; justify-content: center; height: 100%; color: var(--text3); font-size: 14px; text-align: center; }

/* Tabs */
.editor-tabs { display: flex; gap: 0; margin-bottom: 16px; border-bottom: 1px solid var(--border); }
.editor-tab {
  padding: 8px 16px; font-size: 12px; font-weight: 500; color: var(--text3);
  cursor: pointer; border-bottom: 2px solid transparent; transition: all 0.15s; font-family: inherit;
  background: none; border-top: none; border-left: none; border-right: none;
}
.editor-tab:hover { color: var(--text); }
.editor-tab.active { color: var(--accent); border-bottom-color: var(--accent); }

.tab-panel { display: none; }
.tab-panel.active { display: block; }

.editor-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px; }
.editor-header h2 { font-size: 16px; font-weight: 600; }
.editor-actions { display: flex; gap: 6px; }

/* Card editor */
.card-editor {
  background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  padding: 14px; margin-bottom: 10px; position: relative; cursor: grab; transition: box-shadow 0.15s;
}
.card-editor:hover { box-shadow: 0 2px 8px rgba(0,0,0,0.15); }
.card-editor.dragging { opacity: 0.5; }
.card-editor .card-num {
  position: absolute; top: 10px; left: -8px; width: 22px; height: 22px;
  background: var(--accent); color: #fff; border-radius: 50%;
  display: flex; align-items: center; justify-content: center; font-size: 11px; font-weight: 700;
}
.card-editor .card-meta { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.card-editor .card-cat { font-size: 10px; text-transform: uppercase; letter-spacing: 1px; color: var(--accent); font-weight: 600; }
.card-editor .card-peso { font-size: 10px; color: var(--text3); font-family: 'JetBrains Mono', monospace; }
.card-editor .card-actions {
  position: absolute; top: 8px; right: 8px; display: flex; gap: 4px;
}
.card-editor .card-actions button {
  background: none; border: 1px solid var(--border); color: var(--text3); cursor: pointer;
  font-size: 11px; padding: 2px 7px; border-radius: 4px; font-family: inherit;
}
.card-editor .card-actions button:hover { background: var(--surface2); color: var(--text); }
.card-editor .card-actions .card-remove:hover { background: var(--red-light); color: var(--red); border-color: var(--red); }

.card-editor input.card-titulo {
  width: 100%; border: none; border-bottom: 1px solid var(--border); font-size: 14px; font-weight: 600;
  padding: 4px 0; margin-bottom: 6px; background: transparent; font-family: inherit; color: var(--text);
}
.card-editor textarea.card-corpo {
  width: 100%; border: none; border-bottom: 1px solid var(--border); font-size: 13px;
  padding: 4px 0; resize: vertical; min-height: 48px; background: transparent;
  font-family: inherit; color: var(--text); line-height: 1.5;
}
.card-editor .card-fonte { font-size: 11px; color: var(--text3); margin-top: 6px; }

/* WhatsApp editor */
.whatsapp-editor { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 14px; margin-top: 16px; }
.whatsapp-editor h4 { font-size: 12px; text-transform: uppercase; letter-spacing: 1px; color: var(--green); margin-bottom: 8px; }
.whatsapp-editor textarea {
  width: 100%; min-height: 160px; border: 1px solid var(--border); border-radius: 4px;
  padding: 10px; font-size: 13px; font-family: inherit; resize: vertical;
  background: var(--bg); color: var(--text); line-height: 1.6;
}

/* === ITEM SELECTOR TAB === */
.item-list { max-height: calc(100vh - 220px); overflow-y: auto; }
.item-row {
  display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px;
  border: 1px solid var(--border); border-radius: 6px; margin-bottom: 6px;
  transition: all 0.15s; cursor: pointer;
}
.item-row:hover { background: var(--surface2); }
.item-row.selected { border-color: var(--accent); background: var(--accent-light); }
.item-row input[type="checkbox"] { margin-top: 3px; accent-color: var(--accent); }
.item-row .item-info { flex: 1; min-width: 0; }
.item-row .item-titulo { font-size: 13px; font-weight: 500; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.item-row .item-sub { font-size: 11px; color: var(--text3); margin-top: 2px; }
.item-row .item-peso-badge {
  font-size: 10px; padding: 2px 6px; border-radius: 3px; font-weight: 600;
  font-family: 'JetBrains Mono', monospace; flex-shrink: 0;
}
.item-row .item-peso-badge.high { background: var(--green-light); color: var(--green); }
.item-row .item-peso-badge.mid { background: var(--amber-light); color: var(--amber); }
.item-row .item-peso-badge.low { background: var(--surface2); color: var(--text3); }
.selector-actions { display: flex; gap: 8px; margin-bottom: 12px; align-items: center; }
.selector-actions .sel-count { font-size: 12px; color: var(--text3); margin-left: auto; }

/* === PREVIEW === */
.preview { background: var(--surface); border-left: 1px solid var(--border); padding: 16px; overflow-y: auto; }
.preview h3 { font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px; color: var(--text3); margin-bottom: 12px; }

.insta-preview { width: 100%; max-width: 340px; margin: 0 auto 20px; }
.insta-card {
  width: 100%; aspect-ratio: 1; background: #0c1220; border-radius: 8px;
  margin-bottom: 8px; display: flex; flex-direction: column;
  position: relative; overflow: hidden;
}
.insta-card .ic-sidebar {
  position: absolute; top: 0; left: 0; width: 4px; height: 100%;
  background: linear-gradient(180deg, #38bdf8 0%, #2563eb 100%);
}
.insta-card .ic-header {
  display: flex; justify-content: space-between; align-items: center;
  padding: 18px 20px 0 20px;
}
.insta-card .ic-logo-area {
  font-family: 'JetBrains Mono', 'Courier New', monospace;
  font-size: 11px; font-weight: 700; color: #38bdf8; letter-spacing: 2px;
}
.insta-card .ic-logo-sub {
  font-size: 7px; color: #475569; letter-spacing: 1px; font-weight: 400; margin-top: 1px;
}
.insta-card .ic-badge {
  font-size: 8px; text-transform: uppercase; letter-spacing: 2px; font-weight: 600;
  color: #0c1220; background: #38bdf8; padding: 3px 8px; border-radius: 3px;
}
.insta-card .ic-content { flex: 1; padding: 16px 20px; display: flex; flex-direction: column; justify-content: center; }
.insta-card .ic-title {
  font-size: 17px; font-weight: 700; color: #e2e8f0; line-height: 1.35;
  margin-bottom: 10px;
}
.insta-card .ic-body { font-size: 12px; color: #94a3b8; line-height: 1.6; }
.insta-card .ic-valor {
  font-size: 22px; font-weight: 800; color: #facc15; margin-top: 12px;
  font-family: 'JetBrains Mono', monospace; letter-spacing: 1px;
}
.insta-card .ic-footer {
  display: flex; justify-content: space-between; align-items: center;
  padding: 0 20px 14px 20px; border-top: 1px solid #1e293b; margin-top: auto; padding-top: 10px;
}
.insta-card .ic-fonte { font-size: 9px; color: #475569; }
.insta-card .ic-municipio { font-size: 9px; color: #475569; text-align: right; }
.insta-dots { display: flex; justify-content: center; gap: 6px; margin: 8px 0 16px; }
.insta-dots .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--border); cursor: pointer; }
.insta-dots .dot.active { background: var(--accent); }

.wa-preview { background: #1a2e1a; border-radius: 8px; padding: 16px; max-width: 340px; margin: 0 auto; }
.wa-bubble {
  background: #1f4a2a; border-radius: 8px; padding: 10px 12px;
  font-size: 13px; line-height: 1.6; color: #d4e8d4; white-space: pre-wrap;
  word-wrap: break-word; box-shadow: 0 1px 1px rgba(0,0,0,0.15);
}
.wa-bubble .wa-time { font-size: 10px; color: #6a9a6a; text-align: right; margin-top: 4px; }

.export-section { margin-top: 16px; display: flex; flex-direction: column; gap: 6px; }

/* Status bar */
.status-bar {
  position: fixed; bottom: 0; left: 0; right: 0; background: var(--surface);
  border-top: 1px solid var(--border); padding: 6px 24px; font-size: 11px;
  color: var(--text3); display: flex; justify-content: space-between; z-index: 100;
}
.status-bar .status-msg { color: var(--green); }

/* Loading */
.loading-overlay {
  position: fixed; top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(26,30,42,0.88); display: none; align-items: center;
  justify-content: center; z-index: 500; flex-direction: column; gap: 12px;
}
.loading-overlay.active { display: flex; }
.spinner { width: 32px; height: 32px; border: 3px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: spin 0.8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* Dialogs */
.dialog-overlay {
  position: fixed; top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(15,18,28,0.85); display: none; align-items: center;
  justify-content: center; z-index: 400;
}
.dialog-overlay.active { display: flex; }
.dialog-box {
  background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  padding: 20px; max-width: 440px; width: 90%; max-height: 70vh; overflow-y: auto;
}
.dialog-box h3 { font-size: 14px; font-weight: 600; margin-bottom: 12px; color: var(--text); }
.dialog-box .dialog-desc { font-size: 12px; color: var(--text2); margin-bottom: 14px; line-height: 1.5; }
.dialog-box .dialog-actions { display: flex; gap: 8px; margin-top: 14px; }
.dialog-fill-item {
  display: flex; gap: 8px; align-items: center; padding: 8px 10px;
  border: 1px solid var(--border); border-radius: 4px; margin-bottom: 4px;
  cursor: pointer; font-size: 12px; transition: all 0.15s;
}
.dialog-fill-item:hover { background: var(--surface2); }
.dialog-fill-item .dfi-peso { font-size: 10px; color: var(--text3); font-family: 'JetBrains Mono', monospace; width: 24px; }
.dialog-fill-item .dfi-titulo { flex: 1; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dialog-fill-item .dfi-cat { font-size: 10px; color: var(--accent); text-transform: uppercase; }

/* Expand menu */
.expand-menu {
  position: absolute; right: 8px; top: 34px; background: var(--surface);
  border: 1px solid var(--border); border-radius: 6px; padding: 4px;
  z-index: 50; box-shadow: 0 4px 12px rgba(0,0,0,0.3); display: none;
}
.expand-menu.show { display: block; }
.expand-menu button {
  display: block; width: 100%; text-align: left; padding: 7px 12px;
  background: none; border: none; color: var(--text); font-size: 12px;
  cursor: pointer; border-radius: 4px; font-family: inherit; white-space: nowrap;
}
.expand-menu button:hover { background: var(--surface2); }
.expand-menu .em-desc { font-size: 10px; color: var(--text3); margin-top: 1px; }

@media (max-width: 1100px) { .layout { grid-template-columns: 240px 1fr 320px; } }
@media (max-width: 900px) {
  .layout { grid-template-columns: 1fr; height: auto; }
  .sidebar, .preview { border: none; border-bottom: 1px solid var(--border); }
}
</style>
</head>
<body>

<!-- HEADER -->
<div class="header">
  <div class="header-left">
    <div class="header-logo">P.O.V.O. <span>Comunicador</span></div>
    <div class="header-city">{{ municipio }}/{{ uf }}</div>
  </div>
  <div class="header-right">
    <a href="/" class="back-link">Voltar ao Painel</a>
  </div>
</div>

<!-- LAYOUT -->
<div class="layout">

  <!-- SIDEBAR -->
  <div class="sidebar">
    <h3>Gerar Conteudo</h3>
    <div class="gerar-section">
      <label>Edicao do DO</label>
      <input type="text" id="inp-edicao" placeholder="ex: 1795 (vazio = mais recente)">
      <button class="btn btn-primary btn-full" id="btn-gerar" onclick="gerarFlash()">
        Gerar Flash Diario
      </button>
    </div>

    <h3>Rascunhos Salvos</h3>
    <div id="rascunho-lista" class="rascunho-lista">
      <div style="color:var(--text3);font-size:12px">Nenhum rascunho ainda</div>
    </div>

    <div class="pesos-section">
      <h3>Pesos de Relevancia</h3>
      <div id="pesos-container"></div>
      <button class="btn btn-outline btn-sm btn-full" onclick="salvarPesos()" style="margin-top:8px">Salvar Pesos</button>
    </div>
  </div>

  <!-- EDITOR CENTRAL -->
  <div class="editor" id="editor-area">
    <div class="editor-empty" id="editor-empty">
      <div>
        <div style="font-size:32px;margin-bottom:8px">&#128240;</div>
        <div>Gere um flash diario para comecar</div>
        <div style="font-size:12px;margin-top:4px;color:var(--text3)">
          O comunicador transforma os dados do Diario Oficial<br>
          em conteudo pronto para Instagram e WhatsApp
        </div>
      </div>
    </div>
    <div id="editor-content" style="display:none">
      <!-- TABS -->
      <div class="editor-tabs">
        <button class="editor-tab active" onclick="mudarAba('cards')">Cards</button>
        <button class="editor-tab" onclick="mudarAba('selecionar')">Selecionar Itens</button>
      </div>

      <!-- TAB: CARDS -->
      <div class="tab-panel active" id="tab-cards">
        <div class="editor-header">
          <h2 id="editor-titulo">Flash Diario</h2>
          <div class="editor-actions">
            <button class="btn btn-outline btn-sm" onclick="adicionarCard()">+ Card</button>
            <button class="btn btn-primary btn-sm" onclick="salvarRascunho()">Salvar</button>
          </div>
        </div>
        <div id="cards-container"></div>
        <div class="whatsapp-editor">
          <h4>Texto WhatsApp</h4>
          <textarea id="wa-texto" oninput="atualizarPreviewWA()"></textarea>
        </div>
      </div>

      <!-- TAB: SELECIONAR ITENS -->
      <div class="tab-panel" id="tab-selecionar">
        <div class="selector-actions">
          <button class="btn btn-green btn-sm" onclick="criarCardsDosSelecionados()">Criar Cards dos Selecionados</button>
          <button class="btn btn-outline btn-sm" onclick="selecionarTodos()">Todos</button>
          <button class="btn btn-outline btn-sm" onclick="deselecionarTodos()">Nenhum</button>
          <span class="sel-count" id="sel-count">0 selecionados</span>
        </div>
        <div class="item-list" id="item-list">
          <div style="color:var(--text3);font-size:12px;padding:20px;text-align:center">
            Gere um flash primeiro para carregar os itens
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- PREVIEW -->
  <div class="preview">
    <h3>Preview Instagram</h3>
    <div class="insta-preview" id="insta-preview">
      <div style="color:var(--text3);font-size:12px;text-align:center;padding:40px 0">
        Gere um flash para ver o preview
      </div>
    </div>

    <h3>Preview WhatsApp</h3>
    <div class="wa-preview" id="wa-preview">
      <div class="wa-bubble" id="wa-bubble">
        <div style="color:var(--text3);font-size:12px;text-align:center">...</div>
      </div>
    </div>

    <div class="export-section">
      <button class="btn btn-outline btn-sm btn-full" onclick="copiarWhatsApp()">Copiar Texto WhatsApp</button>
      <button class="btn btn-outline btn-sm btn-full" onclick="exportarPNG()">Exportar Cards PNG</button>
    </div>
  </div>

</div>

<!-- STATUS BAR -->
<div class="status-bar">
  <span id="status-msg"></span>
  <span id="status-info"></span>
</div>

<!-- LOADING -->
<div class="loading-overlay" id="loading">
  <div class="spinner"></div>
  <div id="loading-text" style="font-size:13px;color:var(--text2)">Gerando conteudo...</div>
</div>

<!-- DIALOG: PREENCHER CARD -->
<div class="dialog-overlay" id="dialog-fill">
  <div class="dialog-box">
    <h3>Preencher Card Automaticamente</h3>
    <div class="dialog-desc">Escolha um item do Diario Oficial para preencher o card, ou feche para deixar vazio.</div>
    <div id="dialog-fill-list" style="max-height:40vh;overflow-y:auto"></div>
    <div class="dialog-actions">
      <button class="btn btn-outline btn-sm" onclick="fecharDialogFill()">Fechar</button>
    </div>
  </div>
</div>

<script>
// === STATE ===
let rascunhoAtual = null;
let pesosAtuais = {};
let previewCardIdx = 0;
let itensDoDisponiveis = [];
let itensSelecionados = new Set();
let expandMenuAberto = null;

// === INIT ===
document.addEventListener('DOMContentLoaded', function(){
  carregarRascunhos();
  carregarPesos();
  document.addEventListener('click', function(e){
    if(expandMenuAberto && !e.target.closest('.expand-menu') && !e.target.closest('.btn-expand')){
      expandMenuAberto.classList.remove('show');
      expandMenuAberto = null;
    }
  });
});

// === TABS ===
function mudarAba(aba){
  document.querySelectorAll('.editor-tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelector('.editor-tab[onclick*="'+aba+'"]').classList.add('active');
  document.getElementById('tab-'+aba).classList.add('active');
  if(aba === 'selecionar') carregarItensDO();
}

// === GERAR FLASH ===
function gerarFlash(){
  const ed = document.getElementById('inp-edicao').value.trim();
  const btn = document.getElementById('btn-gerar');
  btn.disabled = true; btn.textContent = 'Gerando...';
  document.getElementById('loading').classList.add('active');

  fetch('/api/comunicador/gerar', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({edicao: ed || null})
  }).then(r => r.json()).then(d => {
    document.getElementById('loading').classList.remove('active');
    btn.disabled = false; btn.textContent = 'Gerar Flash Diario';
    if(!d.ok){ setStatus('Erro: ' + (d.error || 'falha'), true); return; }
    rascunhoAtual = d.rascunho;
    renderizarEditor();
    renderizarPreview();
    carregarRascunhos();
    carregarItensDO();
    setStatus('Flash gerado — ' + (d.rascunho.cards||[]).length + ' cards');
  }).catch(e => {
    document.getElementById('loading').classList.remove('active');
    btn.disabled = false; btn.textContent = 'Gerar Flash Diario';
    setStatus('Erro: ' + e, true);
  });
}

// === EDITOR ===
function renderizarEditor(){
  if(!rascunhoAtual) return;
  document.getElementById('editor-empty').style.display = 'none';
  document.getElementById('editor-content').style.display = 'block';

  const titulo = rascunhoAtual.tipo === 'flash_diario'
    ? 'Flash Diario — DO Ed. ' + rascunhoAtual.edicao_do + ' — ' + rascunhoAtual.data_referencia
    : 'Newsletter Semanal';
  document.getElementById('editor-titulo').textContent = titulo;

  const container = document.getElementById('cards-container');
  container.innerHTML = '';
  (rascunhoAtual.cards || []).forEach((card, i) => {
    container.appendChild(criarCardEditor(card, i));
  });

  document.getElementById('wa-texto').value = rascunhoAtual.texto_whatsapp || '';
  setupDragDrop();
}

function criarCardEditor(card, idx){
  const div = document.createElement('div');
  div.className = 'card-editor';
  div.draggable = true;
  div.dataset.idx = idx;

  div.innerHTML = `
    <div class="card-num">${idx + 1}</div>
    <div class="card-actions">
      <button class="btn-expand" onclick="toggleExpandMenu(event,${idx})" title="Expandir">&#8942;</button>
      <button class="card-remove" onclick="removerCard(${idx})" title="Remover">&times;</button>
    </div>
    <div class="expand-menu" id="expand-menu-${idx}">
      <button onclick="expandirCard(${idx},'expandir')">
        Expandir texto<div class="em-desc">+2-3 linhas de contexto</div>
      </button>
      <button onclick="expandirCard(${idx},'dividir')">
        Dividir em cards<div class="em-desc">Separar em 2-3 cards</div>
      </button>
    </div>
    <div class="card-meta">
      <span class="card-cat">${esc(card.categoria || '')}</span>
      <span class="card-peso">peso: ${card.relevancia_peso || 0}</span>
    </div>
    <input class="card-titulo" value="${esc(card.titulo || '')}" placeholder="Titulo do card"
           oninput="atualizarCard(${idx}, 'titulo', this.value)" maxlength="80">
    <textarea class="card-corpo" placeholder="Corpo do card"
              oninput="atualizarCard(${idx}, 'corpo', this.value)">${esc(card.corpo || '')}</textarea>
    <div style="display:flex;gap:8px;align-items:center;margin-top:6px">
      <input class="card-titulo" value="${esc(card.valor_destaque || '')}" placeholder="Valor destaque (ex: R$ 500.000,00)"
             oninput="atualizarCard(${idx}, 'valor_destaque', this.value)"
             style="font-size:12px;color:#facc15;font-weight:700;flex:1">
      <span style="font-size:10px;color:var(--text3)">valor</span>
    </div>
    <div class="card-fonte">${esc(card.fonte || '')}</div>
  `;
  return div;
}

function atualizarCard(idx, campo, valor){
  if(!rascunhoAtual || !rascunhoAtual.cards[idx]) return;
  rascunhoAtual.cards[idx][campo] = valor;
  renderizarPreview();
}

function removerCard(idx){
  if(!rascunhoAtual) return;
  rascunhoAtual.cards.splice(idx, 1);
  rascunhoAtual.cards.forEach((c, i) => c.ordem = i + 1);
  renderizarEditor();
  renderizarPreview();
  // Abre diálogo de preenchimento
  abrirDialogFill();
}

function adicionarCard(){
  if(!rascunhoAtual) return;
  abrirDialogFill();
}

// === EXPAND MENU ===
function toggleExpandMenu(e, idx){
  e.stopPropagation();
  const menu = document.getElementById('expand-menu-'+idx);
  if(expandMenuAberto && expandMenuAberto !== menu){
    expandMenuAberto.classList.remove('show');
  }
  menu.classList.toggle('show');
  expandMenuAberto = menu.classList.contains('show') ? menu : null;
}

function expandirCard(idx, modo){
  if(!rascunhoAtual || !rascunhoAtual.cards[idx]) return;
  if(expandMenuAberto){ expandMenuAberto.classList.remove('show'); expandMenuAberto = null; }

  const card = rascunhoAtual.cards[idx];
  document.getElementById('loading').classList.add('active');
  document.getElementById('loading-text').textContent = modo === 'expandir' ? 'Expandindo texto...' : 'Dividindo em cards...';

  fetch('/api/comunicador/expandir-card', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({card: card, modo: modo})
  }).then(r => r.json()).then(d => {
    document.getElementById('loading').classList.remove('active');
    document.getElementById('loading-text').textContent = 'Gerando conteudo...';

    if(!d.ok){ setStatus('Erro: ' + (d.error || '?'), true); return; }

    if(modo === 'expandir' && d.titulo){
      rascunhoAtual.cards[idx].titulo = d.titulo;
      rascunhoAtual.cards[idx].corpo = d.corpo;
      setStatus('Texto expandido');
    } else if(modo === 'dividir' && d.cards){
      // Remove o card original e insere os novos
      const fonte = card.fonte;
      const cat = card.categoria;
      const peso = card.relevancia_peso;
      rascunhoAtual.cards.splice(idx, 1);
      d.cards.forEach((nc, i) => {
        rascunhoAtual.cards.splice(idx + i, 0, {
          ordem: 0, titulo: nc.titulo, corpo: nc.corpo,
          fonte: fonte, categoria: cat, relevancia_peso: peso
        });
      });
      rascunhoAtual.cards.forEach((c, i) => c.ordem = i + 1);
      setStatus('Card dividido em ' + d.cards.length);
    }
    renderizarEditor();
    renderizarPreview();
  }).catch(e => {
    document.getElementById('loading').classList.remove('active');
    document.getElementById('loading-text').textContent = 'Gerando conteudo...';
    setStatus('Erro: ' + e, true);
  });
}

// === DIALOG: PREENCHER CARD ===
function abrirDialogFill(){
  const container = document.getElementById('dialog-fill-list');
  if(!itensDoDisponiveis.length){
    container.innerHTML = '<div style="color:var(--text3);font-size:12px;padding:12px">Carregando itens...</div>';
    document.getElementById('dialog-fill').classList.add('active');
    carregarItensDO(function(){ _renderDialogFill(); });
    return;
  }
  _renderDialogFill();
  document.getElementById('dialog-fill').classList.add('active');
}

function _renderDialogFill(){
  const container = document.getElementById('dialog-fill-list');
  // Filtra itens que já são cards
  const titulosUsados = new Set((rascunhoAtual?.cards || []).map(c => c.titulo));
  const disponiveis = itensDoDisponiveis.filter(i => i.peso > 0 && !titulosUsados.has(i.titulo));

  if(!disponiveis.length){
    container.innerHTML = '<div style="color:var(--text3);font-size:12px;padding:12px">Todos os itens relevantes ja estao nos cards</div>';
    return;
  }

  container.innerHTML = disponiveis.slice(0, 20).map(item => `
    <div class="dialog-fill-item" onclick="preencherComItem('${esc(item.id)}')">
      <span class="dfi-peso">${item.peso}</span>
      <span class="dfi-titulo">${esc(item.titulo)}</span>
      <span class="dfi-cat">${esc(item.categoria)}</span>
    </div>
  `).join('');
}

function preencherComItem(itemId){
  const item = itensDoDisponiveis.find(i => i.id === itemId);
  if(!item || !rascunhoAtual) return;

  rascunhoAtual.cards.push({
    ordem: rascunhoAtual.cards.length + 1,
    titulo: item.titulo,
    corpo: item.resumo || '',
    fonte: item.fonte || 'DO Ed. ' + (rascunhoAtual.edicao_do || '?'),
    categoria: item.categoria || '',
    relevancia_peso: item.peso || 50,
    _item_id: item.id
  });
  fecharDialogFill();
  renderizarEditor();
  renderizarPreview();
  setStatus('Card adicionado: ' + (item.titulo||'').substring(0, 40));
}

function fecharDialogFill(){
  document.getElementById('dialog-fill').classList.remove('active');
}

// === ITEM SELECTOR TAB ===
function carregarItensDO(callback){
  const ed = rascunhoAtual ? rascunhoAtual.edicao_do : document.getElementById('inp-edicao').value.trim();
  const url = '/api/comunicador/itens-do' + (ed ? '?edicao=' + ed : '');
  fetch(url).then(r => r.json()).then(d => {
    if(!d.ok) return;
    itensDoDisponiveis = d.itens || [];
    renderizarListaItens();
    if(callback) callback();
  });
}

function renderizarListaItens(){
  const container = document.getElementById('item-list');
  if(!itensDoDisponiveis.length){
    container.innerHTML = '<div style="color:var(--text3);font-size:12px;padding:20px;text-align:center">Nenhum item encontrado</div>';
    return;
  }

  container.innerHTML = itensDoDisponiveis.map(item => {
    const checked = itensSelecionados.has(item.id);
    const pesoClass = item.peso >= 70 ? 'high' : item.peso >= 40 ? 'mid' : 'low';
    return `
      <div class="item-row${checked ? ' selected' : ''}" onclick="toggleItem('${item.id}')">
        <input type="checkbox" ${checked ? 'checked' : ''} onclick="event.stopPropagation();toggleItem('${item.id}')">
        <div class="item-info">
          <div class="item-titulo">${esc(item.titulo)}</div>
          <div class="item-sub">${esc(item.categoria)} | ${esc(item.fonte)}</div>
        </div>
        <span class="item-peso-badge ${pesoClass}">${item.peso}</span>
      </div>
    `;
  }).join('');
  atualizarContSel();
}

function toggleItem(id){
  if(itensSelecionados.has(id)) itensSelecionados.delete(id);
  else itensSelecionados.add(id);
  renderizarListaItens();
}

function selecionarTodos(){
  itensDoDisponiveis.filter(i => i.peso > 0).forEach(i => itensSelecionados.add(i.id));
  renderizarListaItens();
}

function deselecionarTodos(){
  itensSelecionados.clear();
  renderizarListaItens();
}

function atualizarContSel(){
  document.getElementById('sel-count').textContent = itensSelecionados.size + ' selecionados';
}

function criarCardsDosSelecionados(){
  if(!rascunhoAtual || !itensSelecionados.size){ setStatus('Selecione itens primeiro', true); return; }

  const novos = [];
  itensSelecionados.forEach(id => {
    const item = itensDoDisponiveis.find(i => i.id === id);
    if(!item) return;
    // Evita duplicatas
    if(rascunhoAtual.cards.some(c => c._item_id === id)) return;
    novos.push({
      ordem: 0, titulo: item.titulo, corpo: item.resumo || '',
      fonte: item.fonte, categoria: item.categoria,
      relevancia_peso: item.peso, _item_id: item.id
    });
  });

  if(!novos.length){ setStatus('Itens ja estao nos cards', true); return; }

  // Ordena por peso e adiciona
  novos.sort((a,b) => b.relevancia_peso - a.relevancia_peso);
  rascunhoAtual.cards = rascunhoAtual.cards.concat(novos);
  rascunhoAtual.cards.forEach((c, i) => c.ordem = i + 1);

  itensSelecionados.clear();
  mudarAba('cards');
  renderizarEditor();
  renderizarPreview();
  setStatus(novos.length + ' cards adicionados');
}

// === DRAG & DROP ===
function setupDragDrop(){
  const container = document.getElementById('cards-container');
  let dragIdx = null;
  container.querySelectorAll('.card-editor').forEach(el => {
    el.addEventListener('dragstart', () => { dragIdx = parseInt(el.dataset.idx); el.classList.add('dragging'); });
    el.addEventListener('dragend', () => { el.classList.remove('dragging'); });
    el.addEventListener('dragover', e => { e.preventDefault(); });
    el.addEventListener('drop', e => {
      e.preventDefault();
      const dropIdx = parseInt(el.dataset.idx);
      if(dragIdx !== null && dragIdx !== dropIdx && rascunhoAtual){
        const cards = rascunhoAtual.cards;
        const item = cards.splice(dragIdx, 1)[0];
        cards.splice(dropIdx, 0, item);
        cards.forEach((c, i) => c.ordem = i + 1);
        renderizarEditor();
        renderizarPreview();
      }
      dragIdx = null;
    });
  });
}

// === PREVIEW ===
function renderizarPreview(){
  if(!rascunhoAtual) return;
  renderizarPreviewInsta();
  atualizarPreviewWA();
}

function renderizarPreviewInsta(){
  const container = document.getElementById('insta-preview');
  const cards = rascunhoAtual.cards || [];
  if(!cards.length){
    container.innerHTML = '<div style="color:var(--text3);font-size:12px;text-align:center;padding:40px 0">Sem cards</div>';
    return;
  }
  previewCardIdx = Math.min(previewCardIdx, cards.length - 1);
  const card = cards[previewCardIdx];
  // Valor em destaque: campo separado ou extrai do corpo
  let valor = card.valor_destaque || '';
  let corpoSemValor = card.corpo || '';
  if(!valor){
    const valorMatch = corpoSemValor.match(/R\$\s*[\d.,]+/);
    if(valorMatch){ valor = valorMatch[0]; corpoSemValor = corpoSemValor.replace(valorMatch[0], '').trim(); }
  }

  let html = `
    <div class="insta-card">
      <div class="ic-sidebar"></div>
      <div class="ic-header">
        <div class="ic-logo-area">P.O.V.O.<div class="ic-logo-sub">TRANSPARENCIA CIVICA</div></div>
        <div class="ic-badge">${esc(card.categoria || 'DESTAQUE')}</div>
      </div>
      <div class="ic-content">
        <div class="ic-title">${esc(card.titulo || '')}</div>
        <div class="ic-body">${esc(corpoSemValor)}</div>
        ${valor ? '<div class="ic-valor">'+esc(valor)+'</div>' : ''}
      </div>
      <div class="ic-footer">
        <div class="ic-fonte">${esc(card.fonte || '')}</div>
        <div class="ic-municipio">{{ municipio }}/{{ uf }}</div>
      </div>
    </div>
    <div class="insta-dots">
  `;
  cards.forEach((_, i) => {
    html += `<div class="dot${i === previewCardIdx ? ' active' : ''}" onclick="mudarPreviewCard(${i})"></div>`;
  });
  html += '</div>';
  container.innerHTML = html;
}

function mudarPreviewCard(idx){ previewCardIdx = idx; renderizarPreviewInsta(); }

function atualizarPreviewWA(){
  const texto = document.getElementById('wa-texto').value;
  const bubble = document.getElementById('wa-bubble');
  if(rascunhoAtual) rascunhoAtual.texto_whatsapp = texto;
  const agora = new Date();
  const hora = agora.getHours().toString().padStart(2,'0') + ':' + agora.getMinutes().toString().padStart(2,'0');
  bubble.innerHTML = esc(texto || '...').replace(/\n/g, '<br>') + `<div class="wa-time">${hora}</div>`;
}

// === RASCUNHOS ===
function carregarRascunhos(){
  fetch('/api/comunicador/rascunhos').then(r => r.json()).then(d => {
    const container = document.getElementById('rascunho-lista');
    const lista = d.rascunhos || [];
    if(!lista.length){ container.innerHTML = '<div style="color:var(--text3);font-size:12px">Nenhum rascunho ainda</div>'; return; }
    container.innerHTML = lista.map(r => `
      <div class="rascunho-item${rascunhoAtual && rascunhoAtual.id === r.id ? ' active' : ''}"
           onclick="abrirRascunho('${r.id}')">
        <div class="ri-tipo">${r.tipo === 'flash_diario' ? 'Flash' : 'Newsletter'}${r.editado ? ' (editado)' : ''}</div>
        <div class="ri-data">DO Ed. ${r.edicao_do || '?'} — ${r.data_referencia || '?'}</div>
        <div class="ri-cards">${r.n_cards} cards</div>
      </div>
    `).join('');
  });
}

function abrirRascunho(id){
  fetch('/api/comunicador/rascunho/' + id).then(r => r.json()).then(d => {
    if(d.error){ setStatus('Erro: ' + d.error, true); return; }
    rascunhoAtual = d;
    renderizarEditor();
    renderizarPreview();
    carregarRascunhos();
    carregarItensDO();
  });
}

function salvarRascunho(){
  if(!rascunhoAtual) return;
  fetch('/api/comunicador/rascunho/' + rascunhoAtual.id, {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ cards: rascunhoAtual.cards, texto_whatsapp: rascunhoAtual.texto_whatsapp })
  }).then(r => r.json()).then(d => {
    if(d.ok) setStatus('Rascunho salvo');
    else setStatus('Erro ao salvar', true);
    carregarRascunhos();
  });
}

// === PESOS ===
function carregarPesos(){
  fetch('/api/comunicador/pesos').then(r => r.json()).then(d => { pesosAtuais = d; renderizarPesos(); });
}

function renderizarPesos(){
  const container = document.getElementById('pesos-container');
  const p = pesosAtuais.pesos || {};
  const nomes = {
    inexigibilidade:'Inexigibilidade', contrato_valor_alto:'Contrato alto', aditivo_contratual:'Aditivo',
    licitacao_nova:'Licitacao', decreto_relevante:'Decreto relev.', obra_publica:'Obra publica',
    desapropriacao:'Desapropriacao', meio_ambiente:'Meio ambiente', nomeacao_exoneracao:'Nomeacao',
    disciplinar:'Disciplinar', financas:'Financas', portaria:'Portaria',
    decreto_rotineiro:'Decreto rotina', ferias_licenca:'Ferias'
  };
  let html = '';
  for(const [k, label] of Object.entries(nomes)){
    const val = p[k] || 0;
    html += `<div class="peso-row">
      <label>${label}</label>
      <input type="range" min="0" max="100" value="${val}"
             oninput="pesosAtuais.pesos['${k}']=parseInt(this.value);this.nextElementSibling.textContent=this.value">
      <span class="peso-val">${val}</span>
    </div>`;
  }
  container.innerHTML = html;
}

function salvarPesos(){
  fetch('/api/comunicador/pesos', {
    method: 'PUT', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(pesosAtuais)
  }).then(r => r.json()).then(d => { if(d.ok) setStatus('Pesos salvos'); });
}

// === EXPORT ===
function copiarWhatsApp(){
  const texto = document.getElementById('wa-texto').value;
  if(!texto){ setStatus('Nada para copiar', true); return; }
  navigator.clipboard.writeText(texto).then(() => setStatus('Texto copiado'))
  .catch(() => {
    const ta = document.createElement('textarea'); ta.value = texto;
    document.body.appendChild(ta); ta.select(); document.execCommand('copy');
    document.body.removeChild(ta); setStatus('Texto copiado');
  });
}

function exportarPNG(){
  if(!rascunhoAtual || !rascunhoAtual.cards || !rascunhoAtual.cards.length){
    setStatus('Nenhum card para exportar', true); return;
  }
  const cards = rascunhoAtual.cards;
  const canvas = document.createElement('canvas');
  canvas.width = 1080; canvas.height = 1080;
  const c = canvas.getContext('2d');

  cards.forEach((card, i) => {
    // Background
    c.fillStyle = '#0c1220'; c.fillRect(0, 0, 1080, 1080);

    // Sidebar accent
    const grad = c.createLinearGradient(0, 0, 0, 1080);
    grad.addColorStop(0, '#38bdf8'); grad.addColorStop(1, '#2563eb');
    c.fillStyle = grad; c.fillRect(0, 0, 10, 1080);

    // Header area
    // Logo P.O.V.O.
    c.font = '700 32px "Courier New", monospace'; c.fillStyle = '#38bdf8';
    c.fillText('P.O.V.O.', 50, 72);
    c.font = '400 14px "Courier New", monospace'; c.fillStyle = '#475569';
    c.fillText('TRANSPARENCIA CIVICA', 50, 92);

    // Badge
    const badgeText = (card.categoria || 'DESTAQUE').toUpperCase();
    c.font = '600 20px Inter, sans-serif';
    const badgeW = c.measureText(badgeText).width + 24;
    c.fillStyle = '#38bdf8';
    const bx = 1080 - badgeW - 50, by = 52, bw = badgeW, bh = 30, br = 4;
    c.beginPath();
    c.moveTo(bx+br, by); c.lineTo(bx+bw-br, by); c.quadraticCurveTo(bx+bw, by, bx+bw, by+br);
    c.lineTo(bx+bw, by+bh-br); c.quadraticCurveTo(bx+bw, by+bh, bx+bw-br, by+bh);
    c.lineTo(bx+br, by+bh); c.quadraticCurveTo(bx, by+bh, bx, by+bh-br);
    c.lineTo(bx, by+br); c.quadraticCurveTo(bx, by, bx+br, by); c.closePath();
    c.fill();
    c.fillStyle = '#0c1220';
    c.fillText(badgeText, 1080 - badgeW - 38, 74);

    // Separator
    c.fillStyle = '#1e293b'; c.fillRect(50, 120, 980, 1);

    // Title
    c.font = '700 48px Inter, sans-serif'; c.fillStyle = '#e2e8f0';
    const titleEndY = wrapText(c, card.titulo || '', 50, 200, 980, 58);

    // Body text
    const bodyStartY = Math.max(titleEndY + 30, 360);
    c.font = '400 30px Inter, sans-serif'; c.fillStyle = '#94a3b8';

    // Valor em destaque: campo separado ou extrai do corpo
    let valorStr = card.valor_destaque || '';
    let corpoClean = card.corpo || '';
    if(!valorStr){
      const valorM = corpoClean.match(/R\$\s*[\d.,]+/);
      if(valorM){ valorStr = valorM[0]; corpoClean = corpoClean.replace(valorM[0],'').trim(); }
    }
    const bodyEndY = wrapText(c, corpoClean, 50, bodyStartY, 980, 40);

    // Valor em destaque (amarelo grande)
    if(valorStr){
      const valorY = Math.max(bodyEndY + 50, 700);
      c.font = '800 64px "Courier New", monospace'; c.fillStyle = '#facc15';
      c.fillText(valorStr, 50, valorY);
    }

    // Footer separator
    c.fillStyle = '#1e293b'; c.fillRect(50, 980, 980, 1);

    // Footer
    c.font = '400 22px Inter, sans-serif'; c.fillStyle = '#475569';
    c.fillText(card.fonte || '', 50, 1040);
    const mun = '{{ municipio }}/{{ uf }}';
    const munW = c.measureText(mun).width;
    c.fillText(mun, 1030 - munW, 1040);

    const link = document.createElement('a');
    link.download = `card_${i + 1}.png`; link.href = canvas.toDataURL('image/png'); link.click();
  });
  setStatus(cards.length + ' cards exportados como PNG');
}

function wrapText(c, text, x, y, maxW, lineH){
  const words = text.split(' '); let line = ''; let curY = y;
  for(const word of words){
    const test = line + word + ' ';
    if(c.measureText(test).width > maxW && line){
      c.fillText(line.trim(), x, curY); line = word + ' '; curY += lineH;
    } else { line = test; }
  }
  if(line.trim()) c.fillText(line.trim(), x, curY);
  return curY;
}

// === UTILS ===
function esc(s){ const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
function setStatus(msg, isError){
  const el = document.getElementById('status-msg');
  el.textContent = msg; el.style.color = isError ? 'var(--red)' : 'var(--green)';
  setTimeout(() => { el.textContent = ''; }, 5000);
}
</script>

</body>
</html>"""
