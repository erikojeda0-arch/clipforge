/* ClipForge front end - plain JS, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = { sys: null, cfg: null, projects: [], cur: null, curSig: "", drawerClip: null, jobs: [] };

async function api(method, url, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(url, opt);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) throw new Error((data && (data.detail?.toString?.() || data.detail)) || `Request failed (${r.status})`);
  return data;
}

function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 9000 : 4500);
}

const fmtT = (s) => { s = Math.max(0, s || 0); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = Math.floor(s % 60);
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const fmtDur = (s) => { s = Math.round(s); return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
const fmtSize = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB";
const ago = (t) => { const d = (Date.now() / 1000 - t); if (d < 3600) return Math.max(1, Math.round(d / 60)) + " min ago";
  if (d < 86400) return Math.round(d / 3600) + " h ago"; return new Date(t * 1000).toLocaleDateString(); };
const scoreClass = (s) => s >= 70 ? "hi" : s >= 60 ? "mid" : "lo";
const opts = (obj, sel) => Object.entries(obj).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${esc(v)}</option>`).join("");

const CONTENT_TYPES = { auto: "Auto detect", gaming: "Gaming with facecam", irl: "IRL stream", podcast: "Podcast / talking", gameplay: "Gameplay, no cam" };

/* ------------------------------------------------------------------ routing */
function route() {
  const h = location.hash.slice(1) || "new";
  closeDrawer(); closeModal();
  $$(".pitem").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === "#" + h));
  $("#settingsLink").classList.toggle("active", h === "settings");
  $("#schedLink").classList.toggle("active", h === "schedule");
  if (h.startsWith("p/")) return viewProject(h.slice(2));
  if (h.startsWith("setup/")) return viewSetup(h.slice(6));
  if (h === "settings") return viewSettings();
  if (h === "schedule") return viewSchedule();
  return viewNew();
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ sidebar */
function renderSidebar() {
  const h = location.hash;
  $("#projectList").innerHTML = S.projects.map((p) => {
    const working = ["queued", "processing"].includes(p.status);
    const meta = p.status === "error" ? `<span class="bad">Needs attention</span>`
      : p.status === "setup" ? "Not started"
      : working ? esc(p.stage || "Queued")
      : `${p.clip_count} clips${p.rendered ? `, ${p.rendered} rendered` : ""}`;
    const href = p.status === "setup" ? `#setup/${p.id}` : `#p/${p.id}`;
    return `<a class="pitem ${h === href ? "active" : ""}" href="${href}">
      <span class="pname">${esc(p.name)}</span><span class="pmeta">${meta}</span>
      ${working ? `<div class="pbar"><i style="width:${Math.round((p.progress || 0) * 100)}%"></i></div>` : ""}</a>`;
  }).join("") || `<p class="muted small" style="padding:0 10px">Your videos show up here.</p>`;
  const running = S.jobs.filter((j) => j.status === "running");
  const queued = S.jobs.filter((j) => j.status === "queued");
  $("#queueInfo").innerHTML = running.length
    ? `<b>Working:</b> ${esc(running[0].label)}${queued.length ? `<br>${queued.length} more in line` : ""}` : "";
}

/* ------------------------------------------------------------------ new video */
async function viewNew() {
  const capWarn = S.sys.ffmpeg && !S.sys.captions_ok ? `<div class="errbox">${esc(S.sys.captions_fix)}</div>` : "";
  const aiWarn = !S.sys.ai_mode ? `<div class="errbox">Clip picking isn't set up on this computer yet. Install Claude Code and sign in, or add an Anthropic API key in <a href="#settings">Settings</a>. Caption-only clips still work.</div>` : "";
  $("#main").innerHTML = `
  <div class="newwrap">
    <div><h1>Clip a video</h1><p class="muted" style="margin-top:8px">Pick a recording or drop one in. You'll choose captions, layout and the rest before anything runs.</p></div>
    ${capWarn}${aiWarn}
    <div id="drop" class="drop big">
      <b>Drop a video here</b><span class="muted">or <label class="linkish">browse<input type="file" id="nFile" accept="video/*,.mkv,.flv,.ts" hidden></label></span>
    </div>
    <div class="optbox">
      <h3>Paste a link</h3>
      <div class="row" style="flex-wrap:nowrap"><input type="text" id="nLink" placeholder="https://www.youtube.com/watch?v=...   (YouTube, Twitch VOD, Kick, most sites)"><button class="btn primary" id="nLinkGo">Grab it</button></div>
      <p class="help">Downloads the video to this computer first, then you set it up like any other file.</p>
    </div>
    <div class="optbox">
      <h3>Use a file path</h3>
      <div class="row" style="flex-wrap:nowrap"><input type="text" id="nPath" placeholder="C:\\Users\\you\\Videos\\stream.mkv  or  /Users/you/Movies/stream.mp4"><button class="btn primary" id="nGo">Continue</button></div>
      <p class="help">Best for big VODs: nothing gets copied.</p>
    </div>
    <div>
      <h2>Your recordings</h2>
      <div id="lib" class="lib"><div class="lib-row muted">Looking in your folders...</div></div>
      <p class="help" id="libFolders" style="margin-top:8px"></p>
    </div>
  </div>`;
  const startPath = async (path) => {
    try { const p = await api("POST", "/api/projects", { path }); await refreshProjects(); location.hash = "setup/" + p.id; }
    catch (e) { toast(e.message, true); }
  };
  $("#nGo").onclick = () => startPath($("#nPath").value);
  $("#nLinkGo").onclick = () => startLink($("#nLink").value);
  $("#nLink").onkeydown = (e) => { if (e.key === "Enter") startLink($("#nLink").value); };
  $("#nPath").onkeydown = (e) => { if (e.key === "Enter") startPath($("#nPath").value); };
  const drop = $("#drop");
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) startUpload(f); });
  $("#nFile").onchange = (e) => { const f = e.target.files[0]; if (f) startUpload(f); };
  try {
    const lib = await api("GET", "/api/library");
    $("#libFolders").innerHTML = `Showing videos from ${lib.folders.map(esc).join(", ") || "no folders"}. Change folders in <a href="#settings">Settings</a>.`;
    $("#lib").innerHTML = lib.items.length ? lib.items.slice(0, 40).map((it, i) => `
      <div class="lib-row"><div class="lib-name" title="${esc(it.path)}">${esc(it.name)}</div>
      <div class="muted hide-sm">${ago(it.mtime)}</div><div class="muted hide-sm">${fmtSize(it.size)}</div>
      <button class="btn small ${it.added ? "" : "primary"}" data-i="${i}">${it.added ? "Clip again" : "Clip it"}</button></div>`).join("")
      : `<div class="lib-row muted">No videos found. Add your recordings folder in Settings, or drop a file above.</div>`;
    $$("#lib button").forEach((b) => b.onclick = () => startPath(lib.items[+b.dataset.i].path));
  } catch (e) { $("#lib").innerHTML = `<div class="lib-row bad">${esc(e.message)}</div>`; }
}

/* uploads keep going in the background while you set things up */
function startUpload(file) {
  const up = { file, name: file.name.replace(/\.[^.]+$/, ""), progress: 0, project: null, error: "", startOnDone: false,
               localUrl: URL.createObjectURL(file) };
  S.pending = up;
  S.setupOpts = null;
  const fd = new FormData();
  fd.append("file", file);
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/upload");
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) { up.progress = e.loaded / e.total; paintUpload(); } };
  xhr.onload = async () => {
    if (xhr.status >= 300) { up.error = (() => { try { return JSON.parse(xhr.responseText).detail; } catch { return xhr.responseText.slice(0, 200); } })(); paintUpload(); toast("Upload failed: " + up.error, true); return; }
    up.project = JSON.parse(xhr.responseText);
    up.progress = 1;
    await refreshProjects();
    if (S.pending === up && location.hash === "#setup/pending") {
      history.replaceState(null, "", "#setup/" + up.project.id);
      S.cur = up.project;
      S.setupOptsFor = up.project.id;
      onSetupProjectReady();
      if (up.startOnDone) createFromSetup();
    }
  };
  xhr.onerror = () => { up.error = "Connection lost"; paintUpload(); toast("Upload failed", true); };
  xhr.send(fd);
  location.hash = "setup/pending";
}

/* links download in the background the same way uploads do */
async function startLink(url) {
  url = (url || "").trim();
  if (!url) return;
  const btn = $("#nLinkGo"); btn.disabled = true; btn.textContent = "Checking link...";
  let rec;
  try { rec = await api("POST", "/api/link", { url }); }
  catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Grab it"; return; }
  const up = { name: rec.title, progress: 0, project: null, error: "", startOnDone: false, link: rec.id,
               localDuration: rec.duration || 0, thumb: rec.thumbnail || "", label: "Downloading" };
  S.pending = up; S.setupOpts = null;
  location.hash = "setup/pending";
  const tick = async () => {
    if (S.pending !== up) return;
    let st;
    try { st = await api("GET", "/api/link/" + rec.id); } catch (e) { up.error = e.message; paintUpload(); return; }
    up.progress = st.progress; up.label = st.speed ? `Downloading ${st.speed}` : "Downloading";
    if (st.status === "error") { up.error = st.error; paintUpload(); toast("Download failed: " + st.error, true); return; }
    if (st.status === "done") {
      up.project = st.project; up.progress = 1;
      await refreshProjects();
      if (S.pending === up && location.hash === "#setup/pending") {
        history.replaceState(null, "", "#setup/" + up.project.id);
        S.cur = up.project; S.setupOptsFor = up.project.id;
        onSetupProjectReady();
        if (up.startOnDone) createFromSetup();
      }
      return;
    }
    paintUpload();
    setTimeout(tick, 1000);
  };
  tick();
}

function lenLabel(v) {
  const ks = Array.isArray(v) ? v : [];
  return ks.length ? ks.map((k) => S.sys.clip_lengths[k]).filter(Boolean).join(", ") : S.sys.clip_length_auto || "Auto (0m-3m)";
}

/* ------------------------------------------------------------------ setup screen */
const HOOK_PREVIEW = {
  classic: { font: "CF Poppins ExtraBold", bg: "#fff", color: "#111", upper: false },
  bold: { font: "CF Anton", bg: "#FF3B5C", color: "#fff", upper: true },
  outline: { font: "CF Poppins Black", bg: "transparent", color: "#fff", stroke: "#000", upper: false },
};

function capTile(key, sel = S.setupOpts?.caption_style) {
  return `<button class="tile-opt cap ${sel === key ? "sel" : ""}" data-cap="${key}">
    <img src="/api/caption_preview/${key}.png?v=${(S.sys.preview_keys || {})[key] || ""}" loading="lazy" alt=""><video muted loop playsinline preload="none"></video>
    <span class="tile-lbl">${esc(S.sys.caption_styles[key])}</span></button>`;
}
function capKeys() { return Object.keys(S.sys.caption_styles).filter((k) => k !== "none"); }
function wireCapTiles(root, onPick) {
  $$("[data-cap]", root).forEach((b) => {
    const v = b.querySelector("video");
    if (!v) { b.onclick = () => onPick(b.dataset.cap); return; }
    b.addEventListener("mouseenter", () => { if (!v.src) v.src = `/api/caption_preview/${b.dataset.cap}.mp4?v=${(S.sys.preview_keys || {})[b.dataset.cap] || ""}`; v.hidden = false; v.currentTime = 0; v.play().catch(() => {}); });
    b.addEventListener("mouseleave", () => { v.pause(); v.hidden = true; });
    v.hidden = true;
    b.onclick = () => onPick(b.dataset.cap);
  });
}
function openStyleLibrary() {
  const keys = capKeys();
  openModal(`<div class="row" style="justify-content:space-between"><h2 style="margin:0">Caption styles</h2><span class="muted small">Hover to play. ${keys.length} styles.</span></div>
    <div class="lib-grid">${keys.map(capTile).join("")}</div>`);
  wireCapTiles($("#modal"), (k) => { S.setupOpts.caption_style = k; closeModal(); renderCapRow(); paintSummary(); });
}
function renderCapRow() {
  const el = $("#capRow");
  if (!el) return;
  const keys = capKeys();
  let shown = keys.slice(0, 7);
  if (!shown.includes(S.setupOpts.caption_style) && keys.includes(S.setupOpts.caption_style)) shown = [S.setupOpts.caption_style, ...keys.slice(0, 6)];
  el.innerHTML = shown.map(capTile).join("") + `<button class="tile-opt more" id="capMore"><b>${keys.length - shown.length} more</b><span>View all styles</span></button>`;
  wireCapTiles(el, (k) => { S.setupOpts.caption_style = k; $$("#capRow [data-cap]").forEach((x) => x.classList.toggle("sel", x.dataset.cap === k)); paintSummary(); });
  $("#capMore").onclick = openStyleLibrary;
}
function hookTile(key, o, bg) {
  const t = o.upper ? "THIS CHANGED EVERYTHING" : "This changed everything";
  const style = `font-family:'${o.font}',sans-serif;background:${o.bg};color:${o.color};${o.stroke ? `-webkit-text-stroke:5px ${o.stroke};paint-order:stroke fill;` : ""}`;
  return `<button class="tile-opt hook ${S.setupOpts.hook_style === key ? "sel" : ""}" data-hook="${key}" style="${bg}">
    <span class="hook-prev" style="${style}">${t}</span><span class="tile-lbl">${esc(S.sys.hook_styles[key])}</span></button>`;
}
const toggle = (id, on, disabled = false) => `<label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""} ${disabled ? "disabled" : ""}><span></span></label>`;

