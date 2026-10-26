'use strict';
let CFG, MODE = 't2v', FILES = [], URLS = [], busyPoll = false;
let CSWAP_PORT_FILE = null, CSWAP_TURN_FILE = null, CSWAP_VIDEO_FILE = null, CSWAP_SOURCE_MODE = 'studio';
let CHARACTERS = [], ACTIVE_SWAP_CHAR_ID = '', ACTIVE_GEN_CHAR_ID = '', REF_MODE = 'face_body';
let CSWAP_TURN_VIEWS = [], CUSTOM_ANGLE_MAP = [0, 45, 90, 135, 180, 225, 270, 315];
let ALL_JOBS = [], CURRENT_FILTER = 'all', SEARCH_QUERY = '';
let PROMPT_TEMPLATES_DATA = [];
let PROMPT_HISTORY = [];

const $ = id => document.getElementById(id);
const ACTIVE = new Set(['queued', 'running', 'cancelling', 'paused']);

const CANONICAL_ANGLES = [
  { angle: 0, label: '0° Front (Vorderansicht)' },
  { angle: 45, label: '45° Front 3/4 Left' },
  { angle: 90, label: '90° Left Profile' },
  { angle: 135, label: '135° Rear 3/4 Left' },
  { angle: 180, label: '180° Back (Rückansicht)' },
  { angle: 225, label: '225° Rear 3/4 Right' },
  { angle: 270, label: '270° Right Profile' },
  { angle: 315, label: '315° Front 3/4 Right' }
];

const PROMPT_TAGS_BY_CAT = {
  kamera: [
    { label: '🎬 Steadicam Follow', tag: 'Smooth fluid steadicam follow shot at eye level, tracking subject steadily' },
    { label: '🎥 Slow Dolly In', tag: 'Cinematic slow push-in dolly forward, focusing on subtle emotional expression' },
    { label: '🔄 360° Orbit', tag: 'Graceful 360-degree rotating camera orbit around the subject with parallax depth' },
    { label: '🚁 Drohnenflug', tag: 'High-altitude sweeping drone descent gliding through open atmospheric space' },
    { label: '🏃 Handheld Dynamik', tag: 'Subtle natural handheld camera breathing, authentic documentary feel' }
  ],
  licht: [
    { label: '🌅 Golden Hour', tag: 'Radiant warm golden hour sunset lighting, soft rim light haloing hair and silhouette' },
    { label: '💡 Volumetrisch', tag: 'Atmospheric volumetric god rays cutting through diffuse morning haze' },
    { label: '🏙️ Cyberpunk Neon', tag: 'Vibrant cyan and magenta neon signage glowing on reflective wet asphalt' },
    { label: '🕯️ Moody Rembrandt', tag: 'Dramatic cinematic chiaroscuro lighting, distinct Rembrandt triangle on cheek' },
    { label: '☁️ Diffuses Softlight', tag: 'Even flattering north-facing window light, zero harsh shadows, clinical clarity' }
  ],
  detail: [
    { label: '✨ Poren & Haut', tag: 'Ultra-photorealistic human skin, micro-pores, natural epidermal texture, zero waxy filter' },
    { label: '👀 Mikrosakkaden', tag: 'Subtle authentic eye micro-saccades, gentle eyelid flutter, lifelike human gaze' },
    { label: '🌬️ Atmung', tag: 'Subtle involuntary chest rise and fall, natural human micro-motion engine' },
    { label: '🎞️ Film Grain', tag: 'Organic 35mm fine film grain, natural optical roll-off and highlights' },
    { label: '🔍 8K Makro', tag: 'Razor-sharp macro detail, shallow depth of field with creamy bokeh background' }
  ],
  medizin: [
    { label: '🏥 Klinikflur', tag: 'Hell erleuchteter, moderner Krankenhausflur, polierte Böden, große Fenster' },
    { label: '🩺 Scrubs & Ausweis', tag: 'Dunkelblaue Klinik-Scrubs, medizinisches Stethoskop um den Hals, Klinik-Ausweis' },
    { label: '👩‍⚕️ Ärztin konzentriert', tag: 'Eine junge Ärztin geht zielstrebig durch den Flur, bleibt kurz stehen und lächelt warm' },
    { label: '🔬 OP / High-Tech', tag: 'Modernster medizinischer Behandlungsraum, chirurgische Monitore, sterile Eleganz' }
  ],
  stil: [
    { label: '🎬 Anamorphic 35mm', tag: 'Shot on 35mm anamorphic prime lens, subtle horizontal flare, cinematic 2.39:1 aspect' },
    { label: '📸 Kodak Portra', tag: 'Kodak Portra 400 color science, rich warm skin tones, gentle shadow desaturation' },
    { label: '🎥 Arri Alexa 65', tag: 'Arri Alexa 65 cinema camera look, dynamic range, authentic cinematic grade' },
    { label: '🌟 Slow-Mo 60fps', tag: '60fps high frame rate slowed down to 24fps cinematic motion, ethereal smooth movement' }
  ]
};

const HINTS = {
  ltx: '<b>LTX-2.5 22B</b> · lokale Text-/Bild-zu-Video-Generierung mit Audio. Offizieller Distilled-Zweipass: 8 Steps + x2-Latent-Upscaler + 3 Steps. Bis zu 30 Minuten Videolänge via automatischer Szenen-Pipeline, Last-Frame-Conditioning & nahtlosem Concat.',
  wan5: '<b>Wan 2.2 TI2V 5B</b> · kompakter, vollständig lokaler Text-/Bild-zu-Video-Modus. Apache 2.0. Keine generierte Tonspur. Multi-Scene-Unterstützung bis zu 30 Minuten.',
  wan14: '<b>Wan 2.2 A14B Q8</b> · zwei spezialisierte 14B-Experten für hohe/niedrige Rauschstufen; beide werden verwendet. Starke Bilddetails; bis zu 30 Minuten via automatischer Szenenfortführung.',
  h3: '<b>MiniMax H3 · 33B</b> · komplett lokal: Text-, First/Last-Frame- und Reference-to-Video mit nativem Stereoschall. Master: 25 Steps, res_multistep, beta, kein Turbo (Dein Standard). Vollständige Long-Video-Generierung bis 30 Minuten.',
  h3ref: '<b>MiniMax H3 Referenz · 33B</b> · komplett lokal: bis zu 9 Referenzbilder (Person / Outfit / Ort) → Video mit Sound. Automatische Szenenfortführung mit Identitätserhalt bis 30 Minuten.',
  h3charswap: '<b>MiniMax H3 Character Swap LoRA (akatz-ai V1.5 & V1)</b> · Ersetzt eine Person in der Quellaufnahme durch einen Zielcharakter (<Picture 1> / <Picture 2>). Erhält Posen, Mimik, Kleidung, Beleuchtung und Audio. Vollständig lokal.'
};

const PRESET_DURATIONS = [
  [5, '5 Sekunden (1 Szene)'],
  [10, '10 Sekunden (Single / 2 Szenen)'],
  [30, '30 Sekunden (6 Szenen)'],
  [60, '1 Minute (12 Szenen)'],
  [300, '5 Minuten (60 Szenen)'],
  [600, '10 Minuten (120 Szenen)'],
  [900, '15 Minuten (180 Szenen)'],
  [1200, '20 Minuten (240 Szenen)'],
  [1800, '30 Minuten (360 Szenen)'],
  ['custom', 'Individuell (5–1.800 s)…']
];

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  }[c]));
}

function optionList(sel, items, value) {
  sel.replaceChildren(...items.map(([v, l]) => {
    const o = document.createElement('option');
    o.value = v;
    o.textContent = l;
    return o;
  }));
  if ([...sel.options].some(o => o.value === String(value))) sel.value = value;
}

function defaultPreset(e) {
  return CFG.settings[e === 'h3ref' ? 'h3_preset' : `${e}_preset`] || Object.keys(CFG.engines[e].presets)[0];
}

function fmt(s) {
  s = Math.max(0, Math.round(s || 0));
  return s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
}

async function api(path, options) {
  const response = await fetch(path, options);
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error(`HTTP ${response.status}`);
  }
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

// Frame snapshot grabber tool
function captureVideoFrame(video, filename) {
  if (!video || !video.videoWidth) {
    alert('Video muss zuerst geladen sein, um einen Frame zu erfassen.');
    return;
  }
  const canvas = document.createElement('canvas');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
  const dataUrl = canvas.toDataURL('image/png');
  const a = document.createElement('a');
  a.href = dataUrl;
  a.download = filename || `oryvia_frame_${Math.round(video.currentTime * 1000)}ms.png`;
  a.click();
}

// ======================================================================
// Character Library Management & Data Loading
// ======================================================================

