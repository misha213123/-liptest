// auto-clipper result viewer — zero deps, node >= 16
const http = require('http');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile } = require('child_process');
const { spawn } = require('child_process');
const filmDownloads = require('./film_downloads');

const ROOT = path.resolve(__dirname, '..');
const SESSIONS = path.join(ROOT, 'output', 'sessions');
const PUBLIC = path.join(__dirname, 'public');
const PORT = process.env.PORT || 3000;
// Desktop launcher is local-only. Existing manual/remote startup is unchanged.
const DESKTOP_TOKEN = process.env.CLIPPER_DESKTOP_TOKEN || '';
delete process.env.CLIPPER_DESKTOP_TOKEN;
let desktopStopping = false;
const isWin = process.platform === 'win32';
// Use the project virtual environment before global Python.
// A system Python can have cv2 but lack yt_dlp, breaking preview/AI jobs.
const { execFileSync } = require('child_process');
function resolvePy() {
  if (process.env.CLIPPER_PY) return process.env.CLIPPER_PY;
  const venvPy = path.join(ROOT, '.venv', isWin ? 'Scripts/python.exe' : 'bin/python');
  const cands = [
    ...(fs.existsSync(venvPy) ? [venvPy] : []),
    ...(isWin ? ['py', 'python', 'python3'] : ['/usr/bin/python3', 'python3', 'python']),
  ];
  for (const c of cands) {
    try {
      execFileSync(c, ['-c', 'import cv2, yt_dlp, sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'], { stdio: 'ignore', timeout: 20000 });
      return c;
    } catch {}
  }
  // Prefer the local venv even when dependencies are missing, so the startup
  // error refers to that environment instead of silently using another Python.
  return cands[0];
}
const PY = resolvePy();

// Resolve bundled/system ffmpeg: <ROOT>/ffmpeg/ffmpeg[.exe] first, then PATH, else 'ffmpeg'.
const FFMPEG = (() => {
  const bundled = path.join(ROOT, 'ffmpeg', isWin ? 'ffmpeg.exe' : 'ffmpeg');
  if (fs.existsSync(bundled)) return bundled;
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    const full = path.join(dir, isWin ? 'ffmpeg.exe' : 'ffmpeg');
    if (fs.existsSync(full)) return full;
  }
  return 'ffmpeg';
})();

// Force Python child stdout/stderr to be line-buffered instead of block-buffered.
// Without this, helper scripts (process_session, render_clip, phase1_create,
// refind_highlights) buffer their output and process.log / the live-progress %
// only flushes when the ~8KB buffer fills -- so long steps (e.g. local Whisper
// transcription) appear "stuck" at a stale percentage until the process exits.
process.env.PYTHONUNBUFFERED = '1';
process.env.PYTHONUTF8 = '1';
process.env.PYTHONIOENCODING = 'utf-8';

// --- Auth: password login (cookie HMAC) ---
const COOKIE_NAME = 'clipper_auth';
const BOT_TOKEN = (() => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8')).telegram_bot_token || ''; } catch { return ''; } })();
const AUTH_KEY = crypto.createHash('sha256').update('clipper-web:' + BOT_TOKEN + ':' + process.env.CLIPPER_PASS || '').digest();
const ADMIN_PASS = process.env.CLIPPER_PASS;

const signVal = v => crypto.createHmac('sha256', AUTH_KEY).update(v).digest('base64url');
const b64u = s => Buffer.from(String(s), 'utf8').toString('base64url');
const SESSION_MS = 24 * 3600 * 1000; // sesi login berlaku 24 jam
const makeToken = (id, name) => { const exp = Date.now() + SESSION_MS; const nb = b64u(name || ''); return `${id}|${exp}|${nb}|${signVal(id + '|' + exp + '|' + nb)}`; };
function checkToken(t) {
  if (!t) return null;
  const parts = String(t).split('|');
  if (parts.length !== 4) return null;
  const [id, exp, nb, sig] = parts;
  try {
    const a = Buffer.from(signVal(id + '|' + exp + '|' + nb)), b = Buffer.from(sig);
    if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
  } catch { return null; }
  return Number(exp) > Date.now() ? { id, name: Buffer.from(nb, 'base64url').toString('utf8') } : null;
}
const getCookie = h => Object.fromEntries(String(h || '').split(';').map(c => c.trim().split(/=(.*)/s).slice(0, 2)).filter(p => p[0]));

// Login rate limit: maks 5 percobaan per IP per 5 menit
const LOGIN_MAX = 5;
const LOGIN_WINDOW_MS = 5 * 60 * 1000;
const LOGIN_ATTEMPTS = new Map(); // ip -> { count, resetTime }
function checkLoginLimit(ip) {
  const now = Date.now();
  let rec = LOGIN_ATTEMPTS.get(ip);
  if (!rec || now >= rec.resetTime) {
    rec = { count: 0, resetTime: now + LOGIN_WINDOW_MS };
    LOGIN_ATTEMPTS.set(ip, rec);
  }
  rec.count++;
  LOGIN_ATTEMPTS.set(ip, rec);
  // bersihkan entri kedaluwarsa biar Map tidak membesar
  if (LOGIN_ATTEMPTS.size > 1000) {
    for (const [k, v] of LOGIN_ATTEMPTS) if (now >= v.resetTime) LOGIN_ATTEMPTS.delete(k);
  }
  const remaining = Math.max(0, LOGIN_MAX - rec.count);
  return { allowed: remaining > 0, remaining, resetInSec: Math.max(0, Math.ceil((rec.resetTime - now) / 1000)) };
}

// Statistik disk partisi root (satuan byte), dipakai widget sidebar /api/disk
function getDiskStats() {
  const def = { total: 0, used: 0, free: 0, usedPercent: 0, error: null };
  return new Promise(res => {
    execFile('df', ['-B1', '/'], { timeout: 5000 }, (err, stdout) => {
      if (err) return res({ ...def, error: String(err.message || err) });
      const line = String(stdout || '').split('\n').filter(l => l.trim() && !/^Filesystem/i.test(l.trim()))[0];
      if (!line) return res({ ...def, error: 'df: output kosong' });
      const parts = line.trim().split(/\s+/);
      if (parts.length < 5) return res({ ...def, error: 'df: format tidak dikenal' });
      const total = parseInt(parts[1], 10) || 0;
      const used = parseInt(parts[2], 10) || 0;
      const free = parseInt(parts[3], 10) || 0;
      return res({ total, used, free, usedPercent: total ? Math.round((used / total) * 100) : 0, error: null });
    });
  });
}

function fmtGB(bytes) {
  if (!bytes) return '0 GB';
  return (bytes / (1024 ** 3)).toFixed(1) + ' GB';
}
function diskBarColor(pct) {
  // hijau < 80, kuning < 90, merah >= 90 (peringatan visual sebelum penuh)
  return pct >= 90 ? 'bg-red-500' : pct >= 80 ? 'bg-yellow-400' : 'bg-emerald-500';
}
// Suntik widget ke sidebar: sebelum "Engine Status" desktop, dan sisipkan
// varian mobile di strip bawah. Halaman tanpa komentar anchor fallback ke nav.
// NOTE 2026-09-14: widget disk & dark mode sekarang sudah statis di HTML (desktop+mobile),
// jadi inject server dinonaktifkan untuk hindari duplikat.
function injectDisk(html, widget) {
  return html; // no-op: widget sudah ada di HTML statis
}
// Auto-refresh widget disk tiap 30 detik (polling /api/disk, update label + bar)
const DISK_REFRESH_JS = `<script>
(function(){
  var label=document.getElementById('diskLabel'), bar=document.querySelector('.disk-widget .h-full');
  var mob=document.getElementById('diskWidgetMob');
  if(!label && !bar) return;
  function fmt(b){ return b ? (b/1073741824).toFixed(1)+' GB' : '0 GB'; }
  function color(p){ return p>=90 ? 'bg-red-500' : p>=80 ? 'bg-yellow-400' : 'bg-emerald-500'; }
  function refresh(){
    fetch('/api/disk').then(function(r){ return r.json(); }).then(function(d){
      if(d && !d.error && d.total){
        if(label) label.textContent = fmt(d.used)+' / '+fmt(d.total);
        if(bar){ bar.style.width = Math.min(100, d.usedPercent)+'%'; bar.className = 'h-full rounded-full transition-all duration-500 '+color(d.usedPercent); }
        var vb=bar; if(mob){ var mb=mob.querySelector('.h-full'); if(mb){ mb.style.width=Math.min(100,d.usedPercent)+'%'; mb.className='h-full rounded-full transition-all duration-500 '+color(d.usedPercent); } }
      }
    }).catch(function(){});
  }
  setInterval(refresh, 30000);
})();
</script>`;
// helper render JSON sekaligus inject script refresh ke HTML
// NOTE 2026-09-14: refresh disk sekarang ditangani ui.js (polling /api/disk 30s),
// jadi inject script server dinonaktifkan.
function injectDiskScript(html) {
  return html; // no-op: ui.js sudah handle refresh disk
}

// final-output preference order inside each clip folder
const VARIANTS = ['credit.mp4', 'watermark.mp4', 'captioned.mp4', 'portrait.mp4'];

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml' };

// job render aktif: key "session/clipDir" -> { proc, code, startedAt }
const RENDER_JOBS = new Map();
// job create (phase1) & process (phase2)
let CREATE_JOB = null;
const PROCESS_JOBS = new Map();
const REFIND_JOBS = new Map();
let TRANS_JOB = null;
let STREAMER_PREVIEW_JOB = null;
let STREAMER_HIGHLIGHT_PREVIEW_JOB = null;
let STREAMER_ANALYZE_JOB = null;
let STREAMER_RENDER_JOB = null;
let FILM_RENDER_JOB = null;
let FILM_PRO_COLOR_BUSY = false;
let FILM_HIGHLIGHTS_JOB = null;

// Plans are persisted by source identity, independently of browser storage.
// Keep old analysis files intact and recover pre-upgrade results when possible.
const filmPlanDir=(rank=false)=>path.join(ROOT,'output',rank?'rank_comedy_plans_v1':'film_saved_plans');
function filmPlanSource(payload){
  const input_id=String(payload.input_id||'');
  if(input_id){
    if(!/^[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)$/.test(input_id))return null;
    return {input_id,url:'',season:'',episode:'',voice:''};
  }
  const url=String(payload.url||'');
  if(!url||url.length>2048)return null;
  try{const u=new URL(url);if(!['http:','https:'].includes(u.protocol)||u.username||u.password)return null;}catch{return null;}
  return {input_id:'',url,season:String(payload.season||'').slice(0,100),episode:String(payload.episode||'').slice(0,100),voice:String(payload.voice||'').slice(0,100)};
}
function filmPlanPath(source,rank=false){
  return path.join(filmPlanDir(rank),crypto.createHash('sha256').update(JSON.stringify(source)).digest('hex')+'.json');
}
function readPlanFile(file){
  try{if(fs.statSync(file).size>4*1024*1024)return null;return JSON.parse(fs.readFileSync(file,'utf8'));}catch{return null;}
}
function saveFilmPlan(payload,result){
  const source=filmPlanSource(payload);
  if(!source||!result?.ok||!Array.isArray(result.highlights)||!result.highlights.length)return;
  const settings={count:payload.count,min_duration:payload.min_duration,max_duration:payload.max_duration,language:payload.language,story_mode:payload.story_mode,story_ending:payload.story_ending,story_topic:payload.story_topic,scene_cuts:payload.scene_cuts};
  const item={source,label:String(payload.source_label||'').slice(0,200),saved_at:Date.now(),settings,result};
  const rank=payload.rank_layout===true;
  if(rank)Object.assign(settings,{rank_total_seconds:payload.rank_total_seconds,rank_require_mats:payload.rank_require_mats,rank_fill_local:payload.rank_fill_local});
  const dir=filmPlanDir(rank);fs.mkdirSync(dir,{recursive:true});
  const file=filmPlanPath(source,rank),tmp=file+'.'+crypto.randomBytes(6).toString('hex')+'.tmp';
  try{fs.writeFileSync(tmp,JSON.stringify(item),'utf8');fs.renameSync(tmp,file);}finally{try{fs.unlinkSync(tmp)}catch{}}
}
function filmPlanLibrary(rank=false){
  const plans=new Map();
  try{
    for(const entry of fs.readdirSync(filmPlanDir(rank)).filter(x=>/^[a-f0-9]{64}\.json$/.test(x))){
      const p=readPlanFile(path.join(filmPlanDir(rank),entry)),source=p&&filmPlanSource(p.source||{});
      if(!source||!p.result?.ok||!Array.isArray(p.result.highlights))continue;
      plans.set(JSON.stringify(source),p);
    }
  }catch{}
  // Legacy outputs contain input_id but not complete catalog source identity.
  if(!rank)try{
    const files=fs.readdirSync(path.join(ROOT,'output')).filter(x=>/^\.film_highlights_\d+\.json$/.test(x))
      .sort((a,b)=>Number(b.match(/\d+/)[0])-Number(a.match(/\d+/)[0])).slice(0,500);
    for(const name of files){
      const result=readPlanFile(path.join(ROOT,'output',name));
      if(!result?.ok||!result.input_id||!Array.isArray(result.highlights)||!result.highlights.length)continue;
      const source=filmPlanSource({input_id:result.input_id});
      if(!source||plans.has(JSON.stringify(source)))continue;
      plans.set(JSON.stringify(source),{source,label:'',saved_at:Number(name.match(/\d+/)[0]),settings:null,result});
    }
  }catch{}
  return [...plans.values()].filter(p=>!p.source.input_id||fs.existsSync(path.join(ROOT,'output','film_inputs',p.source.input_id)));
}

let FILM_PREVIEW_BUSY = false;
let FILM_DETAIL_INSTALLING = false;

// Film Studio uses Python -> FFmpeg -> Video2X subprocesses. Killing only
// Python on Windows leaves the heavy Vulkan child running after Ctrl+C.
function filmRenderElapsedMs(job) {
  if (!job) return null;
  if (Number.isFinite(job.elapsedMs)) return job.elapsedMs;
  return Math.max(0, Number((process.hrtime.bigint() - job.startedMono) / 1000000n));
}
function stopFilmProcessTree(job) {
  if (!job || job.code !== undefined || !job.proc || !job.proc.pid) return false;
  job.cancelled = true;
  const pid = String(job.proc.pid);
  try {
    if (isWin) {
      // /T: include descendants, /F: terminate the entire render process tree
      // and release GPU memory (unlike job.proc.kill() alone).
      execFileSync('taskkill', ['/PID', pid, '/T', '/F'], {
        timeout: 15000, stdio: 'ignore', windowsHide: true
      });
    } else {
      try { process.kill(-job.proc.pid, 'SIGTERM'); }
      catch { job.proc.kill('SIGTERM'); }
    }
  } catch (error) {
    try { job.proc.kill('SIGKILL'); } catch {}
  }
  return true;
}
// job story clip & facebook upload
let STORY_JOBS = new Map(); // key "run" -> job (biar /api/tasks legible)
const FB_JOBS = new Map();  // key "run" -> job

function safe(seg) {
  const decoded = decodeURIComponent(seg || '');
  if (!decoded || decoded.includes('..') || decoded.includes('/') || decoded.includes('\\')) throw new Error('bad path');
  return decoded;
}

function json(res, code, obj) {
  const body = JSON.stringify(obj);
  if (!res.headersSent) {
    res.writeHead(code, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) });
  }
  res.end(body);
}

function hmsToSec(t) {
  const m = String(t || '').match(/^(\d+):(\d+):(\d+)/);
  return m ? (+m[1] * 3600 + +m[2] * 60 + +m[3]) : -1;
}

const normT = s => String(s || '').toLowerCase().replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();

// cari highlight: 1) overlap waktu >= 50%, 2) fallback overlap kata judul
function matchHighlight(hlList, meta) {
  if (!hlList || !hlList.length) return null;
  const cs = hmsToSec(meta.start_time), ce = hmsToSec(meta.end_time);
  if (cs >= 0 && ce > cs) {
    let best = null, bestR = 0;
    for (const h of hlList) {
      const hs = hmsToSec(h.start_time), he = hmsToSec(h.end_time);
      if (hs < 0 || he <= hs) continue;
      const ov = Math.min(ce, he) - Math.max(cs, hs);
      if (ov <= 0) continue;
      const r = ov / Math.min(ce - cs, he - hs);
      if (r > bestR) { bestR = r; best = h; }
    }
    if (bestR >= 0.5) return best;
  }
  const title = meta.title;
  const exact = hlList.find(h => normT(h.title) === normT(title));
  if (exact) return exact;
  const tw = new Set(normT(title).split(' ').filter(Boolean));
  let best = null, bestSc = 0;
  for (const h of hlList) {
    const hw = new Set(normT(h.title).split(' ').filter(Boolean));
    let inter = 0;
    hw.forEach(w => { if (tw.has(w)) inter++; });
    const sc = inter / Math.max(hw.size, tw.size);
    if (sc > bestSc) { bestSc = sc; best = h; }
  }
  return bestSc >= 0.5 ? best : null;
}

function listClips(sessionDir, highlights) {
  const cdir = path.join(sessionDir, 'clips');
  if (!fs.existsSync(cdir)) return [];
  const hlMap = new Map((highlights || []).map(h => [String(h.title || '').trim().toLowerCase(), h]));
  return fs.readdirSync(cdir)
    .filter(f => fs.statSync(path.join(cdir, f)).isDirectory())
    .sort()
    .flatMap(dir => {
      try {
        const meta = JSON.parse(fs.readFileSync(path.join(cdir, dir, 'data.json')));
        const files = fs.readdirSync(path.join(cdir, dir)).filter(f => f.toLowerCase().endsWith('.mp4')).sort();
        // ponytail: file terbaru (bukan hook/landscape) = hasil final dari semua proses
        const cands = files.filter(f => !['hook.mp4', 'landscape.mp4'].includes(f));
        const mt = f => { try { return fs.statSync(path.join(cdir, dir, f)).mtimeMs; } catch { return 0; } };
        const primary = cands.slice().sort((a, b) => mt(b) - mt(a))[0] || files[0];
        if (!primary) return [];
        let created = 0;
        for (const f of cands) created = Math.max(created, mt(f));
        const hl = matchHighlight(highlights, meta) || {};
        const sk = meta.social_kit || {};
        return [{
          dir,
          title: meta.title || dir.replace(/^\d+_/, ''),
          post_title: sk.title || '',
          hook_text: meta.hook_text || hl.hook_text || '',
          desc: sk.description || hl.description || '',
          hashtags: sk.hashtags || '',
          analysis: sk.ai_analysis || '',
          score: hl.virality_score ?? null,
          start_time: meta.start_time || hl.start_time || '',
          end_time: meta.end_time || hl.end_time || '',
          duration: meta.duration_seconds ?? hl.duration_seconds ?? '',
          start_sec: hmsToSec(meta.start_time || hl.start_time),
          transcript: hl.transcript_text || '',
          channel: meta.channel_name || '',
          aspect: meta.aspect_ratio || '',
          captions: !!meta.has_captions,
          hook: !!meta.has_hook,
          watermark: !!meta.has_watermark,
          credit: !!meta.has_credit,
          has_bgm: !!meta.has_bgm,
          has_broll: !!meta.has_broll,
          has_transition: !!meta.has_transition,
          hook_v2: !!meta.hook_v2,
          portrait_mode: meta.portrait_mode || '',
          watermark_position: meta.watermark_position || '',
          akun_tujuan: meta.akun_tujuan || '',
          tipe_akun: meta.tipe_akun || '',
          thumbnail: meta.thumbnail || '',
          file: primary,
          size_bytes: (() => { try { return fs.statSync(path.join(cdir, dir, primary)).size; } catch { return 0; } })(),
          created: created || null,
          files,
        }];
      } catch { return []; }
    });
}

function listSessions() {
  // ponytail: cache 1.5s biar polling UI nggak scan ulang semua folder sesi
  const now = Date.now();
  if (SESSIONS_CACHE.data && now - SESSIONS_CACHE.t < 1500) return SESSIONS_CACHE.data;
  const data = _listSessions();
  SESSIONS_CACHE.t = now;
  SESSIONS_CACHE.data = data;
  return data;
}

const SESSIONS_CACHE = { t: 0, data: null };
const invalidateSessions = () => { SESSIONS_CACHE.t = 0; };
const DASH_STORY_CACHE = { t: 0, data: [] };

function _listSessions() {
  return fs.readdirSync(SESSIONS)
    .filter(d => fs.existsSync(path.join(SESSIONS, d, 'session_data.json')))
    .map(d => {
      try {
        const sd = path.join(SESSIONS, d);
        const data = JSON.parse(fs.readFileSync(path.join(sd, 'session_data.json')));
        const hlCount = Array.isArray(data.highlights) ? data.highlights.length : 0;
        return {
          id: d,
          url: data.url || null,
          status: data.status || 'unknown',
          title: (data.video_info && data.video_info.title) || d,
          channel: (data.video_info && data.video_info.channel) || '',
          created: fs.statSync(sd).mtime,
          total: listClips(sd, data.highlights).length,
          total_highlights: hlCount,
          clips: listClips(sd, data.highlights),
        };
      } catch { return null; }
    })
    .filter(Boolean);
}