async function viewSetup(pid) {
  let project = null;
  if (pid === "pending") {
    if (!S.pending) { location.hash = "new"; return; }
    project = S.pending.project;
    if (project) { history.replaceState(null, "", "#setup/" + project.id); }
  } else {
    try { project = await api("GET", "/api/projects/" + pid); } catch (e) { $("#main").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (project.status !== "setup") { location.hash = "p/" + pid; return; }
    if (!S.pending || S.pending.project?.id !== pid) S.pending = null;
  }
  S.cur = project;
  const pr = await api("GET", "/api/presets");
  S.presetList = pr;
  if (!S.setupOpts || S.setupOptsFor !== (project?.id || "pending")) {
    const base = { ...pr.defaults, ...((pr.presets.find((x) => x.id === pr.default) || {}).options || {}) };
    S.setupOpts = { ...(project?.options && Object.keys(project.options).length ? project.options : base) };
    S.setupPreset = pr.default;
    S.setupOptsFor = project?.id || "pending";
  }
  renderSetup();
}

function setupDuration() { return S.cur?.meta?.duration || S.pending?.localDuration || 0; }

function renderSetup() {
  const o = S.setupOpts, p = S.cur, sys = S.sys;
  const name = p?.name || S.pending?.name || "Video";
  const dur = setupDuration();
  const frameBg = p ? `background-image:linear-gradient(rgba(0,0,0,.35),rgba(0,0,0,.35)),url('/api/projects/${p.id}/frame?t=${(dur * 0.4).toFixed(1)}&w=480')` : "";
  const presetOpts = Object.fromEntries(S.presetList.presets.map((x) => [x.id, x.name]));
  const brand = sys.brand || {};
  const ap = o.auto_post || { enabled: false, platforms: [], top: 5, every_hours: 6, time: "", privacy: "public" };
  const anyConn = (sys.publish?.accounts || []).some((a) => a.connected);
  const curProfile = (S.presetList.profiles || []).find((x) => x.id === S.setupProfile) || null;
  const pfLogo = !!(curProfile && curProfile.has_logo);
  $("#main").innerHTML = `
  <div class="setup-head"><a href="#new" class="back" aria-label="Back">‹</a><h1>${esc(name)}</h1></div>
  <div class="setup">
    <div class="setup-main">
      <section class="card s-video">
        <div class="s-thumb" id="sThumb">${p ? `<img src="/api/projects/${p.id}/frame?t=${(dur * 0.3).toFixed(1)}&w=640" alt="">` : S.pending.link ? (S.pending.thumb ? `<img src="${esc(S.pending.thumb)}" alt="" referrerpolicy="no-referrer">` : "") : `<video src="${S.pending.localUrl}" muted playsinline preload="metadata"></video>`}
          <div class="s-up" id="sUp"></div></div>
        <div class="s-range">
          <div class="row" style="justify-content:space-between"><h3 style="margin:0">Part to clip</h3><span class="muted small" id="rLen"></span></div>
          <div class="strip" id="strip">${p ? `<img src="/api/projects/${p.id}/filmstrip" alt="">` : ""}
            <div class="sel" id="rSel"><i class="h l" data-h="l"></i><i class="h r" data-h="r"></i></div></div>
          <div class="row times"><input type="text" id="rA" aria-label="Start"><span class="muted small">to</span><input type="text" id="rB" aria-label="End">
            <button class="btn small ghost" id="rAll">Whole video</button></div>
          <div class="grid3">
            <label class="f">Spoken language <select id="oLang">${opts(sys.languages, o.language || "")}</select></label>
            <label class="f">Video type <select id="oType">${opts(CONTENT_TYPES, o.content_type)}</select></label>
            <label class="f">Layout <select id="oLayout">${opts(sys.layouts, o.layout)}</select></label>
          </div>
        </div>
      </section>

      <section class="card s-preset">
        <div class="s-pick"><span class="ico">◉</span><div><b>Profile</b><select id="oProfile">${opts({ "": "None (global brand kit)", ...Object.fromEntries((S.presetList.profiles || []).map((x) => [x.id, x.name])) }, S.setupProfile || "")}</select></div>
          ${(S.presetList.profiles || []).length ? "" : `<a class="btn small ghost" href="#settings">Make one</a>`}</div>
        <div class="s-pick"><span class="ico">▦</span><div><b>Preset</b><select id="oPreset">${opts(presetOpts, S.setupPreset)}</select></div>
          <button class="btn small ghost" id="pSave">Save as preset</button></div>
        <div class="s-pick"><span class="ico">◆</span><div><b>Brand kit</b>
          <span class="muted small">${pfLogo ? `<img src="/api/profiles/${S.setupProfile}/logo" class="logo-mini" alt="">${esc(curProfile.name)} logo on every clip` : brand.has_logo ? `<img src="/api/brand/logo" class="logo-mini" alt="">Your logo on every clip` : `No logo yet. <a href="#settings">Add one</a>`}</span></div>
          ${toggle("oBrand", o.brand && (brand.has_logo || pfLogo), !(brand.has_logo || pfLogo))}</div>
        <p class="help" id="presetDesc"></p>
      </section>

      <section class="card opt">
        <header><div><h3>Find clips with AI</h3><p class="help">Claude reads the transcript and picks the best moments. Off = one clip of the whole part.</p></div>${toggle("oClip", o.clipping)}</header>
        <div class="opt-body" ${o.clipping ? "" : "hidden"}>
          <div class="grid3">
            <label class="f">How many clips <select id="oPicks">${opts({ 0: "Auto", 5: "5", 10: "10", 15: "15", 20: "20", 30: "30", 40: "40" }, String(o.ai_picks || 0))}</select></label>
            <label class="f">Clip length <div class="multi" id="oLen"><button type="button" class="multi-btn" id="oLenBtn">${esc(lenLabel(o.clip_length))} <span class="chev">⌄</span></button>
              <div class="multi-pop" id="oLenPop" hidden>${Object.entries(sys.clip_lengths).map(([k, v]) => `<label><input type="checkbox" value="${k}" ${(o.clip_length || []).includes(k) ? "checked" : ""}> ${esc(v)}</label>`).join("")}<p class="help" style="margin:6px 0 0">Nothing ticked = Auto, 0 to 3 minutes.</p></div></div></label>
            <label class="f">Render automatically <select id="oAuto">${opts({ 99: "All clips", 5: "Top 5", 10: "Top 10", 20: "Top 20", 0: "None, I'll pick" }, String(o.auto_render))}</select></label>
          </div>
          <label class="f">Moments to include (optional) <input type="text" id="oFocus" value="${esc(o.focus || "")}" placeholder="e.g. every time I rage, or the funniest chat moments"></label>
        </div>
      </section>

      <section class="card opt">
        <header><div><h3>Captions</h3><p class="help">Word-by-word, synced to the speech. If your video already has captions burned in, move these to the top or turn them off.</p></div>
          <div class="row" style="flex-wrap:nowrap"><select id="oCapPos" aria-label="Caption position" style="width:auto">${opts({ auto: "Auto spot", top: "Top", middle: "Middle", bottom: "Bottom" }, o.caption_position || "auto")}</select>${toggle("oCap", o.captions)}</div></header>
        <div class="opt-body tiles" id="capRow" ${o.captions ? "" : "hidden"}></div>
      </section>

      <section class="card opt">
        <header><div><h3>Hook title</h3><p class="help">Big text for the first 3 seconds, written by the AI. Edit it per clip later.</p></div>${toggle("oHook", o.hook)}</header>
        <div class="opt-body tiles" ${o.hook ? "" : "hidden"}>${Object.entries(HOOK_PREVIEW).map(([k, v]) => hookTile(k, v, frameBg)).join("")}</div>
      </section>

      <section class="card opt">
        <header><div><h3>Sound</h3></div></header>
        <div class="opt-rows">
          <div class="opt-row"><div><b>Cut long pauses</b><span class="help">Jump-cuts dead air between sentences.</span></div>${toggle("oPause", o.cut_pauses)}</div>
          <div class="opt-row"><div><b>Remove ums and uhs</b><span class="help">Cuts filler words out of the video.</span></div>${toggle("oFill", o.remove_fillers)}</div>
          <div class="opt-row"><div><b>Clean up voice</b><span class="help">Less background noise, steadier volume.</span></div>${toggle("oVoice", o.enhance_audio)}</div>
          <div class="opt-row"><div><b>Sound effects</b><span class="help">Whooshes, pops and hits on the effects below.</span></div>${toggle("oSfx", o.sfx)}</div>
        </div>
      </section>

      <section class="card opt">
        <header><div><h3>Effects</h3><p class="help">Claude picks where each effect lands, per clip.</p></div></header>
        <div class="opt-rows">
          <div class="opt-row"><div><b>AI emojis</b><span class="help">Emojis pop up on the words that match them.</span></div>${toggle("oEmoji", o.emojis)}</div>
          <div class="opt-row"><div><b>Motion graphics</b><span class="help">Big animated callouts on key moments, like "+$40K" or "NO WAY".</span></div>${toggle("oGfx", o.graphics)}</div>
          <div class="opt-row"><div><b>Auto zoom</b><span class="help">Quick punch-ins on punchlines and loud moments.</span></div>${toggle("oZoom", o.zoom)}</div>
          <div class="opt-row"><div><b>Game fit</b><span class="help">Facecam layouts: keep the whole game frame under the cam instead of cropping it, blurred fill around it.</span></div>${toggle("oGameFit", o.game_fit)}</div>
          <div class="opt-row"><div><b>Auto B-roll</b><span class="help">${sys.broll_ready ? "Stock footage cutaways from Pexels where they help." : `Needs a free Pexels key. <a href="#settings">Add it in Settings</a>.`}</span></div>${toggle("oBroll", o.broll && sys.broll_ready, !sys.broll_ready)}</div>
          <div class="opt-row"><div><b>Transitions</b><span class="help">Quick zoom on every jump cut. Pairs with "Cut long pauses".</span></div>${toggle("oTrans", o.transitions)}</div>
          <div class="opt-row"><div><b>Color fix</b><span class="help">More contrast and color, a little sharper.</span></div>${toggle("oColor", o.color_fix)}</div>
        </div>
      </section>

      <section class="card opt">
        <header><div><h3>Auto post</h3><p class="help">Posts the best clips on their own as they finish exporting, spaced out so your feed stays steady.</p></div>${toggle("oAP", ap.enabled, !anyConn)}</header>
        <div class="opt-rows" id="apRows" ${ap.enabled ? "" : "hidden"}>
          <div class="opt-row"><div><b>Where</b><span class="help">${anyConn ? "Only connected accounts show. " : ""}Connect accounts in <a href="#settings">Settings</a>.</span></div>
            <div class="row" style="gap:12px;flex-wrap:wrap;justify-content:flex-end">${accountChecks("apPlat", ap.platforms)}</div></div>
          <div class="opt-row"><div><b>How many</b><span class="help">The top clips by score. The rest wait for you.</span></div><input type="number" id="apTop" min="1" max="60" value="${ap.top}" style="width:80px"></div>
          <div class="opt-row"><div><b>Spacing</b><span class="help">Hours between posts.</span></div><input type="number" id="apEvery" min="0.5" max="168" step="0.5" value="${ap.every_hours}" style="width:80px"></div>
          <div class="opt-row"><div><b>First post at</b><span class="help">Leave blank to start an hour after the first export.</span></div><input type="time" id="apTime" value="${esc(ap.time || "")}"></div>
          <div class="opt-row"><div><b>YouTube visibility</b><span class="help">Stays private until your Google API project passes YouTube's audit.</span></div><select id="apPriv" style="width:140px">${opts({ private: "Private", unlisted: "Unlisted", public: "Public" }, ap.privacy)}</select></div>
        </div>
      </section>
    </div>

    <aside class="setup-side"><div class="card summary" id="sum"></div></aside>
  </div>`;
  wireSetup();
  renderCapRow();
  initRange();
  paintUpload();
  paintSummary();
  presetDesc();
  if (!p && S.pending && !S.pending.link) {
    const v = $("#sThumb video");
    v.addEventListener("loadedmetadata", () => { S.pending.localDuration = v.duration; v.currentTime = Math.min(v.duration * 0.3, 30); initRange(); paintSummary(); });
  }
}

function applyProfile(pfId) {
  const pf = (S.presetList.profiles || []).find((x) => x.id === pfId);
  S.setupProfile = pf ? pf.id : "";
  const o = S.setupOpts;
  if (pf) {
    if (pf.preset_id && S.presetList.presets.find((x) => x.id === pf.preset_id) && pf.preset_id !== S.setupPreset) {
      const ps = S.presetList.presets.find((x) => x.id === pf.preset_id);
      S.setupOpts = { ...S.presetList.defaults, ...(ps.options || {}), range: o.range };
      S.setupPreset = pf.preset_id;
    }
    const ap = pf.auto_post || {};
    S.setupOpts.auto_post = { enabled: ap.enabled !== false && pf.accounts.length > 0, platforms: pf.accounts.slice(), top: ap.top || 5, every_hours: ap.every_hours || 6, time: ap.time || "", privacy: ap.privacy || "public" };
    S.setupOpts.brand = true;
  }
  renderSetup();
}

function presetDesc() {
  const ps = S.presetList.presets.find((x) => x.id === S.setupPreset);
  const el = $("#presetDesc");
  if (el) el.textContent = ps ? ps.description || "" : "";
}

function wireSetup() {
  const o = S.setupOpts;
  const on = (id, ev, fn) => { const el = $("#" + id); if (el) el.addEventListener(ev, fn); };
  const bindSel = (id, key, num = false) => on(id, "change", (e) => { o[key] = num ? +e.target.value : e.target.value; paintSummary(); });
  bindSel("oLang", "language"); bindSel("oType", "content_type"); bindSel("oLayout", "layout");
  bindSel("oPicks", "ai_picks", true); bindSel("oAuto", "auto_render", true);
  on("oLenBtn", "click", (e) => { e.preventDefault(); $("#oLenPop").hidden = !$("#oLenPop").hidden; });
  $$("#oLenPop input").forEach((i) => i.onchange = () => { o.clip_length = $$("#oLenPop input:checked").map((x) => x.value); $("#oLenBtn").firstChild.textContent = lenLabel(o.clip_length) + " "; paintSummary(); });
  document.addEventListener("click", (e) => { const pop = $("#oLenPop"); if (pop && !pop.hidden && !e.target.closest("#oLen")) pop.hidden = true; });
  bindSel("oCapPos", "caption_position");
  on("oFocus", "input", (e) => { o.focus = e.target.value; });
  const bindTog = (id, key, section) => on(id, "change", (e) => {
    o[key] = e.target.checked;
    if (section) { const body = e.target.closest(".opt").querySelector(".opt-body"); if (body) body.hidden = !e.target.checked; }
    if (key === "clipping" && !e.target.checked) o.auto_render = Math.max(1, o.auto_render || 1);
    paintSummary();
  });
  bindTog("oClip", "clipping", true); bindTog("oCap", "captions", true); bindTog("oHook", "hook", true);
  bindTog("oPause", "cut_pauses"); bindTog("oFill", "remove_fillers"); bindTog("oVoice", "enhance_audio"); bindTog("oBrand", "brand");
  bindTog("oSfx", "sfx"); bindTog("oEmoji", "emojis"); bindTog("oGfx", "graphics"); bindTog("oZoom", "zoom"); bindTog("oGameFit", "game_fit");
  const apSync = () => { o.auto_post = { enabled: $("#oAP").checked, platforms: $$("input[name=apPlat]:checked").map((i) => i.value), top: +$("#apTop").value || 5, every_hours: +$("#apEvery").value || 6, time: $("#apTime").value, privacy: $("#apPriv").value }; $("#apRows").hidden = !o.auto_post.enabled; paintSummary(); };
  on("oAP", "change", apSync); $$("input[name=apPlat]").forEach((i) => i.onchange = apSync);
  ["apTop", "apEvery", "apTime", "apPriv"].forEach((id) => on(id, "change", apSync));
  bindTog("oBroll", "broll"); bindTog("oTrans", "transitions"); bindTog("oColor", "color_fix");
  $$("[data-hook]").forEach((b) => b.onclick = () => { o.hook_style = b.dataset.hook; $$("[data-hook]").forEach((x) => x.classList.toggle("sel", x === b)); });
  on("oPreset", "change", (e) => {
    const ps = S.presetList.presets.find((x) => x.id === e.target.value);
    const keepRange = o.range, keepAp = o.auto_post;
    S.setupOpts = { ...S.presetList.defaults, ...(ps?.options || {}), range: keepRange, auto_post: keepAp };
    S.setupPreset = e.target.value;
    renderSetup();
  });
  on("oProfile", "change", (e) => applyProfile(e.target.value));
  on("pSave", "click", async () => {
    const name = prompt("Name this preset (it saves everything except the range):", "My preset");
    if (!name) return;
    try {
      const entry = await api("POST", "/api/presets", { name, options: o });
      S.presetList = await api("GET", "/api/presets");
      S.setupPreset = entry.id;
      const sel = $("#oPreset");
      sel.innerHTML = opts(Object.fromEntries(S.presetList.presets.map((x) => [x.id, x.name])), entry.id);
      toast(`Saved preset "${entry.name}"`);
      if (confirm("Use this preset by default for new videos?")) { await api("POST", "/api/presets/default", { id: entry.id }); toast("It's your default now"); }
    } catch (e) { toast(e.message, true); }
  });
}

function initRange() {
  const dur = setupDuration();
  const o = S.setupOpts;
  const strip = $("#strip"), sel = $("#rSel");
  if (!strip) return;
  if (!dur) { sel.style.left = "0%"; sel.style.width = "100%"; $("#rA").value = "0:00"; $("#rB").value = "--:--"; return; }
  let [a, b] = o.range || [0, dur];
  const paint = () => {
    sel.style.left = (a / dur * 100) + "%";
    sel.style.width = ((b - a) / dur * 100) + "%";
    if (document.activeElement !== $("#rA")) $("#rA").value = fmtT(a);
    if (document.activeElement !== $("#rB")) $("#rB").value = fmtT(b);
    $("#rLen").textContent = `${fmtT(b - a)} of ${fmtT(dur)}`;
    o.range = (a <= 0.5 && b >= dur - 0.5) ? null : [Math.round(a * 10) / 10, Math.round(b * 10) / 10];
    paintSummary();
  };
  let drag = null;
  sel.querySelectorAll(".h").forEach((h) => h.addEventListener("pointerdown", (e) => { e.preventDefault(); drag = h.dataset.h; strip.setPointerCapture(e.pointerId); }));
  strip.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const r = strip.getBoundingClientRect();
    const t = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * dur;
    if (drag === "l") a = Math.min(t, b - 5); else b = Math.max(t, a + 5);
    a = Math.max(0, a); b = Math.min(dur, b);
    paint();
  });
  strip.addEventListener("pointerup", () => drag = null);
  const parse = (v) => { const parts = v.trim().split(":").map(Number); if (parts.some(isNaN)) return null; return parts.reduce((acc, x) => acc * 60 + x, 0); };
  $("#rA").onchange = (e) => { const v = parse(e.target.value); if (v !== null) { a = Math.max(0, Math.min(v, b - 5)); } paint(); };
  $("#rB").onchange = (e) => { const v = parse(e.target.value); if (v !== null) { b = Math.min(dur, Math.max(v, a + 5)); } paint(); };
  $("#rAll").onclick = () => { a = 0; b = dur; paint(); };
  paint();
}