async function loadCharacters() {
  try {
    const res = await api('/api/characters');
    CHARACTERS = res.characters || [];
    const countBadge = $('charCountBadge');
    if (countBadge) countBadge.textContent = CHARACTERS.length;

    // Populate CSwap dropdown
    const cswapSel = $('cswapCharSelect');
    if (cswapSel) {
      cswapSel.replaceChildren(new Option('Eigene Uploads / Neuer Charakter', ''));
      CHARACTERS.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c.id;
        opt.textContent = `${c.name} (${c.reference_mode === 'face_only' ? 'Face' : c.reference_mode === 'body_only' ? 'Body' : 'Face+Body'})`;
        cswapSel.appendChild(opt);
      });
      if (ACTIVE_SWAP_CHAR_ID) cswapSel.value = ACTIVE_SWAP_CHAR_ID;
    }

    // Populate Gen dropdown
    const genSel = $('genCharSelect');
    if (genSel) {
      genSel.replaceChildren(new Option('Kein Charakter (Freie Prompt-Generierung)', ''));
      CHARACTERS.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c.id;
        opt.textContent = `👤 ${c.name} (Identity Lock)`;
        genSel.appendChild(opt);
      });
      if (ACTIVE_GEN_CHAR_ID) genSel.value = ACTIVE_GEN_CHAR_ID;
    }

    renderCharLibraryGrid();
  } catch (e) {
    console.error('Konnte Charaktere nicht laden:', e);
  }
}

function renderCharLibraryGrid() {
  const grid = $('charLibGrid');
  const empty = $('charLibEmpty');
  if (!grid) return;
  if (!CHARACTERS.length) {
    if (empty) empty.style.display = 'block';
    grid.replaceChildren();
    return;
  }
  if (empty) empty.style.display = 'none';
  grid.replaceChildren(...CHARACTERS.map(c => {
    const card = document.createElement('div');
    card.className = 'charCard';

    const modeLabel = c.reference_mode === 'face_only' ? 'Face Only' : c.reference_mode === 'body_only' ? 'Body Only' : 'Face + Body';

    card.innerHTML = `
      <div class="charStrip">
        <img class="charPortraitThumb" src="/api/characters/${c.id}/portrait" alt="${esc(c.name)} Portrait" onerror="this.src='/static/help.html'">
        <div class="charTurnStrip">
          ${[0, 45, 90, 135, 180, 225, 270, 315].map(a => `<img src="/api/characters/${c.id}/views/${a}" alt="${a}°" onerror="this.style.opacity=0.3">`).join('')}
        </div>
      </div>
      <div class="charCardBody">
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b style="font-size:14px;color:var(--txt)">${esc(c.name)}</b>
          <span class="tag done" style="font-size:10px">Lock Aktiv</span>
        </div>
        <div style="font-size:11px;color:var(--mut);line-height:1.3">${esc(c.description || 'Keine Beschreibung')}</div>
        <div style="display:flex;gap:4px;flex-wrap:wrap;margin:4px 0">
          <span class="tag">${modeLabel}</span>
          <span class="tag">Face: ${(c.face_strength * 100).toFixed(0)}%</span>
          <span class="tag">Body: ${(c.body_strength * 100).toFixed(0)}%</span>
          <span class="tag">${c.views_count || 8} Ansichten</span>
        </div>
        <div class="acts" style="margin-top:auto">
          <button data-act="load-swap" data-id="${c.id}" style="color:var(--acc2);font-weight:600">In Swap laden</button>
          <button data-act="load-gen" data-id="${c.id}" style="color:var(--ok);font-weight:600">In Generator</button>
          <button data-act="dup" data-id="${c.id}">Kopieren</button>
          <button data-act="del" data-id="${c.id}" style="color:var(--err)">Löschen</button>
        </div>
      </div>
    `;

    card.querySelectorAll('button').forEach(b => {
      b.onclick = async () => {
        const act = b.dataset.act;
        const cid = b.dataset.id;
        if (act === 'load-swap') {
          selectSwapCharacter(cid);
          closeCharLibrary();
          setMode('cswap');
        } else if (act === 'load-gen') {
          selectGenCharacter(cid);
          closeCharLibrary();
          if (MODE === 'cswap') setMode('t2v');
        } else if (act === 'dup') {
          try {
            await api(`/api/characters/${cid}/duplicate`, { method: 'POST' });
            await loadCharacters();
          } catch (e) { alert(e.message); }
        } else if (act === 'del') {
          if (confirm(`Charakter "${c.name}" wirklich dauerhaft löschen?`)) {
            try {
              await api(`/api/characters/${cid}`, { method: 'DELETE' });
              if (ACTIVE_SWAP_CHAR_ID === cid) clearSwapCharacter();
              if (ACTIVE_GEN_CHAR_ID === cid) clearGenCharacter();
              await loadCharacters();
            } catch (e) { alert(e.message); }
          }
        }
      };
    });

    return card;
  }));
}

async function selectSwapCharacter(charId) {
  if (!charId) {
    clearSwapCharacter();
    return;
  }
  try {
    const char = await api(`/api/characters/${charId}`);
    ACTIVE_SWAP_CHAR_ID = char.id;
    $('cswapCharSelect').value = char.id;
    $('cswapActiveCharBadge').style.display = 'block';
    $('cswapActiveCharName').textContent = char.name;

    // Set Portrait preview
    $('cswapRefImg').src = `/api/characters/${char.id}/portrait?t=${Date.now()}`;
    $('cswapRefPreview').style.display = 'flex';
    if (char.face_analysis) {
      renderFaceAnalysis(char.face_analysis);
    }

    // Set 8-View Turnaround preview
    if (char.views) {
      const viewList = Object.values(char.views).sort((a, b) => a.angle - b.angle);
      renderTurnaroundViews(viewList.map((v, i) => ({
        index: i,
        angle: v.angle,
        name: v.name,
        label: v.label,
        data_url: `/api/characters/${char.id}/views/${v.angle}?t=${Date.now()}`
      })));
      if (char.body_analysis) {
        renderBodyAnalysis(char.body_analysis);
      }
      $('cswapTurnPreviewBox').style.display = 'block';
    }

    // Set mode & settings
    setRefMode(char.reference_mode || 'face_body');
    $('cswapFaceStrength').value = char.face_strength || 0.95;
    $('cswapFaceStrengthVal').textContent = (+char.face_strength || 0.95).toFixed(2);
    $('cswapBodyStrength').value = char.body_strength || 0.90;
    $('cswapBodyStrengthVal').textContent = (+char.body_strength || 0.90).toFixed(2);
    $('cswapIdentityLock').checked = char.identity_lock !== false;
    $('cswapPriority').value = char.priority || 'balanced';
    $('cswapTemporal').value = char.temporal_consistency || 0.90;
    $('cswapTemporalVal').textContent = (+char.temporal_consistency || 0.90).toFixed(2);
    $('cswapNaturalMotion').checked = char.natural_motion !== false;

    CSWAP_PORT_FILE = null;
    CSWAP_TURN_FILE = null;
  } catch (e) {
    console.error('Fehler beim Laden des Charakters:', e);
  }
}

function clearSwapCharacter() {
  ACTIVE_SWAP_CHAR_ID = '';
  $('cswapCharSelect').value = '';
  $('cswapActiveCharBadge').style.display = 'none';
  $('cswapActiveCharName').textContent = '';
  $('cswapRefPreview').style.display = 'none';
  $('cswapTurnPreviewBox').style.display = 'none';
  $('cswapRefImg').src = '';
  CSWAP_PORT_FILE = null;
  CSWAP_TURN_FILE = null;
  CSWAP_TURN_VIEWS = [];
}

function selectGenCharacter(charId) {
  ACTIVE_GEN_CHAR_ID = charId;
  $('genCharSelect').value = charId;
  if (!charId) {
    $('genCharInfo').style.display = 'none';
    return;
  }
  const char = CHARACTERS.find(c => c.id === charId);
  if (char) {
    $('genCharInfo').style.display = 'flex';
    $('genCharSummary').textContent = `${char.name} · ${char.reference_mode === 'face_only' ? 'Face' : char.reference_mode === 'body_only' ? 'Body' : 'Face+Body'} Lock`;
  }
}

function clearGenCharacter() {
  ACTIVE_GEN_CHAR_ID = '';
  $('genCharSelect').value = '';
  $('genCharInfo').style.display = 'none';
}

function openCharLibrary() {
  $('charLibModal').style.display = 'flex';
  renderCharLibraryGrid();
}

function closeCharLibrary() {
  $('charLibModal').style.display = 'none';
}

// ======================================================================
// Reference Modes (Face Only, Body Only, Face + Body)
// ======================================================================

