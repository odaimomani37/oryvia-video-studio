'use strict';
let CFG, MODE='t2v', FILES=[], URLS=[], busyPoll=false;
let CSWAP_REF_FILE=null, CSWAP_VIDEO_FILE=null, CSWAP_SOURCE_MODE='studio';
const $=id=>document.getElementById(id);
const ACTIVE=new Set(['queued','running','cancelling','paused']);
const HINTS={
 ltx:'<b>LTX-2.5 22B</b> · lokale Text-/Bild-zu-Video-Generierung mit Audio. Offizieller Distilled-Zweipass: 8 Steps + x2-Latent-Upscaler + 3 Steps. Bis zu 30 Minuten Videolänge via automatischer Szenen-Pipeline, Last-Frame-Conditioning & nahtlosem Concat.',
 wan5:'<b>Wan 2.2 TI2V 5B</b> · kompakter, vollständig lokaler Text-/Bild-zu-Video-Modus. Apache 2.0. Keine generierte Tonspur. Multi-Scene-Unterstützung bis zu 30 Minuten.',
 wan14:'<b>Wan 2.2 A14B Q8</b> · zwei spezialisierte 14B-Experten für hohe/niedrige Rauschstufen; beide werden verwendet. Starke Bilddetails; bis zu 30 Minuten via automatischer Szenenfortführung.',
 h3:'<b>MiniMax H3 · 33B</b> · komplett lokal: Text-, First/Last-Frame- und Reference-to-Video mit nativer Stereoschall. Master: 25 Steps, res_multistep, beta, kein Turbo (Dein Standard). Vollständige Long-Video-Generierung bis 30 Minuten.',
 h3ref:'<b>MiniMax H3 Referenz · 33B</b> · komplett lokal: bis zu 9 Referenzbilder (Person / Outfit / Ort) → Video mit Sound. Automatische Szenenfortführung mit Identitätserhalt bis 30 Minuten.',
 h3charswap:'<b>MiniMax H3 Character Swap LoRA (akatz-ai V1.5 & V1)</b> · Ersetzt eine Person in der Quellaufnahme durch einen Zielcharakter (<Picture 1> / <Picture 2>). Erhält Posen, Mimik, Kleidung, Beleuchtung und Audio. Vollständig lokal.'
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

// All API/user strings are escaped for both text and quoted attributes before innerHTML.
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function optionList(sel, items, value){
 sel.replaceChildren(...items.map(([v,l])=>{const o=document.createElement('option');o.value=v;o.textContent=l;return o}));
 if([...sel.options].some(o=>o.value===String(value)))sel.value=value;
}
function defaultPreset(e){return CFG.settings[e==='h3ref'?'h3_preset':`${e}_preset`]||Object.keys(CFG.engines[e].presets)[0]}

function refresh(){
 if(MODE === 'cswap') return;
 const eng=$('engine').value, e=CFG.engines[eng];
 optionList($('preset'),Object.entries(e.presets).map(([k,p])=>[k,p.label]),defaultPreset(eng));
 optionList($('seconds'), PRESET_DURATIONS, CFG.settings.default_seconds || 5);
 onDurationChange();
 $('go').disabled=!e.available;
 $('go').textContent=e.available?'Video generieren':(e.quality_notice?'Wegen Bildfehlern deaktiviert':'Modelldownload wird geprüft');
 $('hint').innerHTML=HINTS[eng]+(e.quality_notice?'<p class=notice>'+esc(e.quality_notice)+'</p>':'');
 $('lastWrap').style.display=eng==='h3'&&MODE==='i2v'?'flex':'none';
 $('dropHint').textContent=MODE==='r2v'?'bis zu 9 Bilder':eng==='h3'?'Startbild; zweites Bild optional als letzter Frame':'Ein Startbild · Bildinhalt wird animiert';
}

function onDurationChange(){
 const isCustom = $('seconds').value === 'custom';
 $('customDurationBox').style.display = isCustom ? 'block' : 'none';
 if(isCustom){
  syncCustomDur($('customSeconds').value || 30);
 }
}

function syncCustomDur(val){
 const clamped = Math.max(5, Math.min(1800, parseInt(val, 10) || 5));
 $('customSlider').value = clamped;
 $('customSeconds').value = clamped;
 $('customDurLabel').textContent = fmt(clamped);
}

async function loadStudioVideos(){
 try{
  const res = await api('/api/character-swap/source-videos');
  const sel = $('cswapSourceVideo');
  if(!res.videos || !res.videos.length){
   sel.replaceChildren(new Option('Noch keine fertigen Studio-Videos vorhanden', ''));
  } else {
   sel.replaceChildren(...res.videos.map(v => {
    const opt = document.createElement('option');
    opt.value = v.id;
    opt.textContent = `${v.title} (${v.engine.toUpperCase()}, ${v.duration}s)`;
    return opt;
   }));
  }
 }catch(e){
  console.error('Konnte Studio-Videos nicht laden:', e);
 }
}

function setSourceMode(sm){
 CSWAP_SOURCE_MODE = sm;
 $('btnSourceStudio').classList.toggle('on', sm === 'studio');
 $('btnSourceUpload').classList.toggle('on', sm === 'upload');
 $('cswapStudioBox').style.display = sm === 'studio' ? 'block' : 'none';
 $('cswapUploadBox').style.display = sm === 'upload' ? 'block' : 'none';
}

function setMode(mode){
 MODE=mode;
 document.querySelectorAll('#modeTabs button').forEach(b=>{b.classList.toggle('on',b.dataset.m===mode);b.setAttribute('aria-pressed',b.dataset.m===mode)});
 if(mode === 'cswap'){
  $('genBox').style.display = 'none';
  $('cswapBox').style.display = 'block';
  loadStudioVideos();
  return;
 }
 $('genBox').style.display = 'block';
 $('cswapBox').style.display = 'none';
 $('imgBox').style.display=mode==='t2v'?'none':'block';
 $('imgLabel').textContent=mode==='r2v'?'Referenzbilder (Person / Outfit / Ort)':'Startbild';
 const list=Object.entries(CFG.engines).filter(([,e])=>e.modes.includes(mode));
 optionList($('engine'),list.map(([k,e])=>[k,e.label+(e.available?'':' · nicht aktiv')]),CFG.settings.default_engine);
 optionList($('aspect'),CFG.aspects.filter(a=>mode!=='t2v'||a!=='image').map(a=>[a,a==='image'?'wie Bild':a]),mode==='t2v'?CFG.settings.default_aspect:'image');
 refresh();drawThumbs();
}

function drawThumbs(){
 URLS.forEach(u=>URL.revokeObjectURL(u));URLS=[];$('thumbs').replaceChildren();
 FILES.forEach((f,i)=>{
  const d=document.createElement('div'), im=document.createElement('img'), caption=document.createElement('span'), remove=document.createElement('button');
  const u=URL.createObjectURL(f);URLS.push(u);im.src=u;im.alt=`Eingabebild ${i+1}: ${f.name}`;caption.textContent=MODE==='r2v'?`Bild ${i+1}`:i?'Ende':'Start';
  remove.textContent='×';remove.setAttribute('aria-label',`Bild ${i+1} entfernen`);remove.style.cssText='position:absolute;right:0;top:0;border:0;border-radius:5px;cursor:pointer';
  remove.onclick=()=>{FILES.splice(i,1);drawThumbs()};d.append(im,caption,remove);$('thumbs').append(d);
 });
}

function addFiles(list){
 const max=MODE==='r2v'?9:$('engine').value==='h3'?2:1;
 if(FILES.length+[...list].length>max){alert(`Dieses Modell akzeptiert maximal ${max} Bild(er). Vorhandenes Bild erst entfernen.`);return}
 const candidates=[...list];
 if(candidates.some(f=>(!f.type.startsWith('image/')&&!/\.(jpe?g|png|webp|heic|heif|bmp|tiff?)$/i.test(f.name))||f.size>50*1024*1024)){alert('Nur Bilder bis 50 MB');return}
 FILES.push(...candidates);
 drawThumbs();
}

async function api(path,options){
 const response=await fetch(path,options);let data;
 try{data=await response.json()}catch{throw new Error(`HTTP ${response.status}`)}
 if(!response.ok)throw new Error(data.error||`HTTP ${response.status}`);return data;
}

function fmt(s){
 s=Math.max(0,Math.round(s||0));
 return s>=3600?`${Math.floor(s/3600)} h ${Math.floor(s%3600/60)} min`:s>=60?`${Math.floor(s/60)} min ${s%60} s`:`${s} s`;
}

async function boot(){
 CFG=await api('/api/config');
 $('upscale').value=CFG.settings.delivery_upscale||'1080p';
 $('fps').value=CFG.settings.default_fps||24;
 $('transition').value=CFG.settings.default_transition||'cut';
 $('enhance').checked=CFG.settings.enhance_prompt;
 $('s_emodel').value=CFG.settings.enhancer_model;$('s_eurl').value=CFG.settings.enhancer_url;
 for(const [id,key] of [['s_free','free_memory_before_render'],['s_restore','restore_services_after'],['s_awake','keep_awake']])$(id).checked=CFG.settings[key];
 $('s_out').value=CFG.settings.output_dir;$('s_istr').value=CFG.settings.ltx_image_strength;
 document.querySelectorAll('#modeTabs button').forEach(b=>b.onclick=()=>setMode(b.dataset.m));
 $('engine').onchange=refresh;
 $('seconds').onchange=onDurationChange;
 $('customSlider').oninput=e=>syncCustomDur(e.target.value);
 $('customSeconds').oninput=e=>syncCustomDur(e.target.value);
 $('file').onchange=e=>{addFiles(e.target.files);e.target.value=''};
 const drop=$('drop');drop.onclick=()=>$('file').click();drop.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();$('file').click()}};
 drop.ondragover=e=>{e.preventDefault();drop.classList.add('hover')};drop.ondragleave=()=>drop.classList.remove('hover');
 drop.ondrop=e=>{e.preventDefault();drop.classList.remove('hover');addFiles(e.dataTransfer.files)};

 // Character Swap bindings
 $('btnSourceStudio').onclick=()=>setSourceMode('studio');
 $('btnSourceUpload').onclick=()=>setSourceMode('upload');

 $('cswapRefDrop').onclick=()=>$('cswapRefFile').click();
 $('cswapRefFile').onchange=e=>{
  if(e.target.files && e.target.files[0]){
   CSWAP_REF_FILE = e.target.files[0];
   $('cswapRefImg').src = URL.createObjectURL(CSWAP_REF_FILE);
   $('cswapRefPreview').style.display = 'flex';
  }
 };

 $('cswapVideoDrop').onclick=()=>$('cswapVideoFile').click();
 $('cswapVideoFile').onchange=e=>{
  if(e.target.files && e.target.files[0]){
   CSWAP_VIDEO_FILE = e.target.files[0];
   $('cswapVideoName').textContent = `Video gewählt: ${CSWAP_VIDEO_FILE.name} (${Math.round(CSWAP_VIDEO_FILE.size/1024/1024*10)/10} MB)`;
  }
 };

 $('cswapStrength').oninput=e=>$('cswapStrengthVal').textContent=(+e.target.value).toFixed(2);
 $('cswapExpr').oninput=e=>$('cswapExprVal').textContent=e.target.value+'%';

 document.querySelectorAll('.chk').forEach(d=>{const inp=d.querySelector('input'),span=d.querySelector('span');if(inp&&span){const l=document.createElement('label');l.htmlFor=inp.id;l.style.cssText='margin:0;color:inherit;font:inherit;cursor:pointer';l.append(...span.childNodes);span.replaceWith(l)}});
 setMode('t2v');await poll();await status();setInterval(poll,3000);setInterval(status,6000);
}