function onSetupProjectReady() {
  const p = S.cur;
  if (!$("#sThumb")) return;
  const dur = p.meta.duration;
  $("#strip").insertAdjacentHTML("afterbegin", `<img src="/api/projects/${p.id}/filmstrip" alt="">`);
  initRange();
  paintUpload();
  paintSummary();
  $$(".tile-opt.hook").forEach((t) => t.style.backgroundImage = `linear-gradient(rgba(0,0,0,.35),rgba(0,0,0,.35)),url('/api/projects/${p.id}/frame?t=${(dur * 0.4).toFixed(1)}&w=480')`);
}

function paintUpload() {
  const el = $("#sUp");
  if (!el) return;
  const up = S.pending;
  if (!up || up.project && up.progress >= 1) { el.hidden = true; return; }
  el.hidden = false;
  const verb = up.link ? (up.label || "Downloading") : "Uploading";
  el.innerHTML = up.error ? `<span class="bad">${up.link ? "Download" : "Upload"} failed: ${esc(up.error)}</span>` : `${verb} ${Math.round(up.progress * 100)}%<div class="progress"><i style="width:${up.progress * 100}%"></i></div>`;
  paintSummary();
}

function estimateMinutes() {
  const o = S.setupOpts, sys = S.sys, dur = setupDuration();
  if (!dur) return null;
  const span = o.range ? o.range[1] - o.range[0] : dur;
  const tx = (o.clipping || o.captions || o.cut_pauses || o.remove_fillers) ? span / (sys.cuda ? 40 : sys.platform === "darwin" ? 7 : 4) : 0;
  const ai = o.clipping ? Math.max(15, Math.ceil(span / 1500) * 20) : 0;
  const n = o.clipping ? Math.min(o.auto_render || 0, o.ai_picks || Math.max(3, Math.round(span / 300))) : 1;
  const mids = { u30: 20, "30_59": 45, "60_89": 75, "90_3m": 130, "3_5m": 240, "5_10m": 450, "10_15m": 750 };
  const picked = (o.clip_length || []).map((k) => mids[k]).filter(Boolean);
  const avgLen = o.clipping ? (picked.length ? picked.reduce((a, b) => a + b, 0) / picked.length : 45) : span;
  const perClip = avgLen * (sys.hw_encoder ? 0.6 : 1.4) + 8;
  return Math.max(1, Math.round((tx + ai + n * perClip) / 60));
}

function paintSummary() {
  const el = $("#sum");
  if (!el) return;
  const o = S.setupOpts, sys = S.sys, dur = setupDuration();
  const span = dur ? (o.range ? o.range[1] - o.range[0] : dur) : 0;
  const up = S.pending;
  const uploading = up && !up.project;
  const est = estimateMinutes();
  const aiLabel = { claude_code: "Claude Code (your plan)", api: "Anthropic API key", mock: "Test mode", "": "Not set up" }[sys.ai_mode || ""];
  const needAi = o.clipping && !sys.ai_mode;
  const rows = [
    ["Video", dur ? fmtT(dur) : "Reading..."],
    ["Clipping", dur ? (o.range ? `${fmtT(span)} (${fmtT(o.range[0])} to ${fmtT(o.range[1])})` : "Whole video") : "-"],
    ["Profile", ((S.presetList.profiles || []).find((x) => x.id === S.setupProfile) || {}).name || "None"],
    ["Clips", o.clipping ? `${o.ai_picks ? o.ai_picks : "Auto"}, ${lenLabel(o.clip_length)}` : "1, the whole part"],
    ["Auto post", o.auto_post?.enabled && o.auto_post.platforms.length ? `Top ${o.auto_post.top} to ${o.auto_post.platforms.map((k) => accountLabel(k).split(" · ")[0]).join(", ")}, every ${o.auto_post.every_hours}h` : "Off"],
    ["Auto render", o.auto_render ? (o.auto_render >= 99 ? "All" : `Top ${o.auto_render}`) : "None"],
    ["Captions", o.captions ? S.sys.caption_styles[o.caption_style] : "Off"],
    ["Hook title", o.hook ? S.sys.hook_styles[o.hook_style] : "Off"],
    ["Sound", [o.cut_pauses && "cut pauses", o.remove_fillers && "no ums", o.enhance_audio && "clean voice", o.sfx && "sound effects"].filter(Boolean).join(", ") || "As recorded"],
    ["Effects", [o.emojis && "emojis", o.graphics && "callouts", o.zoom && "zooms", o.broll && "B-roll", o.transitions && "transitions", o.color_fix && "color"].filter(Boolean).join(", ") || "None"],
  ];
  el.innerHTML = `<h3>Summary</h3>
    <dl class="sumlist">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <div class="sum-total"><span>Cost</span><b>$0</b></div>
    <p class="help">${est ? `Takes about ${est} min on this computer.` : ""} AI picks with ${aiLabel}.</p>
    ${needAi ? `<p class="bad small">Clip picking isn't set up. Turn off "Find clips with AI" or set it up in <a href="#settings">Settings</a>.</p>` : ""}
    <button class="btn primary block big" id="sGo" ${needAi || (up && up.error) ? "disabled" : ""}>${uploading ? (up.startOnDone ? `Starts after ${up.link ? "download" : "upload"} (${Math.round(up.progress * 100)}%)` : "Create clips") : "Create clips"}</button>`;
  $("#sGo").onclick = () => {
    if (uploading) { up.startOnDone = true; paintSummary(); toast(`It'll start as soon as the ${up.link ? "download" : "upload"} finishes`); return; }
    createFromSetup();
  };
}

async function createFromSetup() {
  const p = S.cur;
  if (!p) return;
  try {
    await api("POST", `/api/projects/${p.id}/start`, { options: S.setupOpts, preset: S.setupPreset, profile: S.setupProfile || null });
    S.pending = null; S.setupOpts = null;
    await refreshProjects();
    location.hash = "p/" + p.id;
    poll();
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ project */
async function viewProject(pid) {
  try { S.cur = await api("GET", "/api/projects/" + pid); } catch (e) { $("#main").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (S.cur.status === "setup") { location.hash = "setup/" + pid; return; }
  await ensurePresets();
  S.curSig = "";
  const p = S.cur;
  const cfg = S.cfg;
  $("#main").innerHTML = `
    <div class="ptop">
      <div class="crumb"><a href="#new">My projects</a><span>/</span>${I.film}<b id="pName">${esc(p.name)}</b></div>
      <label class="search">${I.search}<input type="search" id="pFind" placeholder="Find keywords or moments..."><kbd>⌘ K</kbd></label>
      <div class="spacer"></div>
      <button class="tbtn" id="pRe" title="Re-run the AI pick">${I.sparkle} Find again</button>
      <button class="tbtn" id="pDel" title="Delete project">${I.trash}</button>
    </div>
    <div id="pStatus"></div>
    <div class="secbar">
      <div class="vtog"><button class="on" title="Grid">${I.grid}</button></div>
      <span class="sect">Original clips<span class="count" id="pCount"></span></span>
      <span class="chip">${I.grid} ${esc(presetName(p))}</span>${profileName(p) ? `<span class="chip">◉ ${esc(profileName(p))}</span>` : ""}
      <div class="spacer"></div>
      <button class="tbtn boxed" id="tAll" title="Export every clip that isn't exported yet">${I.check} Export all</button>
      <button class="tbtn" id="tLay">${I.filter} Layout</button>
      <button class="tbtn" id="tCap">${I.sort} Captions</button>
      <button class="tbtn" id="tCam" title="Pick where your facecam and the gameplay are">${I.cam} Facecam</button>
    </div>
    <div class="toolbar" id="pTools" hidden>
      <label class="f">Layout <select id="tLayout">${opts(S.sys.layouts, p.layout)}</select></label>
      <label class="f">Captions <select id="tStyle">${opts(S.sys.caption_styles, p.caption_style)}</select></label>
      <div class="spacer"></div>
      <label class="f" style="min-width:120px">Export score ≥ <input type="number" id="tMin" value="${cfg.clips.auto_render_min_score}" min="0" max="100"></label>
      <p class="help" style="margin:0">Changing these applies to clips you export after.</p>
    </div>
    <div id="pClips" class="clips"></div>`;
  const tools = $("#pTools");
  $("#tLay").onclick = () => { tools.hidden = !tools.hidden; $("#tLayout").focus(); };
  $("#tCap").onclick = () => { tools.hidden = !tools.hidden; $("#tStyle").focus(); };
  $("#pFind").oninput = (e) => { S.find = e.target.value.trim().toLowerCase(); paintProject(true); };
  document.addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "k" && $("#pFind")) { e.preventDefault(); $("#pFind").focus(); } });
  $("#tLayout").onchange = (e) => patchProject({ layout: e.target.value }, "Layout saved. Re-render clips to apply.");
  $("#tStyle").onchange = (e) => patchProject({ caption_style: e.target.value }, "Caption style saved. Re-render clips to apply.");
  $("#tCam").onclick = () => openFacecam();
  $("#tAll").onclick = async () => {
    try { const js = await api("POST", `/api/projects/${p.id}/render_all`, { min_score: +$("#tMin").value }); toast(js.length ? `Rendering ${js.length} clip(s)` : "Nothing new to render at that score"); poll(); }
    catch (e) { toast(e.message, true); }
  };
  $("#pRe").onclick = () => openReprocess();
  $("#pDel").onclick = async () => {
    if (!confirm("Delete this project and its rendered clips? Your original video stays where it is.")) return;
    await api("DELETE", "/api/projects/" + p.id); await refreshProjects(); location.hash = "new";
  };
  paintProject();
}

async function patchProject(body, msg) {
  try { S.cur = await api("PATCH", "/api/projects/" + S.cur.id, body); if (msg) toast(msg); paintProject(true); }
  catch (e) { toast(e.message, true); }
}