function setRefMode(mode) {
  REF_MODE = mode;
  document.querySelectorAll('#refModeTabs button').forEach(b => {
    const on = b.dataset.rmode === mode;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on);
  });

  const secPort = $('secPortrait');
  const secTurn = $('secTurnaround');
  const hint = $('refModeHint');

  if (mode === 'face_only') {
    secPort.style.opacity = '1';
    secTurn.style.opacity = '0.45';
    hint.innerHTML = '<b>Face Only</b>: Verwendet ausschließlich das hochauflösende Porträtfoto zur Gesichtsidentitätsbestimmung.';
  } else if (mode === 'body_only') {
    secPort.style.opacity = '0.45';
    secTurn.style.opacity = '1';
    hint.innerHTML = '<b>Body Only</b>: Verwendet ausschließlich das 8-View Turnaround Sheet zur Körper- und Haltungsdefinition.';
  } else {
    secPort.style.opacity = '1';
    secTurn.style.opacity = '1';
    hint.innerHTML = '<b>Face + Body</b>: Porträtfoto definiert die Gesichtsidentität, Turnaround Sheet steuert Körperbau, Proportionen &amp; Mehrwinkel-Perspektiven.';
  }
}

// ======================================================================
// Live Analysis Rendering
// ======================================================================

function renderFaceAnalysis(fa) {
  const box = $('portAnalysisSummary');
  if (!fa) { box.innerHTML = ''; return; }
  const skinHex = fa.skin_tone_hex || '#d0a080';
  box.innerHTML = `
    <div class="analysisRow"><span>Hautton:</span> <span><span class="colorSwatch" style="background:${skinHex}"></span><b>${esc(fa.skin_tone_desc || 'Natürlich')}</b></span></div>
    <div class="analysisRow"><span>Haar:</span> <b>${esc(fa.hair_tone_desc || 'Dunkel')}</b></div>
    <div class="analysisRow"><span>Kiefer / Kontur:</span> <b>${esc(fa.jawline_structure || 'Definiert')}</b></div>
    <div class="analysisRow"><span>Hautstruktur:</span> <span style="color:var(--ok)">Poren &amp; Textur geschützt ✓</span></div>
  `;
}

function renderBodyAnalysis(ba) {
  const box = $('bodyAnalysisSummary');
  if (!ba) { box.innerHTML = ''; return; }
  box.innerHTML = `
    <div style="font-weight:600;color:var(--acc2);margin-bottom:4px">Körperanalyse &amp; Proportionen:</div>
    <div class="analysisRow"><span>Körperbau:</span> <b>${esc(ba.build_physique || 'Ausgewogen')}</b></div>
    <div class="analysisRow"><span>Schulter / Taille:</span> <b>${ba.shoulder_to_waist_ratio || '1.25'} Ratio</b></div>
    <div class="analysisRow"><span>Taille / Hüfte:</span> <b>${ba.waist_to_hip_ratio || '0.80'} Ratio</b></div>
    <div class="analysisRow"><span>Körpergröße (relativ):</span> <b>${ba.head_body_ratio || '1:7.5 heads'} (${ba.height_px || 800}px)</b></div>
    <div class="analysisRow"><span>Haltung:</span> <span style="color:var(--ok)">Aufrecht, anatomisch konsistent ✓</span></div>
  `;
}

