// Separate ranking workspace. Reuse Film Studio controls without editing film.html.
function rankingPage(html) {
  // Git for Windows may check out CRLF. Normalize before applying substitutions.
  html = html.replace(/\r\n?/g, '\n');
  function replace(from, to) {
    if (!html.includes(from)) throw new Error('Ranking Studio: incompatible Film Studio template: '+from.slice(0,80));
    html = html.replace(from, to);
  }
  replace('<title>Фильмы и сериалы — Auto Clipper</title>', '<title>ТОП моментов — Auto Clipper</title>');
  replace('<h1>Film &amp; Series Studio</h1>', '<h1>TOP Moments Studio</h1>');
  html = html.replace("<h2>Рабочее пространство</h2><a href=\"/film-rank.html\" class=\"button\" style=\"display:flex;width:100%;margin-bottom:12px;box-sizing:border-box\">🏆 ТОП моментов</a><div class=\"studio-nav\" id=\"studioNav\" role=\"tablist\"></div>", "<h2>Рабочее пространство</h2><a href=\"/film.html\" class=\"button secondary\" style=\"display:flex;width:100%;margin-bottom:12px;box-sizing:border-box\">← Обычные фильмы и сериалы</a><div class=\"studio-nav\" id=\"studioNav\" role=\"tablist\"></div>");
  replace('Фильмы и сериалы → выбор сцены → готовый клип', 'Сцены сверху · рейтинг снизу · отдельная студия');
  replace('<a href="/film.html" class="current">Фильмы и сериалы</a>', '<a href="/film.html">Фильмы и сериалы</a><a href="/film-rank.html" class="current">ТОП моментов</a>');
  replace('<h2>2. AI Story Director · режиссёр монтажа</h2>', '<h2>2. AI Story Director · ТОП моментов</h2>');
  html = html.replace(/(<select id="highlightCount">)[\s\S]*?(<\/select>)/, '$1<option value="1">1 мом.</option><option value="2">2 мом.</option><option value="3">3 мом.</option><option value="4">4 мом.</option><option value="5">5 мом.</option><option value="6">6 мом.</option><option value="7">7 мом.</option><option value="8" selected>8 мом.</option><option value="9">9 мом.</option><option value="10">10 мом.</option>$2');
  replace('<option value="45" selected>45 с</option>', '<option value="45">45 с</option>');
  replace('<option value="8">8 с</option>', '<option value="8" selected>8 с</option>');
  replace('<option value="90" selected>90 с</option>', '<option value="90">90 с</option>');
  replace('<select id="highlightMax">\n              <option value="30">30 с</option>', '<select id="highlightMax">\n              <option value="30" selected>30 с</option>');
  replace('<h2>3. Выбор момента и кадрирование</h2>', '<h2>3. Выбор момента и оформление рейтинга</h2>');
  replace('<p class="hint">Первый вариант модуля использует выбранные тобой таймкоды. Максимум 5 минут на клип.</p>', [
    '<div class="fieldset" style="margin-top:16px"><h3>Оформление ТОП</h3>',
    '<p class="hint">Видео сверху, номера и названия снизу. Для очереди названия берутся из найденных сцен; при желании впиши свои по местам от 1 до 10.</p>',
    '<label for="rankTitles">Названия (по одному на строку, место 1 сверху)</label><textarea id="rankTitles" rows="10" maxlength="410" style="width:100%" placeholder="Место 1&#10;Место 2&#10;..."></textarea>',
    '<div class="grid2"><div><label for="rankDirection">Порядок показа</label><select id="rankDirection"><option value="down">С последнего → 1 · раскрывать снизу</option><option value="up">1 → до последнего · раскрывать сверху</option><option value="all">Показывать все названия</option></select></div>',
    '<div><label for="rankPosition">Место для одиночной сцены</label><input id="rankPosition" type="number" min="1" max="10" value="8"></div></div>',
    '<label class="toggle"><input id="rankCombine" type="checkbox" checked> Объединить выбранные моменты в один MP4 (до 10)</label>',
    '<label class="toggle"><input id="rankBatch" type="checkbox"> Единый проход (только совместимые фильтры)</label>',
    '<p class="hint">Для плавности, ретуши, Vivid и AI программа обрабатывает сцены отдельно, не смешивая кадры соседних моментов. Склейка без повторного сжатия. Единый проход только для совместимых настроек.</p>',
    '<p class="hint">Названия из AI-плана подставляются при пакетном рендере. Для одиночного клипа пустые строки остаются скрытыми. Субтитры по умолчанию в верхнем видео.</p></div>'
  ].join('\n'));
  replace('<option value="9:16">9:16 · Reels / Shorts</option><option value="4:5">4:5 · Instagram</option>', '');
  replace('<option value="1:1">1:1 · квадрат</option>', '');
  replace('<option value="3:4">3:4 · вертикальный</option><option value="2:3">2:3 · вертикальный</option>', '');
  replace('<option value="4:3">4:3 · классика</option>', '<option value="4:3" selected>4:3 · как в примере</option>');
  replace('<option value="9:21">9:21 · высокий вертикальный</option>', '');
  replace('for="ratio">Соотношение', 'for="ratio">Формат верхнего видео');
  replace('id="blurBackground" type="checkbox"> Размытый фон · удалять чёрные полосы исходника', 'id="blurBackground" type="checkbox" checked> Размытый фон рейтинга (выключить: тёмный фон)');
  replace('<select id="canvasRatio" disabled><option value="same" selected>Как основной формат</option><option value="9:16">9:16 · Reels / Shorts</option><option value="5:4">5:4</option><option value="4:5">4:5</option><option value="1:1">1:1</option><option value="16:9">16:9</option></select>', '<select id="canvasRatio" disabled><option value="9:16" selected>9:16 · Reels / Shorts</option></select>');
  replace('id="captionPosition" type="range" min="10" max="95" step="1" value="78"', 'id="captionPosition" type="range" min="10" max="95" step="1" value="35"');
  replace("const size=Number($('size').value), ratio=$('blurBackground').checked&&$('canvasRatio').value!=='same'?$('canvasRatio').value:$('ratio').value;", "const size=Number($('size').value), ratio='9:16';");
  replace("return {blur_background:$('blurBackground').checked,canvas_ratio:$('canvasRatio').value==='same'?$('ratio').value:$('canvasRatio').value,letterbox_trim:$('letterboxTrim').value,blur_strength:Number($('blurStrength').value)};", "return {rank_layout:true,rank_blur:$('blurBackground').checked,blur_background:true,canvas_ratio:'9:16',letterbox_trim:$('letterboxTrim').value,blur_strength:Number($('blurStrength').value)};");
  html=html.replaceAll('filmStudioLastLocalInputV1','rankStudioLastLocalInputV1').replaceAll('filmStudioLastLocalRangeV1','rankStudioLastLocalRangeV1').replaceAll('filmPlanUIV1:','rankPlanUIV1:').replaceAll('filmStudioVisualPresetsV1','rankStudioVisualPresetsV1');
  replace('function buildRenderPayload(start,end){', [
    'function rankOptions(items=[]){',
    "  const manual=$('rankTitles').value.split(/\\r?\\n/).slice(0,10).map(x=>x.trim().slice(0,40));",
    "  const dir=$('rankDirection').value, count=items.length?items.length:Math.max(1,Math.min(10,Number($('highlightCount').value)||8));",
    "  const titles=Array.from({length:count},(_,i)=>manual[i]||'');",
    "  const positions=items.map((_,i)=>dir==='up'||dir==='all'?i+1:count-i);",
    "  if(items.length)items.forEach((h,i)=>{const rank=positions[i];titles[rank-1]=titles[rank-1]||String(h.title||$('exportTitle').value||('Момент '+rank)).slice(0,40)});",
    "  const current=Math.max(1,Math.min(count,Math.trunc(Number($('rankPosition').value)||1)));",
    "  if(items.length===1&&!titles[current-1])titles[current-1]=String(items[0].title||$('exportTitle').value||selectedHighlight?.title||'').trim().slice(0,40);",
    "  return {rank_titles:titles,rank_reveal:current,rank_direction:dir,positions};",
    '}',
    'function rankPreviewOptions(){',
    "  const chosen=foundHighlights.filter(h=>checkedHighlights.has(h));",
    "  const limit=Number($('highlightCount').value)||8;",
    "  const items=(chosen.length?chosen:foundHighlights).slice(0,limit);",
    "  const options=rankOptions(items);const index=items.indexOf(selectedHighlight);",
    "  if(items.length)options.rank_reveal=index>=0?options.positions[index]:Math.max(1,Math.min(items.length,Number($('rankPosition').value)||items.length));",
    "  return options;",
    '}',
    'function buildRenderPayload(start,end){'
  ].join('\n'));
  replace('...previewImageSettings()\n  };', '...previewImageSettings(), ...rankPreviewOptions()\n  };');
  replace('async function runRenderQueue(items){', 'async function runRenderQueue(items){\n  if(items.length>10||items.length>Number($("highlightCount").value))return status("renderStatus","Выбери не больше моментов, чем указано в настройке ТОП (1–10).");');
  replace('const jobs=items.map((h,index)=>({h,payload:{', 'const rank=rankOptions(items);\n  let jobs=items.map((h,index)=>({h,payload:{');
  replace('export_part:Number(h.part)|| (items.length>1?index+1:0)\n  }}));', [
    'export_part:Number(h.part)|| (items.length>1?index+1:0),',
    'rank_titles:rank.rank_titles,rank_direction:rank.rank_direction,rank_reveal:items.length>1?rank.positions[index]:rank.rank_reveal',
    '  }}));',
    "  if(jobs.length>1&&$('rankCombine').checked){",
    "    const first=jobs[0]; const segments=jobs.map(({payload})=>({start:payload.start,end:payload.end,rank_reveal:payload.rank_reveal}));",
    "    if(first.payload.captions&&first.payload.speech_engine!=='local'&&!confirm('Для субтитров выбран платный OpenAI. Продолжить общий рендер?'))return;",
    "    jobs=[{h:{...first.h,title:'ТОП '+segments.length+' моментов'},payload:{...first.payload,rank_segments:segments,rank_total_seconds:Number($('rankTotal').value),rank_batch:$('rankBatch').checked,export_title:'ТОП '+segments.length+' моментов',export_part:0}}];",
    "  }"
  ].join('\n'));
  html=html.replaceAll("fetch('/api/film/plans',","fetch('/api/film/plans?rank=1',").replaceAll("fetch('/api/film/plans?source='","fetch('/api/film/plans?rank=1&source='").replaceAll("fetch('/api/film/exports/open',","fetch('/api/film/exports/open?rank=1',");
  replace("    ...source,\n    source_label:", "    ...source,rank_layout:true,\n    source_label:");
  html=html.replaceAll("$('canvasRatio').disabled=$('blurStrength').disabled=$('letterboxTrim').disabled=!$('blurBackground').checked;", "$('canvasRatio').disabled=true;$('blurStrength').disabled=!$('blurBackground').checked;$('letterboxTrim').disabled=false;");
  replace("document.addEventListener('click',()=>{if(!queueRunning)updateBatchButtons()});", [
    "for(const id of ['rankTitles','rankDirection','rankPosition'])$(id).addEventListener('change',()=>scheduleFilmPreview());",
    "for(const id of ['rankTitles','rankDirection','rankPosition','rankCombine','rankBatch']){",
    "  const el=$(id),key='rankStudio:'+id;",
    "  try{const saved=localStorage.getItem(key);if(saved!==null){if(el.type==='checkbox')el.checked=saved==='true';else el.value=saved}}catch{}",
    "  el.addEventListener('change',()=>{try{localStorage.setItem(key,el.type==='checkbox'?String(el.checked):el.value)}catch{}});",
    "}",
    "$('blurStrength').disabled=false;$('letterboxTrim').disabled=false;",
    "document.addEventListener('click',()=>{if(!queueRunning)updateBatchButtons()});"
  ].join('\n'));
  // A dedicated preview appears before the first FFmpeg preview.
  replace('<h2>Предпросмотр HD</h2>', '<h2>Миниатюра ТОП · 9:16</h2>');
  replace('<div class="preview-stage" id="previewStage">', '<div class="grid2" style="margin-bottom:10px"><div><label for="rankPreviewCount">Моментов в ролике</label><select id="rankPreviewCount"><option value="1">1 мом.</option><option value="2">2 мом.</option><option value="3">3 мом.</option><option value="4">4 мом.</option><option value="5">5 мом.</option><option value="6">6 мом.</option><option value="7">7 мом.</option><option value="8" selected>8 мом.</option><option value="9">9 мом.</option><option value="10">10 мом.</option></select></div><div><label for="rankPreviewPlace">Показать место</label><select id="rankPreviewPlace"></select></div></div><div class="preview-stage" id="previewStage">');
  replace('<span id="emptyPreview" class="muted" style="text-align:center;padding:20px">Импортируй серию и нажми «Показать миниатюру»</span>', '<div id="emptyPreview" style="position:absolute;inset:0;background:#211c1b"><div id="rankMockMessage" style="height:42%;display:grid;place-items:center;background:linear-gradient(145deg,#47403a,#181719);color:#e2c5ad;text-align:center;padding:10px;font-size:12px">Видео появится после импорта</div><div id="rankMockRows" style="position:absolute;top:45.5%;left:6.5%;right:10%;height:47%;display:flex;flex-direction:column;justify-content:space-between;font-family:Georgia,serif;font-style:italic;color:white"></div></div>');
  const controlsStart=html.indexOf('<div class="preview-compare-controls">');
  const frameStart=html.indexOf('<div id="preview" class="preview">',controlsStart);
  const frameEnd=html.indexOf('<video id="resultVideo"',frameStart);
  const videoEnd=html.indexOf('</video>',frameEnd)+8;
  const frameClose=html.indexOf('</div>',videoEnd)+6;
  if(controlsStart<0||frameStart<0||frameEnd<0||videoEnd<8||frameClose<6)throw Error('Missing preview structure');
  html=html.slice(0,controlsStart)+html.slice(frameStart,frameClose)+'\n'+html.slice(controlsStart,frameStart)+html.slice(frameClose);
  replace('Готовые ролики: <strong>output/film_exports</strong>', 'Готовые ролики: <strong>output/rank_exports</strong>');
  replace("count:Number($('highlightCount').value),","count:Number($('highlightCount').value),rank_total_seconds:Number($('rankTotal').value),rank_require_mats:$('rankMats').checked,");
  replace("foundHighlights=data.highlights;selectedHighlight=null;","foundHighlights=data.highlights.slice(0,Number($('highlightCount').value)||8);selectedHighlight=null;");
  replace("$('emptyPreview').textContent='Кадр не создан — смотри ошибку под миниатюрой';", "$('rankMockMessage').textContent='Кадр не создан — смотри ошибку под миниатюрой';");
  replace("function updateBatchButtons(){","function updateBatchButtons(){\n  if($('rankPreviewCount'))refreshRankMiniature();");
  replace("function rankOptions(items=[]){", [
    "function refreshRankMiniature(){",
    "  const n=Number($('highlightCount').value)||8,select=$('rankPreviewPlace');",
    "  $('rankPreviewCount').value=String(n);",
    "  const chosen=foundHighlights.filter(h=>checkedHighlights.has(h)),items=(chosen.length?chosen:foundHighlights).slice(0,n);",
    "  const rank=rankOptions(items),idx=items.indexOf(selectedHighlight);",
    "  const current=idx>=0?rank.positions[idx]:Math.max(1,Math.min(rank.rank_titles.length,Number($('rankPosition').value)||n));",
    "  if(select.options.length!==rank.rank_titles.length){select.replaceChildren(...rank.rank_titles.map((_,i)=>new Option('Место '+(i+1),String(i+1))));}",
    "  select.value=String(current);",
    "  const rows=$('rankMockRows');if(!rows)return;",
    "  rows.replaceChildren(...rank.rank_titles.map((name,i)=>{const row=document.createElement('div');row.style.cssText='display:flex;align-items:center;gap:8px;font-size:'+Math.min(16,100/rank.rank_titles.length+3)+'px;line-height:1.05';const num=document.createElement('span');num.style.cssText='background:#090909;border-radius:4px;padding:2px 6px;min-width:24px;text-align:center';num.textContent=(i+1)+'.';row.append(num);const visible=rank.rank_direction==='all'||(rank.rank_direction==='down'?i+1>=current:i+1<=current);if(name&&visible){const label=document.createElement('span');label.style.cssText='background:#090909;padding:2px 5px;border-radius:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';label.textContent=name;row.append(label)}return row}));",
    "}",
    "function rankOptions(items=[]){"
  ].join('\n'));
  replace("if(uploadedId)loadSavedFilmPlan();", [
    "if(uploadedId)loadSavedFilmPlan();",
    "$('rankPreviewCount').onchange=()=>{$('highlightCount').value=$('rankPreviewCount').value;$('highlightCount').dispatchEvent(new Event('change'));};",
    "$('highlightCount').addEventListener('change',()=>{$('rankPosition').value=String(Math.min(Number($('rankPosition').value)||1,Number($('highlightCount').value)||8));refreshRankMiniature();scheduleFilmPreview();});",
    "$('rankPreviewPlace').onchange=()=>{const rank=Number($('rankPreviewPlace').value);$('rankPosition').value=String(rank);const chosen=foundHighlights.filter(h=>checkedHighlights.has(h)),items=(chosen.length?chosen:foundHighlights).slice(0,Number($('highlightCount').value)||8);const index=rankOptions(items).positions.indexOf(rank);if(index>=0)chooseFilmHighlight(items[index],null);else {selectedHighlight=null;scheduleFilmPreview();}refreshRankMiniature();};",
    "$('highlightsList').addEventListener('change',()=>{refreshRankMiniature();scheduleFilmPreview()});",
    "for(const id of ['rankTitles','rankDirection','rankPosition'])$(id).addEventListener('change',refreshRankMiniature);",
    "refreshRankMiniature();"
  ].join('\n'));
  html=html.replace(/(<select id="storyMode">)[\s\S]*?(<\/select>)/,'$1<option value="complete" selected>Смешные законченные сцены</option>$2');
  html=html.replace(/(<select id="storyEnding">)[\s\S]*?(<\/select>)/,'$1<option value="complete" selected>Только завершённый диалог</option>$2');
  html=html.replace(/(<select id="highlightMax">)[\s\S]*?(<\/select>)/,'$1<option value="12">12 с</option><option value="15">15 с</option><option value="20" selected>20 с</option><option value="25">25 с</option><option value="30">30 с</option><option value="45">45 с</option><option value="60">60 с</option>$2');
  replace('<p id="storyModeHint" class="hint"></p>','<p id="storyModeHint" class="hint"></p><div class="grid2" style="margin-top:12px"><div><label for="rankTotal">Максимальная длина всего ТОП</label><select id="rankTotal"><option value="60">1 минута</option><option value="90" selected>1 минута 30 секунд</option><option value="120">2 минуты</option><option value="180">3 минуты</option></select></div><div style="align-self:end"><label class="toggle"><input id="rankMats" type="checkbox" checked> Только смешные сцены с матом</label></div></div><p class="hint">AI ищет шутку и завершённый ответ. Если подходящих моментов меньше, случайные сцены не добавляются.</p>');
  replace('Создать сюжетный план','Найти смешные моменты');
  replace("complete:'Самостоятельные сцены с развязкой, не посреди кульминации.'","complete:'Юмор, мат и завершённый диалог. Без случайных дополнений.'");
  replace("const analysisFields={","const analysisFields={rankTotal:'rank_total_seconds',rankMats:'rank_require_mats',");
  html=html.replaceAll('rankPlanUIV1:','rankComedyPlanUIV1:');
  html=html.replaceAll("key='rankStudio:'+id","key='rankStudio:'+(id==='rankBatch'?'safeBatchV2':id)");
  replace("    const first=jobs[0]; const segments=jobs.map(({payload})=>({start:payload.start,end:payload.end,rank_reveal:payload.rank_reveal}));","    const first=jobs[0]; const segments=jobs.map(({payload})=>({start:payload.start,end:payload.end,rank_reveal:payload.rank_reveal}));\n    const total=segments.reduce((sum,s)=>sum+s.end-s.start,0);\n    if(total>Number($('rankTotal').value)+.05)return status('renderStatus','Общая длина превышает лимит ТОП. Убери лишние сцены или увеличь лимит.');");
  replace("foundHighlights=data.highlights.slice(0,Number($('highlightCount').value)||8);selectedHighlight=null;","foundHighlights=data.highlights.slice(0,Number($('highlightCount').value)||8);selectedHighlight=null;");
  replace("    reason.textContent=h.reason;","    reason.textContent=h.reason+(h.mat_count?' · Мат: '+h.mat_count:'');");
  replace("    (data.local_count?' Локально дополнено: '+data.local_count+'.':'')+","    (Number.isFinite(data.total_seconds)?' Общая длительность: '+Math.round(data.total_seconds)+' с.':'')+");
  replace("  $('selectionCount').textContent='Выбрано: '+checkedHighlights.size;","  $('selectionCount').textContent='Выбрано: '+checkedHighlights.size+' · '+Math.round([...checkedHighlights].reduce((s,h)=>s+Number(h.end)-Number(h.start),0))+' с / '+$('rankTotal').value+' с';");
  replace("function rankOptions(items=[]){","function rankOptions(items=[],preview=false){");
  replace("const dir=$('rankDirection').value, count=items.length?items.length:Math.max(1,Math.min(10,Number($('highlightCount').value)||8));","const dir=$('rankDirection').value, count=preview?Math.max(1,Math.min(10,Number($('highlightCount').value)||8)):(items.length||Math.max(1,Math.min(10,Number($('highlightCount').value)||8)));");
  replace("dir==='up'||dir==='all'?i+1:count-i","dir==='up'||dir==='all'?i+1:items.length-i");
  replace("const options=rankOptions(items);const index=items.indexOf(selectedHighlight);","const options=rankOptions(items,true);const index=items.indexOf(selectedHighlight);");
  replace("Math.min(items.length,Number($('rankPosition').value)||items.length)","Math.min(options.rank_titles.length,Number($('rankPosition').value)||options.rank_titles.length)");
  replace("const rank=rankOptions(items),idx=items.indexOf(selectedHighlight);","const rank=rankOptions(items,true),idx=items.indexOf(selectedHighlight);");
  replace("Максимальная длина всего ТОП","Целевая длина всего ТОП");
  replace("AI ищет шутку и завершённый ответ. Если подходящих моментов меньше, случайные сцены не добавляются.","Приоритет — выбранное количество. Если сцены не помещаются, длительность увеличится без обрыва диалогов. Расширенный поиск использует API только с разрешения.");
  replace("rank_total_seconds:Number($('rankTotal').value),rank_batch:","rank_total_seconds:Math.ceil(total),rank_batch:");
  replace("if(total>Number($('rankTotal').value)+.05)return status('renderStatus','Общая длина превышает лимит ТОП. Убери лишние сцены или увеличь лимит.');","if(total>Number($('rankTotal').value)+.05&&!confirm('Для '+segments.length+' законченных сцен нужно '+Math.ceil(total)+' с. Цель: '+$('rankTotal').value+' с. Продолжить без обрыва диалогов?'))return;");
  replace("id=\"rankPreviewPlace\"></select></div></div>","id=\"rankPreviewPlace\"></select></div></div><p id=\"rankReady\" class=\"hint\" role=\"status\"></p>");
  replace("  $('rankPreviewCount').value=String(n);","  $('rankPreviewCount').value=String(n);\n  $('rankReady').textContent='Найдено: '+foundHighlights.length+' / '+n+' · '+Math.round(foundHighlights.reduce((s,h)=>s+Number(h.end)-Number(h.start),0))+' с. '+(foundHighlights.length<n?'Недостающие места пока пустые.':'');");
  replace("check.checked=Array.isArray(saved.checked)&&saved.checked.includes(momentKey(h));","check.checked=!Array.isArray(saved.checked)||saved.checked.includes(momentKey(h));");
  replace("async function runRenderQueue(items){","async function runRenderQueue(items,requireCount=false){\n  if(requireCount&&$('rankCombine').checked&&items.length!==Number($('highlightCount').value))return status('renderStatus','Для выбранного ТОП нужно '+$('highlightCount').value+' сцен. Сейчас выбрано '+items.length+'. Найди недостающие или явно измени количество.');");
  replace("runRenderQueue(foundHighlights.filter(h=>checkedHighlights.has(h)))","runRenderQueue(foundHighlights.filter(h=>checkedHighlights.has(h)),true)");
  replace("runRenderQueue(foundHighlights.slice())","runRenderQueue(foundHighlights.slice(),true)");
  html=html.replace(/(<select id="highlightMin">)[\s\S]*?(<\/select>)/,'$1<option value="4">4 с</option><option value="5">5 с</option><option value="6">6 с</option><option value="8" selected>8 с</option><option value="15">15 с</option><option value="18">18 с</option><option value="30">30 с</option><option value="45">45 с</option><option value="60">60 с</option><option value="90">90 с</option>$2');
  replace("displayedPlanSource=highlightsSource;displayFilmHighlights(data.result,sourceState());","displayedPlanSource=highlightsSource;displayFilmHighlights(data.result,{});saveMomentSelection();");
  replace("остальные не помещаются без повторов или обрыва реплики. Попробуй уменьшить минимум или увеличить максимум.","не хватает проверенных смешных сцен. Уменьши минимум, увеличь максимум отдельной сцены или отключи обязательный мат.");
  replace("' с / '+$('rankTotal').value+' с'","' с · цель '+$('rankTotal').value+' с'");
  replace("Только смешные сцены с матом","Сцены с матом (приоритет юмора)");
  replace("Приоритет — выбранное количество. Если сцены не помещаются, длительность увеличится без обрыва диалогов. Расширенный поиск использует API только с разрешения.","Приоритет — выбранное количество. При нехватке AI-сцен можно добрать реплики из расшифровки без API.");
  replace("</select></div><div style=\"align-self:end\"><label class=\"toggle\"><input id=\"rankMats\" type=\"checkbox\" checked> Сцены с матом (приоритет юмора)</label></div></div>","</select></div><div style=\"align-self:end\"><label class=\"toggle\"><input id=\"rankMats\" type=\"checkbox\" checked> Сцены с матом (приоритет юмора)</label></div></div><label class=\"toggle\" style=\"margin-top:8px\"><input id=\"rankFillLocal\" type=\"checkbox\" checked> Добрать до выбранного количества из расшифровки (без API; при необходимости 4–20/30 с на сцену)</label><p class=\"hint\">Локальные кандидаты содержат реальные реплики и паузы, но юмор нужно проверить вручную. Фильтр мата сохраняется.</p>");
  replace("rank_require_mats:$('rankMats').checked,","rank_require_mats:$('rankMats').checked,rank_fill_local:$('rankFillLocal').checked,");
  replace("rankMats:'rank_require_mats',","rankMats:'rank_require_mats',rankFillLocal:'rank_fill_local',");
  replace("dir==='up'||dir==='all'?i+1:items.length-i","dir==='up'||dir==='all'?i+1:count-i");
  replace("const index=rankOptions(items).positions.indexOf(rank);","const index=rankOptions(items,true).positions.indexOf(rank);");
  replace("if(items.length===1&&!titles[current-1])","if(!preview&&items.length===1&&!titles[current-1])");
  replace("badge.textContent=h.score==null?'По порядку':Math.round(h.score)+'/100';","badge.textContent=h.selection_source==='local'?'Проверить':h.score==null?'По порядку':Math.round(h.score)+'/100';");
  replace("(Number.isFinite(data.total_seconds)?' Общая длительность: '+Math.round(data.total_seconds)+' с.':'')+","(Number.isFinite(data.total_seconds)?' Общая длительность: '+Math.round(data.total_seconds)+' с.':'')+(data.local_count?' Локальных кандидатов для проверки: '+data.local_count+'.':'')+");
  replace("не хватает проверенных смешных сцен. Уменьши минимум, увеличь максимум отдельной сцены или отключи обязательный мат.","недостаточно непересекающихся реплик с подходящими границами. Попробуй увеличить максимум сцены или отключить обязательный мат.");
  replace("const total=segments.reduce((sum,s)=>sum+s.end-s.start,0);","const total=segments.reduce((sum,s)=>sum+s.end-s.start,0);\n    if(items.some(h=>h.selection_source==='local')&&!confirm('В ТОП есть '+items.filter(h=>h.selection_source==='local').length+' локальных кандидатов. Их юмор и завершённость не подтверждены ИИ. Ты проверил сцены в предпросмотре?'))return;");
  replace("Названия (по одному на строку, место 1 сверху)","Названия: одно слово на место (каждое с новой строки)");
  replace("placeholder=\"Место 1&#10;Место 2&#10;...\"","placeholder=\"Парашют&#10;Дупло&#10;Заправщики\"");
  replace("Для очереди названия берутся из найденных сцен; при желании впиши свои по местам от 1 до 10.","ИИ автоматически подбирает одно слово на сцену. Можно вписать свои слова по местам от 1 до 10.");
  replace("function rankOptions(items=[],preview=false){","function rankOneWord(value,manual=false){\n  const words=String(value||'').match(/[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*/g)||[];\n  if(!words.length)return '';\n  const stop=new Set('это вот такой такая такое просто очень когда потом который которая вообще конечно момент реплика'.split(' '));\n  const useful=words.filter(w=>!stop.has(w.toLowerCase()));\n  const word=manual?words[0]:(useful.length?useful:words).reduce((a,b)=>a.length>b.length?a:b);\n  return (word[0].toUpperCase()+word.slice(1)).slice(0,24).replace(/-+$/,'');\n}\nfunction rankOptions(items=[],preview=false){");
  replace(".map(x=>x.trim().slice(0,40));",".map(x=>rankOneWord(x,true));");
  replace("String(h.title||$('exportTitle').value||('Момент '+rank)).slice(0,40)","rankOneWord(h.title||$('exportTitle').value)||'Момент'");
  replace("String(items[0].title||$('exportTitle').value||selectedHighlight?.title||'').trim().slice(0,40)","rankOneWord(items[0].title||$('exportTitle').value||selectedHighlight?.title||'')||'Момент'");
  replace("for(const id of ['rankTitles','rankDirection','rankPosition'])$(id).addEventListener('change',refreshRankMiniature);","$('rankTitles').addEventListener('change',()=>{$('rankTitles').value=$('rankTitles').value.split(/\\r?\\n/).slice(0,10).map(x=>rankOneWord(x,true)).join('\\n');});\nfor(const id of ['rankTitles','rankDirection','rankPosition'])$(id).addEventListener('change',refreshRankMiniature);");
  return html;
}
module.exports = { rankingPage };