function paintProject(force = false) {
  const p = S.cur;
  if (!p || !$("#pClips")) return;
  const sig = JSON.stringify([p.status, p.progress, p.stage, p.error, p.layout, p.clips.map((c) => [c.id, c.status, c.progress, c.title, c.start, c.end, c.render_ver, c.stale, c.score])]);
  if (!force && sig === S.curSig) return;
  S.curSig = sig;
  const m = p.meta || {};
  const an = p.analysis || {};
  const lay = p.layout === "auto" && an.layout ? `auto: ${S.sys.layouts[an.layout] || an.layout}` : (S.sys.layouts[p.layout] || p.layout);
  $("#pName").title = m.duration ? `${fmtT(m.duration)} long, ${m.width}x${m.height}. Layout ${lay}.` : "";
  const effLay = p.layout === "auto" ? an.layout : p.layout;
  $("#tCam").hidden = !(String(effLay || "").startsWith("facecam") || effLay === "gameplay_crop");
  $("#pCount").textContent = ` (${p.clips.length})`;
  const st = $("#pStatus");
  if (["queued", "processing"].includes(p.status)) {
    st.innerHTML = `<div class="status-line"><div class="row" style="justify-content:space-between;margin-bottom:6px"><span>${esc(p.stage || "Waiting in line")}</span><span class="muted">${Math.round((p.progress || 0) * 100)}%</span></div><div class="progress"><i style="width:${(p.progress || 0) * 100}%"></i></div>
      <p class="help" style="margin-top:8px">${p.stage?.startsWith("Transcrib") ? "Transcribing is the long part. A 3 hour VOD takes a few minutes on your GPU." : ""}</p></div>`;
  } else if (p.status === "error") {
    st.innerHTML = `<div class="errbox"><b>That didn't finish.</b>\n${esc(p.error)}\n\n<button class="btn small" id="pRetry">Try again</button></div>`;
    $("#pRetry").onclick = () => reprocess("all");
  } else st.innerHTML = "";

  let clips = [...p.clips].sort((a, b) => (b.score || 0) - (a.score || 0));
  if (S.find) clips = clips.filter((c) => [c.title, c.hook_text, c.reason, c.description, (c.keywords || []).join(" ")].join(" ").toLowerCase().includes(S.find));
  $("#pClips").innerHTML = clips.length ? clips.map(tileHTML).join("") : S.find ? `<div class="empty" style="grid-column:1/-1">No clips match "${esc(S.find)}".</div>`
    : (p.status === "ready" ? `<div class="empty" style="grid-column:1/-1">Claude didn't find clips worth posting. Try "Find clips again" with a hint about what to look for.</div>` : "");
  $$("#pClips .tile").forEach((t) => {
    t.onclick = (e) => { if (e.target.closest(".acts")) return; openClip(t.dataset.id); };
    const id = t.dataset.id;
    const a = t.querySelector(".acts");
    a.querySelector("[data-a=post]").onclick = () => openPost(id);
    a.querySelector("[data-a=cut]").onclick = () => openClip(id);
    const v = t.querySelector("video");
    if (v) {  // like Opus: rendered clips play on hover
      t.addEventListener("mouseenter", () => { if (!v.src) v.src = v.dataset.src; v.play().catch(() => {}); });
      t.addEventListener("mouseleave", () => { v.pause(); });
    }
  });
}

function profileName(p) { const pf = (S.presetList?.profiles || []).find((x) => x.id === p.profile_id); return pf ? pf.name : ""; }
function presetName(p) {
  const ps = (S.presetList?.presets || []).find((x) => x.id === (p.preset_id || "clip_long"));
  const fx = ["emojis", "graphics", "zoom", "broll"].filter((k) => p.options?.[k]).length;
  return `${ps ? ps.name : "Clip long video"}${fx ? ` (${fx} feature${fx > 1 ? "s" : ""})` : ""}`;
}

const I = {
  film: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9l5 3-5 3z" fill="currentColor"/></svg>`,
  search: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>`,
  grid: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/></svg>`,
  check: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>`,
  filter: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 5h16l-6 8v6l-4-2v-4z"/></svg>`,
  sort: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 7h10M4 12h7M4 17h4M18 7v10m0 0l-3-3m3 3l3-3"/></svg>`,
  cam: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="7" width="13" height="10" rx="2"/><path d="M16 11l5-3v8l-5-3"/></svg>`,
  sparkle: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z"/></svg>`,
  trash: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>`,
  cal: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>`,
  dl: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 4v11m0 0l-4-4m4 4l4-4M4 19h16"/></svg>`,
  cut: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M8 7.5L20 18M8 16.5L20 6"/></svg>`,
  cube: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/></svg>`,
};

function tileHTML(c) {
  const p = S.cur;
  const rendered = c.status === "rendered";
  const busy = ["queued", "rendering"].includes(c.status);
  const badge = rendered ? (c.stale ? `<span class="badge work">Edited</span>` : ``)
    : busy ? `<span class="badge work">${c.status === "queued" ? "In line" : Math.round((c.progress || 0) * 100) + "%"}</span>`
    : c.status === "error" ? `<span class="badge err">Failed</span>` : `<span class="badge">Not exported</span>`;
  const img = `/api/projects/${p.id}/clips/${c.id}/thumb?v=${c.render_ver || 0}`;
  const media = rendered
    ? `<video muted loop playsinline preload="none" poster="${img}" data-src="/api/projects/${p.id}/clips/${c.id}/video?v=${c.render_ver || 0}"></video>`
    : `<img loading="lazy" src="${img}" alt="">`;
  return `<div class="tile" data-id="${c.id}" tabindex="0">
    <div class="frame ${rendered ? "" : "src"}"><div class="bgblur" style="background-image:url('${img}')"></div><div class="vid">${media}</div>
      <span class="cube">${I.cube}</span>${badge}
      <span class="dur">00:00<span>${fmtDur(c.end - c.start)}</span></span>
      ${busy ? `<div class="bar"><i style="width:${(c.progress || 0) * 100}%"></i></div>` : ""}</div>
    <div class="trow"><div class="score ${scoreClass(c.score || 0)}">${c.score || "–"}</div>
      <div class="acts"><button data-a="post" title="Post or schedule" ${rendered ? "" : "disabled"}>${I.cal}</button>
      <a class="dlbtn" ${rendered ? `href="/api/projects/${p.id}/clips/${c.id}/video?download=1"` : ""} title="Download"><button data-a="dl" ${rendered ? "" : "disabled"}>${I.dl}</button></a>
      <button data-a="cut" title="Edit">${I.cut}</button></div></div>
    <div class="ttl">${esc(c.title)}</div><div class="meta">at ${fmtT(c.start)}</div></div>`;
}

async function reprocess(stage, extra = {}) {
  try { await api("POST", `/api/projects/${S.cur.id}/reprocess`, { stage, ...extra }); toast("Started"); poll(); }
  catch (e) { toast(e.message, true); }
}

function openReprocess() {
  const p = S.cur;
  openModal(`<h2>Find clips again</h2>
    <p class="muted">Re-runs the AI pick on the existing transcript (fast). Rendered clips are kept.</p>
    <div style="display:grid;gap:12px;margin:14px 0">
      <label class="f">What kind of video <select id="rType">${opts(CONTENT_TYPES, p.content_type || "auto")}</select></label>
      <label class="f">What should Claude look for? <input type="text" id="rFocus" value="${esc(p.focus || "")}" placeholder="e.g. clutch plays and funny chat moments"></label>
      <label class="check"><input type="checkbox" id="rFull"> Start over completely (transcribe again)</label>
    </div>
    <div class="row" style="justify-content:flex-end"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="rGo">Find clips</button></div>`, true);
  $("#rGo").onclick = () => { reprocess($("#rFull").checked ? "all" : "select", { focus: $("#rFocus").value, content_type: $("#rType").value }); closeModal(); };
}

/* ------------------------------------------------------------------ clip editor (live preview, like Opus) */
let ED = null;   // { live, c, pid, cid, dirty, tab, busy }

function fmtClock(s) { s = Math.max(0, s || 0); return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}.${String(Math.floor((s % 1) * 10))}`; }

const FX_LIST = [
  ["emojis", "AI emojis", "Pops an emoji on key words"], ["zoom", "Zoom punch-ins", "Zooms in on big moments"],
  ["graphics", "Callouts", "Big word stickers on hype lines"], ["broll", "Auto B-roll", "Cutaways from Pexels (needs key)"],
  ["transitions", "Transitions", "Zoom bumps at every cut"], ["color_fix", "Color fix", "Contrast, saturation, sharpen"],
  ["cut_pauses", "Cut pauses", "Removes silent gaps"], ["remove_fillers", "Remove ums", "Drops um, uh, erm"],
  ["sfx", "Sound effects", "Whoosh, pop, ding, boom"], ["enhance_audio", "Clean voice", "Noise cut + compressor (export only)"],
  ["logo", "Brand logo", "Your logo from Settings"],
  ["game_fit", "Game fit", "Facecam layouts: whole game frame, no crop, blurred fill"],
];