$('go').onclick=async()=>{
 if(!$('prompt').value.trim()){$('prompt').focus();return}
 if(MODE!=='t2v'&&!FILES.length){alert('Bitte ein Bild hinzufügen');return}
 const fd=new FormData();
 const dur = $('seconds').value === 'custom' ? $('customSeconds').value : $('seconds').value;
 fd.append('seconds', dur);
 for(const key of ['prompt','engine','preset','aspect','count','seed','upscale','fps','transition'])fd.append(key,$(key).value);
 fd.append('enhance',$('enhance').checked?'1':'0');fd.append('use_last_frame',$('lastframe').checked?'1':'0');
 if(MODE!=='t2v')FILES.forEach(f=>fd.append('images',f,f.name));
 $('go').disabled=true;$('go').textContent='Wird eingereiht…';
 try{await api('/api/generate',{method:'POST',body:fd});await poll()}catch(e){alert(e.message)}finally{refresh()}
};

$('goSwap').onclick=async()=>{
 if(!CSWAP_REF_FILE){
  alert('Bitte ein Referenzfoto der Zielperson hochladen');
  return;
 }
 const fd = new FormData();
 fd.append('reference_image', CSWAP_REF_FILE, CSWAP_REF_FILE.name);
 if(CSWAP_SOURCE_MODE === 'studio'){
  const targetId = $('cswapSourceVideo').value;
  if(!targetId){
   alert('Bitte ein Studio-Video auswählen oder ein eigenes Video hochladen');
   return;
  }
  fd.append('target_job_id', targetId);
 } else {
  if(!CSWAP_VIDEO_FILE){
   alert('Bitte ein Zielvideo zum Austauschen hochladen');
   return;
  }
  fd.append('target_video', CSWAP_VIDEO_FILE, CSWAP_VIDEO_FILE.name);
 }

 fd.append('model', $('cswapModel').value);
 fd.append('quality', $('cswapQuality').value);
 fd.append('face_selector', $('cswapSelector').value);
 fd.append('swap_strength', $('cswapStrength').value);
 fd.append('preserve_expression', '1');
 fd.append('expression_factor', $('cswapExpr').value);
 fd.append('use_occlusion', $('cswapOcclusion').checked ? '1' : '0');
 fd.append('upscale', $('cswapUpscale').value);

 $('goSwap').disabled = true;
 $('goSwap').textContent = 'Swap wird gestartet…';
 try{
  await api('/api/character-swap', {method:'POST', body: fd});
  await poll();
  alert('Character Swap erfolgreich eingereiht! Fortschritt siehe rechts.');
 }catch(e){
  alert('Fehler: ' + e.message);
 }finally{
  $('goSwap').disabled = false;
  $('goSwap').textContent = 'Character Swap starten';
 }
};