function sendFile(req, res, fp, download, downloadName) {
  if (!fs.existsSync(fp) || !fs.statSync(fp).isFile()) return json(res, 404, { error: 'not found' });
  const size = fs.statSync(fp).size;
  const range = req.headers.range;
  const base = { 'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store' };
  // inline wajib biar browser (terutama in-app/Telegram) MEMUTAR, bukan mendownload
  const originalName = downloadName || path.basename(fp);
  const asciiName=originalName.replace(/[^\x20-\x7e]|["\\;]/g,'_') || 'video.mp4';
  const encodedName=encodeURIComponent(originalName).replace(/['()*]/g,ch=>'%'+ch.charCodeAt(0).toString(16).toUpperCase());
  base['Content-Disposition']=(download?'attachment':'inline')+'; filename="'+asciiName+'"; filename*=UTF-8'+"''"+encodedName;
  if (range) {
    const m = range.match(/bytes=(\d*)-(\d*)/);
    let start = m[1] ? parseInt(m[1]) : 0;
    let end = m[2] ? parseInt(m[2]) : size - 1;
    end = Math.min(end, size - 1);
    res.writeHead(206, { ...base, 'Content-Range': `bytes ${start}-${end}/${size}`, 'Content-Length': end - start + 1 });
    fs.createReadStream(fp, { start, end }).pipe(res);
  } else {
    res.writeHead(200, { ...base, 'Content-Length': size });
    fs.createReadStream(fp).pipe(res);
  }
}

// cari file video beneran di folder klip; fallback ke VARIANTS kalau file
// yang diminta tidak ada (nama final bisa beda: captioned/portrait/dst).
// Mengembalikan path absolut atau null. Mencegah browser mendownload JSON 404.
function resolveClipFile(session, dir, file) {
  const base = path.join(SESSIONS, session, 'clips', dir);
  if (!base.startsWith(SESSIONS) || !fs.existsSync(base)) return null;
  const cand = p => path.join(base, p);
  if (file && fs.existsSync(cand(file)) && fs.statSync(cand(file)).isFile()) return cand(file);
  const files = fs.readdirSync(base)
    .filter(f => f.toLowerCase().endsWith('.mp4') && !['hook.mp4', 'landscape.mp4'].includes(f));
  const byVariant = VARIANTS.find(v => files.includes(v));
  if (byVariant) return cand(byVariant);
  if (files.length) {
    return files.slice().sort((a, b) => fs.statSync(cand(b)).mtimeMs - fs.statSync(cand(a)).mtimeMs)[0];
  }
  return null;
}

// ponytail: baca ekor file doang, bukan seluruh log
function lastLogLine(p) {
  try {
    const st = fs.statSync(p);
    if (!st.isFile() || !st.size) return '';
    const len = Math.min(st.size, 4096);
    const buf = Buffer.alloc(len);
    const fd = fs.openSync(p, 'r');
    fs.readSync(fd, buf, 0, len, st.size - len);
    fs.closeSync(fd);
    const lines = buf.toString('utf8').split('\n').filter(l => l.trim());
    return (lines[lines.length - 1] || '').slice(-300);
  } catch { return ''; }
}

function tailFile(fp, max = 12000) {
  try {
    const stat = fs.existsSync(fp) ? fs.statSync(fp).size : 0;
    if (!stat) return '';
    const fd = fs.openSync(fp, 'r');
    const buf = Buffer.alloc(Math.min(stat, max));
    fs.readSync(fd, buf, 0, buf.length, Math.max(0, stat - buf.length));
    fs.closeSync(fd);
    return buf.toString('utf8');
  } catch { return ''; }
}

// Ekstrak persen progres terakhir dari log (format: "... (overall: 42.5%)")
// Cocok untuk clip_progress (process/render) maupun [progress] (create/refind).
// Render dashboard uses structured telemetry, never guesses completed stages
// from the old weighted overall percentage. All timestamps are server-monotonic.
function attachFilmTelemetry(job){
  job.telemetry={phases:[],config:null,metrics:null,attempts:0};
  let pending=Buffer.alloc(0);
  job.proc.stdout.on('data',chunk=>{
    pending=Buffer.concat([pending,Buffer.from(chunk)]);
    let pos;
    while((pos=pending.indexOf(10))>=0){
      const line=pending.subarray(0,pos).toString('utf8').trim();pending=pending.subarray(pos+1);
      if(!line.startsWith('[render-ui] '))continue;
      try{applyFilmTelemetry(job.telemetry,JSON.parse(line.slice(12)),filmRenderElapsedMs(job));}catch{}
    }
    if(pending.length>65536)pending=Buffer.alloc(0);
  });
}
function applyFilmTelemetry(state,e,ms){
  if(!e||typeof e!=='object')return;
  const current=state.phases[state.phases.length-1];
  if(e.kind==='phase'){
    if(typeof e.key!=='string'||typeof e.title!=='string'||state.phases.length>=40)return;
    if(current&&current.end_ms==null)current.end_ms=ms;
    state.phases.push({key:e.key,title:e.title.slice(0,160),device:String(e.device||'').slice(0,100),start_ms:ms,end_ms:null,attempts:0});
    state.metrics=null;
  }else if(e.kind==='config'){
    state.config={duration:e.duration,width:e.width,height:e.height,fps:e.fps,mode:e.mode};
  }else if(e.kind==='attempt'&&current){
    current.device=String(e.device||'').slice(0,100);current.attempts++;
    state.metrics=null;
  }else if(e.kind==='phase_error'&&current){
    current.failed=true;current.error=String(e.message||'').slice(0,500);current.end_ms=ms;state.metrics=null;
  }else if(e.kind==='metrics'&&current&&!current.failed){
    if(![e.done,e.total,e.elapsed].every(Number.isFinite)||e.total<=0||e.done<0||e.elapsed<0||!['seconds','frames'].includes(e.unit))return;
    state.metrics={done:Math.min(e.done,e.total),total:e.total,elapsed:e.elapsed,unit:e.unit,
      fps:Number.isFinite(e.fps)&&e.fps>=0?e.fps:null,received_ms:ms};
  }
}

function parseOverall(logText) {
  if (!logText) return null;
  let m, last = null;
  const re = /overall:\s*([\d.]+)/g;
  while ((m = re.exec(logText)) !== null) last = parseFloat(m[1]);
  if (last === null || isNaN(last)) return null;
  return Math.max(0, Math.min(100, last));
}

const isLocalAddr = a => ['127.0.0.1','::1','::ffff:127.0.0.1','localhost'].includes(String(a).replace(/^::ffff:/, ''));
const isLocalRequest = req => isLocalAddr(req.connection.remoteAddress);

const server = http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  const p = u.pathname;
  try {
    if (DESKTOP_TOKEN) {
      // Prevent DNS rebinding and cross-origin browser API requests.
      const host = String(req.headers.host || '');
      const origin = String(req.headers.origin || '');
      if (!isLocalRequest(req) || !['127.0.0.1:'+PORT,'localhost:'+PORT].includes(host)
          || (origin && origin !== 'http://'+host)
          || req.headers['sec-fetch-site'] === 'cross-site') {
        return json(res,403,{error:'Desktop server accepts same-origin local requests only.'});
      }
      if (desktopStopping) return json(res,503,{error:'Desktop server is stopping.'});
    }
    if (p === '/api/desktop/status' || p === '/api/desktop/stop') {
      const provided = Buffer.from(String(req.headers['x-auto-clipper-desktop'] || ''));
      const expected = Buffer.from(DESKTOP_TOKEN);
      if (!DESKTOP_TOKEN || !isLocalRequest(req) || provided.length !== expected.length
          || !crypto.timingSafeEqual(provided, expected)) {
        return json(res,403,{error:'Desktop launcher authorization required.'});
      }
      const jobs = [CREATE_JOB, TRANS_JOB, STREAMER_PREVIEW_JOB, STREAMER_HIGHLIGHT_PREVIEW_JOB,
        STREAMER_ANALYZE_JOB, STREAMER_RENDER_JOB, FILM_RENDER_JOB, FILM_HIGHLIGHTS_JOB,
        ...RENDER_JOBS.values(), ...PROCESS_JOBS.values(), ...REFIND_JOBS.values(),
        ...STORY_JOBS.values(), ...FB_JOBS.values()];
      const busy = FILM_PREVIEW_BUSY || FILM_PRO_COLOR_BUSY || jobs.some(j=>j && j.code === undefined);
      if (p === '/api/desktop/status' && req.method === 'GET') return json(res,200,{ok:true,busy});
      if (p === '/api/desktop/stop' && req.method === 'POST') {
        if (busy) return json(res,409,{error:'Finish running jobs before updating.'});
        desktopStopping=true;
        json(res,200,{ok:true});
        server.close(()=>process.exit(0));
        setTimeout(()=>process.exit(0),1000).unref();
        return;
      }
      return json(res,405,{error:'Method not allowed.'});
    }
    // --- public routes (auth is disabled) ---
    // Old login URL now redirects straight to the app.
    if (p === '/login.html') {
      res.writeHead(302, { Location: '/' });
      return res.end();
    }
    // auth endpoint
    if (p === '/api/auth/login' && req.method === 'POST') {
      const ip = req.connection.remoteAddress || 'unknown';
      const lim = checkLoginLimit(ip);
      // batasi percobaan sebelum dicek: 429 + sisa percobaan supaya UI bisa tampil
      if (!lim.allowed) {
        return json(res, 429, { error: `Terlalu banyak percobaan. Coba lagi dalam ${Math.ceil(lim.resetInSec / 60)} menit.`, remaining: 0, resetInSec: lim.resetInSec });
      }
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        try {
          const { password } = JSON.parse(body || '{}');
          if (String(password) === ADMIN_PASS) {
            const token = makeToken('admin', 'admin');
            res.writeHead(200, { 'Set-Cookie': `${COOKIE_NAME}=${token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${Math.floor(SESSION_MS / 1000)}` });
            return json(res, 200, { ok: true });
          }
          return json(res, 401, { error: 'Password salah', remaining: Math.max(0, LOGIN_MAX - (LOGIN_ATTEMPTS.get(ip) || { count: 0 }).count) });
        } catch(e) { return json(res, 400, { error: 'invalid request' }); }
      });
      return;
    }
    // GET /api/disk — statistik disk (total/used/free/usedPercent dalam byte) untuk widget sidebar
    if (p === '/api/disk' && req.method === 'GET') {
      getDiskStats().then(st => json(res, st.error ? 500 : 200, st));
      return;
    }
    if (p === '/logout') { res.writeHead(302, { Location: '/', 'Set-Cookie': `${COOKIE_NAME}=; Path=/; Max-Age=0` }); return res.end(); }
    // Flat published film files: only a single sanitized filename.
    if (p === '/api/film/exports/open' && req.method === 'POST') {
      if (!isLocalRequest(req) || (req.headers.origin && req.headers.origin !== 'http://'+req.headers.host) || req.headers['sec-fetch-site']==='cross-site') return json(res,403,{error:'Только локальный доступ.'});
      const dir=path.join(ROOT,'output',u.searchParams.get('rank')==='1'?'rank_exports':'film_exports');
      fs.mkdirSync(dir,{recursive:true});
      if(!isWin)return json(res,400,{error:'Папка: '+dir});
      const child=spawn('explorer.exe',[dir],{detached:true,stdio:'ignore',windowsHide:true});
      child.once('error',()=>json(res,500,{error:'Не удалось открыть папку.'}));
      child.once('spawn',()=>{child.unref();json(res,200,{ok:true});});
      return;
    }
    const published=p.match(/^\/film-exports\/(video|download)\/([^/]+)$/);
    if(published && req.method==='GET'){
      const name=decodeURIComponent(published[2]);
      if(!name.endsWith('.mp4')||name.startsWith('.')||name!==path.basename(name)||/[\\/:<>"|?*\x00-\x1f]/.test(name))return json(res,400,{error:'Неверное имя.'});
      return sendFile(req,res,path.join(ROOT,'output','film_exports',name),published[1]==='download',name);
    }
    const rankPublished=p.match(/^\/rank-exports\/(video|download)\/([^/]+)$/);
    if(rankPublished && req.method==='GET'){
      const name=decodeURIComponent(rankPublished[2]);
      if(!name.endsWith('.mp4')||name.startsWith('.')||name!==path.basename(name)||/[\\/:<>"|?*\x00-\x1f]/.test(name))return json(res,400,{error:'Неверное имя.'});
      return sendFile(req,res,path.join(ROOT,'output','rank_exports',name),rankPublished[1]==='download',name);
    }
    // --- public routes: video stream & download (tanpa auth) ---
    const mVidPub = p.match(/^\/(video|download)\/([^/]+)\/(.+)$/);
    if (mVidPub && !/^\/(video|download)\/film\/[a-f0-9]{12}\/(final|film_prepared)\.mp4$/.test(p) && !/^\/video\/film\/source\/[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)$/.test(p)) {
      const parts = mVidPub[3].split('/').map(safe);
      if (parts.length !== 2) return json(res, 400, { error: 'bad path' });
      const fp = resolveClipFile(safe(mVidPub[2]), parts[0], parts[1]);
      if (!fp) { res.writeHead(404, { 'Content-Type': 'video/mp4' }); return res.end(); }
      return sendFile(req, res, fp, mVidPub[1] === 'download');
    }
    // /video/story/:clip/:file — stream hasil Story Clip (output/story_clips)
    const mVidStory = p.match(/^\/video\/story\/([^/]+)\/(.+)$/);
    if (mVidStory) {
      const clipDir = path.join(ROOT, 'output', 'story_clips', safe(mVidStory[1]));
      const file = path.basename(mVidStory[2]);
      const fp = path.join(clipDir, file);
      if (!clipDir.startsWith(ROOT) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) { res.writeHead(404, { 'Content-Type': 'video/mp4' }); return res.end(); }
      return sendFile(req, res, fp, false);
    }

    // --- Auth disabled: this RunPod web UI is intentionally open ---
    // Keep /api/me for frontend compatibility, but always expose the local admin identity.
    if (p === '/api/me') {
      return json(res, 200, { id: 'local', name: 'admin' });
    }
    // Streamer preview JPEG (authenticated)
    const mStreamerPreview = p.match(/^\/streamer-preview\/([^/]+\.jpg)$/i);
    if (mStreamerPreview && req.method === 'GET') {
      const name = path.basename(mStreamerPreview[1]);
      const fp = path.join(ROOT, 'output', 'streamer_previews', name);
      if (!fp.startsWith(path.join(ROOT, 'output', 'streamer_previews')) || !fs.existsSync(fp)) {
        return json(res, 404, { error: 'preview not found' });
      }
      const st = fs.statSync(fp);
      res.writeHead(200, {
        'Content-Type': 'image/jpeg',
        'Content-Length': st.size,
        'Cache-Control': 'no-store'
      });
      fs.createReadStream(fp).pipe(res);
      return;
    }

    // Playable lightweight previews of AI-found highlights.
    const mStreamerHighlightPreview = p.match(/^\/streamer-highlight-preview\/([^/]+\.mp4)$/i);
    if (mStreamerHighlightPreview && req.method === 'GET') {
      const name = path.basename(mStreamerHighlightPreview[1]);
      const base = path.join(ROOT, 'output', 'streamer_highlight_previews');
      const fp = path.join(base, name);
      if (!fp.startsWith(base) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
        return json(res, 404, { error: 'highlight preview not found' });
      }
      return sendFile(req, res, fp, false);
    }

    // Streamer advertising assets (authenticated): images + video creatives.
    const mStreamerAsset = p.match(/^\/streamer-asset\/([^/]+\.(?:png|jpe?g|webp|mp4|m4v|mov|webm))$/i);
    if (mStreamerAsset && req.method === 'GET') {
      const name = path.basename(mStreamerAsset[1]);
      const base = path.join(ROOT, 'output', 'streamer_assets');
      const fp = path.join(base, name);
      if (!fp.startsWith(base) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
        return json(res, 404, { error: 'streamer asset not found' });
      }
      const ext = path.extname(fp).toLowerCase();
      const mime = {
        '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
        '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm'
      }[ext] || 'application/octet-stream';
      const st = fs.statSync(fp);
      const range = req.headers.range;
      const baseHeaders = {
        'Content-Type': mime,
        'Accept-Ranges': 'bytes',
        'Cache-Control': 'no-store',
        'Content-Disposition': 'inline'
      };
      if (range && mime.startsWith('video/')) {
        const m = range.match(/bytes=(\d*)-(\d*)/);
        let start = m && m[1] ? parseInt(m[1]) : 0;
        let end = m && m[2] ? parseInt(m[2]) : st.size - 1;
        end = Math.min(end, st.size - 1);
        res.writeHead(206, {
          ...baseHeaders,
          'Content-Range': `bytes ${start}-${end}/${st.size}`,
          'Content-Length': end - start + 1
        });
        fs.createReadStream(fp, { start, end }).pipe(res);
      } else {
        res.writeHead(200, { ...baseHeaders, 'Content-Length': st.size });
        fs.createReadStream(fp).pipe(res);
      }
      return;
    }

    // Flat folder with finished Streamer Clips only.
    const mStreamerReady = p.match(/^\/download\/streamer-ready\/([^/]+)$/);
    if (mStreamerReady) {
      const file = path.basename(mStreamerReady[1]);
      const base = path.join(ROOT, 'output', 'FINAL_STREAMER_CLIPS');
      const fp = path.join(base, file);
      if (!fp.startsWith(base) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
        return json(res, 404, { error: 'finished streamer clip not found' });
      }
      return sendFile(req, res, fp, true);
    }

    // Streamer output video / download
    const mStreamerVideo = p.match(/^\/(video|download)\/streamer\/([^/]+)\/([^/]+)$/);
    if (mStreamerVideo) {
      const clipId = safe(mStreamerVideo[2]);
      const file = path.basename(mStreamerVideo[3]);
      const base = path.join(ROOT, 'output', 'streamer_clips', clipId);
      const fp = path.join(base, file);
      if (!fp.startsWith(base) || !fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
        return json(res, 404, { error: 'streamer video not found' });
      }
      return sendFile(req, res, fp, mStreamerVideo[1] === 'download');
    }

    if (p === '/api/sessions') return json(res, 200, listSessions());
    // GET /api/sessions/:session/clip/:clipDir — detail 1 klip (ringan, tanpa scan semua sesi)
    const mClip = p.match(/^\/api\/sessions\/([^/]+)\/clip\/([^/]+)$/);
    if (mClip) {
      const sessId = safe(mClip[1]), clipId = safe(mClip[2]);
      const sd = path.join(SESSIONS, sessId);
      if (!sd.startsWith(SESSIONS) || !fs.existsSync(sd)) return json(res, 404, { error: 'session not found' });
      try {
        const sdata = JSON.parse(fs.readFileSync(path.join(sd, 'session_data.json'), 'utf8'));
        const allClips = listClips(sd, sdata.highlights);
        const clip = allClips.find(c => c.dir === clipId);
        if (!clip) return json(res, 404, { error: 'clip not found' });
        return json(res, 200, {
          session: {
            id: sessId,
            url: sdata.url || null,
            title: (sdata.video_info && sdata.video_info.title) || sessId,
            channel: (sdata.video_info && sdata.video_info.channel) || '',
          },
          clip,
        });
      } catch { return json(res, 500, { error: 'read error' }); }
    }
    // GET/POST /api/sessions/:session/subtitle — ambil & simpan editan subtitle SRT
    const mSub = p.match(/^\/api\/sessions\/([^/]+)\/subtitle$/);
    if (mSub) {
      const dir = path.join(SESSIONS, safe(mSub[1]));
      if (!dir.startsWith(SESSIONS) || !fs.existsSync(dir)) return json(res, 404, { error: 'session not found' });
      let srt = fs.readdirSync(dir).find(f => f.endsWith('.srt'));
      if (req.method === 'GET') {
        if (!srt) return json(res, 404, { error: 'no srt' });
        res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
        return res.end(fs.readFileSync(path.join(dir, srt)));
      }
      if (req.method === 'POST') {
        let body = '';
        req.on('data', c => body += c);
        req.on('end', () => {
          let o = {};
          try { o = JSON.parse(body || '{}'); } catch {}
          if (typeof o.content !== 'string') return json(res, 400, { error: 'content required' });
          if (!srt) srt = 'transcript.srt';
          const target = path.join(dir, srt);
          fs.writeFileSync(target, o.content, 'utf8');
          return json(res, 200, { ok: true });
        });
        return;
      }
    }
    // GET/POST /api/presets — simpan & ambil custom presets
    if (p === '/api/presets') {
      const pFile = path.join(ROOT, 'config', 'custom_presets.json');
      if (req.method === 'GET') {
        try {
          if (!fs.existsSync(pFile)) return json(res, 200, {});
          return json(res, 200, JSON.parse(fs.readFileSync(pFile, 'utf8')));
        } catch { return json(res, 200, {}); }
      }
      if (req.method === 'POST') {
        let body = '';
        req.on('data', c => body += c);
        req.on('end', () => {
          let o = {};
          try { o = JSON.parse(body || '{}'); } catch {}
          if (!o.name || typeof o.name !== 'string' || (!o.cfg && !o.config)) return json(res, 400, { error: 'invalid preset format' });
          const presetCfg = o.cfg || o.config;
          try {
            fs.mkdirSync(path.dirname(pFile), { recursive: true });
            let current = {};
            try { if (fs.existsSync(pFile)) current = JSON.parse(fs.readFileSync(pFile, 'utf8')); } catch {}
            if (o.delete) {
              delete current[o.name];
            } else {
              current[o.name] = { label: o.label || o.name, desc: o.desc || 'Custom preset', cfg: presetCfg, config: presetCfg };
            }
            fs.writeFileSync(pFile, JSON.stringify(current, null, 2), 'utf8');
            return json(res, 200, { ok: true, presets: current });
          } catch (e) { return json(res, 500, { error: String(e) }); }
        });
        return;
      }
    }
    // POST /api/delete/:session/:clipDir — hapus folder klip (trash bila ada, fallback rm)
    const mDel = p.match(/^\/api\/delete\/([^/]+)\/([^/]+)$/);
    if (mDel && req.method === 'POST') {
      const dir = path.join(SESSIONS, safe(mDel[1]), 'clips', safe(mDel[2]));
      if (!dir.startsWith(SESSIONS) || !fs.existsSync(dir)) return json(res, 404, { error: 'not found' });
      invalidateSessions();
            // Cross-platform delete: shell-trash (Win/mac/Linux) bila ada, fallback rm
            try {
              require('shell-trash').trash(dir).then(
                () => json(res, 200, { ok: true, method: 'trash' }),
                () => { fs.rmSync(dir, { recursive: true, force: true }); json(res, 200, { ok: true, method: 'rm' }); }
              );
            } catch { fs.rmSync(dir, { recursive: true, force: true }); json(res, 200, { ok: true, method: 'rm' }); }
            return;
    }
    // POST /api/delete-session/:session — hapus seluruh folder sesi (trash bila ada, fallback rm)
    const mDelS = p.match(/^\/api\/delete-session\/([^/]+)$/);
    if (mDelS && req.method === 'POST') {
      const dir = path.join(SESSIONS, safe(mDelS[1]));
      if (!dir.startsWith(SESSIONS) || !fs.existsSync(dir)) return json(res, 404, { error: 'not found' });
      invalidateSessions();
            // Cross-platform delete: shell-trash (Win/mac/Linux) bila ada, fallback rm
            try {
              require('shell-trash').trash(dir).then(
                () => json(res, 200, { ok: true, method: 'trash' }),
                () => { fs.rmSync(dir, { recursive: true, force: true }); json(res, 200, { ok: true, method: 'rm' }); }
              );
            } catch { fs.rmSync(dir, { recursive: true, force: true }); json(res, 200, { ok: true, method: 'rm' }); }
            return;
    }
    // GET /api/config — konfigurasi aktif (satu sumber dengan bot /config)
    if (p === '/api/config' && req.method === 'GET') {
      try {
        const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json')));
        const mp = cfg.mediapipe_settings || {};
        const ap = cfg.ai_providers || {};
        const fwSize = ((ap.caption_maker || {}).faster_whisper || {}).model_size || 'small';
        let fwInstalled = false;
        try {
          fwInstalled = fs.existsSync(path.join(os.homedir(), '.cache', 'huggingface', 'hub', 'models--Systran--faster-whisper-' + fwSize));
        } catch {}
        return json(res, 200, {
          hook: cfg.hook_enabled !== false,
          captions: cfg.subtitle_enabled !== false,
          watermark: !!(cfg.watermark && cfg.watermark.enabled),
          credit: !!(cfg.credit_watermark && cfg.credit_watermark.enabled),
          num_clips: cfg.num_clips ?? 5,
          resolution: cfg.resolution || '1080p',
          aspect_ratio: cfg.aspect_ratio || '9:16',
          subtitle_style: cfg.subtitle_style || 'pop',
          sync_offset: cfg.subtitle_sync_offset ?? -0.3,
          portrait_mode: cfg.portrait_mode || 'crop',
          face_tracking_mode: cfg.face_tracking_mode || 'opencv',
          smooth_follow: !!mp.smooth_follow,
          pan_speed_limit: mp.pan_speed_limit ?? 1.8,
          center_weight: mp.center_weight ?? 0.15,
          switch_threshold: mp.switch_threshold ?? 0.18,
          min_shot_duration: mp.min_shot_duration ?? 45,
          lip_activity: mp.lip_activity_threshold ?? 0.08,
          speaker_dead_zone: mp.speaker_dead_zone ?? 0.18,
          speaker_switch_confirm: mp.speaker_switch_confirm ?? 4,
          speaker_score_ratio: mp.speaker_score_ratio ?? 1.65,
          speaker_switch_cooldown: mp.speaker_switch_cooldown ?? 0.80,
          gpu: !!(cfg.gpu_acceleration && cfg.gpu_acceleration.enabled),
          hf_model: (ap.highlight_finder || {}).model || 'AUTO',
          server_url: (ap.highlight_finder || {}).base_url || '',
          fw_model: fwSize,
          fw_installed: fwInstalled,
          wm: cfg.watermark || {},
          cw: cfg.credit_watermark || {},
          hook_style: cfg.hook_style || {},
          core_model: cfg.model || 'gpt-4.1',
          tts_model: (cfg.ai_providers&&cfg.ai_providers.hook_maker&&cfg.ai_providers.hook_maker.model) || cfg.tts_model || 'tts-1',
          temperature: cfg.temperature ?? 1.0,
          subtitle_language: cfg.subtitle_language || 'ru-orig',
          subtitle_settings: cfg.subtitle_settings || {},
          hf_system_message: ((ap.highlight_finder || {}).system_message) || '',
          hf_api_key: (ap.highlight_finder || {}).api_key || cfg.api_key || process.env.HF_API_KEY || process.env.OPENAI_API_KEY || '',
          hf_api_key_set: !!((ap.highlight_finder || {}).api_key || cfg.api_key || process.env.HF_API_KEY || process.env.OPENAI_API_KEY),
          // Pro video editing features
          pro_settings: cfg.pro_settings || {},
          face_detector_model: 'mediapipe',
          font_preset: cfg.font_preset || 'DEFAULT',
          auto_broll: cfg.auto_broll || {},
          pexels_api_key: (cfg.pexels_api_key || ''),
          thumbnail: cfg.thumbnail || {},
        });
      } catch { return json(res, 500, { error: 'Не удалось прочитать config.json' }); }
    }
    // POST /api/config — simpan perubahan parameter (merge; key lain tidak disentuh)
    if (p === '/api/config' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const fp = path.join(ROOT, 'config.json');
        let cfg;
        try { cfg = JSON.parse(fs.readFileSync(fp, 'utf8')); } catch { return json(res, 500, { error: 'Не удалось прочитать config.json' }); }
        const isNum = v => typeof v === 'number' && isFinite(v);
        if ('hook' in o) cfg.hook_enabled = !!o.hook;
        if ('captions' in o) cfg.subtitle_enabled = !!o.captions;
        if ('watermark' in o) (cfg.watermark = cfg.watermark || {}).enabled = !!o.watermark;
        if ('credit' in o) (cfg.credit_watermark = cfg.credit_watermark || {}).enabled = !!o.credit;
        if ('gpu' in o) (cfg.gpu_acceleration = cfg.gpu_acceleration || {}).enabled = !!o.gpu;
        if (isNum(o.num_clips)) cfg.num_clips = Math.max(1, Math.round(o.num_clips));
        if (typeof o.resolution === 'string' && o.resolution) cfg.resolution = o.resolution;
        if (typeof o.aspect_ratio === 'string' && o.aspect_ratio) cfg.aspect_ratio = o.aspect_ratio;
        if (typeof o.subtitle_style === 'string' && o.subtitle_style) {
          cfg.subtitle_style = o.subtitle_style === 'karaoke' ? 'karaoke' : 'pop';
        }
        if (isNum(o.sync_offset)) cfg.subtitle_sync_offset = o.sync_offset;
        if (o.subtitle_settings && typeof o.subtitle_settings === 'object') {
          cfg.subtitle_settings = Object.assign({}, cfg.subtitle_settings || {});
          const ss = o.subtitle_settings;
          if (isNum(ss.font_size)) cfg.subtitle_settings.font_size = Math.max(28, Math.min(90, Math.round(ss.font_size)));
          if (isNum(ss.position_y_pct)) cfg.subtitle_settings.position_y_pct = Math.max(0.45, Math.min(0.90, ss.position_y_pct));
          if (isNum(ss.safe_margin)) cfg.subtitle_settings.safe_margin = Math.max(30, Math.min(180, Math.round(ss.safe_margin)));
          if (isNum(ss.max_words)) cfg.subtitle_settings.max_words = Math.max(1, Math.min(6, Math.round(ss.max_words)));
          if (isNum(ss.max_chars)) cfg.subtitle_settings.max_chars = Math.max(10, Math.min(40, Math.round(ss.max_chars)));
          if (isNum(ss.outline)) cfg.subtitle_settings.outline = Math.max(0, Math.min(8, Math.round(ss.outline)));
          if (isNum(ss.shadow)) cfg.subtitle_settings.shadow = Math.max(0, Math.min(6, Math.round(ss.shadow)));
          if (isNum(ss.lead_seconds)) cfg.subtitle_settings.lead_seconds = Math.max(0, Math.min(0.60, ss.lead_seconds));
          for (const k of ['text_color', 'highlight_color']) {
            if (typeof ss[k] === 'string' && /^#[0-9a-fA-F]{6}$/.test(ss[k])) cfg.subtitle_settings[k] = ss[k];
          }
          if (typeof ss.font_name === 'string' && ss.font_name.trim()) cfg.subtitle_settings.font_name = ss.font_name.trim().slice(0, 80);
        }
        if (typeof o.portrait_mode === 'string' && o.portrait_mode) cfg.portrait_mode = o.portrait_mode;
        if (typeof o.face_tracking_mode === 'string' && o.face_tracking_mode) cfg.face_tracking_mode = o.face_tracking_mode;
        cfg.mediapipe_settings = cfg.mediapipe_settings || {};
        if ('smooth_follow' in o) cfg.mediapipe_settings.smooth_follow = !!o.smooth_follow;
        for (const k of ['pan_speed_limit', 'center_weight', 'switch_threshold']) if (isNum(o[k])) cfg.mediapipe_settings[k] = o[k];
        if (isNum(o.min_shot_duration)) cfg.mediapipe_settings.min_shot_duration = Math.max(1, Math.round(o.min_shot_duration));
        if (isNum(o.lip_activity)) cfg.mediapipe_settings.lip_activity_threshold = o.lip_activity;
        if (isNum(o.speaker_dead_zone)) cfg.mediapipe_settings.speaker_dead_zone = Math.max(0.05, Math.min(0.30, o.speaker_dead_zone));
        if (isNum(o.speaker_switch_confirm)) cfg.mediapipe_settings.speaker_switch_confirm = Math.max(2, Math.min(8, Math.round(o.speaker_switch_confirm)));
        if (isNum(o.speaker_score_ratio)) cfg.mediapipe_settings.speaker_score_ratio = Math.max(1.1, Math.min(3.0, o.speaker_score_ratio));
        if (isNum(o.speaker_switch_cooldown)) cfg.mediapipe_settings.speaker_switch_cooldown = Math.max(0.2, Math.min(2.0, o.speaker_switch_cooldown));
        // Pro video editing features
        cfg.pro_settings = cfg.pro_settings || {};
        if ('stabilize' in o) cfg.pro_settings.stabilize = !!o.stabilize;
        if (typeof o.color_grade === 'string') cfg.pro_settings.color_grade = o.color_grade;
        if (isNum(o.motion_blur)) cfg.pro_settings.motion_blur = Math.max(0, Math.min(10, o.motion_blur));
        if (isNum(o.vignette)) cfg.pro_settings.vignette = Math.max(0, Math.min(1, o.vignette));
        if (isNum(o.speed_ramp_start)) cfg.pro_settings.speed_ramp_start = Math.max(0, o.speed_ramp_start);
        if (isNum(o.speed_ramp_end)) cfg.pro_settings.speed_ramp_end = Math.max(0, o.speed_ramp_end);
        if (isNum(o.speed_factor)) cfg.pro_settings.speed_factor = Math.max(0.1, Math.min(2, o.speed_factor));
        if (isNum(o.ducking_level_db)) cfg.pro_settings.ducking_level_db = Math.max(-30, Math.min(0, o.ducking_level_db));
        cfg.face_detector_model = 'mediapipe';
        delete cfg.yolo_size;
        if (typeof o.font_preset === 'string' && o.font_preset.trim()) cfg.font_preset = o.font_preset.trim();
        if (typeof o.wm === 'object' && o.wm) {
          if (typeof o.wm.position === 'string') cfg.watermark.position = o.wm.position;
          if (typeof o.wm.text === 'string') cfg.watermark.text = o.wm.text;
          if (isNum(o.wm.padding)) cfg.watermark.padding = o.wm.padding;
        }
        if (o.thumbnail && typeof o.thumbnail === 'object') {
          cfg.thumbnail = Object.assign({}, cfg.thumbnail, o.thumbnail);
          if ('enabled' in o.thumbnail) cfg.thumbnail.enabled = !!o.thumbnail.enabled;
        }
        // Normalisasi input UI (boolean/string sederhana) ke bentuk object dict yang dipakai engine
        cfg.auto_broll = cfg.auto_broll || {};
        if (typeof o.auto_broll === 'boolean') cfg.auto_broll.enabled = o.auto_broll;
        if (typeof o.auto_broll === 'string') cfg.auto_broll.enabled = o.auto_broll !== 'none' && o.auto_broll !== 'false' && o.auto_broll !== '';
        if (typeof o.pexels_api_key === 'string') {
          const pk = o.pexels_api_key.trim();
          if (pk) cfg.pexels_api_key = pk; else delete cfg.pexels_api_key;
        }
        cfg.thumbnail = cfg.thumbnail || {};
        if (typeof o.thumbnail === 'boolean') cfg.thumbnail.enabled = o.thumbnail;
        cfg.font_preset = cfg.font_preset || 'default';
        if (typeof o.font_preset === 'string' && o.font_preset.trim()) cfg.font_preset = o.font_preset.trim();
        if (o.metadata_settings && typeof o.metadata_settings === 'object') {
          cfg.metadata_settings = Object.assign({}, cfg.metadata_settings, o.metadata_settings);
        }
        if (o.facebook_uploader && typeof o.facebook_uploader === 'object') {
          cfg.facebook_uploader = Object.assign({}, cfg.facebook_uploader, o.facebook_uploader);
          // jangan simpan field kosong (biar loader pakai env fallback)
          for (const k of ['page_id', 'access_token', 'graph_version']) if (cfg.facebook_uploader[k] === '') delete cfg.facebook_uploader[k];
        }
        cfg.ai_providers = cfg.ai_providers || {};
        cfg.ai_providers.highlight_finder = cfg.ai_providers.highlight_finder || {};
        if (typeof o.hf_model === 'string' && o.hf_model.trim()) cfg.ai_providers.highlight_finder.model = o.hf_model.trim();
        if (typeof o.server_url === 'string' && o.server_url.trim()) cfg.ai_providers.highlight_finder.base_url = o.server_url.trim();
        const fwVal = (o.fw_model || o.faster_whisper_model || '').trim();
        if (fwVal) {
          cfg.ai_providers.caption_maker = cfg.ai_providers.caption_maker || {};
          cfg.ai_providers.caption_maker.faster_whisper = Object.assign({}, cfg.ai_providers.caption_maker.faster_whisper, { model_size: fwVal });
        }
        if (o.wm && typeof o.wm === 'object') {
          cfg.watermark = cfg.watermark || {};
          if ('enabled' in o.wm) cfg.watermark.enabled = !!o.wm.enabled;
          for (const k of ['position_x', 'position_y', 'opacity', 'scale']) if (isNum(o.wm[k])) cfg.watermark[k] = o.wm[k];
        }
        if (o.cw && typeof o.cw === 'object') {
          cfg.credit_watermark = cfg.credit_watermark || {};
          if ('enabled' in o.cw) cfg.credit_watermark.enabled = !!o.cw.enabled;
          for (const k of ['position_x', 'position_y', 'size', 'opacity']) if (isNum(o.cw[k])) cfg.credit_watermark[k] = o.cw[k];
        }
        if (o.hook_style && typeof o.hook_style === 'object') {
          cfg.hook_style = Object.assign({}, cfg.hook_style);
          if (typeof o.hook_style.box_mode === 'string') cfg.hook_style.box_mode = o.hook_style.box_mode;
          if (isNum(o.hook_style.bg_opacity)) cfg.hook_style.bg_opacity = Math.max(0, Math.min(100, Math.round(o.hook_style.bg_opacity)));
          for (const k of ['font_size', 'corner_radius', 'position_x', 'position_y', 'duration']) if (isNum(o.hook_style[k])) cfg.hook_style[k] = o.hook_style[k];
          for (const k of ['font_color', 'bg_color']) if (typeof o.hook_style[k] === 'string' && /^#[0-9a-fA-F]{6}$/.test(o.hook_style[k])) cfg.hook_style[k] = o.hook_style[k];
          if ('glitch' in o.hook_style) cfg.hook_style.glitch = !!o.hook_style.glitch;
        }
        if (isNum(o.temperature)) cfg.temperature = Math.min(2, Math.max(0, o.temperature));
        if (typeof o.core_model === 'string' && o.core_model.trim()) cfg.model = o.core_model.trim();
        if (typeof o.tts_model === 'string' && o.tts_model.trim()) {
          const v=o.tts_model.trim();
          cfg.tts_model = v;
          // sync ke hook_maker juga biar proses clip pakai model terbaru
          cfg.ai_providers = cfg.ai_providers||{};
          cfg.ai_providers.hook_maker = cfg.ai_providers.hook_maker||{};
          cfg.ai_providers.hook_maker.model = v;
        }
        if (typeof o.subtitle_language === 'string' && o.subtitle_language.trim()) cfg.subtitle_language = o.subtitle_language.trim();
        cfg.ai_providers.highlight_finder = cfg.ai_providers.highlight_finder || {};
        if (typeof o.hf_system_message === 'string' && o.hf_system_message.trim()) cfg.ai_providers.highlight_finder.system_message = o.hf_system_message;
        if (typeof o.hf_api_key === 'string' && o.hf_api_key.trim()) cfg.ai_providers.highlight_finder.api_key = o.hf_api_key.trim();
        try {
          const tmp = fp + '.tmp';
          fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2));
          fs.renameSync(tmp, fp);
          json(res, 200, { ok: true });
        } catch (e) { json(res, 500, { error: String(e) }); }
      });
      return;
    }
    // POST /api/test-connection — cek reachable + valid API key (list models, OpenAI-compatible)
const TC_SRC = `import os, json
from openai import OpenAI
u=os.environ.get('TC_URL','').strip()
k=os.environ.get('TC_KEY','').strip()
try:
    c=OpenAI(api_key=k or 'x', base_url=u or None)
    m=c.models.list()
    ids=[getattr(x,'id',str(x)) for x in m.data if getattr(x,'id',str(x))]
    print(json.dumps({'ok':True,'count':len(ids),'sample':ids,'models':ids}))
except Exception as e:
    print(json.dumps({'ok':False,'error':str(e)[:300]}))`;
    // proxy TTS models via 9Router cookie auth (POST /api/auth/login {password} -> GET /api/providers)
    if (p === '/api/tts/9router' && req.method === 'POST') {
      let body=''; req.on('data',c=>body+=c); req.on('end',()=>{
        let o={}; try{o=JSON.parse(body||'{}')}catch{}
        const pwd=String(o.password||'123456').trim();
        const serverUrl=String(o.server_url||'').trim().replace(/\/v1\/?$/,'').replace(/\/$/,'') || 'http://localhost:20128';
        const http = require('http'); const https=require('https');
        const loginUrl=new URL('/api/auth/login', serverUrl+'/');
        const postData=JSON.stringify({password: pwd});
        const mod = loginUrl.protocol==='https:'?https:http;
        const reqLogin=mod.request({hostname: loginUrl.hostname, port: loginUrl.port||(loginUrl.protocol==='https:'?443:80), path: loginUrl.pathname, method:'POST', headers:{'Content-Type':'application/json','Content-Length': Buffer.byteLength(postData)}}, rLogin=>{
          let d=''; rLogin.on('data',c=>d+=c); rLogin.on('end',()=>{
            const cookies=(rLogin.headers['set-cookie']||[]).join('; ');
            if(rLogin.statusCode!==200) return json(res,200,{ok:false, error:'Login gagal: '+d.slice(0,200)});
            const provUrl=new URL('/api/providers', serverUrl+'/');
            const mod2 = provUrl.protocol==='https:'?https:http;
            const req2=mod2.request({hostname: provUrl.hostname, port: provUrl.port||(provUrl.protocol==='https:'?443:80), path: provUrl.pathname, method:'GET', headers:{'Cookie': cookies, 'Accept':'application/json'}}, r2=>{
              let dd=''; r2.on('data',c=>dd+=c); r2.on('end',()=>{
                try{
                  const j=JSON.parse(dd);
                  // extract TTS models dari connections keys modelLock_*tts*
                  // dashboard: Edge TTS, Google TTS, Local Device selalu Ready; OpenRouter/NVIDIA/ElevenLabs = Connected
                  const dashboardReady = ['edge-tts','google-tts','local-device','elevenlabs','openai','openrouter','nvidia','gemini','antigravity'];
                  const activeProviders = new Set([...(j.connections||[]).filter(c=>c.testStatus==='active').map(c=>c.provider), ...dashboardReady]);
                  const ids=[];
                  const conns = j.connections ? (Array.isArray(j.connections) ? j.connections : [j.connections]) : [];
                  conns.forEach(c=>{
                    if(!activeProviders.has(c.provider)) return;
                    Object.keys(c).forEach(k=>{
                      if(!k.startsWith('modelLock_')) return;
                      const raw=k.slice(10); // setelah modelLock_
                      // format: provider/model/voice atau model/voice
                      const full = raw.includes('/') ? (raw.startsWith(c.provider+'/')? raw : c.provider+'/'+raw) : raw;
                      if(/tts/i.test(full)) ids.push(full);
                    });
                  });
                  // fallback: cari di all keys jika masih kosong
                  if(!ids.length && j.connections && typeof j.connections==='object' && !Array.isArray(j.connections)){
                    Object.keys(j.connections).forEach(k=>{
                      const m=k.match(/^modelLock_(.+?)\//);
                      if(m && /tts/i.test(m[1])) ids.push(m[1]);
                    });
                  }
                  // tambah model TTS statis untuk provider Ready yang tidak ada di modelLock
                  const staticTts = [];
                  if(activeProviders.has('edge-tts')) staticTts.push('edge-tts/id-ID-GadisNeural','edge-tts/id-ID-ArdiNeural','edge-tts/en-US-AriaNeural','edge-tts/en-US-GuyNeural');
                  if(activeProviders.has('google-tts')) staticTts.push('google-tts/id','google-tts/en');
                  if(activeProviders.has('local-device')) staticTts.push('local-device/tts-1');
                  if(activeProviders.has('elevenlabs') || activeProviders.has('elevenlabs')) staticTts.push('elevenlabs/eleven_multilingual_v2','elevenlabs/eleven_flash_v2_5');
                  const all=[...ids, ...staticTts];
                  const uniq=[...new Set(all)];
                  if(uniq.length) return json(res,200,{ok:true, count:uniq.length, sample:uniq, activeProviders:[...activeProviders]});
                }catch(e){ return json(res,200,{ok:false, error:'Parse error:'+String(e)}); }
                return json(res,200,{ok:false, error:'Tidak ada TTS model ditemukan. Providers aktif:'+[...activeProviders].join(',')});
              });
            });
            req2.on('error',e=> json(res,200,{ok:false, error:String(e)})); req2.end();
          });
        });
        reqLogin.on('error',e=> json(res,200,{ok:false, error:String(e)})); reqLogin.write(postData); reqLogin.end();
      });
      return;
    }
    // POST /api/tts/test {server_url, api_key, model} -> test audio/speech
    if (p === '/api/tts/test' && req.method === 'POST') {
      let body=''; req.on('data',c=>body+=c); req.on('end',()=>{
        let o={}; try{o=JSON.parse(body||'{}')}catch{}
        const serverUrl=String(o.server_url||'http://localhost:20128').trim().replace(/\/$/,'');
        let apiKey=String(o.api_key||o.hf_api_key||'').trim();
        // TTS Edge butuh key eleven/sk-624..., fb-shared tidak bisa -> fallback ke hook_maker key di config
        if(!apiKey || apiKey==='fb-shared-040826'){
          try{ const cfg=JSON.parse(require('fs').readFileSync(require('path').join(__dirname,'..','config.json'),'utf8')); apiKey=(cfg.ai_providers&&cfg.ai_providers.hook_maker&&cfg.ai_providers.hook_maker.api_key)||process.env.OPENAI_API_KEY || ''; }catch{ apiKey=process.env.OPENAI_API_KEY || ''; }
        }
        const model=String(o.model||'gemini/gemini-2.5-flash-preview-tts/Erinome').trim();
        const input=String(o.input||'Hello, this is a text to speech test.').slice(0,500);
        const language=String(o.language||'Indonesian').trim();
        const payload=JSON.stringify({model, input, language});
        const u=new URL('/v1/audio/speech', serverUrl+'/');
        const mod=u.protocol==='https:'?require('https'):require('http');
        const req2=mod.request({hostname:u.hostname, port:u.port||(u.protocol==='https:'?443:80), path:u.pathname, method:'POST', headers:{'Content-Type':'application/json','Authorization':`Bearer ${apiKey}`,'Content-Length': Buffer.byteLength(payload)}}, r2=>{
          let chunks=[]; r2.on('data',c=>chunks.push(c)); r2.on('end',()=>{
            const buf=Buffer.concat(chunks);
            const ct=r2.headers['content-type']||'';
            if(r2.statusCode===200 && ct.includes('audio')) return json(res,200,{ok:true, bytes:buf.length, content_type:ct});
            return json(res,200,{ok:false, error: buf.toString('utf8').slice(0,400), status:r2.statusCode});
          });
        });
        req2.on('error',e=> json(res,200,{ok:false, error:String(e)})); req2.write(payload); req2.end();
      });
      return;
    }
    // GET /api/tts/preview?model=... -> proxy audio mp3 untuk preview di browser
    if (p.startsWith('/api/tts/preview')) {
      const model = u.searchParams.get('model') || 'edge-tts/id-ID-GadisNeural';
      const apiKey = (()=>{ try{ return JSON.parse(require('fs').readFileSync(require('path').join(ROOT,'config.json'),'utf8')).ai_providers.hook_maker.api_key; }catch{ return process.env.OPENAI_API_KEY || ''; } })();
      const serverUrl = (()=>{ try{ return JSON.parse(require('fs').readFileSync(require('path').join(ROOT,'config.json'),'utf8')).ai_providers.hook_maker.base_url || 'http://localhost:20128/v1'; }catch{ return 'http://localhost:20128/v1'; } })().replace(/\/$/,'');
      const input=(new URL(req.url,'http://x').searchParams.get('input')||'Hello, this is a text to speech test.').slice(0,500);
      const language=new URL(req.url,'http://x').searchParams.get('language')||'Indonesian';
      const payload=JSON.stringify({model, input, language});
      const uu=new URL('/v1/audio/speech', serverUrl+'/');
      const mod=uu.protocol==='https:'?require('https'):require('http');
      const req2=mod.request({hostname:uu.hostname, port:uu.port||(uu.protocol==='https:'?443:80), path:uu.pathname, method:'POST', headers:{'Content-Type':'application/json','Authorization':`Bearer ${apiKey}`,'Content-Length': Buffer.byteLength(payload)}}, r2=>{
        if(r2.statusCode===200 && (r2.headers['content-type']||'').includes('audio')){
          res.writeHead(200, {'Content-Type': r2.headers['content-type']});
          r2.pipe(res);
        } else {
          let b=''; r2.on('data',c=>b+=c); r2.on('end',()=> json(res, r2.statusCode, {error: b.slice(0,300)}));
        }
      });
      req2.on('error',e=> json(res,500,{error:String(e)})); req2.write(payload); req2.end();
      return;
    }
    if ((p === '/api/test-connection' || p === '/api/test-llm') && req.method === 'POST') {
  let body = '';
  req.on('data', c => body += c);
  req.on('end', () => {
    let o = {};
    try { o = JSON.parse(body || '{}'); } catch {}
    // Fallback ke config tersimpan kalau field kosong (supaya tidak 401 setelah reload)
    let savedUrl = '', savedKey = '';
    try {
      const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
      const hf = cfg.ai_providers && cfg.ai_providers.highlight_finder;
      if (hf) { savedUrl = hf.base_url || ''; savedKey = hf.api_key || ''; }
    } catch {}
    const env = { ...process.env, TC_URL: String(o.server_url || savedUrl || '').trim(), TC_KEY: String(o.api_key || o.hf_api_key || savedKey || '') };
    execFile(PY, ['-c', TC_SRC], { env }, (err, stdout, stderr) => {
      const out = (stdout || '').toString().trim().split('\n').pop();
      try { return json(res, 200, JSON.parse(out)); } catch { return json(res, 200, { ok: false, error: (stderr || stdout || '').toString().slice(-300) }); }
    });
  });
  return;
}
// GET /api/whisper/models — cek semua faster-whisper model (installed/ size)
    if (p === '/api/whisper/models') {
      const sizes = ['tiny','base','small','medium','large-v3'];
      const PYCHK = `from pathlib import Path;import sys;sys.path.insert(0,r'${ROOT.replace(/\\/g,'\\\\')}');from utils.dependency_manager import check_dependency;import json;app=Path(r'${ROOT.replace(/\\/g,'\\\\')}');print(json.dumps({s: check_dependency(f'faster_whisper_model_'+s, app) for s in ['tiny','base','small','medium','large-v3']}))`;
      execFile(PY, ['-c', PYCHK], (err, stdout) => {
        let map={}; try{ map=JSON.parse(stdout.trim().split('\n').pop()); }catch{}
        const out=sizes.map(s=>{
          const dir=path.join(ROOT,'faster_whisper_models',s);
          let bytes=0; try{ bytes=fs.statSync(path.join(dir,'model.bin')).size; }catch{}
          return { size:s, installed:!!map[s], bytes, mb: bytes?(bytes/1048576).toFixed(1)+' MB':'' };
        });
        json(res, 200, out);
      });
      return;
    }
    // POST /api/whisper/download {size} — download model async
    if (p === '/api/whisper/download' && req.method === 'POST') {
      let body=''; req.on('data',c=>body+=c); req.on('end',()=>{
        let o={}; try{o=JSON.parse(body||'{}')}catch{}
        const size=String(o.size||'').trim();
        if(!['tiny','base','small','medium','large-v3'].includes(size)) return json(res,400,{error:'invalid size'});
        const logPath=path.join(ROOT,'output',`whisper_download_${size}.log`);
        const out=fs.createWriteStream(logPath,{flags:'a'});
        fs.appendFileSync(logPath,`\n===== download ${size} ${new Date().toISOString()} =====\n`);
        const child=spawn(PY, ['-c', `from pathlib import Path;from utils.dependency_manager import setup_faster_whisper_model;import sys;ok=setup_faster_whisper_model(Path(r'${ROOT.replace(/\\/g,'\\\\')}'), '${size}');print('DONE:'+str(ok));sys.exit(0 if ok else 1)`], {env:{...process.env, PYTHONIOENCODING:'utf-8'}});
        child.stdout.pipe(out); child.stderr.pipe(out);
        child.on('close',code=>{ out.end(); });
        json(res,200,{ok:true, started:true, log: logPath});
      });
      return;
    }
    // GET /api/binaries — status dependensi
    if (p === '/api/binaries') {
          // Cross-platform binary probe: bundled first (with .exe on Windows), then PATH.
          const findBin = (name, rel) => {
            const probe = isWin ? [rel + '.exe', rel] : [rel];
            for (const p of probe) if (fs.existsSync(p)) return { ok: true, detail: p + ' (bundled)' };
            for (const dir of (process.env.PATH || '').split(path.delimiter)) {
              for (const p of probe) {
                const full = path.join(dir, path.basename(p));
                if (fs.existsSync(full)) return { ok: true, detail: full + ' (PATH)' };
              }
            }
            return { ok: false, detail: 'tidak terdeteksi' };
          };
          const bin = [
            { name: 'ffmpeg', ...findBin('ffmpeg', path.join(ROOT, 'ffmpeg', 'ffmpeg')) },
            { name: 'deno', ...findBin('deno', path.join(ROOT, 'bin', 'deno')) },
          ];
      // ponytail: versi yt-dlp dicek tiap request (~300ms); cache kalau jadi bottleneck
      execFile(PY, ['-c', 'import yt_dlp;print(yt_dlp.version.__version__)'], (err, stdout) => {
        bin.push({ name: 'yt-dlp', ok: !err, detail: err ? 'tidak terdeteksi' : 'v' + stdout.trim() + ' (module)' });
        json(res, 200, bin);
      });
      return;
    }
    // POST /api/render/:session/:clipDir — re-render klip dgn config aktif (async + log)
    const mRen = p.match(/^\/api\/render\/([^/]+)\/([^/]+)$/);
    if (mRen && req.method === 'POST') {
      const sessDir = path.join(SESSIONS, safe(mRen[1]));
      const clipDir = path.join(sessDir, 'clips', safe(mRen[2]));
      if (!clipDir.startsWith(SESSIONS) || !fs.existsSync(clipDir)) return json(res, 404, { error: 'not found' });
      if (!fs.existsSync(path.join(clipDir, 'landscape.mp4'))) return json(res, 400, { error: 'landscape.mp4 tidak ada — sumber render hilang' });
      const key = `${mRen[1]}/${mRen[2]}`;
      const prev = RENDER_JOBS.get(key);
      if (prev && !prev.proc.killed && prev.code === undefined) return json(res, 409, { error: 'render untuk klip ini masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let opt = {};
        try { opt = JSON.parse(body || '{}'); } catch {}
        const env = { ...process.env, RENDER_OPTS: JSON.stringify(opt) };
        const logPath = path.join(clipDir, 'render.log');
        fs.appendFileSync(logPath, `\n===== render start ${new Date().toISOString()} opts=${JSON.stringify(opt)} =====\n`);
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(PY, [path.join(__dirname, 'render_clip.py'), sessDir, clipDir], { env });
        child.stdout.pipe(out);
        child.stderr.pipe(out);
        const job = { proc: child, code: undefined, startedAt: Date.now() };
        RENDER_JOBS.set(key, job);
        child.on('close', code => {
          job.code = code;
          job.finishedAt = Date.now();
          invalidateSessions();
          out.end();
        });
        json(res, 200, { ok: true, started: true });
      });
      return;
    }
    // GET /api/render/status/:session/:clipDir — status + tail log
    const mRst = p.match(/^\/api\/render\/status\/([^/]+)\/([^/]+)$/);
    if (mRst) {
      const clipDir = path.join(SESSIONS, safe(mRst[1]), 'clips', safe(mRst[2]));
      if (!clipDir.startsWith(SESSIONS)) return json(res, 403, { error: 'forbidden' });
      const key = `${mRst[1]}/${mRst[2]}`;
      const job = RENDER_JOBS.get(key);
      const logPath = path.join(clipDir, 'render.log');
      let log = '';
      try {
        const stat = fs.existsSync(logPath) ? fs.statSync(logPath).size : 0;
        if (stat > 0) {
          const fd = fs.openSync(logPath, 'r');
          const buf = Buffer.alloc(Math.min(stat, 12000));
          fs.readSync(fd, buf, 0, buf.length, Math.max(0, stat - buf.length));
          fs.closeSync(fd);
          log = buf.toString('utf8');
        }
      } catch {}
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log,
        progress: parseOverall(log),
      });
    }
    // POST /api/streamer/banner-video — raw video upload (MP4/MOV/WEBM/M4V), reused in every clip.
    if (p === '/api/streamer/banner-video' && req.method === 'POST') {
      const rawName = String(req.headers['x-filename'] || 'banner.mp4');
      let decodedName = rawName;
      try { decodedName = decodeURIComponent(rawName); } catch {}
      const ext = path.extname(decodedName).toLowerCase();
      const allowed = new Set(['.mp4', '.m4v', '.mov', '.webm']);
      if (!allowed.has(ext)) return json(res, 400, { error: 'Нужен видеофайл MP4, MOV, WEBM или M4V.' });

      const maxBytes = 250 * 1024 * 1024;
      const declared = parseInt(req.headers['content-length'] || '0');
      if (declared > maxBytes) return json(res, 413, { error: 'Видео рекламы больше 250 МБ.' });

      const chunks = [];
      let size = 0, tooLarge = false;
      req.on('data', chunk => {
        if (tooLarge) return;
        size += chunk.length;
        if (size > maxBytes) { tooLarge = true; return; }
        chunks.push(chunk);
      });
      req.on('end', () => {
        if (tooLarge) return json(res, 413, { error: 'Видео рекламы больше 250 МБ.' });
        const buf = Buffer.concat(chunks);
        if (!buf.length) return json(res, 400, { error: 'Пустой видеофайл.' });

        const dir = path.join(ROOT, 'output', 'streamer_assets');
        fs.mkdirSync(dir, { recursive: true });
        const name = 'banner_video_' + Date.now() + '_' + crypto.randomBytes(4).toString('hex') + ext;
        fs.writeFileSync(path.join(dir, name), buf);
        return json(res, 200, {
          ok: true,
          file: name,
          url: '/streamer-asset/' + encodeURIComponent(name),
          size_bytes: buf.length,
          original_name: path.basename(decodedName)
        });
      });
      return;
    }

    // POST /api/streamer/banner — save one PNG/JPG/WEBP banner for reuse in every rendered clip.
    if (p === '/api/streamer/banner' && req.method === 'POST') {
      let body = '';
      let tooLarge = false;
      req.on('data', chunk => {
        if (tooLarge) return;
        body += chunk;
        if (body.length > 16 * 1024 * 1024) tooLarge = true;
      });
      req.on('end', () => {
        if (tooLarge) return json(res, 413, { error: 'Баннер слишком большой. Максимум около 10 МБ.' });
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const dataUrl = String(o.data_url || '');
        const match = dataUrl.match(/^data:image\/(png|jpe?g|webp);base64,([A-Za-z0-9+/=\r\n]+)$/i);
        if (!match) return json(res, 400, { error: 'Нужен PNG, JPG или WEBP.' });

        let ext = match[1].toLowerCase();
        if (ext === 'jpeg') ext = 'jpg';
        let buf;
        try { buf = Buffer.from(match[2].replace(/\s/g, ''), 'base64'); }
        catch { return json(res, 400, { error: 'Не удалось прочитать изображение.' }); }
        if (!buf.length || buf.length > 10 * 1024 * 1024) {
          return json(res, 413, { error: 'Баннер должен быть не больше 10 МБ.' });
        }

        const dir = path.join(ROOT, 'output', 'streamer_assets');
        fs.mkdirSync(dir, { recursive: true });
        const name = 'banner_' + Date.now() + '_' + crypto.randomBytes(4).toString('hex') + '.' + ext;
        fs.writeFileSync(path.join(dir, name), buf);
        return json(res, 200, {
          ok: true,
          file: name,
          url: '/streamer-asset/' + encodeURIComponent(name),
          size_bytes: buf.length
        });
      });
      return;
    }

    // POST /api/streamer/preview — download a tiny range and extract one frame.
    if (p === '/api/streamer/preview' && req.method === 'POST') {
      if (STREAMER_PREVIEW_JOB && STREAMER_PREVIEW_JOB.code === undefined) {
        return json(res, 409, { error: 'Превью уже загружается' });
      }
      let body = '';
      req.on('data', chunk => body += chunk);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const url = String(o.url || '').trim();
        const timestamp = String(o.timestamp || '00:00:10').trim();
        if (!/^https?:\/\//.test(url)) return json(res, 400, { error: 'Неверная ссылка' });

        const stamp = Date.now();
        const logPath = path.join(ROOT, 'output', 'streamer_preview_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', '.streamer_preview_' + stamp + '.json');
        const out = fs.createWriteStream(logPath, { flags: 'a' });

        const child = spawn(
          PY,
          [path.join(__dirname, 'streamer_preview.py'), url, timestamp, resultFile],
          { env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }
        );
        child.stdout.pipe(out);
        child.stderr.pipe(out);

        STREAMER_PREVIEW_JOB = {
          proc: child,
          code: undefined,
          startedAt: Date.now(),
          logPath,
          resultFile,
          url,
          timestamp
        };
        child.on('close', code => {
          STREAMER_PREVIEW_JOB.code = code;
          STREAMER_PREVIEW_JOB.finishedAt = Date.now();
          out.end();
        });
        return json(res, 200, { ok: true, started: true });
      });
      return;
    }

    if (p === '/api/streamer/preview/status' && req.method === 'GET') {
      const job = STREAMER_PREVIEW_JOB;
      let result = null;
      try {
        if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
          result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8'));
          if (result && result.ok && result.image_name) {
            result.image_url = '/streamer-preview/' + encodeURIComponent(result.image_name);
          }
        }
      } catch {}
      const log = job && job.logPath ? tailFile(job.logPath) : '';
      // Python import/startup errors may occur before it writes result JSON.
      // Always provide a helpful error instead of an unexplained "Ошибка".
      if (job && job.code !== undefined && (!result || !result.ok)) {
        const tail = log.trim().split(/\r?\n/).filter(Boolean).slice(-8).join(' | ')
          .replace(/https?:\/\/\S+/g, '[URL]')
          .replace(/sk-[A-Za-z0-9_-]+/g, '[TOKEN]');
        if (!result) {
          result = { ok: false, error: 'Не удалось получить кадр (код ' + job.code + '). ' +
            (tail.slice(-1000) || 'Python не создал файл результата. Проверьте серверный журнал.') };
        }
      }
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        log,
        progress: parseOverall(log),
        result
      });
    }

    // POST /api/streamer/highlight-preview — lightweight playable video for an AI-found moment.
    if (p === '/api/streamer/highlight-preview' && req.method === 'POST') {
      if (STREAMER_HIGHLIGHT_PREVIEW_JOB && STREAMER_HIGHLIGHT_PREVIEW_JOB.code === undefined) {
        return json(res, 409, { error: 'Предпросмотр другого момента уже готовится' });
      }

      let body = '';
      req.on('data', chunk => body += chunk);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}

        const url = String(o.url || '').trim();
        const startTime = String(o.start_time || '').trim();
        const endTime = String(o.end_time || '').trim();
        if (!/^https?:\/\//.test(url)) return json(res, 400, { error: 'Неверная ссылка' });
        if (!startTime || !endTime) return json(res, 400, { error: 'Нет таймкодов предпросмотра' });

        const stamp = Date.now();
        const id = crypto.randomBytes(6).toString('hex');
        const logPath = path.join(ROOT, 'output', 'streamer_highlight_preview_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', '.streamer_highlight_preview_' + stamp + '.json');
        const jobFile = path.join(ROOT, 'output', '.streamer_highlight_preview_job_' + stamp + '.json');

        fs.writeFileSync(jobFile, JSON.stringify({
          id,
          url,
          start_time: startTime,
          end_time: endTime
        }, null, 2), 'utf8');

        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(
          PY,
          [path.join(__dirname, 'streamer_highlight_preview.py'), jobFile, resultFile],
          { env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }
        );
        child.stdout.pipe(out);
        child.stderr.pipe(out);

        STREAMER_HIGHLIGHT_PREVIEW_JOB = {
          proc: child,
          code: undefined,
          startedAt: Date.now(),
          logPath,
          resultFile,
          jobFile,
          id
        };
        child.on('close', code => {
          STREAMER_HIGHLIGHT_PREVIEW_JOB.code = code;
          STREAMER_HIGHLIGHT_PREVIEW_JOB.finishedAt = Date.now();
          out.end();
          try { fs.unlinkSync(jobFile); } catch {}
        });

        return json(res, 200, { ok: true, started: true, id });
      });
      return;
    }

    if (p === '/api/streamer/highlight-preview/status' && req.method === 'GET') {
      const job = STREAMER_HIGHLIGHT_PREVIEW_JOB;
      let result = null;
      try {
        if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
          result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8'));
          if (result && result.ok && result.file) {
            result.video_url = '/streamer-highlight-preview/' + encodeURIComponent(result.file);
          }
        }
      } catch {}
      const log = job && job.logPath ? tailFile(job.logPath, 16000) : '';
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log,
        progress: parseOverall(log),
        result
      });
    }

    // Local browser-download bridge (HDrezka Grabber -> Film Studio).
    // Strictly loopback-only because the rest of this server has auth disabled.
    if (p === '/api/film/downloads' && req.method === 'GET') {
      if (!isLocalRequest(req)) {
        return json(res, 403, { error: 'Импорт загрузок доступен только на этом компьютере.' });
      }
      return json(res, 200, { ok: true, ...filmDownloads.listDownloads() });
    }

    if (p === '/api/film/import-download' && req.method === 'POST') {
      if (!isLocalRequest(req)) {
        return json(res, 403, { error: 'Импорт загрузок доступен только на этом компьютере.' });
      }
      // Prevent cross-origin websites from triggering a local file import.
      const origin = String(req.headers.origin || '');
      if (origin) {
        let sameOrigin = false;
        try {
          const parsed = new URL(origin);
          sameOrigin = parsed.host === req.headers.host &&
            (parsed.protocol === 'http:' || parsed.protocol === 'https:');
        } catch {}
        if (!sameOrigin) return json(res, 403, { error: 'Запрос с другого сайта запрещён.' });
      }
      let raw = '';
      req.on('data', chunk => {
        raw += chunk;
        if (raw.length > 4096) req.destroy();
      });
      req.on('end', () => {
        let payload;
        try { payload = JSON.parse(raw || '{}'); }
        catch { return json(res, 400, { error: 'Некорректный запрос.' }); }
        try {
          const result = filmDownloads.importDownload(
            String(payload.id || ''),
            path.join(ROOT, 'output', 'film_inputs')
          );
          return json(res, 200, result);
        } catch (err) {
          return json(res, 422, { error: String(err.message || err).slice(0, 260) });
        }
      });
      return;
    }

    // Film Studio OpenAI key status: never return credentials or test with a billable call.
    // Only local browser access is supported because the server has auth disabled.
    // Optional neural Real-ESRGAN restoration installer.
    // The user must explicitly click Install; no surprise downloads.
    if (p === '/api/film/detail/status' && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Local only.' });
      execFile(PY, [path.join(__dirname, 'film_ai_detail.py')], {
        timeout: 12000, maxBuffer: 2048,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
      }, (err, stdout) => {
        if (err) return json(res, 500, { installed: false, error: 'Cannot check AI restoration tools.' });
        try {
          const data = JSON.parse(String(stdout || '').trim());
          return json(res, 200, {
            installed: !!data.installed, engine: 'Real-ESRGAN NCNN Vulkan',
            max_clip_seconds: 30,
            installing: FILM_DETAIL_INSTALLING,
          });
        } catch {
          return json(res, 500, { installed: false, error: 'Invalid restoration status.' });
        }
      });
      return;
    }

    if (p === '/api/film/detail/install' && req.method === 'POST') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Local only.' });
      const origin = String(req.headers.origin || '');
      if (origin) {
        let safe = false;
        try { const u = new URL(origin); safe = u.host === req.headers.host &&
          ['http:', 'https:'].includes(u.protocol); } catch {}
        if (!safe) return json(res, 403, { error: 'Bad origin.' });
      }
      if (!isWin) return json(res, 422, { error: 'Installer supports Windows only.' });
      if (FILM_DETAIL_INSTALLING) return json(res, 409, { error: 'Installation already running.' });
      if (FILM_RENDER_JOB && FILM_RENDER_JOB.code === undefined)
        return json(res, 409, { error: 'Stop the render before installing neural models.' });
      FILM_DETAIL_INSTALLING = true;
      const script = path.join(ROOT, 'scripts', 'install-ai-detail-restore.ps1');
      execFile('powershell.exe', [
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-File', script,
      ], {
        cwd: ROOT, timeout: 300000, maxBuffer: 8192, windowsHide: true
      }, (err) => {
        FILM_DETAIL_INSTALLING = false;
        if (err) return json(res, 500, {
          ok: false, error: 'Real-ESRGAN installer failed. Check internet access or run scripts/install-ai-detail-restore.ps1 manually.'
        });
        return json(res, 200, { ok: true, installed: true,
          message: 'Real-ESRGAN NCNN Vulkan installed. Try a 5-second scene.' });
      });
      return;
    }

    if (p === '/api/film/caption-font' && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res,403,{error:'Local only.'});
      const name=u.searchParams.get('name')||'', weight=u.searchParams.get('weight')||'400';
      if (!/^[A-Za-z0-9 ]{1,60}$/.test(name)||!['400','700'].includes(weight))
        return json(res,400,{error:'Invalid font.'});
      execFile(PY,[path.join(__dirname,'film_fonts.py'),name,weight],{
        timeout:90000,maxBuffer:8192,windowsHide:true,
        env:{...process.env,PYTHONIOENCODING:'utf-8'}
      },(err,stdout,stderr)=>{
        if(err){
          const detail=String(stderr||'');
          const reason=/fontTools|fonttools/i.test(detail)?'Не установлен fonttools.':/HTTP Error 404/i.test(detail)?'Файл шрифта не найден у поставщика.':/целостность|целостности/i.test(detail)?'Проверка целостности шрифта не прошла.':/алфавита/i.test(detail)?'Нет полного русского алфавита.':/лицензию/i.test(detail)?'Не удалось проверить лицензию.':/timed out|timeout|urlopen|SSL/i.test(detail)?'Ошибка подключения к поставщику шрифта.':'Не удалось подготовить файл шрифта.';
          return json(res,422,{error:reason});
        }
        try{
          const font=path.resolve(String(stdout||'').trim());
          const root=path.resolve(ROOT,'output','film_fonts')+path.sep;
          if(!font.startsWith(root)||path.extname(font)!=='.ttf')throw Error('Invalid font path.');
          const data=fs.readFileSync(font);
          if(data.length>8*1024*1024)throw Error('Font too large.');
          res.writeHead(200,{'Content-Type':'font/ttf','Content-Length':data.length,'Cache-Control':'private, max-age=86400'});
          res.end(data);
        }catch(e){return json(res,422,{error:'Шрифт недоступен.'});}
      });
      return;
    }

    if (p === '/api/film/openai/status' && req.method === 'GET') {
      if (!isLocalRequest(req)) {
        return json(res, 403, { error: 'Available only on this computer.' });
      }
      execFile(PY, [path.join(__dirname, 'film_openai.py')], {
        timeout: 15000, maxBuffer: 4096,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
      }, (err, stdout) => {
        if (err) return json(res, 500, {
          configured: false,
          error: 'Cannot determine OpenAI key status; check Python environment.'
        });
        try {
          const info = JSON.parse(String(stdout || '').trim());
          // Allowlist only safe fields; never return a token or configuration.
          return json(res, 200, {
            configured: !!info.configured,
            source: String(info.source || '').slice(0, 80),
            model: 'whisper-1',
            retirement_date: '2027-02-26'
          });
        } catch {
          return json(res, 500, { configured: false, error: 'Invalid provider status.' });
        }
      });
      return;
    }

    // Explicit, local-only paid vision color analysis. No API key in browser.
    if (p === '/api/film/pro-color' && req.method === 'POST') {
      if (!isLocalRequest(req)) return json(res,403,{error:'Только локальный доступ.'});
      const origin=String(req.headers.origin||'');
      if(origin){
        try{const parsed=new URL(origin);if(parsed.host!==req.headers.host||!['http:','https:'].includes(parsed.protocol))throw Error();}
        catch{return json(res,403,{error:'Запрос с другого сайта запрещён.'});}
      }
      if(FILM_PRO_COLOR_BUSY)return json(res,409,{error:'Автоцвет уже выполняется.'});
      let raw='';
      req.on('data',chunk=>{raw+=chunk;if(raw.length>4096)req.destroy();});
      req.on('end',()=>{
        let opts;try{opts=JSON.parse(raw);}catch{return json(res,400,{error:'Неверный JSON.'});}
        if(!opts||typeof opts!=='object'||!(/^[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)$/.test(String(opts.input_id||'')))||
          !Number.isFinite(opts.start)||!Number.isFinite(opts.end)||opts.start<0||opts.end<=opts.start||opts.end-opts.start>300||
          !['natural','vivid','cinema','dark'].includes(opts.look))return json(res,400,{error:'Некорректные параметры автоцвета.'});
        if(FILM_PRO_COLOR_BUSY)return json(res,409,{error:'Автоцвет уже выполняется.'});
        FILM_PRO_COLOR_BUSY=true;
        execFile(PY,[path.join(__dirname,'film_pro_color.py'),opts.input_id,String(opts.start),String(opts.end),opts.look],
          {timeout:180000,maxBuffer:16384,env:{...process.env,PYTHONIOENCODING:'utf-8'}},(err,stdout)=>{
          FILM_PRO_COLOR_BUSY=false;
          if(err)return json(res,422,{error:'Не удалось выполнить автоцвет. Проверь Python, FFmpeg и OpenAI.'});
          try{const result=JSON.parse(String(stdout).trim().split(/\r?\n/).pop());return json(res,result.ok?200:422,result);}
          catch{return json(res,422,{error:'Некорректный ответ автоцвета.'});}
        });
      });
      return;
    }

    // Film & Series Studio: catalog lookup is metadata-only; the provider might
    // refuse requests, in which case users can still upload their own MP4/MKV.
    if (p === '/api/film/catalog' && req.method === 'POST') {
      let raw = '';
      req.on('data', chunk => {
        raw += chunk;
        if (raw.length > 8192) req.destroy();
      });
      req.on('end', () => {
        let payload;
        try { payload = JSON.parse(raw || '{}'); }
        catch { return json(res, 400, { error: 'Некорректный запрос.' }); }
        const url = String(payload.url || '').trim();
        let parsed;
        try { parsed = new URL(url); }
        catch { return json(res, 400, { error: 'Нужна ссылка на страницу HDrezka.' }); }
        if (parsed.protocol !== 'https:' ||
            !['hdrezka.rest', 'www.hdrezka.rest'].includes(parsed.hostname)) {
          return json(res, 400, { error: 'Поддерживаются ссылки на hdrezka.rest по HTTPS.' });
        }
        execFile(PY, [path.join(__dirname, 'film_catalog_api.py'), url], {
          timeout: 45000, maxBuffer: 2 * 1024 * 1024,
          env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
        }, (error, stdout, stderr) => {
          let result;
          try { result = JSON.parse(String(stdout || '').trim().split(/\r?\n/).pop()); }
          catch { result = { ok: false, error: 'Не удалось прочитать каталог.' }; }
          const safeError = String(result.error || (error && error.message) || '').slice(0, 450);
          json(res, error || !result.ok ? 422 : 200,
               error || !result.ok ? { ok: false, error: safeError } : result);
        });
      });
      return;
    }

    // Stream large user-provided files straight to disk; never keep them in RAM.
    if (p === '/api/film/upload' && req.method === 'POST') {
      const MAX = 8 * 1024 * 1024 * 1024;
      const raw = String(req.headers['x-filename'] || 'source.mp4');
      let name = raw;
      try { name = decodeURIComponent(raw); } catch {}
      const ext = path.extname(path.basename(name)).toLowerCase();
      if (!['.mp4', '.mkv', '.webm', '.mov', '.m4v'].includes(ext)) {
        return json(res, 400, { error: 'Допустимы MP4, MKV, MOV и WEBM.' });
      }
      const contentLength = Number(req.headers['content-length'] || 0);
      if (contentLength > MAX) return json(res, 413, { error: 'Максимум 8 ГБ.' });
      const base = path.join(ROOT, 'output', 'film_inputs');
      fs.mkdirSync(base, { recursive: true });
      const id = crypto.randomBytes(12).toString('hex') + ext;
      const destination = path.join(base, id);
      const temp = destination + '.part';
      const output = fs.createWriteStream(temp, { flags: 'wx' });
      let length = 0, failed = false;
      const cleanup = () => {
        try { output.destroy(); } catch {}
        try { fs.unlinkSync(temp); } catch {}
      };
      req.on('data', chunk => {
        length += chunk.length;
        if (length > MAX && !failed) {
          failed = true;
          cleanup();
          if (!res.writableEnded) json(res, 413, { error: 'Файл больше 8 ГБ.' });
          req.destroy();
        }
      });
      req.on('aborted', cleanup);
      output.on('error', err => {
        failed = true;
        cleanup();
        if (!res.writableEnded) json(res, 500, { error: 'Ошибка сохранения файла: ' + err.message });
      });
      output.on('finish', () => {
        if (failed) return;
        if (length < 1024) {
          cleanup();
          return json(res, 400, { error: 'Загруженный файл слишком мал.' });
        }
        try {
          fs.renameSync(temp, destination);
          return json(res, 200, { ok: true, input_id: id, bytes: length, filename: name });
        } catch (err) {
          cleanup();
          return json(res, 500, { error: 'Не удалось завершить загрузку.' });
        }
      });
      req.pipe(output);
      return;
    }

    // Real local 1-frame preview: source crop, face position and color.
    // GPU inference runs only when the user explicitly clicks Test AI on 1 frame.
    if (p === '/api/film/source-info' && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res,403,{error:'Только локальный доступ.'});
      const id=u.searchParams.get('id')||'';
      if(!/^[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)$/.test(id))return json(res,400,{error:'Неверный исходник.'});
      const file=path.join(ROOT,'output','film_inputs',id);
      if(!fs.existsSync(file)||!fs.statSync(file).isFile())return json(res,404,{error:'Исходник не найден. Импортируй видео заново.'});
      const binary=path.join(path.dirname(FFMPEG),isWin?'ffprobe.exe':'ffprobe');
      execFile(binary,['-v','error','-select_streams','v:0','-show_entries','stream=width,height:format=duration','-of','json',file],
        {timeout:30000,maxBuffer:65536,windowsHide:true},(err,stdout)=>{
          if(err)return json(res,422,{error:'Не удалось определить длительность исходника.'});
          try{
            const info=JSON.parse(stdout),duration=Number(info.format?.duration);
            if(!Number.isFinite(duration)||duration<=0||!info.streams?.length)throw Error('invalid metadata');
            return json(res,200,{ok:true,duration,width:info.streams[0].width,height:info.streams[0].height});
          }catch{return json(res,422,{error:'Видео не содержит читаемой дорожки или длительности.'});}
        });
      return;
    }
    if (p === '/api/film/preview' && req.method === 'POST') {
      if (!isLocalRequest(req)) {
        return json(res, 403, { error: 'Предпросмотр доступен только на этом компьютере.' });
      }
      const origin = String(req.headers.origin || '');
      if (origin) {
        let ok = false;
        try { const u = new URL(origin);
          ok = u.host === req.headers.host && ['http:', 'https:'].includes(u.protocol);
        } catch {}
        if (!ok) return json(res, 403, { error: 'Запрос с другого сайта запрещён.' });
      }
      if (FILM_PREVIEW_BUSY) return json(res, 409, { error: 'Уже создаётся миниатюра.' });
      let raw = '';
      req.on('data', chunk => {
        raw += chunk;
        if (raw.length > 8192) req.destroy();
      });
      req.on('end', () => {
        let opts;
        try { opts = JSON.parse(raw || '{}'); }
        catch { return json(res, 400, { error: 'Неверный JSON.' }); }
        if (!/^[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)$/.test(String(opts.input_id || ''))) {
          return json(res, 400, { error: 'Сначала импортируй видео для предпросмотра.' });
        }
        const id = crypto.randomBytes(12).toString('hex');
        const directory = path.join(ROOT, 'output', 'film_previews');
        fs.mkdirSync(directory, { recursive: true });
        const jobFile = path.join(directory, id + '.json');
        const outputFile = path.join(directory, id + '.jpg');
        FILM_PREVIEW_BUSY = true;
        fs.writeFileSync(jobFile, JSON.stringify(opts), 'utf8');
        execFile(PY, opts.rank_layout === true ? [path.join(__dirname, 'film_rank.py'), jobFile, outputFile, 'preview'] : [path.join(__dirname, 'film_preview.py'), jobFile, outputFile], {
          timeout: opts.ai_detail_preview === true ? 240000 : 90000,
          maxBuffer: 256 * 1024,
          env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
        }, (err, stdout, stderr) => {
          FILM_PREVIEW_BUSY = false;
          try { fs.unlinkSync(jobFile); } catch {}
          if (err || !fs.existsSync(outputFile)) {
            return json(res, 422, {
              error: String((stderr || err?.message || 'Ошибка создания миниатюры')).slice(-800)
            });
          }
          let details = {};
          try { details = JSON.parse(String(stdout || '').trim().split(/\r?\n/).pop()); } catch {}
          try {
            const bytes = fs.readFileSync(outputFile);
            // Return the native-resolution JPEG inline (up to 8 MB): avoids a second request which could
            // otherwise fail and leave the preview as a blank rectangle.
            if (bytes.length < 500 || bytes.length > 8 * 1024 * 1024 ||
                bytes[0] !== 0xff || bytes[1] !== 0xd8) {
              throw new Error('FFmpeg generated an invalid JPEG preview.');
            }
            return json(res, 200, { ok: true,
              face_detected: !!details.face_detected,
              ai_preview: !!details.ai_preview,
              beauty: {enabled:!!details.beauty?.enabled,faces:Number(details.beauty?.faces)||0,
                retouched_regions:Number(details.beauty?.retouched_regions)||0,changed_pixels:Number(details.beauty?.changed_pixels)||0},
              at: details.at,
              grade_adaptation: String(details.grade_adaptation||'').slice(0,200),
              width: details.width, height: details.height,
              letterbox_top: Number(details.letterbox_top)||0, letterbox_bottom:Number(details.letterbox_bottom)||0,
              image_data: 'data:image/jpeg;base64,' + bytes.toString('base64'),
              before_image_data: (() => {
                const before = path.join(directory, id + '_before.jpg');
                if (!fs.existsSync(before)) return null;
                const original = fs.readFileSync(before);
                if (original.length < 500 || original.length > 8*1024*1024 ||
                    original[0] !== 0xff || original[1] !== 0xd8) return null;
                return 'data:image/jpeg;base64,' + original.toString('base64');
              })(),
              image_url: '/video/film/preview/' + id + '.jpg'
            });
          } catch (error) {
            return json(res, 422, { error: 'Миниатюра повреждена: ' + error.message });
          }
        });
      });
      return;
    }

    const previewFile = p.match(/^\/video\/film\/preview\/([a-f0-9]{24})\.jpg$/);
    if (previewFile && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Forbidden.' });
      const fp = path.join(ROOT, 'output', 'film_previews', previewFile[1] + '.jpg');
      if (!fs.existsSync(fp)) return json(res, 404, { error: 'Preview missing.' });
      res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'no-store' });
      fs.createReadStream(fp).pipe(res);
      return;
    }

    // Film Studio AI highlights: explicit user action; audio is sent to OpenAI
    // only after the user clicks Analyze. Separate from the normal clip render.
    if (p === '/api/film/plans' && req.method === 'GET') {
      if(!isLocalRequest(req))return json(res,403,{error:'Local only.'});
      const items=filmPlanLibrary(u.searchParams.get('rank')==='1').sort((a,b)=>b.saved_at-a.saved_at);
      if(u.searchParams.has('source')){
        let source;try{source=filmPlanSource(JSON.parse(u.searchParams.get('source')))}catch{}
        if(!source)return json(res,400,{error:'Неверный исходник.'});
        return json(res,200,{ok:true,plan:items.find(x=>JSON.stringify(x.source)===JSON.stringify(source))||null});
      }
      return json(res,200,{ok:true,items:items.filter(x=>x.source.input_id).map(x=>({source:x.source,label:x.label,saved_at:x.saved_at,count:x.result.highlights.length}))});
    }
    if (p === '/api/film/highlights/analyze' && req.method === 'POST') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Анализ доступен только на этом компьютере.' });
      const origin = String(req.headers.origin || '');
      if (origin) {
        let same = false;
        try {
          const target = new URL(origin);
          same = target.host === req.headers.host && ['http:', 'https:'].includes(target.protocol);
        } catch {}
        if (!same) return json(res, 403, { error: 'Запрос с другого сайта запрещён.' });
      }
      if (FILM_HIGHLIGHTS_JOB && FILM_HIGHLIGHTS_JOB.code === undefined)
        return json(res, 409, { error: 'Поиск моментов уже идёт.' });
      let raw = '';
      req.on('data', chunk => {
        raw += chunk;
        if (raw.length > 8192) req.destroy();
      });
      req.on('end', () => {
        let payload;
        try { payload = JSON.parse(raw || '{}'); }
        catch { return json(res, 400, { error: 'Неверный запрос.' }); }
        if (!payload || typeof payload !== 'object' || Array.isArray(payload))
          return json(res, 400, { error: 'Некорректные параметры.' });
        if (!payload.input_id && !payload.url)
          return json(res, 400, { error: 'Импортируй серию или выбери эпизод.' });
        const count = Number(payload.count);
        const minDuration = Number(payload.min_duration);
        const maxDuration = Number(payload.max_duration);
        if (!Number.isInteger(count) || count < (payload.rank_layout===true?1:2) || count > (payload.rank_layout===true?10:12) ||
            !Number.isInteger(minDuration) || minDuration < (payload.rank_layout===true?4:8) || minDuration > 90 ||
            !Number.isInteger(maxDuration) || maxDuration < minDuration || maxDuration > 120) {
          return json(res, 400, { error: 'Выбери 2–12 моментов длительностью 8–120 секунд.' });
        }
        const id = crypto.randomBytes(6).toString('hex');
        const stamp = Date.now();
        const logPath = path.join(ROOT, 'output', 'film_highlights_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', (payload.rank_layout===true?'.rank_highlights_':'.film_highlights_') + stamp + '.json');
        const jobFile = path.join(ROOT, 'output', '.film_highlights_job_' + stamp + '.json');
        // Never copy OPENAI_API_KEY into this job file.
        const analysisPayload={
          input_id: String(payload.input_id || ''),
          url: String(payload.url || ''),
          season: String(payload.season || ''),
          episode: String(payload.episode || ''),
          voice: String(payload.voice || ''),
          count, min_duration: minDuration, max_duration: maxDuration,
          cache_only: payload.cache_only !== false,
          story_mode: ['legacy','series','complete','story','full'].includes(payload.story_mode)?payload.story_mode:'legacy',
          story_ending: ['complete','natural','intrigue'].includes(payload.story_ending)?payload.story_ending:'complete',
          story_topic:String(payload.story_topic||'').slice(0,160),
          scene_cuts:payload.scene_cuts===true,
          language: ['ru','en','auto'].includes(payload.language) ? payload.language : 'ru',
          source_label:String(payload.source_label||'').slice(0,200),
        };
        if(payload.rank_layout===true){
          analysisPayload.rank_layout=true;
          analysisPayload.story_mode='complete';analysisPayload.story_ending='complete';
          analysisPayload.rank_total_seconds=[60,90,120,180].includes(Number(payload.rank_total_seconds))?Number(payload.rank_total_seconds):90;
          analysisPayload.rank_require_mats=payload.rank_require_mats!==false;
          analysisPayload.rank_fill_local=payload.rank_fill_local!==false;
        }
        fs.writeFileSync(jobFile,JSON.stringify(analysisPayload),'utf8');
        const log = fs.createWriteStream(logPath, { flags: 'a' });
        const proc = spawn(PY, [path.join(__dirname, analysisPayload.rank_layout===true?'film_rank_highlights.py':'film_highlights.py'), jobFile, resultFile], {
          env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        });
        proc.stdout.pipe(log);
        proc.stderr.pipe(log);
        const job = {
          id, proc, code: undefined, logPath, resultFile, jobFile,
          startedAt: Date.now(), cancelled: false,
        };
        FILM_HIGHLIGHTS_JOB = job;
        proc.on('error', err => {
          job.code = -1;
          fs.appendFileSync(logPath, '\n[analysis] Не удалось запустить Python-процесс.\n');
        });
        proc.on('close', code => {
          job.code = code;
          job.finishedAt = Date.now();
          if(code===0&&!job.cancelled){
            try{saveFilmPlan(analysisPayload,readPlanFile(resultFile));}
            catch(err){console.warn('[film plans] '+err.message);}
          }
          log.end();
          try { fs.unlinkSync(jobFile); } catch {}
        });
        return json(res, 200, { ok: true, id, started: true });
      });
      return;
    }

    if (p === '/api/film/highlights/status' && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Local only.' });
      const job = FILM_HIGHLIGHTS_JOB;
      let result = null;
      if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
        try { result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8')); } catch {}
      }
      const log = job ? tailFile(job.logPath, 18000) : '';
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        cancelled: !!(job && job.cancelled),
        progress: parseOverall(log),
        log,
        result: job && job.cancelled
          ? { ok: false, error: 'Поиск моментов остановлен.' }
          : (result || (job && job.code !== undefined
            ? { ok: false, error: 'Анализ завершился с ошибкой. Смотри журнал.' }
            : null))
      });
    }

    if (p === '/api/film/highlights/cancel' && req.method === 'POST') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Local only.' });
      const origin = String(req.headers.origin || '');
      if (origin) {
        let same = false;
        try { const u = new URL(origin); same = u.host === req.headers.host; } catch {}
        if (!same) return json(res, 403, { error: 'Bad origin.' });
      }
      const job = FILM_HIGHLIGHTS_JOB;
      if (!job || job.code !== undefined) return json(res, 409, { error: 'Нет активного анализа.' });
      const stopped = stopFilmProcessTree(job);
      return json(res, stopped ? 200 : 500, {
        ok: stopped, message: 'Поиск моментов остановлен.'
      });
    }

    // Stream the already imported local episode with browser byte-range support
    // to preview chosen timestamps. Strict filename allowlist, local origin only.
    const filmSource = p.match(/^\/video\/film\/source\/([a-f0-9]{24}\.(?:mp4|mkv|mov|webm|m4v))$/);
    if (filmSource && req.method === 'GET') {
      if (!isLocalRequest(req)) return json(res, 403, { error: 'Local only.' });
      const fp = path.join(ROOT, 'output', 'film_inputs', filmSource[1]);
      if (!fs.existsSync(fp) || !fs.statSync(fp).isFile())
        return json(res, 404, { error: 'Файл серии не найден.' });
      // Browser HTML5 playback varies by input codec/container.
      return sendFile(req, res, fp, false);
    }

    if (p === '/api/film/render' && req.method === 'POST') {
      if (FILM_RENDER_JOB && FILM_RENDER_JOB.code === undefined) {
        return json(res, 409, { error: 'Рендер фильма уже выполняется.' });
      }
      let raw = '';
      req.on('data', chunk => { raw += chunk; if (raw.length > 65536) req.destroy(); });
      req.on('end', () => {
        let payload;
        try { payload = JSON.parse(raw || '{}'); }
        catch { return json(res, 400, { error: 'Неверный JSON.' }); }
        if (!payload.input_id && !payload.url) {
          return json(res, 400, { error: 'Сначала выбери фильм или загрузи файл.' });
        }
        const start = Number(payload.start), end = Number(payload.end);
        if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || end-start > 300) {
          return json(res, 400, { error: 'Укажи начало и конец клипа длительностью до 5 минут.' });
        }
        const id = crypto.randomBytes(6).toString('hex');
        const stamp = Date.now();
        const logPath = path.join(ROOT, 'output', 'film_render_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', '.film_result_' + stamp + '.json');
        const jobFile = path.join(ROOT, 'output', '.film_job_' + stamp + '.json');
        fs.writeFileSync(jobFile, JSON.stringify({ ...payload, id }), 'utf8');
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const proc = spawn(PY, [path.join(__dirname, payload.rank_layout === true ? 'film_rank.py' : 'film_render.py'), jobFile, resultFile], {
          env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
        });
        proc.stdout.pipe(out, { end: false }); proc.stderr.pipe(out, { end: false });
        const job = { proc, code: undefined, startedAt: Date.now(), startedMono: process.hrtime.bigint(), logPath, resultFile, id };
        FILM_RENDER_JOB = job;
        attachFilmTelemetry(job);
        proc.on('error', err => {
          job.elapsedMs = filmRenderElapsedMs(job);
          job.finishedAt = Date.now();
          job.code = -1;
          out.write('\n' + err.message + '\n');
        });
        proc.on('close', code => {
          job.elapsedMs = filmRenderElapsedMs(job);
          job.finishedAt = job.finishedAt || Date.now();
          if (job.code === undefined) job.code = code;
          if (job.cancelled) {
            out.write('\n[film] Job cancelled; render process tree terminated.\n');
          }
          out.end('\n[film] Elapsed render time: ' + (job.elapsedMs / 1000).toFixed(3) + ' s\n');
          try { fs.unlinkSync(jobFile); } catch {}
        });
        return json(res, 200, { ok: true, started: true, id });
      });
      return;
    }

    if (p === '/api/film/render/cancel' && req.method === 'POST') {
      if (!isLocalRequest(req)) {
        return json(res, 403, { error: 'Cancel is local-only.' });
      }
      // Do not accept forged requests from another browser origin.
      const origin = String(req.headers.origin || '');
      if (origin) {
        let allowed = false;
        try { const parsed = new URL(origin); allowed = parsed.host === req.headers.host &&
          ['http:', 'https:'].includes(parsed.protocol); } catch {}
        if (!allowed) return json(res, 403, { error: 'Bad origin.' });
      }
      const job = FILM_RENDER_JOB;
      if (!job || job.code !== undefined) return json(res, 409, { error: 'Нет активного рендера.' });
      const stopped = stopFilmProcessTree(job);
      return json(res, stopped ? 200 : 500, {
        ok: stopped, cancelled: stopped, message: 'Рендер остановлен, включая Video2X и FFmpeg.'
      });
    }

    if (p === '/api/film/render/status' && req.method === 'GET') {
      const job = FILM_RENDER_JOB;
      let result = null;
      try {
        if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
          result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8'));
          if (result && result.ok) {
            result.video_url = '/video/film/' + encodeURIComponent(result.id) + '/final.mp4';
            result.download_url = '/download/film/' + encodeURIComponent(result.id) + '/final.mp4';
            if(result.export_name && path.basename(result.export_name)===result.export_name){
              const folder=result.rank_layout===true?'/rank-exports/':'/film-exports/';
              result.video_url=folder+'video/'+encodeURIComponent(result.export_name);
              result.download_url=folder+'download/'+encodeURIComponent(result.export_name);
            }
          }
        }
      } catch {}
      const log = job ? tailFile(job.logPath, 28000) : '';
      const preparedPath = job && path.join(ROOT, 'output', 'film_clips', job.id, 'film_prepared.mp4');
      const preparedReady = preparedPath && fs.existsSync(preparedPath)
        && fs.statSync(preparedPath).size > 100000
        && /Запускаю Video2X|Video2X: AI|Video2X: RIFE|AI Detail Restore|Клип готов/.test(log);
      return json(res, 200, {
        prepared_url: preparedReady ? '/video/film/' + job.id + '/film_prepared.mp4' : null,
        id: job ? job.id : null,
        elapsed_ms: filmRenderElapsedMs(job),
        telemetry: job?.telemetry || null,
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        progress: parseOverall(log),
        log,
        result: job && job.cancelled
          ? { ok: false, error: 'Рендер остановлен пользователем.' }
          : (result || (job && job.code !== undefined
            ? { ok: false, error: 'Рендер не завершён. Посмотри журнал ниже.' } : null))
      });
    }

    const filmOutput = p.match(/^\/(video|download)\/film\/([a-f0-9]{12})\/(final|film_prepared)\.mp4$/);
    if (filmOutput && req.method === 'GET') {
      const filename = filmOutput[3] + '.mp4';
      const fp = path.join(ROOT, 'output', 'film_clips', filmOutput[2], filename);
      if (!fs.existsSync(fp) || !fs.statSync(fp).isFile()) {
        return json(res, 404, { error: 'Клип не найден.' });
      }
      const part = u.searchParams.get('part') || '';
      const numbered = /^\d{1,4}$/.test(part) && Number(part)>0 ? 'part_'+part.padStart(3,'0')+'.mp4' : undefined;
      return sendFile(req, res, fp, filmOutput[1] === 'download', numbered);
    }

    // POST /api/streamer/analyze — optionally download/analyze only a selected VOD range.
    if (p === '/api/streamer/analyze' && req.method === 'POST') {
      if (STREAMER_ANALYZE_JOB && STREAMER_ANALYZE_JOB.code === undefined) {
        return json(res, 409, { error: 'AI уже анализирует ролик' });
      }

      let body = '';
      req.on('data', chunk => body += chunk);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}

        const url = String(o.url || '').trim();
        if (!/^https?:\/\//.test(url)) return json(res, 400, { error: 'Неверная ссылка' });

        const minDuration = Math.max(10, Math.min(180, parseInt(o.min_duration) || 25));
        const maxDuration = Math.max(minDuration, Math.min(240, parseInt(o.max_duration) || 55));
        const numClips = Math.max(1, Math.min(30, parseInt(o.num_clips) || 5));
        const sourceStart = String(o.source_start || '00:00:00').trim();
        const sourceEnd = String(o.source_end || '').trim();

        const id = crypto.randomBytes(6).toString('hex');
        const stamp = Date.now();
        const logPath = path.join(ROOT, 'output', 'streamer_analyze_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', '.streamer_analyze_' + stamp + '.json');
        const jobFile = path.join(ROOT, 'output', '.streamer_analyze_job_' + stamp + '.json');
        fs.writeFileSync(jobFile, JSON.stringify({
          id,
          url,
          min_duration: minDuration,
          max_duration: maxDuration,
          num_clips: numClips,
          source_start: sourceStart,
          source_end: sourceEnd
        }, null, 2), 'utf8');

        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(
          PY,
          [path.join(__dirname, 'streamer_analyze.py'), jobFile, resultFile],
          { env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }
        );
        child.stdout.pipe(out);
        child.stderr.pipe(out);

        STREAMER_ANALYZE_JOB = {
          proc: child,
          code: undefined,
          startedAt: Date.now(),
          logPath,
          resultFile,
          jobFile,
          id,
          url
        };
        child.on('close', code => {
          STREAMER_ANALYZE_JOB.code = code;
          STREAMER_ANALYZE_JOB.finishedAt = Date.now();
          out.end();
          try { fs.unlinkSync(jobFile); } catch {}
        });

        return json(res, 200, { ok: true, started: true, id });
      });
      return;
    }

    if (p === '/api/streamer/analyze/status' && req.method === 'GET') {
      const job = STREAMER_ANALYZE_JOB;
      let result = null;
      try {
        if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
          result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8'));
        }
      } catch {}
      const log = job && job.logPath ? tailFile(job.logPath, 30000) : '';
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log,
        progress: parseOverall(log),
        result
      });
    }

    // POST /api/streamer/render — render selected webcam box + gameplay.
    if (p === '/api/streamer/render' && req.method === 'POST') {
      if (STREAMER_RENDER_JOB && STREAMER_RENDER_JOB.code === undefined) {
        return json(res, 409, { error: 'Streamer Clip уже рендерится' });
      }

      let body = '';
      req.on('data', chunk => body += chunk);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}

        const url = String(o.url || '').trim();
        const rawMode = String(o.layout_mode || 'stream').trim().toLowerCase();
        const layoutMode = ['irl', 'irl_blur', 'irl_vertical'].includes(rawMode) ? 'irl' : 'stream';
        let rect = o.webcam_rect;
        if (!/^https?:\/\//.test(url)) return json(res, 400, { error: 'Неверная ссылка' });
        const validRect = rect && ['x','y','w','h'].every(k => Number.isFinite(Number(rect[k])));
        if (layoutMode === 'stream' && !validRect) {
          return json(res, 400, { error: 'Сначала выдели веб-камеру рамкой' });
        }
        if (!validRect) rect = { x: 0, y: 0, w: 1, h: 1 };

        const id = crypto.randomBytes(6).toString('hex');
        const stamp = Date.now();
        const logPath = path.join(ROOT, 'output', 'streamer_render_' + stamp + '.log');
        const resultFile = path.join(ROOT, 'output', '.streamer_render_' + stamp + '.json');
        const jobFile = path.join(ROOT, 'output', '.streamer_job_' + stamp + '.json');

        const payload = {
          ...o,
          id,
          url,
          layout_mode: layoutMode,
          webcam_rect: {
            x: Number(rect.x), y: Number(rect.y),
            w: Number(rect.w), h: Number(rect.h)
          }
        };
        fs.writeFileSync(jobFile, JSON.stringify(payload, null, 2), 'utf8');

        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(
          PY,
          [path.join(__dirname, 'streamer_render.py'), jobFile, resultFile],
          { env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }
        );
        child.stdout.pipe(out);
        child.stderr.pipe(out);

        STREAMER_RENDER_JOB = {
          proc: child,
          code: undefined,
          startedAt: Date.now(),
          logPath,
          resultFile,
          jobFile,
          id
        };
        child.on('close', code => {
          STREAMER_RENDER_JOB.code = code;
          STREAMER_RENDER_JOB.finishedAt = Date.now();
          out.end();
          try { fs.unlinkSync(jobFile); } catch {}
        });
        return json(res, 200, { ok: true, started: true, id });
      });
      return;
    }

    if (p === '/api/streamer/render/status' && req.method === 'GET') {
      const job = STREAMER_RENDER_JOB;
      let result = null;
      try {
        if (job && job.code !== undefined && fs.existsSync(job.resultFile)) {
          result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8'));
          if (result && result.ok) {
            const id = encodeURIComponent(result.id);
            result.video_url = '/video/streamer/' + id + '/' + encodeURIComponent(result.final_file);
            result.download_url = result.export_file
              ? '/download/streamer-ready/' + encodeURIComponent(result.export_file)
              : '/download/streamer/' + id + '/' + encodeURIComponent(result.final_file);
            result.source_download_url = '/download/streamer/' + id + '/' + encodeURIComponent(result.source_file);
            result.ready_folder = 'output\\FINAL_STREAMER_CLIPS';
          }
        }
      } catch {}
      const log = job && job.logPath ? tailFile(job.logPath, 24000) : '';
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log,
        progress: parseOverall(log),
        result
      });
    }

    // POST /api/create — phase 1: subtitle + AI highlights (seperti bot)
    if (p === '/api/create' && req.method === 'POST') {
      if (CREATE_JOB && CREATE_JOB.code === undefined) return json(res, 409, { error: 'Analisis masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        if (!o.url || !/^https?:\/\//.test(o.url)) return json(res, 400, { error: 'URL tidak valid' });
        // ponytail: log per-run biar debug create hanya run ini (simpan 10 terakhir)
        const logPath = path.join(ROOT, 'output', `create_phase1_${Date.now()}.log`);
        try {
          const olds = fs.readdirSync(path.join(ROOT, 'output')).filter(f => /^create_phase1_\d+\.log$/.test(f)).sort();
          while (olds.length >= 10) fs.unlinkSync(path.join(ROOT, 'output', olds.shift()));
        } catch {}
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const resultFile = path.join(ROOT, 'output', `.phase1_result_${Date.now()}.json`);
        const child = spawn(PY, [path.join(__dirname, 'phase1_create.py'), String(o.url), String(parseInt(o.num_clips) || 0), resultFile], { detached: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
        child.stdout.pipe(out); child.stderr.pipe(out);
        CREATE_JOB = { proc: child, code: undefined, startedAt: Date.now(), resultFile, logPath, url: String(o.url) };
        child.on('close', code => { CREATE_JOB.code = code; CREATE_JOB.finishedAt = Date.now(); out.end(); });
        json(res, 200, { ok: true, started: true });
      });
      return;
    }
    // GET /api/create/status
    if (p === '/api/create/status') {
      const j = CREATE_JOB;
      let result = null;
      try { if (j && j.code !== undefined && fs.existsSync(j.resultFile)) result = JSON.parse(fs.readFileSync(j.resultFile, 'utf8')); } catch {}
      return json(res, 200, {
        running: !!(j && j.code === undefined),
        code: j ? j.code : null,
        elapsed_s: j ? Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000) : null,
        url: j ? j.url : null,
        log: j && j.logPath ? tailFile(j.logPath) : '',
        progress: j && j.logPath ? parseOverall(tailFile(j.logPath)) : null,
        result,
      });
    }
    // POST /api/create/cancel — hentikan analisis berjalan
    if (p === '/api/create/cancel' && req.method === 'POST') {
      const j = CREATE_JOB;
      if (!j || j.code !== undefined) return json(res, 404, { error: 'Tidak ada analisis berjalan' });
      try { process.kill(-j.proc.pid, 'SIGKILL'); } catch { try { j.proc.kill('SIGKILL'); } catch {} }
      return json(res, 200, { ok: true, cancelled: true });
    }
    // POST /api/upload/watermark — simpan gambar watermark ke assets/watermarks + set config
    if (p === '/api/upload/watermark' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const b64 = String(o.data || '').replace(/^data:[^;]+;base64,/, '').trim();
        if (!b64) return json(res, 400, { error: 'Tidak ada data gambar' });
        const buf = Buffer.from(b64, 'base64');
        if (!buf.length || buf.length > 8 * 1024 * 1024) return json(res, 400, { error: 'Ukuran file 0 atau > 8 MB' });
        let name = String(o.name || 'watermark.png').replace(/[^A-Za-z0-9._-]/g, '_');
        if (!/\.(png|jpg|jpeg)$/i.test(name)) name += '.png';
        try {
          const dir = path.join(ROOT, 'assets', 'watermarks');
          fs.mkdirSync(dir, { recursive: true });
          const dest = path.join(dir, name);
          fs.writeFileSync(dest, buf);
          const fp = path.join(ROOT, 'config.json');
          const cfg = JSON.parse(fs.readFileSync(fp, 'utf8'));
          cfg.watermark = cfg.watermark || {};
          cfg.watermark.image_path = dest;
          const tmp = fp + '.tmp';
          fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2));
          fs.renameSync(tmp, fp);
          json(res, 200, { ok: true, path: dest });
        } catch (e) { json(res, 500, { error: String(e) }); }
      });
      return;
    }
    // --- Cookies management (yt-dlp): upload, status, hapus, test ---
    const COOKIES_FILE = path.join(ROOT, 'cookies.txt');
    const cookiesInfo = () => {
      try {
        const st = fs.statSync(COOKIES_FILE);
        const txt = fs.readFileSync(COOKIES_FILE, 'utf8');
        const lines = txt.split('\n').filter(l => l.trim() && !l.trim().startsWith('#')).length;
        return { exists: true, size: st.size, lines, mtime: st.mtimeMs,
          domains: [...new Set(txt.split('\n').map(l => l.trim().split('\t')[0]).filter(d => d && !d.startsWith('#') && !d.startsWith('http')))].slice(0, 10) };
      } catch { return { exists: false }; }
    };
    // POST /api/cookies — upload cookies.txt (base64 content)
    if (p === '/api/cookies' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c); req.on('error', () => {});
      req.on('end', () => {
        try {
          const o = JSON.parse(body || '{}');
          const b64 = String(o.data || '').trim();
          if (!b64) return json(res, 400, { error: 'Tidak ada data cookies' });
          let txt = Buffer.from(b64, 'base64').toString('utf8');
          if (!/^# (HTTP )?Cookie/m.test(txt) && !txt.includes('\t') && txt.includes('yt-dlp')) {
            return json(res, 400, { error: 'Format bukan cookies.txt (Netscape)' });
          }
          if (!txt.match(/# (HTTP )?Cookie/)) {
            // tambahkan header Netscape bila belum ada (agar yt-dlp mau baca)
            txt = '# Netscape HTTP Cookie File\n# http://curl.haxx.se/rfc/cookie_spec.html\n# This file was generated by AutoClipper web panel\n' + txt;
          }
          fs.writeFileSync(COOKIES_FILE, txt, 'utf8');
          json(res, 200, { ok: true, ...cookiesInfo() });
        } catch (e) { json(res, 500, { error: String(e) }); }
      });
      return;
    }
    // GET /api/cookies — status cookies
    if (p === '/api/cookies' && req.method === 'GET') {
      return json(res, 200, cookiesInfo());
    }
    // DELETE /api/cookies — hapus cookies
    if (p === '/api/cookies' && req.method === 'DELETE') {
      try { if (fs.existsSync(COOKIES_FILE)) fs.rmSync(COOKIES_FILE); json(res, 200, { ok: true, exists: false }); }
      catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // POST /api/cookies/test — uji cookies terhadap video YouTube
    if (p === '/api/cookies/test' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c); req.on('end', () => {
        let o = {}; try { o = JSON.parse(body || '{}'); } catch {}
        if (!fs.existsSync(COOKIES_FILE)) return json(res, 400, { error: 'Файл cookies.txt ещё не загружен' });
        const url = String(o.url || 'https://www.youtube.com/watch?v=jNQXAC9IVRw').trim() || 'https://www.youtube.com/watch?v=jNQXAC9IVRw';
        const args = ['-m', 'yt_dlp', '--cookies', COOKIES_FILE, '--dump-single-json', '--no-warnings', '--skip-download', '--socket-timeout', '15', url];
        const child = execFile(PY, args, { timeout: 60000, maxBuffer: 8 * 1024 * 1024 }, (err, stdout, stderr) => {
          if (err) {
            const msg = String(stderr || err.message || '');
            const needsAuth = /Sign in to confirm|confirm your identity|Sign in to YouTube|LOGIN_REQUIRED|"status": *"fail"/i.test(msg);
            return json(res, 200, {
              ok: false,
              auth: needsAuth ? 'gagal' : 'tidak-yakin',
              message: needsAuth
                ? 'Cookies недействительны — YouTube требует повторную авторизацию. Экспортируйте свежие cookies из браузера, где выполнен вход в YouTube.'
                : 'Не удалось проверить cookies через yt-dlp: ' + msg.split('\n').slice(-3).join(' '),
              detail: msg.split('\n').slice(-8),
            });
          }
          let info = null; try { info = JSON.parse(stdout); } catch {}
          return json(res, 200, {
            ok: true,
            auth: 'ok',
            message: 'Cookies VALID. Login berhasil.',
            title: info && info.title, channel: info && (info.channel || info.uploader), id: info && info.id,
          });
        });
      });
      return;
    }
    // --- Auto BGM management: daftar/upload/hapus file musik per mood ---
    const BGM_MOODS = ['chill', 'epic', 'sad', 'upbeat', 'suspense'];
    const BGM_DIR = path.join(ROOT, 'assets', 'bgm');
    const BGM_EXT = ['.mp3', '.m4a', '.wav', '.aac', '.ogg'];
    const listBgm = () => {
      const out = {};
      for (const mood of BGM_MOODS) {
        const d = path.join(BGM_DIR, mood);
        let files = [];
        try {
          files = fs.readdirSync(d)
            .filter(f => BGM_EXT.includes(path.extname(f).toLowerCase()))
            .map(f => {
              const fp = path.join(d, f);
              let size = 0; try { size = fs.statSync(fp).size; } catch {}
              return { name: f, size };
            })
            .sort((a, b) => a.name.localeCompare(b.name));
        } catch { files = []; }
        out[mood] = files;
      }
      return out;
    };
    // GET /api/bgm — daftar file BGM per mood + toggle status config
    if (p === '/api/bgm' && req.method === 'GET') {
      try {
        const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
        json(res, 200, { moods: BGM_MOODS, bgm: listBgm(), enabled: !!(cfg.auto_bgm && cfg.auto_bgm.enabled) });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // POST /api/bgm — upload file BGM { mood, name, data(base64) }
    if (p === '/api/bgm' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c); req.on('error', () => {});
      req.on('end', () => {
        try {
          const o = JSON.parse(body || '{}');
          const mood = String(o.mood || '').toLowerCase();
          if (!BGM_MOODS.includes(mood)) return json(res, 400, { error: 'Mood tidak valid: ' + mood });
          const b64 = String(o.data || '').replace(/^data:[^;]+;base64,/, '').trim();
          if (!b64) return json(res, 400, { error: 'Tidak ada data audio' });
          const buf = Buffer.from(b64, 'base64');
          if (!buf.length) return json(res, 400, { error: 'File kosong' });
          if (buf.length > 50 * 1024 * 1024) return json(res, 400, { error: 'File > 50 MB' });
          let name = String(o.name || 'bgm.mp3').replace(/[^A-Za-z0-9._-]/g, '_');
          const ext = path.extname(name).toLowerCase();
          if (!BGM_EXT.includes(ext)) { name = name + '.mp3'; }
          const dir = path.join(BGM_DIR, mood);
          fs.mkdirSync(dir, { recursive: true });
          const dest = path.join(dir, name);
          fs.writeFileSync(dest, buf);
          json(res, 200, { ok: true, mood, name, size: buf.length });
        } catch (e) { json(res, 500, { error: String(e) }); }
      });
      return;
    }
    // DELETE /api/bgm/:mood/:file — hapus file BGM
    const mBgmDel = p.match(/^\/api\/bgm\/([^/]+)\/([^/]+)$/);
    if (mBgmDel && req.method === 'DELETE') {
      try {
        const mood = safe(mBgmDel[1]).toLowerCase();
        if (!BGM_MOODS.includes(mood)) return json(res, 400, { error: 'Mood tidak valid' });
        const name = path.basename(safe(mBgmDel[2]));
        const fp = path.join(BGM_DIR, mood, name);
        if (!fp.startsWith(BGM_DIR) || !fs.existsSync(fp)) return json(res, 404, { error: 'File tidak ditemukan' });
        fs.rmSync(fp);
        json(res, 200, { ok: true });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // --- Transition Library management: daftar pool, download, cache, config ---
    const TRANS_CACHE = path.join(ROOT, 'transitions_cache');
    const TRANS_POOL_INFO = [
      { url: 'https://www.youtube.com/watch?v=yfKv03nLaBE', type: 'film_burn', orientation: 'landscape', label: 'GRUNGY Film Burn Transitions' },
      { url: 'https://www.youtube.com/watch?v=uYBcUpLxtEM', type: 'film_burn', orientation: 'landscape', label: 'GRUNGE Film Overlay with Sound' },
      { url: 'https://www.youtube.com/watch?v=YFzGx0JuUUQ', type: 'film_overlay', orientation: 'landscape', label: '35mm Film Overlay' },
      { url: 'https://www.youtube.com/watch?v=iGvnBXS3pyM', type: 'film_leader', orientation: 'landscape', label: 'Dirty Grainy Film Leader' },
      { url: 'https://www.youtube.com/watch?v=BsKj9iiimTE', type: 'film_leader', orientation: 'landscape', label: 'Classic Film Leader Overlays' },
      { url: 'https://www.youtube.com/watch?v=OaK3jjBfOi0', type: 'film_grain', orientation: 'landscape', label: 'Film Grain Overlay with Sound Effect' },
      { url: 'https://www.youtube.com/watch?v=k0BvSreLx5E', type: 'film_burn', orientation: 'vertical', label: 'Vertical Vibrant Film Burn Overlay' },
      { url: 'https://www.youtube.com/watch?v=eiditSLUA3I', type: 'film_burn', orientation: 'vertical', label: 'Vertical Rich and Vibrant Colors' },
    ];
    const listTransCache = () => {
      try { return fs.readdirSync(TRANS_CACHE).filter(f => /\.(mp4|webm|mkv)$/i.test(f)).map(f => { let s=0; try{s=fs.statSync(path.join(TRANS_CACHE,f)).size;}catch{}; return {name:f, size:s}; }); }
      catch { return []; }
    };
    // GET /api/transitions — daftar pool + status cache + config
    if (p === '/api/transitions' && req.method === 'GET') {
      try {
        const cache = listTransCache();
        const cachedIds = new Set(cache.map(f => (f.name.match(/^tmp_raw_(.+?)\.mp4/)||[])[1]).filter(Boolean));
        const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
        const pool = TRANS_POOL_INFO.map(e => ({ ...e, cached: cachedIds.has(e.url.split('v=')[1].split('&')[0]) }));
        json(res, 200, { pool, cache, enabled: !!(cfg.transition_library && cfg.transition_library.enabled), style: (cfg.transition_library && cfg.transition_library.style) || 'random' });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // POST /api/transitions/download — download semua transisi ke cache (async)
    if (p === '/api/transitions/download' && req.method === 'POST') {
      fs.mkdirSync(TRANS_CACHE, { recursive: true });
      const logPath = path.join(ROOT, 'output', 'transitions_download.log');
      fs.mkdirSync(path.dirname(logPath), { recursive: true });
      const out = fs.createWriteStream(logPath, { flags: 'a' });
      fs.appendFileSync(logPath, `\n===== transition download start ${new Date().toISOString()} =====\n`);
      const child = spawn(PY, ['-c', 'from core.transition import download_all_transitions; download_all_transitions()'], { cwd: ROOT });
      child.stdout.pipe(out); child.stderr.pipe(out);
      TRANS_JOB = { proc: child, startedAt: Date.now() };
      child.on('close', code => { TRANS_JOB.code = code; TRANS_JOB.finishedAt = Date.now(); out.end(); });
      json(res, 200, { ok: true, started: true });
      return;
    }
    // GET /api/transitions/status — status download + log
    if (p === '/api/transitions/status' && req.method === 'GET') {
      return json(res, 200, {
        running: !!(TRANS_JOB && TRANS_JOB.code === undefined),
        code: TRANS_JOB ? TRANS_JOB.code : null,
        log: tailFile(path.join(ROOT, 'output', 'transitions_download.log'), 6000),
        cache: listTransCache(),
      });
    }
    // DELETE /api/transitions/cache — bersihkan cache transisi
    if (p === '/api/transitions/cache' && req.method === 'DELETE') {
      try {
        if (fs.existsSync(TRANS_CACHE)) { for (const f of fs.readdirSync(TRANS_CACHE)) fs.rmSync(path.join(TRANS_CACHE, f), { force: true }); }
        json(res, 200, { ok: true });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // --- Thumbnail management: generate dari klip, daftar, hapus, toggle ---
    const THUMB_DIR = path.join(ROOT, 'output', 'thumbnails');
    const listThumbs = () => {
      try {
        return fs.readdirSync(THUMB_DIR).filter(f => /\.(png|jpe?g)$/i.test(f)).map(f => {
          const fp = path.join(THUMB_DIR, f); let s=0; try{s=fs.statSync(fp).size;}catch{};
          return { name: f, size: s, url: '/api/thumbnails/file/' + encodeURIComponent(f) };
        });
      } catch { return []; }
    };
    // GET /api/thumbnails — daftar + config
    if (p === '/api/thumbnails' && req.method === 'GET') {
      try {
        const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
        fs.mkdirSync(THUMB_DIR, { recursive: true });
        json(res, 200, { list: listThumbs(), enabled: !!(cfg.thumbnail && cfg.thumbnail.enabled) });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // POST /api/thumbnails/generate — { session, clipDir }
    if (p === '/api/thumbnails/generate' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c); req.on('end', () => {
        let o = {}; try { o = JSON.parse(body || '{}'); } catch {}
        const sess = String(o.session || ''), clipDir = String(o.clipDir || '');
        if (!sess || !clipDir) return json(res, 400, { error: 'session & clipDir wajib' });
        const clipPath = path.join(SESSIONS, sess, 'clips', clipDir);
        if (!clipPath.startsWith(SESSIONS) || !fs.existsSync(clipPath)) return json(res, 404, { error: 'klip tidak ditemukan' });
        fs.mkdirSync(THUMB_DIR, { recursive: true });
        const outName = (sess + '_' + clipDir + '_' + Date.now() + '.jpg').replace(/[^A-Za-z0-9_.-]/g, '_');
        const outPath = path.join(THUMB_DIR, outName);
        const child = execFile(PY, [path.join(__dirname, 'gen_thumbnail.py'), sess, clipDir, outPath, String(o.frame_ms || 5000), String(o.alpha ?? 128)],
          { cwd: ROOT, timeout: 60000, maxBuffer: 8*1024*1024 }, (err, stdout, stderr) => {
            if (err || !fs.existsSync(outPath)) {
              const msg = String(stderr || err.message || '');
              return json(res, 500, { error: msg.split('\n').filter(Boolean).slice(-3).join(' ') || 'gagal generate' });
            }
            let info = {}; try { info = JSON.parse(stdout); } catch {}
            return json(res, 200, { ok: true, name: outName, url: '/api/thumbnails/file/' + encodeURIComponent(outName), title: info.title });
          });
      });
      return;
    }
    // GET /api/thumbnails/file/:name — sajikan file thumbnail
    const mThumbFile = p.match(/^\/api\/thumbnails\/file\/([^/]+)$/);
    if (mThumbFile) {
      const name = path.basename(safe(mThumbFile[1]));
      const fp = path.join(THUMB_DIR, name);
      if (!fp.startsWith(THUMB_DIR) || !fs.existsSync(fp)) return json(res, 404, { error: 'not found' });
      const ext = path.extname(name).toLowerCase();
      res.writeHead(200, { 'Content-Type': ext === '.png' ? 'image/png' : 'image/jpeg', 'Content-Length': fs.statSync(fp).size, 'Cache-Control': 'no-store' });
      fs.createReadStream(fp).pipe(res);
      return;
    }
    // DELETE /api/thumbnails/file/:name — hapus thumbnail
    const mThumbDel = p.match(/^\/api\/thumbnails\/file\/([^/]+)$/);
    if (mThumbDel && req.method === 'DELETE') {
      try {
        const name = path.basename(safe(mThumbDel[1]));
        const fp = path.join(THUMB_DIR, name);
        if (fp.startsWith(THUMB_DIR) && fs.existsSync(fp)) fs.rmSync(fp);
        json(res, 200, { ok: true });
      } catch (e) { json(res, 500, { error: String(e) }); }
      return;
    }
    // POST /api/refind/:session — regenerate highlights sesi ada (async + log)
    const mRef = p.match(/^\/api\/refind\/([^/]+)$/);
    if (mRef && req.method === 'POST') {
      const sid = safe(mRef[1]);
      if (!fs.existsSync(path.join(SESSIONS, sid, 'session_data.json'))) return json(res, 404, { error: 'session tidak ditemukan' });
      const prev = REFIND_JOBS.get(sid);
      if (prev && prev.code === undefined) return json(res, 409, { error: 'Regenerate untuk sesi ini masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const resultFile = path.join(ROOT, 'output', `.refind_result_${Date.now()}.json`);
        const logPath = path.join(SESSIONS, sid, 'refind.log');
        fs.mkdirSync(path.dirname(logPath), { recursive: true });
        fs.appendFileSync(logPath, `\n===== refind start ${new Date().toISOString()} n=${parseInt(o.num_clips) || 0} =====\n`);
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(PY, [path.join(__dirname, 'refind_highlights.py'), sid, String(parseInt(o.num_clips) || 0), resultFile]);
        child.stdout.pipe(out); child.stderr.pipe(out);
        const job = { proc: child, code: undefined, startedAt: Date.now(), resultFile };
        REFIND_JOBS.set(sid, job);
        child.on('close', code => { job.code = code; job.finishedAt = Date.now(); out.end(); });
        json(res, 200, { ok: true, started: true });
      });
      return;
    }
    // GET /api/refind/status/:session
    const mRfd = p.match(/^\/api\/refind\/status\/([^/]+)$/);
    if (mRfd) {
      const sid = safe(mRfd[1]);
      const job = REFIND_JOBS.get(sid);
      let result = null;
      try { if (job && job.code !== undefined && fs.existsSync(job.resultFile)) result = JSON.parse(fs.readFileSync(job.resultFile, 'utf8')); } catch {}
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log: tailFile(path.join(SESSIONS, sid, 'refind.log'), 6000),
        progress: parseOverall(tailFile(path.join(SESSIONS, sid, 'refind.log'), 6000)),
        result,
      });
    }
    // GET /api/dashboard — ringkasan agregat: total klip, viral tertinggi, story outputs, klip terbaru
        if (p === '/api/dashboard') {
          try {
            const sessions = listSessions(); // pakai cache 1.5s, bukan _listSessions raw scan
            const allClips = sessions.flatMap(s => (s.clips || []).map(c => ({ ...c, session: s.id, sessionTitle: s.title })));
            const scored = allClips.filter(c => c.score != null).sort((a, b) => (b.score || 0) - (a.score || 0)).slice(0, 5);
            const recent = allClips.slice().sort((a, b) => (b.created || 0) - (a.created || 0)).slice(0, 5);
            let storyOutputs = [];
            try {
              const base = path.join(ROOT, 'output', 'story_clips');
              if (fs.existsSync(base)) {
                const now = Date.now();
                if (DASH_STORY_CACHE.t && now - DASH_STORY_CACHE.t < 5000) {
                  storyOutputs = DASH_STORY_CACHE.data;
                } else {
                  storyOutputs = fs.readdirSync(base).filter(d => {
                    try { return fs.statSync(path.join(base, d)).isDirectory(); } catch { return false; }
                  }).sort().flatMap(d => {
                    const dir = path.join(base, d);
                    return fs.readdirSync(dir).filter(f => f.toLowerCase().endsWith('.mp4')).map(f => ({
                      clip: d, file: f,
                      url: '/video/story/' + encodeURIComponent(d) + '/' + encodeURIComponent(f),
                      size_bytes: fs.statSync(path.join(dir, f)).size,
                      mtime: fs.statSync(path.join(dir, f)).mtimeMs,
                    }));
                  }).sort((a, b) => (b.mtime || 0) - (a.mtime || 0)).slice(0, 5);
                  DASH_STORY_CACHE.t = now;
                  DASH_STORY_CACHE.data = storyOutputs;
                }
              }
            } catch {}
            let fb = { count: 0, lastStatus: null };
            try {
              const fp = path.join(ROOT, 'output', 'fb_upload_results.json');
              if (fs.existsSync(fp)) {
                const rows = JSON.parse(fs.readFileSync(fp, 'utf8'));
                fb.count = Array.isArray(rows) ? rows.length : 0;
                fb.lastStatus = Array.isArray(rows) && rows.length ? rows[rows.length - 1] : null;
              }
            } catch {}
            return json(res, 200, {
              total_sessions: sessions.length,
              total_clips: allClips.length,
              top_viral: scored,
              recent: recent,
              story: storyOutputs,
              fb,
            });
          } catch (e) { return json(res, 500, { error: String(e) }); }
        }
    // POST /api/story/run — jalankan Story Clip pipeline (multi-source) async
    if (p === '/api/story/run' && req.method === 'POST') {
      const prev = STORY_JOBS.get('run');
      if (prev && prev.code === undefined) return json(res, 409, { error: 'Story pipeline masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const appDir = ROOT;
        const outDir = path.join(appDir, 'output');
        const storyDir = path.join(outDir, 'story');
        const pick = (v, def) => { try { const r = v && String(v).trim() ? path.resolve(appDir, String(v).trim()) : ''; if (r && (r === ROOT || r.startsWith(ROOT + path.sep)) && fs.existsSync(r)) return r; } catch {} return def; };
        const sourcesJson = pick(o.sources, path.join(storyDir, 'sources.json'));
        const recipeJson = pick(o.recipe, path.join(storyDir, 'story_recipe.json'));
        if (!fs.existsSync(sourcesJson) || !fs.existsSync(recipeJson)) {
          return json(res, 400, { error: `sources.json / story_recipe.json dibutuhkan` });
        }
        let cfgSt = {};
        try { cfgSt = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8')); } catch {}
        const resultFile = path.join(outDir, `.story_result_${Date.now()}.json`);
        const logPath = path.join(outDir, `story_${Date.now()}.log`);
        const opts = JSON.stringify({
          sources_json: sourcesJson,
          recipe_json: recipeJson,
          outputs_dir: outDir,
          whisper_model: o.whisper_model || (cfgSt.story_clip && cfgSt.story_clip.whisper_model) || 'medium',
          skip_download: !!o.skip_download,
          download_height: o.download_height || 'max',
          ratio: o.ratio || '9:16',
        });
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(PY, [path.join(__dirname, 'story_run.py'), resultFile], { env: { ...process.env, PYTHONIOENCODING: 'utf-8', STORY_OPTS: opts } });
        child.stdout.pipe(out); child.stderr.pipe(out);
        STORY_JOBS.set('run', { proc: child, code: undefined, startedAt: Date.now(), resultFile, logPath });
        child.on('close', code => { const j = STORY_JOBS.get('run'); if (j) { j.code = code; j.finishedAt = Date.now(); } out.end(); });
        json(res, 200, { ok: true, started: true, log: logPath });
      });
      return;
    }
    // GET /api/story/status
    if (p === '/api/story/status') {
      const j = STORY_JOBS.get('run');
      let result = null;
      try { if (j && j.code !== undefined && fs.existsSync(j.resultFile)) result = JSON.parse(fs.readFileSync(j.resultFile, 'utf8')); } catch {}
      return json(res, 200, {
        running: !!(j && j.code === undefined),
        code: j ? j.code : null,
        elapsed_s: j ? Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000) : null,
        log: j && j.logPath ? tailFile(j.logPath) : '',
        progress: j && j.logPath ? parseOverall(tailFile(j.logPath)) : null,
        result,
      });
    }
    // POST /api/story/cancel
    if (p === '/api/story/cancel' && req.method === 'POST') {
      const j = STORY_JOBS.get('run');
      if (!j || j.code !== undefined) return json(res, 404, { error: 'Tidak ada story pipeline berjalan' });
      try { process.kill(-j.proc.pid, 'SIGKILL'); } catch { try { j.proc.kill('SIGKILL'); } catch {} }
      return json(res, 200, { ok: true, cancelled: true });
    }
    // GET /api/story/outputs — daftar hasil dari output/story_clips
    if (p === '/api/story/outputs') {
      try {
        const base = path.join(ROOT, 'output', 'story_clips');
        if (!fs.existsSync(base)) return json(res, 200, []);
        const list = fs.readdirSync(base).filter(d => fs.statSync(path.join(base, d)).isDirectory()).sort().flatMap(d => {
          try {
            const dir = path.join(base, d);
            return fs.readdirSync(dir).filter(f => f.toLowerCase().endsWith('.mp4')).map(f => {
              const fp = path.join(dir, f);
              return { clip: d, file: f, url: '/video/story/' + encodeURIComponent(d) + '/' + encodeURIComponent(f), size_bytes: fs.statSync(fp).size, mtime: fs.statSync(fp).mtimeMs };
            });
          } catch { return []; }
        });
        return json(res, 200, list);
      } catch (e) { return json(res, 500, { error: String(e) }); }
    }
    // POST /api/fb/upload — jalankan Facebook Reels uploader async
    if (p === '/api/fb/upload' && req.method === 'POST') {
      const prev = FB_JOBS.get('run');
      if (prev && prev.code === undefined) return json(res, 409, { error: 'Facebook upload masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const outDir = path.join(ROOT, 'output');
        let manifest = o.manifest && fs.existsSync(path.join(ROOT, String(o.manifest))) ? path.join(ROOT, String(o.manifest)) : path.join(outDir, 'render_manifest.json');
        const resultFile = path.join(outDir, `.fb_result_${Date.now()}.json`);
        const logPath = path.join(outDir, `fb_upload_${Date.now()}.log`);
        const opts = JSON.stringify({ manifest, result: path.join(outDir, 'fb_upload_results.json'), updated: manifest + '_fb_uploaded.json', test_mode: !!o.test_mode });
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(PY, [path.join(__dirname, 'fb_upload.py'), resultFile], { env: { ...process.env, PYTHONIOENCODING: 'utf-8', FB_OPTS: opts } });
        child.stdout.pipe(out); child.stderr.pipe(out);
        FB_JOBS.set('run', { proc: child, code: undefined, startedAt: Date.now(), resultFile, logPath });
        child.on('close', code => { const j = FB_JOBS.get('run'); if (j) { j.code = code; j.finishedAt = Date.now(); } out.end(); });
        json(res, 200, { ok: true, started: true });
      });
      return;
    }
    // GET /api/fb/status
    if (p === '/api/fb/status') {
      const j = FB_JOBS.get('run');
      let result = null;
      try { if (j && j.code !== undefined && fs.existsSync(j.resultFile)) result = JSON.parse(fs.readFileSync(j.resultFile, 'utf8')); } catch {}
      return json(res, 200, {
        running: !!(j && j.code === undefined),
        code: j ? j.code : null,
        elapsed_s: j ? Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000) : null,
        log: j && j.logPath ? tailFile(j.logPath) : '',
        result,
      });
    }
    // POST /api/fb/cancel
    if (p === '/api/fb/cancel' && req.method === 'POST') {
      const j = FB_JOBS.get('run');
      if (!j || j.code !== undefined) return json(res, 404, { error: 'Tidak ada upload berjalan' });
      try { process.kill(-j.proc.pid, 'SIGKILL'); } catch { try { j.proc.kill('SIGKILL'); } catch {} }
      return json(res, 200, { ok: true, cancelled: true });
    }
    // GET /api/story/sources | /api/story/recipe — baca JSON input (untuk editor UI)
    if (p === '/api/story/read' && req.method === 'GET') {
      const url = new URL(req.url, 'http://x');
      const file = String(url.searchParams.get('file') || '').replace(/[^a-z_]/gi, '');
      if (file !== 'sources' && file !== 'recipe') return json(res, 400, { error: 'file must be sources|recipe' });
      const fp = path.join(ROOT, 'output', 'story', file === 'sources' ? 'sources.json' : 'story_recipe.json');
      if (!fs.existsSync(fp)) return json(res, 200, { ok: true, content: null });
      try {
        return json(res, 200, { ok: true, content: fs.readFileSync(fp, 'utf8') });
      } catch (e) { return json(res, 500, { error: String(e) }); }
    }
    // POST /api/story/save {file:'sources'|'recipe', content} — simpan JSON input ke output/story
    if (p === '/api/story/save' && req.method === 'POST') {
      let body = ''; req.on('data', c => body += c); req.on('end', () => {
        let o = {}; try { o = JSON.parse(body || '{}'); } catch {}
        const file = String(o.file || '').replace(/[^a-z_]/gi, '');
        if (file !== 'sources' && file !== 'recipe') return json(res, 400, { error: 'file must be sources|recipe' });
        if (typeof o.content !== 'string' || !o.content.trim()) return json(res, 400, { error: 'content required' });
        if (file === 'sources') { try { const j = JSON.parse(o.content); if (typeof j !== 'object') throw 0; } catch { return json(res, 400, { error: 'sources.json bukan JSON valid' }); } }
        if (file === 'recipe') { try { const j = JSON.parse(o.content); if (typeof j !== 'object') throw 0; } catch { return json(res, 400, { error: 'story_recipe.json bukan JSON valid' }); } }
        try {
          const dir = path.join(ROOT, 'output', 'story');
          fs.mkdirSync(dir, { recursive: true });
          const fp = path.join(dir, file === 'sources' ? 'sources.json' : 'story_recipe.json');
          fs.writeFileSync(fp, o.content, 'utf8');
          return json(res, 200, { ok: true, path: fp });
        } catch (e) { return json(res, 500, { error: String(e) }); }
      });
      return;
    }
    // GET /api/fb/manifests — daftar render_manifest*.json di output/
    if (p === '/api/fb/manifests') {
      try {
        const outDir = path.join(ROOT, 'output');
        const files = fs.existsSync(outDir) ? fs.readdirSync(outDir).filter(f => /^render_manifest.*\.json$/.test(f)).sort() : [];
        return json(res, 200, files.map(f => ({ name: f, rel: path.join('output', f), abs: path.join(outDir, f), size: (() => { try { return fs.statSync(path.join(outDir, f)).size; } catch { return 0; } })() })));
      } catch (e) { return json(res, 500, { error: String(e) }); }
    }
    // POST /api/tasks/stop — hentikan job berjalan (SIGTERM → SIGKILL tree)
    if (p === '/api/tasks/stop' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const kind = o.kind, qs = String(o.session || ''), qc = String(o.clip || '');
        let job = null, label = '';
        if (kind === 'create') { job = CREATE_JOB; label = 'find highlight'; }
        else if (kind === 'refind') { job = REFIND_JOBS.get(qs); label = `re-find ${qs}`; }
        else if (kind === 'process') { job = PROCESS_JOBS.get(qs); label = `process ${qs}`; }
        else if (kind === 'render') { job = RENDER_JOBS.get(`${qs}/${qc}`); label = `render ${qs}/${qc}`; }
        else if (kind === 'story') { job = STORY_JOBS.get('run'); label = 'story clip'; }
        else if (kind === 'fb') { job = FB_JOBS.get('run'); label = 'facebook upload'; }
        if (!job) return json(res, 404, { error: 'job tidak ditemukan' });
        if (job.code !== undefined) return json(res, 409, { error: 'job sudah selesai' });
        try {
          const pid = job.proc.pid;
                    // bunuh subtree (python bisa spawn ffmpeg) — pkill di Unix, taskkill /T di Windows
                    if (isWin) {
                      try { execFileSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore' }); } catch {}
                    } else {
                      execFile('pkill', ['-TERM', '-P', String(pid)], () => {});
                    }
          try { process.kill(-pid, 'SIGTERM'); } catch { try { job.proc.kill('SIGTERM'); } catch {} }
          setTimeout(() => { try { process.kill(-pid, 'SIGKILL'); } catch { try { job.proc.kill('SIGKILL'); } catch {} } }, 4000);
        } catch {}
        json(res, 200, { ok: true, stopped: label });
      });
      return;
    }
    // GET /api/tasks — daftar semua job per sesi (buat halaman tasks)
    if (p === '/api/tasks') {
      const jobs = [];
      if (CREATE_JOB) {
        let createSid = '-';
        try { if (CREATE_JOB.resultFile && fs.existsSync(CREATE_JOB.resultFile)) { const r = JSON.parse(fs.readFileSync(CREATE_JOB.resultFile,'utf8')); if (r.session_id) createSid = r.session_id; } } catch {}
        // fallback: coba baca highlight count dari session_data jika ada
        if (createSid === '-' && CREATE_JOB.code === 0) {
          try { const outFiles = fs.readdirSync(path.join(ROOT,'output')).filter(f=>f.startsWith('.phase1_result_')).sort(); if(outFiles.length){ const last=JSON.parse(fs.readFileSync(path.join(ROOT,'output',outFiles[outFiles.length-1]),'utf8')); if(last.session_id) createSid=last.session_id; } } catch {}
        }
        jobs.push({ kind: 'create', type: '🔍 Find Highlight', session: createSid, detail: CREATE_JOB.url || '', running: CREATE_JOB.code === undefined, code: CREATE_JOB.code, elapsed_s: Math.round(((CREATE_JOB.code !== undefined && CREATE_JOB.finishedAt ? CREATE_JOB.finishedAt : Date.now()) - CREATE_JOB.startedAt) / 1000), logPath: CREATE_JOB.logPath });
      }
      for (const [sid, j] of REFIND_JOBS) jobs.push({ kind: 'refind', type: '🔁 Re-find', session: sid, detail: '', running: j.code === undefined, code: j.code, elapsed_s: Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000), logPath: path.join(SESSIONS, sid, 'refind.log') });
      for (const [sid, j] of PROCESS_JOBS) jobs.push({ kind: 'process', type: '🎬 Process', session: sid, detail: '', running: j.code === undefined, code: j.code, elapsed_s: Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000), logPath: path.join(SESSIONS, sid, 'process.log') });
      for (const [key, j] of RENDER_JOBS) {
        const [sid, clip] = key.split('/');
        jobs.push({ kind: 'render', type: '⚙️ Render', session: sid, detail: clip, running: j.code === undefined, code: j.code, elapsed_s: Math.round(((j.code !== undefined && j.finishedAt ? j.finishedAt : Date.now()) - j.startedAt) / 1000), logPath: path.join(SESSIONS, sid, 'clips', clip, 'render.log') });
      }
      const storyJ = STORY_JOBS.get('run');
      if (storyJ) jobs.push({ kind: 'story', type: '🎬 Story Clip', session: '-', detail: '', running: storyJ.code === undefined, code: storyJ.code, elapsed_s: Math.round(((storyJ.code !== undefined && storyJ.finishedAt ? storyJ.finishedAt : Date.now()) - storyJ.startedAt) / 1000), logPath: storyJ.logPath });
      const fbJ = FB_JOBS.get('run');
      if (fbJ) jobs.push({ kind: 'fb', type: '📘 FB Upload', session: '-', detail: '', running: fbJ.code === undefined, code: fbJ.code, elapsed_s: Math.round(((fbJ.code !== undefined && fbJ.finishedAt ? fbJ.finishedAt : Date.now()) - fbJ.startedAt) / 1000), logPath: fbJ.logPath });
      for (const j of jobs) {
        try { j.last_line = lastLogLine(j.logPath); } catch { j.last_line = ''; }
        try { j.progress = parseOverall(tailFile(j.logPath)); } catch { j.progress = null; }
        delete j.logPath;
      }
      return json(res, 200, jobs);
    }
    // GET /api/tasks/log?kind=&session=&clip= — log/debug satu job
    if (p === '/api/tasks/log') {
      const kind = u.searchParams.get('kind');
      const qs = u.searchParams.get('session') || '';
      const qc = u.searchParams.get('clip') || '';
      let job = null, logPath = null;
      try {
        if (kind === 'create') { job = CREATE_JOB; logPath = job && job.logPath; }
        else if (kind === 'refind') { job = REFIND_JOBS.get(qs); logPath = qs ? path.join(SESSIONS, safe(qs), 'refind.log') : null; }
        else if (kind === 'process') { job = PROCESS_JOBS.get(qs); logPath = qs ? path.join(SESSIONS, safe(qs), 'process.log') : null; }
        else if (kind === 'render') { job = RENDER_JOBS.get(`${qs}/${qc}`); logPath = qs && qc ? path.join(SESSIONS, safe(qs), 'clips', safe(qc), 'render.log') : null; }
        else if (kind === 'story') { job = STORY_JOBS.get('run'); logPath = job && job.logPath; }
        else if (kind === 'fb') { job = FB_JOBS.get('run'); logPath = job && job.logPath; }
        else return json(res, 400, { error: 'bad kind' });
      } catch { return json(res, 400, { error: 'bad path' }); }
      if (!job) return json(res, 404, { error: 'job tidak ditemukan' });
      return json(res, 200, {
        running: job.code === undefined,
        code: job.code,
        elapsed_s: Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000),
        log: logPath ? tailFile(logPath) : '',
      });
    }
    // GET /api/highlights/:session — daftar highlight utk picker
    const mHl = p.match(/^\/api\/highlights\/([^/]+)$/);
    if (mHl) {
      try {
        const data = JSON.parse(fs.readFileSync(path.join(SESSIONS, safe(mHl[1]), 'session_data.json'), 'utf8'));
        return json(res, 200, (data.highlights || []).map((h, i) => ({
          i, title: h.title, duration: h.duration_seconds, score: h.virality_score ?? null,
          reason: h.virality_reason || h.description || '',
          hook: h.hook_text || '', start: h.start_time, end: h.end_time,
        })));
      } catch { return json(res, 404, { error: 'not found' }); }
    }
    // POST /api/process/:session — phase 2: download section + render terpilih
    const mProc = p.match(/^\/api\/process\/([^/]+)$/);
    if (mProc && req.method === 'POST') {
      const sessDir = path.join(SESSIONS, safe(mProc[1]));
      if (!sessDir.startsWith(SESSIONS) || !fs.existsSync(path.join(sessDir, 'session_data.json'))) return json(res, 404, { error: 'session tidak ditemukan' });
      const prev = PROCESS_JOBS.get(mProc[1]);
      if (prev && prev.code === undefined) return json(res, 409, { error: 'Process untuk sesi ini masih berjalan' });
      let body = '';
      req.on('data', c => body += c);
      req.on('end', () => {
        let o = {};
        try { o = JSON.parse(body || '{}'); } catch {}
        const sel = Array.isArray(o.selected) ? o.selected.filter(x => Number.isInteger(x)) : [];
        if (!sel.length) return json(res, 400, { error: 'Tidak ada highlight dipilih' });
        const env = { ...process.env,
                  SELECTED: sel.join(','),
                  ADD_HOOK: o.hook ? '1' : '0',
                  ADD_CAPS: o.captions ? '1' : '0',
                  BGM_MOOD: String(o.bgm_mood || ''),
                  BROLL_QUERY: String(o.broll_query || ''),
                };
        const logPath = path.join(sessDir, 'process.log');
        fs.appendFileSync(logPath, `\n===== process start ${new Date().toISOString()} sel=${env.SELECTED} hook=${env.ADD_HOOK} caps=${env.ADD_CAPS} (overall: 5.0%) =====\n`);
        const out = fs.createWriteStream(logPath, { flags: 'a' });
        const child = spawn(PY, [path.join(__dirname, 'process_session.py'), sessDir], { env, detached: true });
        child.stdout.pipe(out); child.stderr.pipe(out);
        const job = { proc: child, code: undefined, startedAt: Date.now() };
        PROCESS_JOBS.set(mProc[1], job);
        child.on('close', code => { job.code = code; job.finishedAt = Date.now(); out.end(); });
        json(res, 200, { ok: true, started: true });
      });
      return;
    }
    // GET /api/process/status/:session
    const mPst = p.match(/^\/api\/process\/status\/([^/]+)$/);
    if (mPst) {
      const sid = safe(mPst[1]);
      const job = PROCESS_JOBS.get(sid);
      return json(res, 200, {
        running: !!(job && job.code === undefined),
        code: job ? job.code : null,
        elapsed_s: job ? Math.round(((job.code !== undefined && job.finishedAt ? job.finishedAt : Date.now()) - job.startedAt) / 1000) : null,
        log: tailFile(path.join(SESSIONS, sid, 'process.log')),
        progress: parseOverall(tailFile(path.join(SESSIONS, sid, 'process.log'))),
      });
    }
    // POST /api/process/cancel/:session — hentikan render sesi berjalan
    const mPcx = p.match(/^\/api\/process\/cancel\/([^/]+)$/);
    if (mPcx && req.method === 'POST') {
      const job = PROCESS_JOBS.get(safe(mPcx[1]));
      if (!job || job.code !== undefined) return json(res, 404, { error: 'Tidak ada proses berjalan untuk sesi ini' });
      try { process.kill(-job.proc.pid, 'SIGKILL'); } catch { try { job.proc.kill('SIGKILL'); } catch {} }
      return json(res, 200, { ok: true, cancelled: true });
    }
    // /thumb/:session/:clipDir — frame @3s, cached ke thumb.jpg (opsional :file = file gambar asli di folder clip)
    const mThumb = p.match(/^\/thumb\/([^/]+)\/([^/]+)(?:\/([^/]+))?$/);
    if (mThumb) {
      const dir = path.join(SESSIONS, safe(mThumb[1]), 'clips', safe(mThumb[2]));
      if (!dir.startsWith(SESSIONS)) return json(res, 403, { error: 'forbidden' });
      const fname = mThumb[3] ? path.basename(mThumb[3]) : null;
      const directImg = fname ? path.join(dir, fname) : '';
      if (fname && fs.existsSync(directImg) && fs.statSync(directImg).isFile() && /\.(png|jpe?g)$/i.test(fname)) {
        res.writeHead(200, { 'Content-Type': /\.png$/i.test(fname) ? 'image/png' : 'image/jpeg', 'Cache-Control': 'max-age=86400' });
        return fs.createReadStream(directImg).pipe(res);
      }
      const out = path.join(dir, 'thumb.jpg');
      const serve = () => { res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Cache-Control': 'max-age=86400' }); fs.createReadStream(out).pipe(res); };
      if (fs.existsSync(out)) return serve();
      let src = null;
      try { const mt = JSON.parse(fs.readFileSync(path.join(dir, 'data.json'))); const t = `${mt.title || ''}.mp4`; if (t && fs.existsSync(path.join(dir, t))) src = t; } catch {}
      if (!src) src = VARIANTS.find(v => fs.existsSync(path.join(dir, v))) || fs.readdirSync(dir).find(f => f.toLowerCase().endsWith('.mp4'));
      if (!src) return json(res, 404, { error: 'no video' });
      const tmp = path.join(dir, 'thumb.tmp.jpg');
      return execFile(FFMPEG, ['-y', '-ss', '3', '-i', path.join(dir, src), '-frames:v', '1', '-vf', 'scale=360:-2', '-q:v', '5', tmp], err => {
        try { if (!err && fs.existsSync(tmp)) fs.renameSync(tmp, out); else fs.existsSync(tmp) && fs.unlinkSync(tmp); } catch {}
        if (err || !fs.existsSync(out)) return json(res, 500, { error: 'ffmpeg failed' });
        serve();
      });
    }
    // inject widget disk ke sidebar semua halaman HTML (tanpa merubah file HTML)
    let fp = path.join(PUBLIC, p === '/' ? 'index.html' : p);
    if ((p === '/' || /\.html$/.test(p)) && !p.includes('login.html')) {
      getDiskStats().then(st => {
        if (!fs.existsSync(fp) || !fs.statSync(fp).isFile()) return json(res, 404, { error: 'not found' });
        let html = fs.readFileSync(fp, 'utf8');
        const widget = st.error ? '' : [
          '<div class="disk-widget px-4 py-3 border-t border-zinc-800/80 text-xs text-zinc-400 bg-zinc-950/40">',
          '  <div class="flex items-center justify-between mb-1.5">',
          '    <span class="font-semibold text-[10px] uppercase tracking-wider text-zinc-400">💾 Disk</span>',
          `    <span class="text-zinc-400" id="diskLabel">${fmtGB(st.used)} / ${fmtGB(st.total)}</span>`,
          '  </div>',
          `  <div class="h-2 w-full bg-zinc-800 rounded-full overflow-hidden" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${st.usedPercent}" aria-label="Penggunaan disk">`,
          `    <div class="h-full rounded-full transition-all duration-500 ${diskBarColor(st.usedPercent)}" style="width:${Math.min(100, st.usedPercent)}%"></div>`,
          '  </div>',
          '</div>'
        ].join('\n');
        if (widget) html = injectDisk(html, widget);
        html = injectDiskScript(html);
        res.writeHead(200, {
          'Content-Type': MIME['.html'],
          'Cache-Control': 'no-cache',
        });
        res.end(html);
      });
      return;
    }
    if (!fp.startsWith(PUBLIC)) return json(res, 403, { error: 'forbidden' });
    if (!fs.existsSync(fp) || !fs.statSync(fp).isFile()) return json(res, 404, { error: 'not found' });
    // static fallback: login.html & semua aset non-HTML (css/js/img) tanpa inject
    res.writeHead(200, {
      'Content-Type': MIME[path.extname(fp)] || 'application/octet-stream',
      'Cache-Control': fp.endsWith('.html') ? 'no-cache' : 'max-age=86400',
    });
    res.end(fs.readFileSync(fp));
  } catch (e) {
    json(res, e.message === 'bad path' ? 400 : 500, { error: e.message });
  }
});

// Prevent orphaned Video2X processes on Ctrl+C or server shutdown.
// Other unrelated Auto Clipper jobs keep their existing lifecycle rules.
process.once('SIGINT', () => {
  stopFilmProcessTree(FILM_RENDER_JOB);
  stopFilmProcessTree(FILM_HIGHLIGHTS_JOB);
  process.exit(130);
});
process.once('SIGTERM', () => {
  stopFilmProcessTree(FILM_RENDER_JOB);
  stopFilmProcessTree(FILM_HIGHLIGHTS_JOB);
  process.exit(0);
});
process.on('exit', () => {
  stopFilmProcessTree(FILM_RENDER_JOB);
  stopFilmProcessTree(FILM_HIGHLIGHTS_JOB);
});

if (DESKTOP_TOKEN) {
  server.listen(Number(PORT), '127.0.0.1', () => console.log('Auto-Clipper Desktop: http://127.0.0.1:'+PORT));
} else {
  server.listen(PORT, () => console.log(`http://localhost:${PORT}  (auth: disabled)`));
}