async function openClip(cid) {
  const p = S.cur;
  const c = p.clips.find((x) => x.id === cid);
  if (!c) return;
  if (ED) { ED.live.destroy(); ED = null; }
  S.drawerClip = cid;
  const d = $("#drawer");
  d.hidden = false;
  const lay = { "": `Project default (${S.sys.layouts[(p.layout === "auto" && p.analysis?.layout) ? p.analysis.layout : p.layout] || p.layout})`, ...Object.fromEntries(Object.entries(S.sys.layouts).filter(([k]) => k !== "auto")) };
  const pos = { auto: "Auto", top: "Top", middle: "Middle", bottom: "Bottom" };
  $(".drawer-panel", d).innerHTML = `
    <div class="ed-top"><div><h2 style="margin:0">${esc(c.title)}</h2><div class="muted small" id="eSub">Loading preview...</div></div><div class="row">
      <button class="btn ghost" id="eDel">Delete clip</button><button class="btn" data-close>Close</button></div></div>
    <div class="ed">
      <div class="live">
        <div class="phone"><canvas id="eCanvas" width="1080" height="1920"></canvas><div class="tap" id="eTap"><div class="big-play" id="eBigPlay"></div></div><div class="busy" id="eBusy">Preparing preview...</div></div>
        <div class="transport">
          <button class="btn" id="ePlay" title="Space">Play</button>
          <span class="tm" id="eTime">0:00.0 / 0:00.0</span>
          <div class="spacer"></div>
          <div class="seg" id="eView"><button class="on" data-v="live">Live</button><button data-v="final" ${c.status === "rendered" ? "" : "disabled"}>Exported</button></div>
        </div>
        <div class="tl" id="eTl"><div class="wv" id="eWv"></div><div class="gap" id="eGapL"></div><div class="gap" id="eGapR"></div><div class="keep" id="eKeep"></div><div class="hnd" id="eHs"></div><div class="hnd" id="eHe"></div><div class="ph" id="ePh"></div><span class="lbl" id="eTlLbl"></span></div>
        <p class="help" style="margin-top:6px">Drag the green handles to trim. Click the bar to scrub. Space plays.</p>
        <div class="row" style="margin-top:10px;flex-wrap:wrap" id="eBtns"></div>
        <div class="subscores">
          <div class="sub"><b>${c.hook}</b><span>Hook</span></div><div class="sub"><b>${c.flow}</b><span>Flow</span></div>
          <div class="sub"><b>${c.value}</b><span>Value</span></div><div class="sub"><b>${c.trend}</b><span>Trend</span></div></div>
        <p class="reason">${esc(c.reason || "")}</p>
        <div class="posts small" id="ePosts"></div>
      </div>
      <div>
        <div class="ed-tabs" id="eTabs"><button class="on" data-t="captions">Captions</button><button data-t="look">Layout & effects</button><button data-t="hook">Hook & title</button><button data-t="post">Post text</button></div>
        <div class="ed-pane" data-p="captions">
          <h3>Style</h3>
          <div class="caprow compact" id="eCapRow"></div>
          <div class="grid2" style="margin-top:12px">
            <label class="f">Position <select id="ePos">${opts(pos, c.caption_position || p.caption_position || "auto")}</select></label>
            <label class="f">Highlight words <input type="text" id="eKw" value="${esc((c.keywords || []).join(", "))}" placeholder="words to color"></label>
          </div>
          <h3 style="margin-top:16px">Transcript <span class="muted" style="font-weight:400">— click a word to fix it, hide it or cut it from the video; click a pause to cut it</span></h3>
          <div class="wordfix" id="eWords">Loading...</div>
        </div>
        <div class="ed-pane" data-p="look" hidden>
          <label class="f">Layout <select id="eLayout">${opts(lay, c.layout || "")}</select></label>
          <h3 style="margin-top:16px">Effects</h3>
          <div class="fxgrid" id="eFx"></div>
          <p class="pill-note" id="eFxNote" hidden></p>
        </div>
        <div class="ed-pane" data-p="hook" hidden>
          <label class="f">Clip title (for you) <input type="text" id="eTitle" value="${esc(c.title)}"></label>
          <div class="row" style="margin-top:14px;align-items:center;gap:10px"><h3 style="margin:0">On-screen hook (first ${S.cfg.render.hook_seconds || 3}s)</h3>${toggle("eHookOn", c.show_hook ?? (p.options?.hook ?? true))}</div>
          <label class="f" style="margin-top:8px"><input type="text" id="eHook" value="${esc(c.hook_text || "")}" placeholder="Big text at the top of the clip"></label>
          <div class="row" style="margin-top:10px;gap:8px" id="eHookStyles">${Object.entries(S.sys.hook_styles).map(([k, v]) => `<button class="btn small ${(c.hook_style || p.options?.hook_style || "headline") === k ? "primary" : ""}" data-hs="${k}">${esc(v)}</button>`).join("")}</div>
        </div>
        <div class="ed-pane" data-p="post" hidden>
          <label class="f">Description <textarea id="eDesc" rows="4">${esc(c.description || "")}</textarea></label>
          <label class="f" style="margin-top:10px">Hashtags <input type="text" id="eTags" value="${esc((c.hashtags || []).join(" "))}"></label>
        </div>
        <div class="row" style="margin-top:22px;justify-content:flex-end;gap:10px;align-items:center">
          <span class="muted small" id="eDirty"></span>
          <button class="btn" id="eSave">Save</button>
          <button class="btn primary" id="eRender">Export clip</button>
        </div>
      </div>
    </div>`;
  paintPosts(c);
  paintClipBtns(c);
  $$("#eTabs button").forEach((b) => b.onclick = () => { $$("#eTabs button").forEach((x) => x.classList.toggle("on", x === b)); $$(".ed-pane").forEach((pn) => pn.hidden = pn.dataset.p !== b.dataset.t); });
  $("#eDel").onclick = async () => { if (!confirm("Delete this clip?")) return; await api("DELETE", `/api/projects/${p.id}/clips/${cid}`); closeDrawer(); refreshCurrent(); };

  const live = new CFLive.Live($("#eCanvas"));
  ED = { live, c, pid: p.id, cid, dirty: false, view: "live" };
  try {
    await live.load(p.id, cid);
  } catch (e) { $("#eBusy").textContent = "Preview failed: " + e.message; return; }
  if (!ED || ED.cid !== cid) { live.destroy(); return; }
  $("#eBusy").hidden = true;
  const st = live.state;
  $("#eSub").textContent = `${S.sys.layouts[live.layout] || live.layout} · ${fmtT(st.start)} to ${fmtT(st.end)}`;

  // ---- captions tab
  const paintCaps = () => {
    const el = $("#eCapRow"); const keys = capKeys();
    let shown = keys.slice(0, 6);
    if (!shown.includes(st.style) && keys.includes(st.style)) shown = [st.style, ...keys.slice(0, 5)];
    el.innerHTML = shown.map((k) => capTile(k, st.style)).join("") + `<button class="tile-opt more" id="eCapMore"><b>${keys.length - shown.length + (st.style === "none" ? 0 : 0)} more</b><span>All styles</span></button><button class="tile-opt more ${st.style === "none" ? "sel" : ""}" data-cap="none"><b>Off</b><span>No captions</span></button>`;
    wireCapTiles(el, (k) => { live.set({ style: k }); markDirty(); paintCaps(); });
    $("#eCapMore").onclick = () => {
      openModal(`<div class="row" style="justify-content:space-between"><h2 style="margin:0">Caption styles</h2><span class="muted small">Hover to play.</span></div><div class="lib-grid">${keys.map((k) => capTile(k, st.style)).join("")}</div>`);
      wireCapTiles($("#modal"), (k) => { live.set({ style: k }); markDirty(); closeModal(); paintCaps(); });
    };
  };
  paintCaps();
  $("#ePos").onchange = (e) => { live.set({ position: e.target.value }); markDirty(); };
  $("#eKw").oninput = (e) => { live.set({ keywords: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) }); markDirty(); };
  const inCut = (w) => (st.cuts || []).some(([a, b]) => w.s >= a - 0.02 && w.e <= b + 0.02);
  const paintWords = () => {
    const el = $("#eWords");
    const ws = live.data.words.filter((w) => w.s >= st.start - 0.05 && w.e <= st.end + 0.2);
    const parts = [];
    ws.forEach((w, i) => {
      const k = w.s.toFixed(2); const ed = k in st.wordEdits; const t = ed ? st.wordEdits[k] : w.w;
      const cls = inCut(w) ? "cut" : ed ? (t ? "edited" : "hidden") : "";
      parts.push(`<span data-k="${k}" data-s="${w.s}" data-e="${w.e}" class="${cls}" title="Click for options">${esc(t || w.w)}</span>`);
      const nx = ws[i + 1];
      if (nx && nx.s - w.e >= 0.4) {
        const gapCut = (st.cuts || []).some(([a, b]) => a <= w.e + 0.05 && b >= nx.s - 0.05);
        parts.push(`<i class="gap ${gapCut ? "cut" : ""}" data-a="${w.e}" data-b="${nx.s}" title="${gapCut ? "Pause removed, click to keep it" : "Pause, click to cut it"}">${(nx.s - w.e).toFixed(1)}s</i>`);
      }
    });
    el.innerHTML = ws.length ? parts.join(" ") : `<span class="muted">No speech in this part.</span>`;
    $$("i.gap", el).forEach((g) => g.onclick = () => {
      const a = +g.dataset.a + 0.08, b = +g.dataset.b - 0.08;
      let cuts = (st.cuts || []).filter(([x, y]) => !(x <= a + 0.1 && y >= b - 0.1));
      if (!g.classList.contains("cut") && b - a > 0.15) cuts.push([+a.toFixed(2), +b.toFixed(2)]);
      live.set({ cuts }); markDirty(); paintWords(); paintTl();
    });
    $$("span[data-k]", el).forEach((sp) => sp.onclick = (ev) => {
      live.pause(); paintPlay();
      const orig = ws.find((w) => w.s.toFixed(2) === sp.dataset.k);
      closeWordMenu();
      const m = document.createElement("div"); m.className = "wmenu"; m.id = "wMenu";
      const isCut = inCut(orig), hid = sp.dataset.k in st.wordEdits && !st.wordEdits[sp.dataset.k];
      m.innerHTML = `<b>${esc(orig.w)}</b><button data-a="fix">Fix text</button><button data-a="hide">${hid ? "Show caption" : "Hide caption"}</button><button data-a="cut">${isCut ? "Put back in video" : "Cut from video"}</button><button data-a="play">Play from here</button>`;
      const r = sp.getBoundingClientRect(); m.style.left = Math.min(r.left, window.innerWidth - 220) + "px"; m.style.top = (r.bottom + 6) + "px";
      document.body.appendChild(m);
      m.onclick = (e) => {
        const a = e.target.dataset.a; if (!a) return;
        closeWordMenu();
        if (a === "fix") {
          const cur = sp.dataset.k in st.wordEdits ? st.wordEdits[sp.dataset.k] : orig.w;
          const v = prompt("Caption text for this word:", cur);
          if (v === null) return;
          const we = { ...st.wordEdits }; if (v.trim() === orig.w || !v.trim()) delete we[sp.dataset.k]; else we[sp.dataset.k] = v.trim();
          live.set({ wordEdits: we });
        } else if (a === "hide") {
          const we = { ...st.wordEdits }; if (hid) delete we[sp.dataset.k]; else we[sp.dataset.k] = "";
          live.set({ wordEdits: we });
        } else if (a === "cut") {
          let cuts = (st.cuts || []).filter(([x, y]) => !(x <= orig.s + 0.02 && y >= orig.e - 0.02));
          if (!isCut) cuts.push([+(orig.s - 0.03).toFixed(2), +(orig.e + 0.03).toFixed(2)]);
          live.set({ cuts });
        } else if (a === "play") { live.seek(Math.max(0, orig.s - st.start - 0.1)); live.play(); paintPlay(); return; }
        markDirty(); paintWords(); paintTl(); live.seek(Math.max(0, orig.s - st.start - 0.3));
      };
      ev.stopPropagation();
    });
  };
  const closeWordMenu = () => { const m = $("#wMenu"); if (m) m.remove(); };
  document.addEventListener("click", (e) => { if (!e.target.closest("#wMenu")) closeWordMenu(); });
  paintWords();

  // ---- look tab
  $("#eLayout").onchange = async (e) => {
    $("#eBusy").hidden = false; $("#eBusy").textContent = "Reframing...";
    try { await live.load(p.id, cid, { layout: e.target.value || undefined }); } catch (err) { toast(err.message, true); }
    $("#eBusy").hidden = true; markDirty(); paintTl(); paintWords();
    $("#eSub").textContent = `${S.sys.layouts[live.layout] || live.layout} · ${fmtT(st.start)} to ${fmtT(st.end)}`;
  };
  const paintFx = () => {
    $("#eFx").innerHTML = FX_LIST.map(([k, l, h]) => `<label class="fx"><span>${l}<small>${h}</small></span>${toggle("fx_" + k, k === "enhance_audio" ? !!(c.enhance_audio ?? p.options?.enhance_audio) : !!st[k], (k === "logo" && !live.data.logo) || (k === "broll" && !S.sys.broll_ready))}</label>`).join("");
    FX_LIST.forEach(([k]) => { const i = $("#fx_" + k); if (i) i.onchange = () => { live.set({ [k]: i.checked }); markDirty(); maybePlanFx(); }; });
  };
  paintFx();
  const PLANNED = ["emojis", "zoom", "graphics", "broll"];
  const fxFlags = () => Object.fromEntries(PLANNED.map((k) => [k, !!st[k]]));
  const fxRangeChanged = () => Math.abs(st.start - live.data.start) > 0.01 || Math.abs(st.end - live.data.end) > 0.01;
  const fxFlagsChanged = () => PLANNED.some((k) => !!st[k] !== !!live.data.fx_wanted[k]);
  const maybePlanFx = async () => {
    const note = $("#eFxNote");
    const need = PLANNED.some((k) => st[k]) && (live.data.fx_pending || fxRangeChanged() || fxFlagsChanged());
    if (!need) { note.hidden = true; return; }
    note.hidden = false; note.textContent = "Claude is picking the moments for emojis, zooms and callouts... the preview updates when it's done.";
    if (ED.planning) { ED.replan = true; return; }
    ED.planning = true;
    try {
      const layoutQ = $("#eLayout").value ? "&layout=" + encodeURIComponent($("#eLayout").value) : "";
      await api("PATCH", `/api/projects/${p.id}/clips/${cid}`, { start: st.start, end: st.end, ...fxFlags(), mark_stale: false });
      const r = await fetch(`/api/projects/${p.id}/clips/${cid}/preview?fx=1${layoutQ}`);
      if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
      if (ED && ED.cid === cid) await live.load(p.id, cid, { layout: $("#eLayout").value || undefined });
      note.hidden = true;
    } catch (e) { note.textContent = "Couldn't plan effects: " + e.message; }
    ED.planning = false;
    if (ED.replan) { ED.replan = false; maybePlanFx(); }
  };
  if (live.data.fx_pending) maybePlanFx();

  // ---- hook tab
  $("#eTitle").oninput = markDirty;
  $("#eHook").oninput = (e) => { live.set({ hookText: e.target.value }); markDirty(); if (live.curClip() > 2.5) live.seek(0); };
  $("#eHookOn").onchange = (e) => { live.set({ hookOn: e.target.checked }); markDirty(); };
  $$("#eHookStyles button").forEach((b) => b.onclick = () => { $$("#eHookStyles button").forEach((x) => x.classList.toggle("primary", x === b)); live.set({ hookStyle: b.dataset.hs }); markDirty(); live.seek(0); });
  $("#eDesc").oninput = markDirty; $("#eTags").oninput = markDirty;

  // ---- transport + timeline
  const paintPlay = () => { $("#ePlay").textContent = live.playing ? "Pause" : "Play"; $("#eBigPlay").hidden = live.playing; };
  const paintTime = (t, tOut) => { $("#eTime").textContent = `${fmtClock(tOut ?? live.remap(t))} / ${fmtClock(live.outDur)}`; $("#ePh").style.left = pct(st.start + t) + "%"; };
  const pr = () => [live.data.proxy_start, live.data.proxy_end];
  const pct = (T) => { const [a, b] = pr(); return clamp01((T - a) / (b - a)) * 100; };
  const clamp01 = (v) => Math.max(0, Math.min(1, v));
  const paintTl = () => {
    $("#eKeep").style.left = pct(st.start) + "%"; $("#eKeep").style.width = (pct(st.end) - pct(st.start)) + "%";
    $("#eHs").style.left = pct(st.start) + "%"; $("#eHe").style.left = pct(st.end) + "%";
    $("#eGapL").style.left = "0"; $("#eGapL").style.width = pct(st.start) + "%";
    $("#eGapR").style.left = pct(st.end) + "%"; $("#eGapR").style.width = (100 - pct(st.end)) + "%";
    $("#eTlLbl").textContent = `${(st.end - st.start).toFixed(1)}s clip${live.keep ? ` → ${live.outDur.toFixed(1)}s after cuts` : ""} · starts ${fmtT(st.start)}`;
    $$("#eTl .cutmark").forEach((x) => x.remove());
    for (const [a, b] of (st.cuts || [])) { const d = document.createElement("div"); d.className = "cutmark"; d.style.left = pct(a) + "%"; d.style.width = (pct(b) - pct(a)) + "%"; $("#eTl").appendChild(d); }
    const wv = $("#eWv"); const [a, b] = pr(); const n = 90; const bins = new Array(n).fill(0.08);
    for (const w of live.data.words) { const i = Math.floor((w.s - a) / (b - a) * n); if (i >= 0 && i < n) bins[i] = Math.min(1, bins[i] + 0.3); }
    wv.innerHTML = bins.map((v) => `<i style="height:${Math.round(v * 100)}%"></i>`).join("");
    paintTime(live.curClip());
  };
  paintTl();
  live.onTime = (t, tOut) => { paintTime(t, tOut); markNow(st.start + t); };
  live.onEnded = paintPlay;
  const markNow = (T) => $$("#eWords span[data-s]").forEach((sp) => sp.classList.toggle("now", T >= +sp.dataset.s && T < +sp.dataset.s + 0.4));
  $("#ePlay").onclick = () => { live.toggle(); paintPlay(); };
  $("#eTap").onclick = () => { if (ED.view !== "live") return; live.toggle(); paintPlay(); };
  $$("#eView button").forEach((b) => b.onclick = () => {
    if (b.disabled) return;
    $$("#eView button").forEach((x) => x.classList.toggle("on", x === b)); ED.view = b.dataset.v;
    const ph = $(".phone"); const old = $("video.final", ph); if (old) old.remove();
    if (ED.view === "final") { live.pause(); paintPlay(); $("#eCanvas").hidden = true; $("#eTap").hidden = true; const v = document.createElement("video"); v.className = "final"; v.controls = true; v.playsInline = true; v.src = `/api/projects/${p.id}/clips/${cid}/video?v=${c.render_ver || 0}`; ph.appendChild(v); }
    else { $("#eCanvas").hidden = false; $("#eTap").hidden = false; }
  });
  const tl = $("#eTl");
  const tlTime = (ev) => { const r = tl.getBoundingClientRect(); const [a, b] = pr(); return a + clamp01((ev.clientX - r.left) / r.width) * (b - a); };
  tl.addEventListener("pointerdown", (ev) => {
    if (ev.target.classList.contains("hnd")) return;
    live.pause(); paintPlay();
    const go = (e) => { const T = Math.max(st.start, Math.min(st.end, tlTime(e))); live.seek(T - st.start); paintTime(T - st.start); };
    go(ev); const mv = (e) => go(e); const up = () => { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
  });
  for (const which of ["start", "end"]) {
    $(which === "start" ? "#eHs" : "#eHe").addEventListener("pointerdown", (ev) => {
      ev.stopPropagation(); live.pause(); paintPlay();
      const mv = (e) => {
        let T = Math.round(tlTime(e) * 10) / 10;
        if (which === "start") T = Math.min(T, st.end - 1); else T = Math.max(T, st.start + 1);
        if (which === "start") live.set({ start: T }); else live.set({ end: T });
        paintTl(); live.seek(which === "start" ? 0 : live.dur - 0.01); markDirty();
      };
      const up = () => { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); paintWords(); maybePlanFx(); $("#eSub").textContent = `${S.sys.layouts[live.layout] || live.layout} · ${fmtT(st.start)} to ${fmtT(st.end)}`; };
      window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
    });
  }
  const keyH = (e) => { if (e.code === "Space" && !["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName) && !$("#drawer").hidden && $("#modal").hidden) { e.preventDefault(); live.toggle(); paintPlay(); } };
  document.addEventListener("keydown", keyH); ED.keyH = keyH;

  // ---- save / export
  function markDirty() { if (!ED) return; ED.dirty = true; $("#eDirty").textContent = "Unsaved changes"; }
  const collect = () => ({
    title: $("#eTitle").value, hook_text: st.hookText, show_hook: st.hookOn, hook_style: st.hookStyle,
    keywords: st.keywords, start: st.start, end: st.end, word_edits: st.wordEdits, cuts: st.cuts || [],
    layout: $("#eLayout").value || null, caption_style: st.style, caption_position: st.position,
    emojis: st.emojis, zoom: st.zoom, graphics: st.graphics, broll: st.broll, transitions: st.transitions, color_fix: st.color_fix,
    cut_pauses: st.cut_pauses, remove_fillers: st.remove_fillers, sfx: st.sfx, brand: st.logo, game_fit: st.game_fit, enhance_audio: $("#fx_enhance_audio")?.checked ?? false,
    description: $("#eDesc").value, hashtags: $("#eTags").value.split(/\s+/).filter(Boolean).map((t) => t.startsWith("#") ? t : "#" + t),
  });
  const save = async () => {
    try { await api("PATCH", `/api/projects/${p.id}/clips/${cid}`, collect()); ED.dirty = false; $("#eDirty").textContent = ""; await refreshCurrent(); return true; }
    catch (e) { toast(e.message, true); return false; }
  };
  $("#eSave").onclick = async () => { if (await save()) toast("Saved"); };
  $("#eRender").onclick = async () => { if (await save()) { await api("POST", `/api/projects/${p.id}/clips/${cid}/render`); toast("Exporting — watch the progress on the clip card"); poll(); } };
  paintPlay();
}

function paintClipBtns(c) {
  const p = S.cur; const el = $("#eBtns"); if (!el) return;
  const rendered = c.status === "rendered";
  el.innerHTML = rendered ? `<a class="btn small" href="/api/projects/${p.id}/clips/${c.id}/video?download=1">Download${c.stale ? " (older export)" : ""}</a><button class="btn small primary" id="ePost">Post</button>${c.stale ? `<span class="muted small">Edited since last export</span>` : ""}`
    : ["queued", "rendering"].includes(c.status) ? `<span class="muted small">Exporting... ${Math.round((c.progress || 0) * 100)}%</span>`
    : c.status === "error" ? `<span class="bad small">Export failed: ${esc((c.error || "").slice(0, 300))}</span>` : `<span class="muted small">Not exported yet</span>`;
  if ($("#ePost")) $("#ePost").onclick = () => openPost(c.id);
  const fb = $('#eView [data-v="final"]'); if (fb) fb.disabled = !rendered;
}

function paintPosts(c) {
  const el = $("#ePosts");
  if (!el) return;
  const ps = c.posts || {};
  el.innerHTML = Object.entries(ps).map(([k, v]) => v.error ? `<div><b>${k}</b>: <span class="bad">${esc(v.error.slice(0, 200))}</span></div>`
    : `<div><b>${k}</b>: ${v.url ? `<a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.url)}</a>` : esc(v.status || "sent")}${v.privacy ? ` (${esc(v.privacy)})` : ""}${v.note ? `<br><span class="muted">${esc(v.note)}</span>` : ""}</div>`).join("");
}