function renderTurnaroundViews(views) {
  CSWAP_TURN_VIEWS = views;
  const grid = $('turnViewsGrid');
  grid.replaceChildren(...views.map((v, i) => {
    const tile = document.createElement('div');
    tile.className = 'viewTile';
    tile.dataset.angle = v.angle;

    const img = document.createElement('img');
    img.src = v.data_url;
    img.alt = v.label || `${v.angle}°`;

    const lbl = document.createElement('div');
    lbl.className = 'angleLabel';
    lbl.textContent = `${v.angle}°`;

    const sel = document.createElement('select');
    CANONICAL_ANGLES.forEach(ca => {
      const opt = document.createElement('option');
      opt.value = ca.angle;
      opt.textContent = `${ca.angle}°`;
      if (ca.angle === v.angle) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.onchange = e => {
      v.angle = parseInt(e.target.value, 10);
      lbl.textContent = `${v.angle}°`;
      CUSTOM_ANGLE_MAP[i] = v.angle;
    };

    tile.append(img, lbl, sel);

    tile.onmouseenter = () => {
      document.querySelectorAll('.viewTile').forEach(t => t.classList.remove('active'));
      tile.classList.add('active');
    };

    return tile;
  }));
}

// ======================================================================
// File Upload & Live Client-Server Processing
// ======================================================================

async function handlePortraitUpload(file) {
  if (!file) return;
  CSWAP_PORT_FILE = file;
  $('cswapRefImg').src = URL.createObjectURL(file);
  $('cswapRefPreview').style.display = 'flex';
  $('portResBadge').textContent = 'Analyse läuft…';

  try {
    const fd = new FormData();
    fd.append('portrait', file, file.name);
    const res = await api('/api/characters/analyze-portrait', { method: 'POST', body: fd });
    if (res.face_analysis) {
      renderFaceAnalysis(res.face_analysis);
      $('portResBadge').textContent = `${file.name} (${res.face_analysis.portrait_width}×${res.face_analysis.portrait_height})`;
    }
  } catch (e) {
    $('portResBadge').textContent = 'Analyse fehlgeschlagen';
    console.error('Portrait-Analyse Fehler:', e);
  }
}

async function handleTurnaroundUpload(file) {
  if (!file) return;
  CSWAP_TURN_FILE = file;
  $('turnResBadge').textContent = 'Analysiere 8 Perspektiven…';

  try {
    const fd = new FormData();
    fd.append('turnaround', file, file.name);
    fd.append('angle_map', JSON.stringify(CUSTOM_ANGLE_MAP));
    const res = await api('/api/characters/analyze-turnaround', { method: 'POST', body: fd });
    if (res.views && res.views.length) {
      renderTurnaroundViews(res.views);
      if (res.body_analysis) renderBodyAnalysis(res.body_analysis);
      $('cswapTurnPreviewBox').style.display = 'block';
      $('turnResBadge').textContent = `8 Ansichten extrahiert ✓`;
    }
  } catch (e) {
    $('turnResBadge').textContent = 'Auto-Slicing Fehler';
    alert('Turnaround-Sheet konnte nicht zerlegt werden: ' + e.message);
  }
}

async function saveCurrentAsCharacter() {
  const name = $('newCharName').value.trim();
  if (!name) {
    alert('Bitte einen Namen für den Charakter eingeben (z. B. "Oryvia")');
    $('newCharName').focus();
    return;
  }
  if (!CSWAP_PORT_FILE && !ACTIVE_SWAP_CHAR_ID) {
    alert('Bitte zuerst ein hochauflösendes Porträtfoto (Portrait Reference) hochladen');
    return;
  }
  if (!CSWAP_TURN_FILE && !ACTIVE_SWAP_CHAR_ID) {
    alert('Bitte zuerst ein 8-View Turnaround Sheet (Multi-Angle Body Reference) hochladen');
    return;
  }

  const btn = $('btnSaveCharacter');
  btn.disabled = true;
  btn.textContent = 'Speichere Charakter…';

  try {
    const fd = new FormData();
    fd.append('name', name);
    fd.append('description', $('newCharDesc').value.trim());
    fd.append('reference_mode', REF_MODE);
    fd.append('face_strength', $('cswapFaceStrength').value);
    fd.append('body_strength', $('cswapBodyStrength').value);
    fd.append('identity_lock', $('cswapIdentityLock').checked ? '1' : '0');
    fd.append('priority', $('cswapPriority').value);
    fd.append('temporal_consistency', $('cswapTemporal').value);
    fd.append('natural_motion', $('cswapNaturalMotion').checked ? '1' : '0');
    fd.append('angle_map', JSON.stringify(CUSTOM_ANGLE_MAP));

    if (CSWAP_PORT_FILE) fd.append('portrait', CSWAP_PORT_FILE, CSWAP_PORT_FILE.name);
    if (CSWAP_TURN_FILE) fd.append('turnaround', CSWAP_TURN_FILE, CSWAP_TURN_FILE.name);

    const newChar = await api('/api/characters', { method: 'POST', body: fd });
    await loadCharacters();
    selectSwapCharacter(newChar.id);
    $('newCharName').value = '';
    $('newCharDesc').value = '';
    alert(`Charakter "${newChar.name}" wurde dauerhaft gespeichert und kann ab sofort in allen Videos wiederverwendet werden!`);
  } catch (e) {
    alert('Fehler beim Speichern des Charakters: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Charakter speichern';
  }
}

// ======================================================================
// App Engine Refresh & View Logic
// ======================================================================

function refresh() {
  if (MODE === 'cswap') return;
  const eng = $('engine').value, e = CFG.engines[eng];
  optionList($('preset'), Object.entries(e.presets).map(([k, p]) => [k, p.label]), defaultPreset(eng));
  optionList($('seconds'), PRESET_DURATIONS, CFG.settings.default_seconds || 5);
  onDurationChange();
  $('go').disabled = !e.available;
  $('go').innerHTML = e.available ? '<span>🎬</span> Video generieren' : (e.quality_notice ? 'Wegen Bildfehlern deaktiviert' : 'Modelldownload wird geprüft');
  $('hint').innerHTML = HINTS[eng] + (e.quality_notice ? '<p class=notice>' + esc(e.quality_notice) + '</p>' : '');
  $('lastWrap').style.display = eng === 'h3' && MODE === 'i2v' ? 'flex' : 'none';
  $('dropHint').textContent = MODE === 'r2v' ? 'bis zu 9 Bilder' : eng === 'h3' ? 'Startbild; zweites Bild optional als letzter Frame' : 'Ein Startbild · Bildinhalt wird animiert';
}

function onDurationChange() {
  const isCustom = $('seconds').value === 'custom';
  $('customDurationBox').style.display = isCustom ? 'block' : 'none';
  if (isCustom) {
    syncCustomDur($('customSeconds').value || 30);
  }
}

function syncCustomDur(val) {
  const clamped = Math.max(5, Math.min(1800, parseInt(val, 10) || 5));
  $('customSlider').value = clamped;
  $('customSeconds').value = clamped;
  $('customDurLabel').textContent = fmt(clamped);
}

function syncAspectChips(val) {
  document.querySelectorAll('#aspectChips .aspectChip').forEach(c => {
    c.classList.toggle('active', c.dataset.ar === val);
  });
}

async function loadStudioVideos() {
  try {
    const res = await api('/api/character-swap/source-videos');
    const sel = $('cswapSourceVideo');
    if (!res.videos || !res.videos.length) {
      sel.replaceChildren(new Option('Noch keine fertigen Studio-Videos vorhanden', ''));
    } else {
      sel.replaceChildren(...res.videos.map(v => {
        const opt = document.createElement('option');
        opt.value = v.id;
        opt.textContent = `${v.title} (${v.engine.toUpperCase()}, ${v.duration}s)`;
        return opt;
      }));
    }
  } catch (e) {
    console.error('Konnte Studio-Videos nicht laden:', e);
  }
}

function setSourceMode(sm) {
  CSWAP_SOURCE_MODE = sm;
  $('btnSourceStudio').classList.toggle('on', sm === 'studio');
  $('btnSourceUpload').classList.toggle('on', sm === 'upload');
  $('cswapStudioBox').style.display = sm === 'studio' ? 'block' : 'none';
  $('cswapUploadBox').style.display = sm === 'upload' ? 'block' : 'none';
}

function setMode(mode) {
  MODE = mode;
  document.querySelectorAll('#modeTabs button').forEach(b => {
    b.classList.toggle('on', b.dataset.m === mode);
    b.setAttribute('aria-pressed', b.dataset.m === mode);
  });
  if (mode === 'cswap') {
    $('genBox').style.display = 'none';
    $('cswapBox').style.display = 'block';
    loadStudioVideos();
    return;
  }
  $('genBox').style.display = 'block';
  $('cswapBox').style.display = 'none';
  $('imgBox').style.display = mode === 't2v' ? 'none' : 'block';
  $('imgLabel').textContent = mode === 'r2v' ? 'Referenzbilder (Person / Outfit / Ort)' : 'Startbild';
  const list = Object.entries(CFG.engines).filter(([, e]) => e.modes.includes(mode));
  optionList($('engine'), list.map(([k, e]) => [k, e.label + (e.available ? '' : ' · nicht aktiv')]), CFG.settings.default_engine);
  optionList($('aspect'), CFG.aspects.filter(a => mode !== 't2v' || a !== 'image').map(a => [a, a === 'image' ? 'wie Bild' : a]), mode === 't2v' ? CFG.settings.default_aspect : 'image');
  syncAspectChips($('aspect').value);
  refresh();
  drawThumbs();
}

function drawThumbs() {
  URLS.forEach(u => URL.revokeObjectURL(u));
  URLS = [];
  $('thumbs').replaceChildren();
  FILES.forEach((f, i) => {
    const d = document.createElement('div'), im = document.createElement('img'), caption = document.createElement('span'), remove = document.createElement('i');
    const u = URL.createObjectURL(f);
    URLS.push(u);
    im.src = u;
    im.alt = `Eingabebild ${i + 1}: ${f.name}`;
    caption.textContent = MODE === 'r2v' ? `Bild ${i + 1}` : i ? 'Ende' : 'Start';
    remove.textContent = '×';
    remove.setAttribute('aria-label', `Bild ${i + 1} entfernen`);
    remove.onclick = () => { FILES.splice(i, 1); drawThumbs(); };
    d.append(im, caption, remove);
    $('thumbs').append(d);
  });
}

function addFiles(list) {
  const max = MODE === 'r2v' ? 9 : $('engine').value === 'h3' ? 2 : 1;
  if (FILES.length + [...list].length > max) {
    alert(`Dieses Modell akzeptiert maximal ${max} Bild(er). Vorhandenes Bild erst entfernen.`);
    return;
  }
  const candidates = [...list];
  if (candidates.some(f => (!f.type.startsWith('image/') && !/\\.(jpe?g|png|webp|heic|heif|bmp|tiff?)$/i.test(f.name)) || f.size > 50 * 1024 * 1024)) {
    alert('Nur Bilder bis 50 MB');
    return;
  }
  FILES.push(...candidates);
  drawThumbs();
}

// ======================================================================
// Prompt Templates & AI Enhancer
// ======================================================================

function updatePromptCount() {
  const p = $('prompt');
  const count = $('promptCount');
  if (!p || !count) return;
  const val = p.value.trim();
  const chars = val.length;
  const words = val ? val.split(/\\s+/).length : 0;
  count.textContent = `${chars} Zeichen · ${words} Wörter`;
}

function renderPromptTags(cat) {
  const row = $('promptTagsRow');
  if (!row) return;
  const tags = PROMPT_TAGS_BY_CAT[cat] || PROMPT_TAGS_BY_CAT.kamera;
  row.replaceChildren(...tags.map(t => {
    const span = document.createElement('span');
    span.className = 'promptTag';
    span.textContent = t.label;
    span.onclick = () => {
      const p = $('prompt');
      const val = t.tag;
      if (!p.value.trim()) {
        p.value = val;
      } else {
        p.value += `, ${val}`;
      }
      updatePromptCount();
      p.focus();
    };
    return span;
  }));
}

async function enhancePromptInteractive() {
  const p = $('prompt');
  const text = p.value.trim();
  if (!text) {
    p.focus();
    return;
  }
  const btn = $('btnEnhanceNow');
  btn.disabled = true;
  btn.textContent = '⏳ Optimiere…';

  try {
    const dur = $('seconds').value === 'custom' ? +$('customSeconds').value : +$('seconds').value;
    const res = await api('/api/prompt/enhance', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt: text,
        engine: $('engine').value,
        seconds: dur || 10,
        has_image: FILES.length > 0 || !!ACTIVE_GEN_CHAR_ID
      })
    });
    if (res.ok && res.enhanced_prompt) {
      PROMPT_HISTORY.push(text);
      $('btnUndoPrompt').style.display = 'inline-flex';
      p.value = res.enhanced_prompt;
      updatePromptCount();
      p.focus();
    }
  } catch (e) {
    alert('KI-Optimierung fehlgeschlagen: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '✨ Mit KI optimieren';
  }
}

function undoPromptEnhancement() {
  if (!PROMPT_HISTORY.length) return;
  const prev = PROMPT_HISTORY.pop();
  $('prompt').value = prev;
  updatePromptCount();
  if (!PROMPT_HISTORY.length) $('btnUndoPrompt').style.display = 'none';
  $('prompt').focus();
}

async function loadPromptTemplates() {
  try {
    const res = await api('/api/prompt/templates');
    PROMPT_TEMPLATES_DATA = res.templates || [];
    renderPromptTemplates();
  } catch (e) {
    console.error('Konnte Prompt-Vorlagen nicht laden:', e);
  }
}

function renderPromptTemplates() {
  const grid = $('tplGrid');
  if (!grid || !PROMPT_TEMPLATES_DATA.length) return;
  grid.replaceChildren(...PROMPT_TEMPLATES_DATA.map(t => {
    const card = document.createElement('div');
    card.className = 'tplCard';
    card.innerHTML = `
      <div class="tplCategory">${esc(t.category)}</div>
      <b>${esc(t.label)}</b>
      <small>${esc(t.prompt)}</small>
    `;
    card.onclick = () => {
      $('prompt').value = t.prompt;
      updatePromptCount();
      closeTemplatesModal();
      $('prompt').focus();
    };
    return card;
  }));
}

function pickRandomPrompt() {
  if (!PROMPT_TEMPLATES_DATA.length) return;
  const idx = Math.floor(Math.random() * PROMPT_TEMPLATES_DATA.length);
  $('prompt').value = PROMPT_TEMPLATES_DATA[idx].prompt;
  updatePromptCount();
  $('prompt').focus();
}

function openTemplatesModal() {
  $('templatesModal').style.display = 'flex';
  if (!PROMPT_TEMPLATES_DATA.length) loadPromptTemplates();
}

function closeTemplatesModal() {
  $('templatesModal').style.display = 'none';
}

// ======================================================================
// Theater Lightbox Modal
// ======================================================================

let LIGHTBOX_CURRENT_JOB = null;

function openLightbox(j) {
  LIGHTBOX_CURRENT_JOB = j;
  const modal = $('lightboxModal');
  const video = $('lightboxVideo');
  const promptBox = $('lightboxPrompt');
  const tagsBox = $('lightboxTags');

  video.src = `/media/${j.id}/video`;
  video.poster = `/media/${j.id}/thumb`;
  promptBox.textContent = j.final_prompt || j.prompt;

  const engLabel = j.type === 'character_swap' ? `Character Swap (${j.model || 'CoreML'})` : (CFG.engines[j.engine]?.label || j.engine);
  const tags = [
    `Modell: ${engLabel}`,
    `Preset: ${j.preset || 'Standard'}`,
    `Seed: ${j.seed}`,
    `Dauer: ${j.seconds || '?'} s`,
    `FPS: ${j.fps || 24}`
  ];
  if (j.character_name) tags.push(`Charakter: ${j.character_name}`);
  tagsBox.replaceChildren(...tags.map(t => {
    const span = document.createElement('span');
    span.className = 'tag';
    span.textContent = t;
    return span;
  }));

  modal.style.display = 'flex';
  video.play().catch(() => {});
}

function closeLightbox() {
  const modal = $('lightboxModal');
  const video = $('lightboxVideo');
  video.pause();
  video.src = '';
  modal.style.display = 'none';
  LIGHTBOX_CURRENT_JOB = null;
}

// ======================================================================
// Video Comparison Modal (Split-Curtain & Side-by-Side)
// ======================================================================

let COMPARE_MODE = 'curtain';
let IS_DRAGGING_CURTAIN = false;

function populateCompareSelectors() {
  const doneJobs = ALL_JOBS.filter(j => j.status === 'done');
  const selA = $('compareSelA');
  const selB = $('compareSelB');
  if (!selA || !selB) return;

  const optionsA = doneJobs.map((j, i) => new Option(`${j.prompt.slice(0, 32)}… (${j.engine})`, j.id, i === 0, i === 0));
  const optionsB = doneJobs.map((j, i) => new Option(`${j.prompt.slice(0, 32)}… (${j.engine})`, j.id, i === 1, i === 1));

  selA.replaceChildren(...optionsA);
  selB.replaceChildren(...optionsB);

  updateCompareSources();
}

function updateCompareSources() {
  const idA = $('compareSelA').value;
  const idB = $('compareSelB').value;
  if (COMPARE_MODE === 'curtain') {
    const vA = $('compVidA');
    const vB = $('compVidB');
    if (idA) vA.src = `/media/${idA}/video`;
    if (idB) vB.src = `/media/${idB}/video`;
  } else {
    const vA = $('compSideVidA');
    const vB = $('compSideVidB');
    if (idA) vA.src = `/media/${idA}/video`;
    if (idB) vB.src = `/media/${idB}/video`;
  }
}

function setCompareMode(mode) {
  COMPARE_MODE = mode;
  $('btnCompCurtain').classList.toggle('on', mode === 'curtain');
  $('btnCompSide').classList.toggle('on', mode === 'side');
  $('compCurtainWrap').style.display = mode === 'curtain' ? 'block' : 'none';
  $('compSideWrap').style.display = mode === 'side' ? 'grid' : 'none';
  updateCompareSources();
}

function openCompareModal() {
  populateCompareSelectors();
  $('compareModal').style.display = 'flex';
}

function closeCompareModal() {
  const vids = [$('compVidA'), $('compVidB'), $('compSideVidA'), $('compSideVidB')];
  vids.forEach(v => { if (v) { v.pause(); v.src = ''; } });
  $('compareModal').style.display = 'none';
}

// ======================================================================
// App Boot & Event Listeners
// ======================================================================

async function boot() {
  CFG = await api('/api/config');
  $('upscale').value = CFG.settings.delivery_upscale || '1080p';
  $('fps').value = CFG.settings.default_fps || 24;
  $('transition').value = CFG.settings.default_transition || 'cut';
  $('enhance').checked = CFG.settings.enhance_prompt;
  $('s_emodel').value = CFG.settings.enhancer_model;
  $('s_eurl').value = CFG.settings.enhancer_url;
  for (const [id, key] of [['s_free', 'free_memory_before_render'], ['s_restore', 'restore_services_after'], ['s_awake', 'keep_awake']]) {
    $(id).checked = CFG.settings[key];
  }
  $('s_out').value = CFG.settings.output_dir;
  $('s_istr').value = CFG.settings.ltx_image_strength;

  document.querySelectorAll('#modeTabs button').forEach(b => b.onclick = () => setMode(b.dataset.m));
  $('engine').onchange = refresh;
  $('seconds').onchange = onDurationChange;
  $('customSlider').oninput = e => syncCustomDur(e.target.value);
  $('customSeconds').oninput = e => syncCustomDur(e.target.value);
  $('file').onchange = e => { addFiles(e.target.files); e.target.value = ''; };

  // Aspect ratio visual chips
  document.querySelectorAll('#aspectChips .aspectChip').forEach(chip => {
    chip.onclick = () => {
      $('aspect').value = chip.dataset.ar;
      syncAspectChips(chip.dataset.ar);
    };
  });
  $('aspect').onchange = e => syncAspectChips(e.target.value);

  // Prompt actions & counting
  $('prompt').oninput = updatePromptCount;
  $('btnEnhanceNow').onclick = enhancePromptInteractive;
  $('btnUndoPrompt').onclick = undoPromptEnhancement;
  $('btnRandomPrompt').onclick = pickRandomPrompt;
  $('btnClearPrompt').onclick = () => { $('prompt').value = ''; updatePromptCount(); };
  $('btnRandomSeed').onclick = () => { $('seed').value = Math.floor(Math.random() * 2147483647); };

  // Tag categories
  document.querySelectorAll('.tagCatBtn').forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll('.tagCatBtn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderPromptTags(btn.dataset.cat);
    };
  });
  renderPromptTags('kamera');

  // Templates modal triggers
  $('btnOpenTemplatesHeader').onclick = openTemplatesModal;
  $('btnCloseTemplates').onclick = closeTemplatesModal;

  // Comparison modal triggers
  $('btnOpenCompareHeader').onclick = openCompareModal;
  $('btnCloseCompare').onclick = closeCompareModal;
  $('btnCompCurtain').onclick = () => setCompareMode('curtain');
  $('btnCompSide').onclick = () => setCompareMode('side');
  $('compareSelA').onchange = updateCompareSources;
  $('compareSelB').onchange = updateCompareSources;

  $('btnCompPlayPause').onclick = () => {
    const vids = COMPARE_MODE === 'curtain' ? [$('compVidA'), $('compVidB')] : [$('compSideVidA'), $('compSideVidB')];
    if (vids[0].paused) {
      vids.forEach(v => v.play().catch(() => {}));
      $('btnCompPlayPause').textContent = '⏸ Pausieren';
    } else {
      vids.forEach(v => v.pause());
      $('btnCompPlayPause').textContent = '▶ Abspielen';
    }
  };
  $('btnCompSyncSeek').onclick = () => {
    const vids = COMPARE_MODE === 'curtain' ? [$('compVidA'), $('compVidB')] : [$('compSideVidA'), $('compSideVidB')];
    vids.forEach(v => { v.currentTime = 0; });
  };

  // Curtain slider drag listener
  const curtainArea = $('compareViewArea');
  const divider = $('curtainDivider');
  const curtainTop = $('compCurtainTop');

  function updateCurtain(x) {
    const rect = curtainArea.getBoundingClientRect();
    const pct = Math.max(0, Math.min(100, ((x - rect.left) / rect.width) * 100));
    divider.style.left = `${pct}%`;
    curtainTop.style.clipPath = `polygon(0 0, ${pct}% 0, ${pct}% 100%, 0 100%)`;
  }

  divider.onmousedown = () => { IS_DRAGGING_CURTAIN = true; };
  window.addEventListener('mouseup', () => { IS_DRAGGING_CURTAIN = false; });
  window.addEventListener('mousemove', e => {
    if (IS_DRAGGING_CURTAIN) updateCurtain(e.clientX);
  });

  // Lightbox modal triggers
  $('btnCloseLightbox').onclick = closeLightbox;
  $('btnCopyLightboxPrompt').onclick = () => {
    if (LIGHTBOX_CURRENT_JOB) {
      navigator.clipboard.writeText(LIGHTBOX_CURRENT_JOB.final_prompt || LIGHTBOX_CURRENT_JOB.prompt);
      $('btnCopyLightboxPrompt').textContent = 'Kopiert ✓';
      setTimeout(() => $('btnCopyLightboxPrompt').textContent = '📋 Prompt kopieren', 1500);
    }
  };
  $('btnLightboxDownload').onclick = () => {
    if (LIGHTBOX_CURRENT_JOB) window.location.href = `/media/${LIGHTBOX_CURRENT_JOB.id}/download`;
  };
  $('btnLightboxReveal').onclick = async () => {
    if (LIGHTBOX_CURRENT_JOB) await api(`/api/jobs/${LIGHTBOX_CURRENT_JOB.id}/reveal`, { method: 'POST' });
  };
  $('btnLightboxSnapshot').onclick = () => {
    const v = $('lightboxVideo');
    if (LIGHTBOX_CURRENT_JOB && v) {
      captureVideoFrame(v, `${LIGHTBOX_CURRENT_JOB.id}_frame_${Math.round(v.currentTime * 1000)}ms.png`);
    }
  };

  // Keyboard navigation for lightbox
  window.addEventListener('keydown', e => {
    if ($('lightboxModal').style.display === 'flex') {
      const v = $('lightboxVideo');
      if (e.key === 'Escape') closeLightbox();
      if (e.key === ' ') {
        e.preventDefault();
        if (v.paused) v.play(); else v.pause();
      }
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        v.currentTime = Math.max(0, v.currentTime - 1 / 24);
      }
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        v.currentTime = Math.min(v.duration || 10, v.currentTime + 1 / 24);
      }
      if (e.key === 'l' || e.key === 'L') {
        v.loop = !v.loop;
      }
    }
  });

  // Gallery filters & search
  $('searchJobs').oninput = e => {
    SEARCH_QUERY = e.target.value.toLowerCase().trim();
    filterAndRenderJobs();
  };
  document.querySelectorAll('#filterPills button').forEach(b => {
    b.onclick = () => {
      document.querySelectorAll('#filterPills button').forEach(p => p.classList.remove('active'));
      b.classList.add('active');
      CURRENT_FILTER = b.dataset.filter;
      filterAndRenderJobs();
    };
  });
  $('btnRefreshJobs').onclick = () => poll();

  // Dropzone setup
  const drop = $('drop');
  drop.onclick = () => $('file').click();
  drop.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } };
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('hover'); };
  drop.ondragleave = () => drop.classList.remove('hover');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('hover'); addFiles(e.dataTransfer.files); };

  // Character Library modal triggers
  $('btnOpenCharLibHeader').onclick = openCharLibrary;
  $('btnManageCharsGen').onclick = openCharLibrary;
  $('btnOpenCharLibSwap').onclick = openCharLibrary;
  $('btnCloseCharLib').onclick = closeCharLibrary;
  $('btnModalNewChar').onclick = () => { closeCharLibrary(); setMode('cswap'); clearSwapCharacter(); };

  // Character selection dropdowns
  $('genCharSelect').onchange = e => selectGenCharacter(e.target.value);
  $('cswapCharSelect').onchange = e => selectSwapCharacter(e.target.value);

  // Three Reference Mode buttons
  document.querySelectorAll('#refModeTabs button').forEach(b => {
    b.onclick = () => setRefMode(b.dataset.rmode);
  });

  // Portrait Upload
  const pDrop = $('cswapRefDrop');
  const pFile = $('cswapRefFile');
  pDrop.onclick = () => pFile.click();
  pDrop.ondragover = e => { e.preventDefault(); pDrop.classList.add('hover'); };
  pDrop.ondragleave = () => pDrop.classList.remove('hover');
  pDrop.ondrop = e => { e.preventDefault(); pDrop.classList.remove('hover'); if (e.dataTransfer.files[0]) handlePortraitUpload(e.dataTransfer.files[0]); };
  pFile.onchange = e => { if (e.target.files[0]) handlePortraitUpload(e.target.files[0]); };

  // Turnaround Sheet Upload
  const tDrop = $('cswapTurnDrop');
  const tFile = $('cswapTurnFile');
  tDrop.onclick = () => tFile.click();
  tDrop.ondragover = e => { e.preventDefault(); tDrop.classList.add('hover'); };
  tDrop.ondragleave = () => tDrop.classList.remove('hover');
  tDrop.ondrop = e => { e.preventDefault(); tDrop.classList.remove('hover'); if (e.dataTransfer.files[0]) handleTurnaroundUpload(e.dataTransfer.files[0]); };
  tFile.onchange = e => { if (e.target.files[0]) handleTurnaroundUpload(e.target.files[0]); };

  $('btnResetAngleOrder').onclick = () => {
    CUSTOM_ANGLE_MAP = [0, 45, 90, 135, 180, 225, 270, 315];
    if (CSWAP_TURN_FILE) handleTurnaroundUpload(CSWAP_TURN_FILE);
  };

  $('btnSaveCharacter').onclick = saveCurrentAsCharacter;

  // Video source buttons
  $('btnSourceStudio').onclick = () => setSourceMode('studio');
  $('btnSourceUpload').onclick = () => setSourceMode('upload');

  $('cswapVideoDrop').onclick = () => $('cswapVideoFile').click();
  $('cswapVideoFile').onchange = e => {
    if (e.target.files && e.target.files[0]) {
      CSWAP_VIDEO_FILE = e.target.files[0];
      $('cswapVideoName').textContent = `Video gewählt: ${CSWAP_VIDEO_FILE.name} (${Math.round(CSWAP_VIDEO_FILE.size / 1024 / 1024 * 10) / 10} MB)`;
    }
  };

  // Sliders
  $('cswapFaceStrength').oninput = e => $('cswapFaceStrengthVal').textContent = (+e.target.value).toFixed(2);
  $('cswapBodyStrength').oninput = e => $('cswapBodyStrengthVal').textContent = (+e.target.value).toFixed(2);
  $('cswapTemporal').oninput = e => $('cswapTemporalVal').textContent = (+e.target.value).toFixed(2);
  $('cswapExpr').oninput = e => $('cswapExprVal').textContent = e.target.value + '%';

  document.querySelectorAll('.chk').forEach(d => {
    const inp = d.querySelector('input'), span = d.querySelector('span');
    if (inp && span) {
      const l = document.createElement('label');
      l.htmlFor = inp.id;
      l.style.cssText = 'margin:0;color:inherit;font:inherit;cursor:pointer';
      l.append(...span.childNodes);
      span.replaceWith(l);
    }
  });

  setMode('t2v');
  await loadCharacters();
  await loadPromptTemplates();
  await poll();
  await status();
  setInterval(poll, 3000);
  setInterval(status, 5000);
}