$('saveS').onclick=async()=>{
 const eng=$('engine').value;
 const dur = $('seconds').value === 'custom' ? +$('customSeconds').value : +$('seconds').value;
 const body={
  output_dir:$('s_out').value,free_memory_before_render:$('s_free').checked,restore_services_after:$('s_restore').checked,
  keep_awake:$('s_awake').checked,ltx_image_strength:+$('s_istr').value,delivery_upscale:$('upscale').value,enhance_prompt:$('enhance').checked,
  enhancer_model:$('s_emodel').value,enhancer_url:$('s_eurl').value,
  default_engine:eng,default_aspect:$('aspect').value,default_seconds:dur,
  default_fps:+$('fps').value,default_transition:$('transition').value
 };
 body[eng==='h3ref'?'h3_preset':`${eng}_preset`]=$('preset').value;
 try{
  CFG.settings=await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  $('saveS').textContent='Gespeichert ✓';setTimeout(()=>$('saveS').textContent='Einstellungen speichern',1600);
 }catch(e){alert(e.message)}
};

const SEEN=new Map();
async function poll(){
 if(busyPoll)return;busyPoll=true;
 try{
 const {jobs}=await api('/api/jobs');$('empty').style.display=jobs.length?'none':'block';
 const grid=$('grid'),ids=new Set(jobs.map(j=>j.id));[...grid.children].forEach(c=>{if(!ids.has(c.dataset.id))c.remove()});
 for(const [idx,j] of jobs.entries()){
  let card=grid.querySelector(`[data-id="${j.id}"]`);
  const elapsed=Date.now()/1000-(j.started||j.created);
  const key=JSON.stringify([j.status,j.phase,j.progress,j.step,j.eta_seconds,j.output,j.error,j.visual_review,j.status==='running'?Math.floor(elapsed/5):0]);
  if(card&&SEEN.get(j.id)===key)continue;SEEN.set(j.id,key);
  const phase=esc(j.phase), step=j.step?` · ${esc(j.step)}`:'',m=j.meta||{};
  const eta=j.eta_seconds?` · Restzeit: ca. ${fmt(j.eta_seconds)}`:'';
  const pct=Math.round((j.progress||0)*100);
  
  const media=j.status==='done'?`<video src="/media/${j.id}/video" controls playsinline preload="metadata" poster="/media/${j.id}/thumb" aria-label="Generiertes Video"></video>`:
   `<div class="ph"><span>${j.status==='error'?'Fehler':phase}${step}${eta}</span>${ACTIVE.has(j.status)?`<div class="bar" role="progressbar" aria-label="Renderfortschritt" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div><span>${pct}% · ${fmt(elapsed)}</span>`:''}</div>`;
  
  const engLabel = j.type === 'character_swap' ? `Character Swap (${j.model || 'CoreML'})` : (CFG.engines[j.engine]?.label || j.engine);
  const tags=[['Status',j.status],[null,engLabel],[null,j.preset],[null,`Seed ${j.seed}`]];
  if(j.seconds) tags.push([null,`${j.seconds} s`]);
  if(j.total_scenes&&j.total_scenes>1)tags.push([null,`${j.total_scenes} Szenen`]);
  if(j.fps)tags.push([null,`${j.fps} fps`]);
  if(m.width)tags.push([null,`${m.width}×${m.height} generiert`]);
  const stream=j.probe?.streams?.find(s=>s.codec_type==='video');
  if(stream)tags.push([null,`${stream.width}×${stream.height} Export`]);
  if(j.probe?.format?.duration)tags.push([null,`${Number(j.probe.format.duration).toFixed(3)} s tatsächlich`]);
  if(j.duration_s)tags.push([null,`Dauer: ${fmt(j.duration_s)}`]);
  const tagHTML=tags.map(([label,value])=>`<span class="tag ${j.status==='done'?'done':j.status==='paused'?'error':j.status==='running'?'running':''}">${esc(label?`${label}: ${value}`:value)}</span>`).join('');
  
  // Storyboard scenes rendering
  let storyboardHTML = '';
  if(j.storyboard && j.storyboard.length > 1){
   storyboardHTML = `<div style="margin-top:8px;font-size:11px;border-top:1px solid var(--line);padding-top:6px">`+
    `<b>Szenen-Plan (${j.storyboard.length} Segmente à ~5 s):</b><div style="display:flex;flex-direction:column;gap:3px;margin-top:4px;max-height:160px;overflow:auto">`+
    j.storyboard.map(sc=>{
     const isCurrent = sc.scene === j.current_scene && j.status === 'running';
     const stClass = sc.status === 'done' ? 'done' : sc.status === 'failed' ? 'error' : isCurrent ? 'running' : '';
     const stLabel = sc.status === 'done' ? 'Fertig ✓' : sc.status === 'failed' ? 'Fehler' : isCurrent ? 'Rendert…' : 'Wartet';
     return `<div style="display:flex;align-items:center;justify-content:space-between;padding:2px 4px;background:var(--panel2);border-radius:6px">`+
      `<span><b>Szene ${sc.scene}</b> (${sc.duration}s): ${esc(sc.title||'')}</span>`+
      `<span class="tag ${stClass}">${stLabel}</span></div>`;
    }).join('') + `</div></div>`;
  }

  const html=`${media}<div class="meta"><div class="p" title="${esc(j.final_prompt||j.prompt)}">${esc(j.prompt)}</div><div class="tags">${tagHTML}</div>
   ${j.error?`<div class="err">${esc(j.error)}</div>`:''}${j.status==='done'?`<small class="${j.visual_review?.verdict==='rejected'?'err':''}">Ergebnis · ${esc(j.visual_review?.verdict==='rejected'?'Visuell abgelehnt':j.visual_review?.verdict==='limited'?'Mit Einschränkungen geprüft':'Geprüft &amp; verifiziert')}</small>${j.visual_review?.reason?`<small>${esc(j.visual_review.reason)}</small>`:''}`:''}
   <div class="acts">${j.status==='done'?'<button data-a="reveal">Im Finder</button><button data-a="native">Nativ</button><button data-a="cswap-load" style="color:var(--acc2);font-weight:600">In Swap laden</button>':''}
   ${j.status==='running'?'<button data-a="pause">Pausieren</button>':''}
   ${j.status==='paused'?'<button data-a="resume">Fortsetzen</button>':''}
   ${ACTIVE.has(j.status)?'<button data-a="cancel">Abbrechen</button>':''}<button data-a="reuse">Prompt/Seed</button>${!ACTIVE.has(j.status)?'<button data-a="del">Entfernen</button>':''}</div>
   <details><summary>Details, Parameter &amp; Protokoll</summary>
   ${storyboardHTML}
   <pre style="white-space:pre-wrap;font-size:11px;overflow-wrap:anywhere;margin-top:6px">${esc(j.final_prompt||j.prompt)}\n\n${esc(JSON.stringify(m,null,2))}\n${esc((j.log||[]).join('\n'))}</pre></details></div>`;
  
  if(!card){card=document.createElement('article');card.className='card';card.dataset.id=j.id;grid.insertBefore(card,grid.children[idx]||null)}
  if(j.status==='done'&&card.dataset.done===j.output&&card.dataset.review===JSON.stringify(j.visual_review))continue;
  const detailsOpen=card.querySelector("details")?.open;
  card.innerHTML=html;if(detailsOpen)card.querySelector("details").open=true;
  if(j.status==='done'){card.dataset.done=j.output;card.dataset.review=JSON.stringify(j.visual_review)}
  card.querySelectorAll('button').forEach(b=>b.onclick=async()=>{try{
   const a=b.dataset.a;
   if(a==='reveal')await api(`/api/jobs/${j.id}/reveal`,{method:'POST'});
   if(a==='native')window.open(`/media/${j.id}/native`);
   if(a==='cswap-load'){
    setMode('cswap');
    setSourceMode('studio');
    await loadStudioVideos();
    $('cswapSourceVideo').value = j.id;
   }
   if(a==='pause')await api(`/api/jobs/${j.id}/pause`,{method:'POST'});
   if(a==='resume')await api(`/api/jobs/${j.id}/resume`,{method:'POST'});
   if(a==='cancel')await api(`/api/jobs/${j.id}/cancel`,{method:'POST'});
   if(a==='del'){await api(`/api/jobs/${j.id}`,{method:'DELETE'});card.remove()}
   if(a==='reuse'){$('prompt').value=j.prompt;$('seed').value=j.seed;setMode(j.engine==='h3ref'?'r2v':j.images?.length?'i2v':'t2v');$('engine').value=j.engine;refresh();$('preset').value=j.preset;$('seconds').value=j.seconds;if(j.images?.length)alert('Bitte das Eingabebild erneut auswählen; es wird nicht stillschweigend ersetzt.')}
   await poll();
  }catch(e){alert(e.message)}});
 }
 }catch(e){$('empty').textContent=`Verbindung unterbrochen: ${e.message}`}finally{busyPoll=false}
}

async function status(){try{const s=await api('/api/status');$('cdot').classList.toggle('on',s.comfy);$('cst').textContent=s.current?'rechnet':s.comfy?'bereit':'bei Bedarf';$('gpu').textContent=s.gpu==null?'–':s.gpu+'%';$('mem').textContent=s.mem_free_pct==null?'–':s.mem_free_pct+'%';$('mem').title=s.swap;$('q').textContent=s.queue+(s.current?' +1':'');const latest=await api('/api/config');const eng=$('engine').value;const changed=CFG.engines[eng].available!==latest.engines[eng].available;CFG.engines=latest.engines;if(changed)refresh()}catch{$('cst').textContent='offline'}}
boot().catch(e=>{$('empty').textContent=e.message;console.error(e)});