function closeDrawer() {
  $("#drawer").hidden = true; S.drawerClip = null;
  if (ED) { ED.live.destroy(); if (ED.keyH) document.removeEventListener("keydown", ED.keyH); ED = null; }
}

/* ------------------------------------------------------------------ modal */
function openModal(html, narrow = false) {
  const m = $("#modal");
  const panel = $(".modal-panel", m);
  panel.classList.toggle("narrow", narrow);
  panel.innerHTML = html;
  m.hidden = false;
}
function closeModal() { $("#modal").hidden = true; }
document.addEventListener("click", (e) => {
  if (e.target.matches("[data-close]")) { if (e.target.closest("#drawer")) closeDrawer(); else closeModal(); }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { if (!$("#modal").hidden) closeModal(); else closeDrawer(); }
  if (e.key === "Enter" && e.target.classList?.contains("tile")) e.target.click();
});

/* ------------------------------------------------------------------ facecam editor */
function openFacecam() {
  const p = S.cur;
  const m = p.meta;
  const ratioDefault = p.split_cam_ratio || S.cfg.render.split_cam_ratio;
  let rect = (p.facecam_rect || p.analysis?.facecam_rect || S.cfg.render.facecam_preset || [0.02, 0.02, 0.25, 0.25]).slice();
  let gcenter = p.gameplay_center ?? 0.5;
  let ratio = ratioDefault;
  const t = (p.clips[0] ? (p.clips[0].start + p.clips[0].end) / 2 : m.duration * 0.3);
  openModal(`<h2>Facecam and gameplay</h2>
    <p class="muted">Drag the green box over your webcam (corner handle resizes). Drag the yellow box sideways to choose the part of the gameplay to keep. The phone shows the result.</p>
    <div class="camedit" style="margin-top:14px">
      <div><div class="stage" id="cStage"><img id="cImg" src="/api/projects/${p.id}/frame?t=${t.toFixed(1)}&w=1280" alt="Video frame">
        <div class="gbox" id="cG"><span class="tag">Gameplay</span></div>
        <div class="box" id="cBox"><span class="tag">Facecam</span><div class="h"></div></div></div>
        <div class="grid2" style="margin-top:12px">
          <label class="f">Facecam size in the clip <input type="range" id="cRatio" min="0.25" max="0.5" step="0.01" value="${ratio}"></label>
          <label class="f">Frame from <input type="range" id="cT" min="0" max="${Math.floor(m.duration)}" step="1" value="${Math.floor(t)}"></label>
        </div></div>
      <div><div class="phone"><canvas id="cPhone" width="360" height="640"></canvas></div></div>
    </div>
    <div class="row" style="justify-content:space-between;margin-top:16px">
      <label class="check"><input type="checkbox" id="cDef" checked> Use this for all my future videos</label>
      <div class="row"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="cSave">Save</button></div></div>`);
  const stage = $("#cStage"), img = $("#cImg"), box = $("#cBox"), gb = $("#cG"), cv = $("#cPhone"), ctx = cv.getContext("2d");
  const gw = () => Math.min(1, (m.height * (1080 / (1920 * (1 - ratio)))) / m.width);
  const place = () => {
    const W = stage.clientWidth, H = stage.clientHeight;
    Object.assign(box.style, { left: rect[0] * W + "px", top: rect[1] * H + "px", width: rect[2] * W + "px", height: rect[3] * H + "px" });
    const w = gw();
    const left = Math.max(0, Math.min(1 - w, gcenter - w / 2));
    Object.assign(gb.style, { left: left * W + "px", width: w * W + "px" });
    draw();
  };
  const draw = () => {
    if (!img.naturalWidth) return;
    const IW = img.naturalWidth, IH = img.naturalHeight, PW = cv.width, PH = cv.height;
    const camH = Math.round(PH * ratio), gameH = PH - camH;
    let [x, y, w, h] = [rect[0] * IW, rect[1] * IH, rect[2] * IW, rect[3] * IH];
    const ta = PW / camH;
    if (w / h > ta) { const nw = h * ta; x += (w - nw) / 2; w = nw; } else { const nh = w / ta; y += (h - nh) / 2; h = nh; }
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, PW, PH);
    ctx.drawImage(img, x, y, w, h, 0, 0, PW, camH);
    const ga = PW / gameH;
    let gh = IH, gwid = Math.min(IW, gh * ga); gh = gwid / ga;
    const gx = Math.max(0, Math.min(IW - gwid, gcenter * IW - gwid / 2));
    ctx.drawImage(img, gx, (IH - gh) / 2, gwid, gh, 0, camH, PW, gameH);
    ctx.fillStyle = "#fff"; ctx.strokeStyle = "#000"; ctx.lineWidth = 6; ctx.font = "900 26px Poppins, sans-serif"; ctx.textAlign = "center";
    ctx.strokeText("YOUR CAPTIONS", PW / 2, camH + 9); ctx.fillText("YOUR CAPTIONS", PW / 2, camH + 9);
  };
  img.onload = place;
  window.addEventListener("resize", place, { once: true });
  let drag = null;
  const onDown = (e, kind) => { e.preventDefault(); e.stopPropagation(); drag = { kind, x: e.clientX, y: e.clientY, r: rect.slice(), g: gcenter }; stage.setPointerCapture(e.pointerId); };
  box.addEventListener("pointerdown", (e) => onDown(e, e.target.classList.contains("h") ? "resize" : "move"));
  gb.addEventListener("pointerdown", (e) => onDown(e, "game"));
  stage.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const W = stage.clientWidth, H = stage.clientHeight, dx = (e.clientX - drag.x) / W, dy = (e.clientY - drag.y) / H;
    if (drag.kind === "move") { rect[0] = Math.max(0, Math.min(1 - rect[2], drag.r[0] + dx)); rect[1] = Math.max(0, Math.min(1 - rect[3], drag.r[1] + dy)); }
    else if (drag.kind === "resize") { rect[2] = Math.max(0.04, Math.min(1 - rect[0], drag.r[2] + dx)); rect[3] = Math.max(0.04, Math.min(1 - rect[1], drag.r[3] + dy)); }
    else gcenter = Math.max(0, Math.min(1, drag.g + dx));
    place();
  });
  stage.addEventListener("pointerup", () => drag = null);
  $("#cRatio").oninput = (e) => { ratio = +e.target.value; place(); };
  $("#cT").onchange = (e) => { img.src = `/api/projects/${p.id}/frame?t=${e.target.value}&w=1280`; };
  $("#cSave").onclick = async () => {
    await patchProject({ facecam_rect: rect.map((v) => +v.toFixed(4)), gameplay_center: +gcenter.toFixed(4), split_cam_ratio: ratio, save_as_default: $("#cDef").checked },
      "Saved. Re-render clips to apply.");
    S.cfg = await api("GET", "/api/config");
    closeModal();
  };
}