// ======================================================================
// Video Generation Execution
// ======================================================================

$('go').onclick = async () => {
  if (!$('prompt').value.trim()) { $('prompt').focus(); return; }
  if (MODE !== 't2v' && !FILES.length && !ACTIVE_GEN_CHAR_ID) {
    alert('Bitte ein Bild hinzufügen oder einen Charakter auswählen');
    return;
  }
  const fd = new FormData();
  const dur = $('seconds').value === 'custom' ? $('customSeconds').value : $('seconds').value;
  fd.append('seconds', dur);
  for (const key of ['prompt', 'engine', 'preset', 'aspect', 'count', 'seed', 'upscale', 'fps', 'transition']) {
    fd.append(key, $(key).value);
  }
  fd.append('enhance', $('enhance').checked ? '1' : '0');
  fd.append('use_last_frame', $('lastframe').checked ? '1' : '0');
  if (ACTIVE_GEN_CHAR_ID) fd.append('character_id', ACTIVE_GEN_CHAR_ID);
  if (MODE !== 't2v') FILES.forEach(f => fd.append('images', f, f.name));

  $('go').disabled = true;
  $('go').innerHTML = '<span>⏳</span> Wird eingereiht…';
  try {
    await api('/api/generate', { method: 'POST', body: fd });
    await poll();
  } catch (e) {
    alert(e.message);
  } finally {
    refresh();
  }
};