/* ------------------------------------------------------------------ posting */
function openPost(cid) {
  const c = S.cur.clips.find((x) => x.id === cid);
  const pub = S.sys.publish;
  const pfs = S.presetList?.profiles || [];
  const curPf = pfs.find((x) => x.id === S.cur.profile_id);
  openModal(`<h2>Post clip</h2>
    ${pfs.length ? `<div class="row" style="gap:6px;flex-wrap:wrap;margin-top:8px">${pfs.map((x) => `<button class="btn small ${x.id === (curPf || {}).id ? "primary" : ""}" data-pf="${x.id}">${esc(x.name)}</button>`).join("")}</div>` : ""}
    <div style="display:grid;gap:8px;margin:12px 0">
      ${accountChecks("plat", curPf ? curPf.accounts : [])}
      ${pub.tiktok?.connected && pub.tiktok?.mode === "inbox" ? `<span class="muted small">TikTok posts land in that account's inbox to finish in the app.</span>` : ""}
    </div>
    <div style="display:grid;gap:12px">
      <label class="f">Title <input type="text" id="poTitle" value="${esc(c.title)}"></label>
      <label class="f">Description <textarea id="poDesc">${esc(c.description || "")}</textarea></label>
      <label class="f">Hashtags <input type="text" id="poTags" value="${esc((c.hashtags || []).join(" "))}"></label>
      <label class="f">YouTube visibility <select id="poPriv">${opts({ private: "Private", unlisted: "Unlisted", public: "Public" }, S.cfg.publish.youtube.privacy)}</select></label>
      <div class="grid2">
        <label class="f">When <select id="poWhen"><option value="now">Right now</option><option value="later">Pick a time</option></select></label>
        <label class="f" id="poAtWrap" hidden>Date and time <input type="datetime-local" id="poAt" value="${defaultPostTime()}"></label>
      </div>
      <p class="help">YouTube keeps uploads private until your Google API project passes YouTube's audit. Instagram posts go live right away. Scheduled posts go out while ClipForge is open.</p>
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="poGo">Post</button></div>`, true);
  $$("[data-pf]").forEach((b) => b.onclick = () => { const pf = pfs.find((x) => x.id === b.dataset.pf); $$("input[name=plat]").forEach((i) => i.checked = pf.accounts.includes(i.value)); $$("[data-pf]").forEach((x) => x.classList.toggle("primary", x === b)); });
  $("#poWhen").onchange = (e) => { $("#poAtWrap").hidden = e.target.value !== "later"; $("#poGo").textContent = e.target.value === "later" ? "Schedule" : "Post"; };
  $("#poGo").onclick = async () => {
    const platforms = $$("input[name=plat]:checked").map((i) => i.value);
    if (!platforms.length) { toast("Pick at least one platform", true); return; }
    const tags = $("#poTags").value.split(/\s+/).filter(Boolean).map((t) => t.startsWith("#") ? t : "#" + t);
    const later = $("#poWhen").value === "later";
    try {
      await api("POST", `/api/projects/${S.cur.id}/clips/${cid}/publish`, { platforms, title: $("#poTitle").value, description: $("#poDesc").value, hashtags: tags, privacy: $("#poPriv").value, at: later ? $("#poAt").value : null });
      const ttChosen = platforms.some((k) => (S.sys.publish.accounts || []).find((a) => a.id === k)?.platform === "tiktok");
      if (!later && ttChosen && pub.tiktok?.mode === "inbox") { try { await navigator.clipboard.writeText(($("#poTitle").value + " " + tags.join(" ")).trim()); toast("TikTok caption copied. Paste it when you finish the post in the app."); } catch { /* clipboard blocked */ } }
      toast(later ? "Scheduled" : "Posting started"); closeModal(); poll(); loadSchedule();
    } catch (e) { toast(e.message, true); }
  };
}

const PLAT_NAME = { youtube: "YouTube Shorts", tiktok: "TikTok", instagram: "Instagram Reels" };
function accountsList() { return (S.sys?.publish?.accounts || []).filter((a) => a.connected); }
function accountLabel(key) { const a = (S.sys?.publish?.accounts || []).find((x) => x.id === key); return a ? `${a.label} · ${PLAT_NAME[a.platform]}` : (PLAT_NAME[key] || key); }
function accountChecks(name, checked = [], extraCls = "") {
  const accs = accountsList();
  if (!accs.length) return `<span class="muted small">No accounts connected yet. <a href="#settings">Connect one</a>.</span>`;
  return accs.map((a) => `<label class="check ${extraCls}"><input type="checkbox" name="${name}" value="${a.id}" ${checked.includes(a.id) || checked.includes(a.platform) ? "checked" : ""}> ${esc(a.label)} <span class="muted small">${PLAT_NAME[a.platform]}</span></label>`).join("");
}

function defaultPostTime() {
  const d = new Date(Date.now() + 3600 * 1000); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
const fmtWhen = (ts) => new Date(ts * 1000).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

async function loadSchedule() {
  try {
    const r = await api("GET", "/api/schedule");
    S.schedule = r.items;
    const n = r.items.filter((x) => x.status === "scheduled").length;
    const el = $("#schedLink"); if (el) el.textContent = n ? `Scheduled posts (${n})` : "Scheduled posts";
  } catch { /* server busy */ }
}

/* ------------------------------------------------------------------ scheduled posts */
async function viewSchedule() {
  await loadSchedule(); await ensurePresets();
  const items = S.schedule || [];
  const pend = items.filter((x) => x.status === "scheduled"), done = items.filter((x) => x.status !== "scheduled");
  const row = (x) => `<div class="srow" data-id="${x.id}">
      <div class="swhen">${x.status === "scheduled" ? `<input type="datetime-local" value="${toLocalInput(x.at)}" data-move="${x.id}">` : fmtWhen(x.at)}</div>
      <div class="smain"><b>${esc(x.title)}</b><span class="muted small">${esc(x.project)} · ${x.platforms.map(accountLabel).join(", ")}${x.source === "auto" ? " · auto" : x.source === "plan" ? " · planned" : ""}</span>
        ${x.error ? `<span class="bad small">${esc(x.error.slice(0, 200))}</span>` : ""}</div>
      <div class="sstat"><span class="pill ${x.status}">${{ scheduled: "Scheduled", posting: "Posting…", done: "Posted", error: "Failed" }[x.status] || x.status}</span></div>
      <div class="sacts"><a class="btn small ghost" href="#p/${x.project_id}">Open</a>${x.status === "scheduled" ? `<button class="btn small ghost" data-cancel="${x.id}">Cancel</button>` : ""}</div></div>`;
  $("#main").innerHTML = `
    <div class="ptop"><div class="crumb"><b>Scheduled posts</b></div><div class="spacer"></div><button class="tbtn boxed" id="sPlan">${I.sparkle} Plan a week</button>${done.length ? `<button class="tbtn" id="sClear">Clear finished</button>` : ""}</div>
    <p class="help">Posts go out while ClipForge is running on this computer. Change a time by editing it here; it saves on its own.</p>
    ${calendarHTML(pend)}
    ${pend.length ? `<div class="slist">${pend.map(row).join("")}</div>` : `<div class="empty">Nothing scheduled. Open a clip, hit Post, and pick a time, or turn on Auto post on the setup screen.</div>`}
    ${done.length ? `<h3 style="margin-top:28px">Finished</h3><div class="slist">${done.map(row).join("")}</div>` : ""}`;
  $("#sPlan").onclick = openPlanner;
  $$("[data-cancel]").forEach((b) => b.onclick = async () => { await api("DELETE", "/api/schedule/" + b.dataset.cancel); viewSchedule(); });
  $$("[data-move]").forEach((i) => i.onchange = async () => { try { await api("PATCH", "/api/schedule/" + i.dataset.move, { at: i.value }); toast("Moved"); } catch (e) { toast(e.message, true); } });
  if ($("#sClear")) $("#sClear").onclick = async () => { await api("POST", "/api/schedule/clear_done"); viewSchedule(); };
}
function calendarHTML(pend) {
  if (!pend.length) return "";
  const days = []; const d0 = new Date(); d0.setHours(0, 0, 0, 0);
  for (let i = 0; i < 14; i++) { const d = new Date(d0.getTime() + i * 86400000); days.push(d); }
  const byDay = (d) => pend.filter((x) => { const t = new Date(x.at * 1000); return t.toDateString() === d.toDateString(); });
  return `<div class="cal">${days.map((d) => { const items = byDay(d); return `<div class="cday ${items.length ? "has" : ""}"><div class="cdate">${d.toLocaleDateString([], { weekday: "short" })}<b>${d.getDate()}</b></div>${items.map((x) => `<div class="cpost" title="${esc(x.title)}"><span>${new Date(x.at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</span>${x.platforms.map((k) => `<i class="dot ${(S.sys.publish.accounts || []).find((a) => a.id === k)?.platform || k}"></i>`).join("")}</div>`).join("")}</div>`; }).join("")}</div>`;
}

function openPlanner() {
  const accs = accountsList();
  const projs = S.projects.filter((p) => p.rendered);
  openModal(`<h2>Plan a week of posts</h2>
    <p class="help">Fills the days and times you pick with your best exported clips that haven't been posted or scheduled yet, highest score first.</p>
    <div style="display:grid;gap:14px;margin-top:12px">
      ${(S.presetList?.profiles || []).length ? `<label class="f">Profile <select id="plPf"><option value="">Pick accounts by hand</option>${S.presetList.profiles.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("")}</select></label>` : ""}
      <div><b class="small">Accounts</b><div class="row" style="gap:10px;flex-wrap:wrap;margin-top:6px">${accs.length ? accs.map((a) => `<label class="check"><input type="checkbox" name="plAcc" value="${a.id}" checked> ${esc(a.label)} <span class="muted small">${PLAT_NAME[a.platform]}</span></label>`).join("") : `<span class="muted small">Connect an account in Settings first.</span>`}</div></div>
      <div><b class="small">Days</b><div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((n, i) => `<label class="check"><input type="checkbox" name="plDay" value="${i}" checked> ${n}</label>`).join("")}</div></div>
      <div class="grid3">
        <label class="f">Times each day <input type="text" id="plTimes" value="12:00, 18:00" placeholder="09:00, 18:00"></label>
        <label class="f">How many clips <input type="number" id="plCount" value="7" min="1" max="60"></label>
        <label class="f">From <select id="plProj"><option value="">All projects</option>${projs.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select></label>
      </div>
      <label class="f">YouTube visibility <select id="plPriv">${opts({ private: "Private", unlisted: "Unlisted", public: "Public" }, "public")}</select></label>
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="plGo">Plan it</button></div>`, true);
  if ($("#plPf")) $("#plPf").onchange = (e) => { const pf = S.presetList.profiles.find((x) => x.id === e.target.value); if (pf) $$("input[name=plAcc]").forEach((i) => i.checked = pf.accounts.includes(i.value)); };
  $("#plGo").onclick = async () => {
    const body = { accounts: $$("input[name=plAcc]:checked").map((i) => i.value), days: $$("input[name=plDay]:checked").map((i) => +i.value),
      times: $("#plTimes").value.split(/[,\s]+/).filter(Boolean), count: +$("#plCount").value || 7, project_id: $("#plProj").value || null, privacy: $("#plPriv").value };
    try { const r = await api("POST", "/api/schedule/plan", body); toast(`${r.scheduled} posts planned`); closeModal(); viewSchedule(); }
    catch (e) { toast(e.message, true); }
  };
}

function toLocalInput(ts) { const d = new Date(ts * 1000); const p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }

/* ------------------------------------------------------------------ settings */
async function ensurePresets() { if (!S.presetList) S.presetList = await api("GET", "/api/presets"); return S.presetList; }

async function viewSettings() {
  S.sys = await api("GET", "/api/system");
  S.presetList = await api("GET", "/api/presets");
  const c = S.cfg = await api("GET", "/api/config");
  const sy = S.sys;
  const yn = (v, good = "Yes", bad = "No") => v ? `<span class="ok">${good}</span>` : `<span class="bad">${bad}</span>`;
  const conn = (k, label) => {
    const st = sy.publish[k];
    const accs = (sy.publish.accounts || []).filter((a) => a.platform === k);
    const rows = accs.map((a) => `<div class="acc"><span>${a.connected ? '<span class="ok">●</span>' : '<span class="bad">●</span>'} <b data-ren="${a.id}" title="Click to rename">${esc(a.label)}</b>${a.ig_user_id ? ` <span class="muted small">${esc(a.ig_user_id)}</span>` : ""}</span><button class="btn small ghost" data-rm="${a.id}">Remove</button></div>`).join("");
    const add = k === "youtube" ? (st.configured ? `<button class="btn small primary" data-addyt>Add YouTube channel</button>` : "")
      : k === "tiktok" ? (st.configured ? `<button class="btn small primary" data-addtt>Add TikTok account</button>` : "")
      : `<button class="btn small primary" data-addig>Add Instagram account</button>${c.publish.instagram.app_id ? "" : ""}`;
    return `<div class="conn"><div><b>${label}</b> <span class="small">${accs.length ? `<span class="ok">${accs.length} account${accs.length > 1 ? "s" : ""}</span>` : st.configured ? "Ready to connect" : '<span class="muted">Not set up</span>'}</span></div><div class="row">${add}</div></div>
      ${rows ? `<div class="acclist">${rows}</div>` : ""}`;
  };
  $("#main").innerHTML = `<div class="settings">
    <h1>Settings</h1>
    <div class="card"><h2>This PC</h2>
      <div class="syslist">
        <span>FFmpeg</span><span>${yn(sy.ffmpeg, "Found", sy.ffmpeg_error || "Missing")}</span>
        <span>Captions</span><span>${yn(sy.captions_ok, "Ready", esc(sy.captions_fix || "Missing"))}</span>
        <span>GPU video encoding</span><span>${yn(sy.hw_encoder, (sy.hw_encoder || "") + " on", "Off (CPU encoding)")}</span>
        <span>GPU transcription</span><span>${sy.platform === "darwin" ? '<span class="muted">CPU on Mac (long VODs go faster on a PC with an NVIDIA GPU)</span>' : yn(sy.cuda, "CUDA on", "Off (CPU, slower)")}</span>
        <span>Claude Code</span><span>${sy.claude_code ? `<span class="ok">${esc(sy.claude_code)}</span>` : '<span class="bad">Not found</span>'}</span>
        <span>Anthropic API key</span><span>${yn(sy.api_key, "Set", "Not set")}</span>
        <span>Auto B-roll</span><span>${yn(sy.broll_ready, "Pexels key set", "No Pexels key")}</span>
        <span>Clip picking</span><span>${sy.ai_mode ? `<span class="ok">Ready (${({ api: "API key", claude_code: "Claude Code", mock: "test mode" })[sy.ai_mode]})</span>` : '<span class="bad">Not set up</span>'}</span>
      </div></div>

    <div class="card"><h2>AI clip picking</h2>
      <div class="grid2">
        <label class="f">Use <select id="sBackend">${opts({ auto: "Automatic", claude_code: "Claude Code (your Claude plan)", api: "Anthropic API key (pay per use)" }, c.ai.backend)}</select></label>
        <label class="f">Claude Code model <select id="sCcModel">${opts({ sonnet: "Sonnet", opus: "Opus", haiku: "Haiku" }, c.ai.claude_code_model)}</select></label>
        <label class="f">API key <input type="password" id="sKey" value="${esc(c.ai.anthropic_api_key || "")}" placeholder="sk-ant-..."></label>
        <label class="f">API model <input type="text" id="sApiModel" value="${esc(c.ai.api_model)}"></label>
      </div>
      <p class="help">Automatic uses Claude Code when it's installed and signed in on this computer, otherwise the API key. Claude Code runs on that person's Claude plan. The API key bills whoever owns the key, roughly cents per hour of video.</p>
    </div>

    <div class="card"><h2>Clips</h2>
      <div class="grid3">
        <label class="f">Auto length: shortest (s) <input type="number" id="sMin" value="${c.clips.min_seconds}"></label>
        <label class="f">Auto length: longest (s) <input type="number" id="sMax" value="${c.clips.max_seconds}"></label>
        <label class="f">Clips to look for per hour <input type="number" id="sPer" value="${c.clips.per_hour}"></label>
      </div>
      <label class="f">Recording folders to show (one per line) <textarea id="sFolders" placeholder="C:\\Users\\you\\Videos\\OBS">${esc((c.library_folders || []).join("\n"))}</textarea></label>
    </div>

    <div class="card"><h2>Render</h2>
      <div class="grid3">
        <label class="f">Frame rate <select id="sFps">${opts({ 30: "30 fps", 60: "60 fps" }, String(c.render.fps))}</select></label>
        <label class="f">Quality (lower is sharper) <input type="number" id="sQ" min="14" max="32" value="${c.render.quality}"></label>
        <label class="f">Encoder <select id="sEnc">${opts({ auto: "Auto", nvenc: "NVIDIA NVENC", videotoolbox: "Apple VideoToolbox", x264: "CPU (x264)" }, c.render.encoder)}</select></label>
        <label class="f">Default caption style <select id="sStyle">${opts(sy.caption_styles, c.render.caption_style)}</select></label>
        <label class="f">Default layout <select id="sLayout">${opts(sy.layouts, c.render.default_layout)}</select></label>
        <label class="f">Whisper model <select id="sWhisper">${opts({ "large-v3-turbo": "large-v3-turbo (fast)", "large-v3": "large-v3 (most accurate)", "medium": "medium", "small": "small" }, c.transcribe.model)}</select></label>
      </div>
      <div class="row"><label class="check"><input type="checkbox" id="sHook" ${c.render.hook_title ? "checked" : ""}> Show the hook text at the start</label>
        <label class="check"><input type="checkbox" id="sLoud" ${c.render.loudnorm ? "checked" : ""}> Even out volume for social</label></div>
    </div>

    <div class="card"><h2>Brand kit</h2>
      <div class="brandrow">
        <div class="logo-box">${sy.brand.has_logo ? `<img src="/api/brand/logo?v=${Date.now()}" alt="Your logo">` : `<span class="muted small">No logo</span>`}</div>
        <div style="display:grid;gap:10px;flex:1">
          <div class="row"><label class="btn small">${sy.brand.has_logo ? "Replace logo" : "Upload logo"}<input type="file" id="bLogo" accept="image/png,image/jpeg,image/webp" hidden></label>
            ${sy.brand.has_logo ? `<button class="btn small ghost" id="bDel">Remove</button>` : ""}<span class="help">PNG with a transparent background looks best.</span></div>
          <div class="grid3">
            <label class="f">Corner <select id="bPos">${opts({ "top-left": "Top left", "top-right": "Top right", "bottom-left": "Bottom left", "bottom-right": "Bottom right" }, c.brand.position)}</select></label>
            <label class="f">Size <input type="range" id="bSize" min="0.06" max="0.35" step="0.01" value="${c.brand.size}"></label>
            <label class="f">Opacity <input type="range" id="bOp" min="0.2" max="1" step="0.05" value="${c.brand.opacity}"></label>
          </div>
        </div>
      </div>
    </div>

    <div class="card"><h2>Auto B-roll</h2>
      <label class="f">Pexels API key <input type="password" id="sPexels" value="${esc((c.broll || {}).pexels_api_key || "")}" placeholder="Free at pexels.com/api"></label>
      <p class="help">Get a free key at <a href="https://www.pexels.com/api/" target="_blank" rel="noopener">pexels.com/api</a>. ClipForge searches it for stock clips that match what's being said. Downloads are cached so the same footage isn't fetched twice.</p>
    </div>

    <div class="card"><h2>Share your setup</h2>
      <p class="help">Send your presets, brand kit, facecam position and caption look to your clipper so his clips come out the same as yours. Logins and keys are never included.</p>
      <div class="row"><a class="btn" href="/api/share/export">Download setup file</a>
        <label class="btn">Import a setup file<input type="file" id="shImp" accept=".json,application/json" hidden></label></div>
    </div>

    <div class="card"><h2>Profiles</h2>
      <p class="help">One per channel or brand: which accounts it posts to, its logo, its default preset and auto-post spacing. Pick a profile on the setup screen and everything follows.</p>
      <div class="acclist" id="pfList">${(S.presetList.profiles || []).map((x) => `<div class="acc"><span>${x.has_logo ? `<img src="/api/profiles/${x.id}/logo?v=${Date.now()}" class="logo-mini" alt="">` : ""}<b>${esc(x.name)}</b> <span class="muted small">${x.accounts.length ? x.accounts.map((k) => accountLabel(k).split(" · ")[0]).join(", ") : "no accounts yet"}${x.preset_id ? ` · ${esc((S.presetList?.presets || []).find((q) => q.id === x.preset_id)?.name || x.preset_id)}` : ""}</span></span>
          <span class="row" style="gap:6px"><button class="btn small ghost" data-pfedit="${x.id}">Edit</button><button class="btn small ghost" data-pfrm="${x.id}">Remove</button></span></div>`).join("") || `<span class="muted small">No profiles yet.</span>`}</div>
      <button class="btn small primary" id="pfAdd">Add profile</button>
    </div>

    <div class="card"><h2>Posting</h2>
      ${conn("youtube", "YouTube Shorts")}
      <p class="help">Put your Google OAuth client file (Desktop app type, YouTube Data API v3 enabled) at <code>secrets\\youtube_client_secret.json</code>, refresh this page, then Connect. Uploads stay private until your project passes <a href="https://developers.google.com/youtube/v3/docs/videos/insert" target="_blank" rel="noopener">YouTube's API audit</a>.</p>
      <div class="sect" style="margin-top:4px">
      ${conn("tiktok", "TikTok")}
      <div class="grid3">
        <label class="f">Client key <input type="text" id="sTtKey" value="${esc(c.publish.tiktok.client_key)}"></label>
        <label class="f">Client secret <input type="password" id="sTtSecret" value="${esc(c.publish.tiktok.client_secret)}"></label>
        <label class="f">Mode <select id="sTtMode">${opts({ inbox: "Send to my TikTok inbox", direct: "Post directly" }, c.publish.tiktok.mode)}</select></label>
      </div>
      <p class="help">Create an app at developers.tiktok.com with Login Kit and Content Posting API, redirect URI <code>http://localhost:${c.server.port}/api/auth/tiktok/callback</code>. Direct posts stay private until TikTok audits your app, so inbox mode is the practical choice.</p></div>
      <div class="sect" style="margin-top:4px">
      ${conn("instagram", "Instagram Reels")}
      <div class="grid2">
        <label class="f">Instagram app ID <input type="text" id="sIgApp" value="${esc(c.publish.instagram.app_id || "")}"></label>
        <label class="f">Instagram app secret <input type="password" id="sIgSecret" value="${esc(c.publish.instagram.app_secret || "")}"></label>
      </div>
      <p class="help">Instagram Login, no Facebook Page needed: at developers.facebook.com make an app, add the <b>Instagram</b> product, and under "API setup with Instagram login" copy the Instagram app ID and secret, set the redirect URI to <code>http://localhost:${c.server.port}/api/auth/instagram/callback</code>, and add each account as an Instagram Tester (accept the invite in that account's Instagram settings). Save, then Add Instagram account logs each one in. Accounts must be Creator or Business. Tokens refresh on their own.</p></div>
    </div>
    <div class="row" style="justify-content:flex-end"><button class="btn primary" id="sSave">Save settings</button></div>
  </div>`;
  const upFile = async (url, file) => { const fd = new FormData(); fd.append("file", file); const r = await fetch(url, { method: "POST", body: fd }); const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Upload failed"); return d; };
  $("#bLogo").onchange = async (e) => { try { await upFile("/api/brand/logo", e.target.files[0]); toast("Logo saved. It goes on every clip you render from now on."); viewSettings(); } catch (err) { toast(err.message, true); } };
  if ($("#bDel")) $("#bDel").onclick = async () => { await api("DELETE", "/api/brand/logo"); viewSettings(); };
  $("#shImp").onchange = async (e) => { try { const r = await upFile("/api/share/import", e.target.files[0]); toast(`Setup imported${r.presets ? `, ${r.presets} preset(s)` : ""}`); S.cfg = await api("GET", "/api/config"); viewSettings(); } catch (err) { toast(err.message, true); } };
  $$("[data-addyt]").forEach((b) => b.onclick = async () => {
    const label = prompt("Name for this YouTube channel (so you can tell them apart):", "Main channel"); if (label === null) return;
    const r = await api("POST", "/api/auth/youtube/start", { label }); toast(r.message); setTimeout(viewSettings, 15000);
  });
  $$("[data-addtt]").forEach((b) => b.onclick = () => {
    const label = prompt("Name for this TikTok account:", "Main TikTok"); if (label === null) return;
    location.href = "/api/auth/tiktok/start?label=" + encodeURIComponent(label);
  });
  $$("[data-addig]").forEach((b) => b.onclick = () => {
    if (c.publish.instagram.app_id) {
      const label = prompt("Name for this Instagram account (leave as is to use its @username):", "Instagram"); if (label === null) return;
      location.href = "/api/auth/instagram/start?label=" + encodeURIComponent(label); return;
    }
    openModal(`<h2>Add an Instagram account</h2>
      <div style="display:grid;gap:12px;margin-top:10px">
        <label class="f">Name <input type="text" id="igLabel" value="Instagram" placeholder="Main, Clips, Spanish..."></label>
        <label class="f">Instagram user ID <input type="text" id="igId" placeholder="1784…"></label>
        <label class="f">Access token <input type="password" id="igTok" placeholder="EAAB…"></label>
        <p class="help">From your Meta developer app: a Professional Instagram account linked to a Facebook Page, with instagram_business_content_publish permission.</p>
      </div>
      <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="igGo">Add</button></div>`, true);
    $("#igGo").onclick = async () => {
      try { await api("POST", "/api/accounts/instagram", { label: $("#igLabel").value, ig_user_id: $("#igId").value, access_token: $("#igTok").value }); closeModal(); toast("Instagram account added"); viewSettings(); }
      catch (e) { toast(e.message, true); }
    };
  });
  const profileModal = (pf) => {
    const accs = (sy.publish.accounts || []);
    const ap = pf?.auto_post || { enabled: true, top: 5, every_hours: 6, time: "", privacy: "public" };
    openModal(`<h2>${pf ? "Edit profile" : "New profile"}</h2>
      <div style="display:grid;gap:12px;margin-top:10px">
        <label class="f">Name <input type="text" id="pfName" value="${esc(pf?.name || "")}" placeholder="Gaming channel, Sports, Spanish..."></label>
        <div><b class="small">Posts to</b><div class="row" style="gap:10px;flex-wrap:wrap;margin-top:6px">${accs.length ? accs.map((a) => `<label class="check"><input type="checkbox" name="pfAcc" value="${a.id}" ${(pf?.accounts || []).includes(a.id) ? "checked" : ""}> ${esc(a.label)} <span class="muted small">${PLAT_NAME[a.platform]}</span></label>`).join("") : `<span class="muted small">Connect accounts below first; you can add them to the profile later.</span>`}</div></div>
        <div class="grid2">
          <label class="f">Default preset <select id="pfPreset">${opts({ "": "Leave as is", ...Object.fromEntries((S.presetList?.presets || []).map((q) => [q.id, q.name])) }, pf?.preset_id || "")}</select></label>
          <label class="f">Logo <input type="file" id="pfLogo" accept="image/*"></label>
        </div>
        ${pf?.has_logo ? `<div class="row" style="gap:10px;align-items:center"><img src="/api/profiles/${pf.id}/logo?v=${Date.now()}" class="logo-mini" alt=""><button class="btn small ghost" id="pfLogoRm">Remove logo</button></div>` : ""}
        <label class="f">Extra hashtags added to every post <input type="text" id="pfTags" value="${esc(pf?.hashtags || "")}" placeholder="#gaming #clips"></label>
        <div class="grid3">
          <label class="f">Auto post top <input type="number" id="pfTop" value="${ap.top}" min="1" max="60"></label>
          <label class="f">Every (hours) <input type="number" id="pfEvery" value="${ap.every_hours}" min="0.5" step="0.5"></label>
          <label class="f">First post at <input type="time" id="pfTime" value="${esc(ap.time || "")}"></label>
        </div>
        <label class="check"><input type="checkbox" id="pfApOn" ${ap.enabled !== false ? "checked" : ""}> Turn on Auto post when this profile is picked</label>
      </div>
      <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="pfGo">${pf ? "Save" : "Create"}</button></div>`, true);
    if ($("#pfLogoRm")) $("#pfLogoRm").onclick = async () => { await api("DELETE", `/api/profiles/${pf.id}/logo`); toast("Logo removed"); closeModal(); viewSettings(); };
    $("#pfGo").onclick = async () => {
      const body = { name: $("#pfName").value, accounts: $$("input[name=pfAcc]:checked").map((i) => i.value), preset_id: $("#pfPreset").value, hashtags: $("#pfTags").value,
        auto_post: { enabled: $("#pfApOn").checked, top: +$("#pfTop").value || 5, every_hours: +$("#pfEvery").value || 6, time: $("#pfTime").value, privacy: "public" } };
      try {
        const saved = pf ? await api("PATCH", `/api/profiles/${pf.id}`, body) : await api("POST", "/api/profiles", body);
        const f = $("#pfLogo").files[0];
        if (f) { const fd = new FormData(); fd.append("file", f); const r = await fetch(`/api/profiles/${saved.id}/logo`, { method: "POST", body: fd }); if (!r.ok) throw new Error((await r.json()).detail); }
        closeModal(); toast(pf ? "Profile saved" : "Profile created"); viewSettings();
      } catch (e) { toast(e.message, true); }
    };
  };
  $("#pfAdd").onclick = () => profileModal(null);
  $$("[data-pfedit]").forEach((b) => b.onclick = () => profileModal((S.presetList.profiles || []).find((x) => x.id === b.dataset.pfedit)));
  $$("[data-pfrm]").forEach((b) => b.onclick = async () => { if (!confirm("Remove this profile? Accounts stay connected.")) return; await api("DELETE", "/api/profiles/" + b.dataset.pfrm); viewSettings(); });
  $$("[data-rm]").forEach((b) => b.onclick = async () => { if (!confirm("Remove this account from ClipForge?")) return; await api("DELETE", "/api/accounts/" + b.dataset.rm); viewSettings(); });
  $$("[data-ren]").forEach((el) => el.onclick = async () => { const v = prompt("Rename account:", el.textContent); if (v === null || !v.trim()) return; await api("PATCH", "/api/accounts/" + el.dataset.ren, { label: v }); viewSettings(); });
  $("#sSave").onclick = async () => {
    const body = {
      library_folders: $("#sFolders").value.split("\n").map((s) => s.trim()).filter(Boolean),
      ai: { backend: $("#sBackend").value, claude_code_model: $("#sCcModel").value, anthropic_api_key: $("#sKey").value, api_model: $("#sApiModel").value },
      clips: { min_seconds: +$("#sMin").value, max_seconds: +$("#sMax").value, per_hour: +$("#sPer").value },
      render: { fps: +$("#sFps").value, quality: +$("#sQ").value, encoder: $("#sEnc").value, caption_style: $("#sStyle").value, default_layout: $("#sLayout").value, hook_title: $("#sHook").checked, loudnorm: $("#sLoud").checked },
      transcribe: { model: $("#sWhisper").value },
      brand: { position: $("#bPos").value, size: +$("#bSize").value, opacity: +$("#bOp").value },
      broll: { pexels_api_key: $("#sPexels").value },
      publish: { tiktok: { client_key: $("#sTtKey").value, client_secret: $("#sTtSecret").value, mode: $("#sTtMode").value },
                 instagram: { app_id: $("#sIgApp").value.trim(), app_secret: $("#sIgSecret").value } },
    };
    try { S.cfg = await api("POST", "/api/config", body); toast("Settings saved"); viewSettings(); } catch (e) { toast(e.message, true); }
  };
}

/* ------------------------------------------------------------------ polling */
async function refreshProjects() { S.projects = await api("GET", "/api/projects"); renderSidebar(); }
async function refreshCurrent() {
  if (!S.cur) return;
  try { S.cur = await api("GET", "/api/projects/" + S.cur.id); } catch { return; }
  paintProject();
  if (S.drawerClip) {
    const c = S.cur.clips.find((x) => x.id === S.drawerClip);
    if (c) { paintClipBtns(c); paintPosts(c); }
  }
}

let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  try {
    S.jobs = await api("GET", "/api/jobs");
    await refreshProjects();
    if (!S._schedTick || Date.now() - S._schedTick > 20000) { S._schedTick = Date.now(); loadSchedule(); }
    if (location.hash.startsWith("#p/") && S.cur) await refreshCurrent();
    if (location.hash.startsWith("#setup/") && S.pending && !S.pending.project) paintUpload();
    const busy = S.jobs.some((j) => ["queued", "running"].includes(j.status));
    S.jobs.filter((j) => j.status === "error" && !j._seen).forEach((j) => { j._seen = true; });
    pollTimer = setTimeout(poll, busy ? 1500 : 5000);
  } catch { pollTimer = setTimeout(poll, 5000); }
}

let seenErrors = new Set();
setInterval(() => {
  S.jobs.filter((j) => j.status === "error" && !seenErrors.has(j.id)).forEach((j) => { seenErrors.add(j.id); toast(`${j.label}: ${j.error}`.slice(0, 300), true); });
  S.jobs.filter((j) => j.kind === "publish" && j.status === "done" && !seenErrors.has(j.id)).forEach((j) => { seenErrors.add(j.id); toast(j.error ? `Posted with issues: ${j.error}` : "Posted"); });
}, 1500);

(async function init() {
  try {
    [S.sys, S.cfg] = await Promise.all([api("GET", "/api/system"), api("GET", "/api/config")]);
    S.jobs = await api("GET", "/api/jobs");
    S.jobs.forEach((j) => seenErrors.add(j.id));
    await refreshProjects();
  } catch (e) { $("#main").innerHTML = `<div class="errbox">Can't reach the ClipForge server: ${esc(e.message)}</div>`; return; }
  route();
  loadSchedule();
  poll();
})();