$('goSwap').onclick = async () => {
  const fd = new FormData();

  if (ACTIVE_SWAP_CHAR_ID) {
    fd.append('character_id', ACTIVE_SWAP_CHAR_ID);
  } else {
    if (!CSWAP_PORT_FILE && REF_MODE !== 'body_only') {
      alert('Bitte ein Porträtfoto für die Gesichtsidentität hochladen oder einen Charakter wählen');
      return;
    }
    if (CSWAP_PORT_FILE) fd.append('reference_image', CSWAP_PORT_FILE, CSWAP_PORT_FILE.name);
    if (CSWAP_TURN_FILE) fd.append('turnaround_sheet', CSWAP_TURN_FILE, CSWAP_TURN_FILE.name);
  }

  if (CSWAP_SOURCE_MODE === 'studio') {
    const targetId = $('cswapSourceVideo').value;
    if (!targetId) {
      alert('Bitte ein Studio-Video auswählen oder ein eigenes Video hochladen');
      return;
    }
    fd.append('target_job_id', targetId);
  } else {
    if (!CSWAP_VIDEO_FILE) {
      alert('Bitte ein Zielvideo zum Austauschen hochladen');
      return;
    }
    fd.append('target_video', CSWAP_VIDEO_FILE, CSWAP_VIDEO_FILE.name);
  }

  fd.append('reference_mode', REF_MODE);
  fd.append('model', $('cswapModel').value);
  fd.append('quality', $('cswapQuality').value);
  fd.append('face_selector', $('cswapSelector').value);
  fd.append('face_strength', $('cswapFaceStrength').value);
  fd.append('body_strength', $('cswapBodyStrength').value);
  fd.append('swap_strength', $('cswapFaceStrength').value);
  fd.append('identity_lock', $('cswapIdentityLock').checked ? '1' : '0');
  fd.append('priority', $('cswapPriority').value);
  fd.append('temporal_consistency', $('cswapTemporal').value);
  fd.append('natural_motion', $('cswapNaturalMotion').checked ? '1' : '0');
  fd.append('preserve_expression', '1');
  fd.append('expression_factor', $('cswapExpr').value);
  fd.append('use_occlusion', $('cswapOcclusion').checked ? '1' : '0');
  fd.append('upscale', $('cswapUpscale').value);

  $('goSwap').disabled = true;
  $('goSwap').innerHTML = '<span>⏳</span> Swap wird gestartet…';
  try {
    await api('/api/character-swap', { method: 'POST', body: fd });
    await poll();
    alert('Multi-Angle Character Swap erfolgreich eingereiht! Fortschritt siehe rechts.');
  } catch (e) {
    alert('Fehler: ' + e.message);
  } finally {
    $('goSwap').disabled = false;
    $('goSwap').innerHTML = '<span>🧬</span> Character Swap starten';
  }
};

$('saveS').onclick = async () => {
  const eng = $('engine').value;
  const dur = $('seconds').value === 'custom' ? +$('customSeconds').value : +$('seconds').value;
  const body = {
    output_dir: $('s_out').value,
    free_memory_before_render: $('s_free').checked,
    restore_services_after: $('s_restore').checked,
    keep_awake: $('s_awake').checked,
    ltx_image_strength: +$('s_istr').value,
    delivery_upscale: $('upscale').value,
    enhance_prompt: $('enhance').checked,
    enhancer_model: $('s_emodel').value,
    enhancer_url: $('s_eurl').value,
    default_engine: eng,
    default_aspect: $('aspect').value,
    default_seconds: dur,
    default_fps: +$('fps').value,
    default_transition: $('transition').value
  };
  body[eng === 'h3ref' ? 'h3_preset' : `${eng}_preset`] = $('preset').value;
  try {
    CFG.settings = await api('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    $('saveS').textContent = 'Gespeichert ✓';
    setTimeout(() => $('saveS').textContent = 'Einstellungen speichern', 1600);
  } catch (e) {
    alert(e.message);
  }
};

// ======================================================================
// Job Polling & UI Rendering
// ======================================================================

const SEEN = new Map();

async function poll() {
  if (busyPoll) return;
  busyPoll = true;
  try {
    const { jobs } = await api('/api/jobs');
    ALL_JOBS = jobs || [];
    filterAndRenderJobs();
  } catch (e) {
    $('empty').textContent = `Verbindung unterbrochen: ${e.message}`;
  } finally {
    busyPoll = false;
  }
}

function filterAndRenderJobs() {
  const filtered = ALL_JOBS.filter(j => {
    if (CURRENT_FILTER === 'done' && j.status !== 'done') return false;
    if (CURRENT_FILTER === 'active' && !ACTIVE.has(j.status)) return false;
    if (SEARCH_QUERY) {
      const hay = `${j.prompt || ''} ${j.final_prompt || ''} ${j.character_name || ''} ${j.engine || ''}`.toLowerCase();
      if (!hay.includes(SEARCH_QUERY)) return false;
    }
    return true;
  });

  const countBadge = $('resultsCount');
  if (countBadge) countBadge.textContent = `${ALL_JOBS.length} Videos`;

  $('empty').style.display = filtered.length ? 'none' : 'block';
  const grid = $('grid');
  const ids = new Set(filtered.map(j => j.id));
  [...grid.children].forEach(c => {
    if (!ids.has(c.dataset.id)) c.remove();
  });

  for (const [idx, j] of filtered.entries()) {
    let card = grid.querySelector(`[data-id="${j.id}"]`);
    const elapsed = Date.now() / 1000 - (j.started || j.created);
    const key = JSON.stringify([j.status, j.phase, j.progress, j.step, j.eta_seconds, j.output, j.error, j.visual_review, j.status === 'running' ? Math.floor(elapsed / 5) : 0]);
    if (card && SEEN.get(j.id) === key) continue;
    SEEN.set(j.id, key);

    const phase = esc(j.phase), step = j.step ? ` · ${esc(j.step)}` : '', m = j.meta || {};
    const eta = j.eta_seconds ? ` · Restzeit: ca. ${fmt(j.eta_seconds)}` : '';
    const pct = Math.round((j.progress || 0) * 100);

    let mediaHTML = '';
    if (j.status === 'done') {
      mediaHTML = `
        <div class="videoContainer" data-vid-id="${j.id}">
          <video src="/media/${j.id}/video" playsinline preload="metadata" poster="/media/${j.id}/thumb" aria-label="Generiertes Video"></video>
          <div class="playerOverlay">
            <div class="playerControlsLeft">
              <button type="button" class="btnPlayer btnPlayPause" title="Abspielen / Pausieren">▶</button>
              <button type="button" class="btnPlayer btnLoop" title="Schleife an/aus">🔁</button>
              <button type="button" class="btnPlayer btnMute" title="Ton an/aus">🔊</button>
              <button type="button" class="btnPlayer btnSpeed" title="Geschwindigkeit">1.0x</button>
              <button type="button" class="btnPlayer btnStepBack" title="1 Frame zurück (1/24s)">⏮</button>
              <button type="button" class="btnPlayer btnStepFwd" title="1 Frame vor (1/24s)">⏭</button>
            </div>
            <div class="playerControlsRight">
              <button type="button" class="btnPlayer btnSnapshot" title="Frame als PNG erfassen">📸</button>
              <button type="button" class="btnPlayer btnDownload" title="Direkt als MP4 herunterladen">💾</button>
              <button type="button" class="btnPlayer btnLightbox" title="Kinomodus (Fullscreen)">⛶</button>
            </div>
          </div>
        </div>
      `;
    } else {
      mediaHTML = `
        <div class="videoContainer">
          <div class="ph">
            <span>${j.status === 'error' ? '❌ Fehler' : phase}${step}${eta}</span>
            ${ACTIVE.has(j.status) ? `<div class="bar" role="progressbar" aria-label="Renderfortschritt" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div><span>${pct}% · ${fmt(elapsed)}</span>` : ''}
          </div>
        </div>
      `;
    }

    const engLabel = j.type === 'character_swap' ? `Character Swap (${j.model || 'CoreML'})` : (CFG.engines[j.engine]?.label || j.engine);
    const tags = [['Status', j.status], [null, engLabel], [null, j.preset], [null, `Seed ${j.seed}`]];
    if (j.character_name) tags.push(['Charakter', j.character_name]);
    if (j.reference_mode) tags.push(['Modus', j.reference_mode]);
    if (j.identity_lock) tags.push([null, 'Identity Lock ✓']);
    if (j.seconds) tags.push([null, `${j.seconds} s`]);
    if (j.total_scenes && j.total_scenes > 1) tags.push([null, `${j.total_scenes} Szenen`]);
    if (j.fps) tags.push([null, `${j.fps} fps`]);
    if (m.width) tags.push([null, `${m.width}×${m.height} generiert`]);
    const stream = j.probe?.streams?.find(s => s.codec_type === 'video');
    if (stream) tags.push([null, `${stream.width}×${stream.height} Export`]);
    if (j.probe?.format?.duration) tags.push([null, `${Number(j.probe.format.duration).toFixed(3)} s tatsächlich`]);
    if (j.duration_s) tags.push([null, `Renderdauer: ${fmt(j.duration_s)}`]);

    const tagHTML = tags.map(([label, value]) => `<span class="tag ${j.status === 'done' ? 'done' : j.status === 'paused' ? 'error' : j.status === 'running' ? 'running' : ''}">${esc(label ? `${label}: ${value}` : value)}</span>`).join('');

    // Storyboard scenes rendering
    let storyboardHTML = '';
    if (j.storyboard && j.storyboard.length > 1) {
      storyboardHTML = `<div style=\"margin-top:8px;font-size:11px;border-top:1px solid var(--line);padding-top:6px\">` +
        `<b>Szenen-Plan (${j.storyboard.length} Segmente à ~5 s):</b><div style=\"display:flex;flex-direction:column;gap:3px;margin-top:4px;max-height:160px;overflow:auto\">` +
        j.storyboard.map(sc => {
          const isCurrent = sc.scene === j.current_scene && j.status === 'running';
          const stClass = sc.status === 'done' ? 'done' : sc.status === 'failed' ? 'error' : isCurrent ? 'running' : '';
          const stLabel = sc.status === 'done' ? 'Fertig ✓' : sc.status === 'failed' ? 'Fehler' : isCurrent ? 'Rendert…' : 'Wartet';
          return `<div style=\"display:flex;align-items:center;justify-content:space-between;padding:3px 6px;background:rgba(255,255,255,0.03);border-radius:6px;border:1px solid var(--line)\">` +
            `<span><b>Szene ${sc.scene}</b> (${sc.duration}s): ${esc(sc.title || '')}</span>` +
            `<span class=\"tag ${stClass}\">${stLabel}</span></div>`;
        }).join('') + `</div></div>`;
    }

    const html = `
      ${mediaHTML}
      <div class="meta">
        <div class="p" title="Klicken für Kinomodus / Details">${esc(j.prompt)}</div>
        <div class="tags">${tagHTML}</div>
        ${j.error ? `<div class="err">${esc(j.error)}</div>` : ''}
        ${j.status === 'done' ? `<small class="${j.visual_review?.verdict === 'rejected' ? 'err' : ''}">Ergebnis · ${esc(j.visual_review?.verdict === 'rejected' ? 'Visuell abgelehnt' : j.visual_review?.verdict === 'limited' ? 'Mit Einschränkungen geprüft' : 'Geprüft &amp; verifiziert')}</small>${j.visual_review?.reason ? `<small>${esc(j.visual_review.reason)}</small>` : ''}` : ''}
        <div class="acts">
          ${j.status === 'done' ? '<button data-a="reveal">📂 Im Finder</button><button data-a="native">Nativ</button><button data-a="cswap-load" style="color:var(--acc2);font-weight:600">🧬 In Swap laden</button>' : ''}
          ${j.status === 'running' ? '<button data-a="pause">Pausieren</button>' : ''}
          ${j.status === 'paused' ? '<button data-a="resume">Fortsetzen</button>' : ''}
          ${ACTIVE.has(j.status) ? '<button data-a="cancel">Abbrechen</button>' : ''}
          <button data-a="reuse">📋 Prompt/Seed</button>
          ${!ACTIVE.has(j.status) ? '<button data-a="del">Entfernen</button>' : ''}
        </div>
        <details>
          <summary>Details, Parameter &amp; Protokoll</summary>
          ${storyboardHTML}
          <pre style="white-space:pre-wrap;font-size:11px;overflow-wrap:anywhere;margin-top:6px">${esc(j.final_prompt || j.prompt)}\n\n${esc(JSON.stringify(m, null, 2))}\n${esc((j.log || []).join('\n'))}</pre>
        </details>
      </div>
    `;

    if (!card) {
      card = document.createElement('article');
      card.className = 'card';
      card.dataset.id = j.id;
      grid.insertBefore(card, grid.children[idx] || null);
    }

    if (j.status === 'done' && card.dataset.done === j.output && card.dataset.review === JSON.stringify(j.visual_review)) continue;
    const detailsOpen = card.querySelector('details')?.open;
    card.innerHTML = html;
    if (detailsOpen) card.querySelector('details').open = true;
    if (j.status === 'done') {
      card.dataset.done = j.output;
      card.dataset.review = JSON.stringify(j.visual_review);
    }

    // Bind custom player overlay controls
    const vid = card.querySelector('video');
    if (vid) {
      const btnPlay = card.querySelector('.btnPlayPause');
      const btnLoop = card.querySelector('.btnLoop');
      const btnMute = card.querySelector('.btnMute');
      const btnSpeed = card.querySelector('.btnSpeed');
      const btnStepBack = card.querySelector('.btnStepBack');
      const btnStepFwd = card.querySelector('.btnStepFwd');
      const btnSnapshot = card.querySelector('.btnSnapshot');
      const btnDownload = card.querySelector('.btnDownload');
      const btnLb = card.querySelector('.btnLightbox');
      const pText = card.querySelector('.p');

      const speeds = [1.0, 1.25, 1.5, 2.0, 0.5];
      let speedIdx = 0;

      if (btnPlay) {
        btnPlay.onclick = () => {
          if (vid.paused) { vid.play(); btnPlay.textContent = '⏸'; }
          else { vid.pause(); btnPlay.textContent = '▶'; }
        };
        vid.onplay = () => { btnPlay.textContent = '⏸'; };
        vid.onpause = () => { btnPlay.textContent = '▶'; };
      }
      if (btnLoop) {
        btnLoop.onclick = () => {
          vid.loop = !vid.loop;
          btnLoop.classList.toggle('active', vid.loop);
        };
      }
      if (btnMute) {
        btnMute.onclick = () => {
          vid.muted = !vid.muted;
          btnMute.textContent = vid.muted ? '🔇' : '🔊';
          btnMute.classList.toggle('active', !vid.muted);
        };
      }
      if (btnSpeed) {
        btnSpeed.onclick = () => {
          speedIdx = (speedIdx + 1) % speeds.length;
          vid.playbackRate = speeds[speedIdx];
          btnSpeed.textContent = `${speeds[speedIdx]}x`;
        };
      }
      if (btnStepBack) {
        btnStepBack.onclick = () => {
          vid.pause();
          vid.currentTime = Math.max(0, vid.currentTime - 1 / (j.fps || 24));
        };
      }
      if (btnStepFwd) {
        btnStepFwd.onclick = () => {
          vid.pause();
          vid.currentTime = Math.min(vid.duration || 10, vid.currentTime + 1 / (j.fps || 24));
        };
      }
      if (btnSnapshot) {
        btnSnapshot.onclick = () => {
          captureVideoFrame(vid, `${j.id}_frame_${Math.round(vid.currentTime * 1000)}ms.png`);
        };
      }
      if (btnDownload) {
        btnDownload.onclick = () => {
          window.location.href = `/media/${j.id}/download`;
        };
      }
      if (btnLb) {
        btnLb.onclick = () => openLightbox(j);
      }
      if (pText) {
        pText.onclick = () => openLightbox(j);
      }
    }

    // Bind action buttons
    card.querySelectorAll('.acts button').forEach(b => {
      b.onclick = async () => {
        try {
          const a = b.dataset.a;
          if (a === 'reveal') await api(`/api/jobs/${j.id}/reveal`, { method: 'POST' });
          if (a === 'native') window.open(`/media/${j.id}/native`);
          if (a === 'cswap-load') {
            setMode('cswap');
            setSourceMode('studio');
            await loadStudioVideos();
            $('cswapSourceVideo').value = j.id;
          }
          if (a === 'pause') await api(`/api/jobs/${j.id}/pause`, { method: 'POST' });
          if (a === 'resume') await api(`/api/jobs/${j.id}/resume`, { method: 'POST' });
          if (a === 'cancel') await api(`/api/jobs/${j.id}/cancel`, { method: 'POST' });
          if (a === 'del') {
            await api(`/api/jobs/${j.id}`, { method: 'DELETE' });
            card.remove();
          }
          if (a === 'reuse') {
            $('prompt').value = j.prompt;
            updatePromptCount();
            $('seed').value = j.seed;
            setMode(j.engine === 'h3ref' ? 'r2v' : j.images?.length ? 'i2v' : 't2v');
            $('engine').value = j.engine;
            refresh();
            $('preset').value = j.preset;
            $('seconds').value = j.seconds;
            if (j.images?.length) alert('Bitte das Eingabebild erneut auswählen; es wird nicht stillschweigend ersetzt.');
          }
          await poll();
        } catch (e) {
          alert(e.message);
        }
      };
    });
  }
}

async function status() {
  try {
    const s = await api('/api/status');
    const isBusy = !!s.current;
    $('cdot').classList.toggle('on', s.comfy && !isBusy);
    $('cdot').classList.toggle('rendering', isBusy);
    $('cst').textContent = isBusy ? 'rendert…' : s.comfy ? 'bereit' : 'bei Bedarf';

    const gpuVal = s.gpu != null ? s.gpu : 0;
    $('gpu').textContent = s.gpu == null ? '–' : `${s.gpu}%`;
    const gpuGauge = $('gpuGauge');
    if (gpuGauge) {
      gpuGauge.style.width = `${Math.min(100, Math.max(0, gpuVal))}%`;
      gpuGauge.style.background = gpuVal > 85 ? 'var(--acc)' : gpuVal > 60 ? 'var(--warn)' : 'var(--ok)';
    }

    const memVal = s.mem_free_pct != null ? s.mem_free_pct : 0;
    $('mem').textContent = s.mem_free_pct == null ? '–' : `${s.mem_free_pct}%`;
    $('mem').title = s.swap || 'Unified Memory';
    const memGauge = $('memGauge');
    if (memGauge) {
      memGauge.style.width = `${Math.min(100, Math.max(0, memVal))}%`;
      memGauge.style.background = memVal < 20 ? 'var(--err)' : memVal < 40 ? 'var(--warn)' : 'var(--ok)';
    }

    $('q').textContent = s.queue + (s.current ? ' +1' : '');

    const latest = await api('/api/config');
    const eng = $('engine').value;
    const changed = CFG.engines[eng].available !== latest.engines[eng].available;
    CFG.engines = latest.engines;
    if (changed) refresh();
  } catch {
    $('cst').textContent = 'offline';
  }
}

boot().catch(e => {
  $('empty').textContent = e.message;
  console.error(e);
});
