/* ClipForge live editor: draws the finished clip on a canvas in real time.
   Same geometry, timing and caption styles as the ffmpeg export (app/render.py + app/captions.py). */
window.CFLive = (() => {
  const OW = 1080, OH = 1920;
  let catalog = null;
  const imgCache = new Map();

  async function getCatalog() {
    if (!catalog) catalog = await (await fetch("/api/live/catalog")).json();
    return catalog;
  }
  function loadImg(url) {
    if (!imgCache.has(url)) imgCache.set(url, new Promise((res) => { const i = new Image(); i.onload = () => res(i); i.onerror = () => res(null); i.src = url; }));
    return imgCache.get(url);
  }
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (t, t1, t2, v1, v2) => t <= t1 ? v1 : t >= t2 ? v2 : v1 + (v2 - v1) * (t - t1) / (t2 - t1);
  const hex = (rgb, a = 1) => { rgb = (rgb || "FFFFFF").replace("#", ""); return `rgba(${parseInt(rgb.slice(0, 2), 16)},${parseInt(rgb.slice(2, 4), 16)},${parseInt(rgb.slice(4, 6), 16)},${a})`; };
  const norm = (w) => String(w).toLowerCase().replace(/[^\w']/g, "");
  const esc = (t) => String(t).replace(/\\/g, "\\\\").replace(/\{/g, "(").replace(/\}/g, ")").replace(/\n/g, " ");

  // ---------------------------------------------------------------- captions (port of captions.py)
  function groupWords(words, maxWords, maxChars) {
    const groups = []; let cur = [];
    for (const w of words) {
      if (cur.length) {
        const gap = w.s - cur[cur.length - 1].e;
        const chars = cur.reduce((n, x) => n + x.w.length + 1, 0) + w.w.length;
        if (cur.length >= maxWords || chars > maxChars || gap > 0.6 || /[.!?…]$/.test(cur[cur.length - 1].w)) { groups.push(cur); cur = []; }
      }
      cur.push(w);
      if (/[,;:]$/.test(w.w) && cur.length >= 2) { groups.push(cur); cur = []; }
    }
    if (cur.length) groups.push(cur);
    return groups;
  }

  function fontCss(fonts, family, italic, sizeUnits) {
    const m = fonts[`${family}|${italic ? 1 : 0}`] || fonts[`${family}|0`] || fonts[`${family}|1`] || { scale: 1, asc: 0.8 };
    return { font: `${italic ? "italic " : ""}${(sizeUnits * m.scale).toFixed(2)}px "CF ${family}"`, asc: m.asc, px: sizeUnits * m.scale };
  }

  function roundRect(ctx, x, y, w, h, r) {
    r = Math.max(0, Math.min(r, h / 2, w / 2));
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  class Live {
    constructor(canvas) {
      this.canvas = canvas; canvas.width = OW; canvas.height = OH;
      this.ctx = canvas.getContext("2d");
      this.base = document.createElement("canvas"); this.base.width = OW; this.base.height = OH;
      this.bctx = this.base.getContext("2d");
      this.measure = document.createElement("canvas").getContext("2d");
      this.state = null; this.data = null; this.video = null; this.playing = false; this.raf = 0;
      this.onTime = null; this.onEnded = null; this.brolls = new Map(); this.lastT = -1; this.sfxPlayed = new Set();
      this.audioEls = {};
    }

    async load(pid, cid, override = {}) {
      this.pid = pid; this.cid = cid;
      const cat = await getCatalog();
      this.cat = cat;
      const q = override.layout ? `?layout=${encodeURIComponent(override.layout)}` : "";
      const data = await (await fetch(`/api/projects/${pid}/clips/${cid}/preview${q}`)).json();
      if (data.detail) throw new Error(data.detail);
      this.data = data;
      const st = this.state || {};
      const next = {
        start: st.start ?? data.start, end: st.end ?? data.end,
        style: st.style ?? data.caption_style, position: st.position ?? data.caption_position,
        hookText: st.hookText ?? data.hook_text, hookOn: st.hookOn ?? data.hook_on, hookStyle: st.hookStyle ?? data.hook_style,
        keywords: st.keywords ?? data.keywords, wordEdits: st.wordEdits ?? data.word_edits, cuts: st.cuts ?? data.cuts,
        cut_pauses: st.cut_pauses ?? data.cut_pauses, remove_fillers: st.remove_fillers ?? data.remove_fillers,
        transitions: st.transitions ?? data.transitions, color_fix: st.color_fix ?? data.color_fix,
        emojis: st.emojis ?? data.fx_wanted.emojis, zoom: st.zoom ?? data.fx_wanted.zoom,
        graphics: st.graphics ?? data.fx_wanted.graphics, broll: st.broll ?? data.fx_wanted.broll, sfx: st.sfx ?? data.sfx,
        logo: st.logo ?? !!data.logo, game_fit: st.game_fit ?? data.game_fit,
      };
      if (this.state) Object.assign(this.state, next); else this.state = next;  // keep the same object: the UI holds a reference
      // fonts
      const fams = new Set();
      for (const s of Object.values(cat.styles)) { if (s.font) fams.add(fontCss(cat.fonts, s.font, s.italic, 40).font); if (s.alt_font) fams.add(fontCss(cat.fonts, s.alt_font, s.alt_italic, 40).font); }
      for (const h of Object.values(cat.hooks)) fams.add(fontCss(cat.fonts, h.font, false, 40).font);
      fams.add(fontCss(cat.fonts, "Anton", false, 40).font);
      await Promise.all([...fams].map((f) => document.fonts.load(f).catch(() => null)));
      // video proxy
      if (!this.video || this.video.dataset.src !== data.proxy_url) {
        if (this.video) { this.video.pause(); this.video.remove(); }
        const v = document.createElement("video");
        v.src = data.proxy_url; v.dataset.src = data.proxy_url; v.preload = "auto"; v.playsInline = true; v.crossOrigin = "anonymous";
        v.style.cssText = "position:fixed;left:-9999px;top:0;width:10px;height:10px;opacity:0;pointer-events:none";
        document.body.appendChild(v);
        this.video = v;
        await new Promise((res) => { if (v.readyState >= 1) res(); else { v.onloadedmetadata = () => res(); v.onerror = () => res(); } });
      }
      this.emojiImgs = await Promise.all((data.emojis || []).map((e) => loadImg(e.url)));
      this.logoImg = data.logo ? await loadImg(data.logo.url) : null;
      for (const b of data.broll || []) {
        if (!this.brolls.has(b.url)) {
          const bv = document.createElement("video"); bv.src = b.url; bv.muted = true; bv.loop = true; bv.preload = "auto"; bv.playsInline = true;
          bv.style.cssText = this.video.style.cssText; document.body.appendChild(bv); this.brolls.set(b.url, bv);
        }
      }
      this.rebuild();
      this.seek(0);
      return data;
    }

    set(patch) { Object.assign(this.state, patch); this.rebuild(); this.draw(this.curClip()); }

    // ---- derived data for the current state
    rebuild() {
      const d = this.data, s = this.state, cat = this.cat;
      const dur = s.end - s.start;
      this.dur = dur;
      let words = d.words.filter((w) => w.s >= s.start - 0.05 && w.e <= s.end + 0.2)
        .map((w) => { const k = w.s.toFixed(2); const t = k in s.wordEdits ? String(s.wordEdits[k]).trim() : w.w; return { w: t, s: +(w.s - s.start).toFixed(3), e: +(Math.min(w.e, s.end) - s.start).toFixed(3) }; });
      const fillers = new Set(cat.fillers);
      const cuts = (s.cuts || []).map(([a, b]) => [Math.max(0, a - s.start), Math.min(dur, b - s.start)]).filter(([a, b]) => b > a);
      this.keep = (s.cut_pauses || s.remove_fillers || cuts.length) ? this.keepSegments(words.filter((w) => w.w), dur, d.fps, fillers, cuts) : null;
      this.outDur = this.keep ? this.keep.reduce((n, [a, b]) => n + b - a, 0) : dur;
      let rel = words;
      if (this.keep) {
        rel = [];
        for (const w of words) {
          const mid = (w.s + w.e) / 2;
          if (s.remove_fillers && fillers.has(norm(w.w))) continue;
          if (this.keep.some(([a, b]) => a <= mid && mid <= b)) rel.push({ w: w.w, s: this.remap(w.s), e: this.remap(w.e) });
        }
      }
      this.words = rel.filter((w) => w.w);
      // zoom events (input time)
      const zev = [];
      if (s.zoom) for (const t of d.zooms) { const r = t - s.start; if (r >= 0 && r < dur) zev.push([r, 0.13, 0.12, 0.9, 0.35]); }
      if (s.transitions && this.keep) for (const [a] of this.keep.slice(1)) zev.push([Math.max(0, a - 0.02), 0.06, 0.05, 0.12, 0.18]);
      this.zev = zev;
      const g = d.geom;
      this.camH = g.cam_h || 0;
      this.layout = d.layout;
      this.capY = this.captionY(this.layout, this.camH, s.position);
      this.hookY = this.layout === "facecam" ? 120 : Math.round(OH * 0.14);
      const kw = new Set();
      for (const phrase of s.keywords || []) for (const part of String(phrase).split(/\s+/)) { const n = norm(part); if (n.length >= 3 && !cat.stopwords.includes(n)) kw.add(n); }
      this.kw = kw;
      this.groups = this.buildGroups();
      this.sfxPlayed.clear();
    }

    captionY(layout, camH, position) {
      if (position === "top") return Math.round(OH * 0.22);
      if (position === "middle") return Math.round(OH * 0.5);
      if (position === "bottom") return Math.round(OH * 0.78);
      if (layout === "facecam") return camH;
      if (layout.startsWith("facecam_bar")) return Math.round(OH * 0.80);
      if (layout === "podcast_stack") return OH / 2;
      if (layout === "gameplay") return Math.round(OH * 0.74);
      return Math.round(OH * 0.72);
    }

    keepSegments(words, dur, fps, fillers, cuts = [], maxGap = 0.55, pad = 0.12) {
      const s = this.state;
      if (!words.length && !cuts.length) return null;
      const remove = cuts.map((c) => [c[0], c[1]]); let spoken = words;
      if (s.remove_fillers) { spoken = []; for (const w of words) { if (fillers.has(norm(w.w))) remove.push([w.s - 0.03, w.e + 0.03]); else spoken.push(w); } }
      if (s.cut_pauses && spoken.length) {
        if (spoken[0].s > maxGap) remove.push([0, spoken[0].s - pad]);
        for (let i = 1; i < spoken.length; i++) if (spoken[i].s - spoken[i - 1].e > maxGap) remove.push([spoken[i - 1].e + pad, spoken[i].s - pad]);
        if (dur - spoken[spoken.length - 1].e > maxGap + 0.4) remove.push([spoken[spoken.length - 1].e + 0.4, dur]);
      }
      const rm = remove.map(([a, b]) => [Math.max(0, a), Math.min(dur, b)]).filter(([a, b]) => b - a > 0.12).sort((x, y) => x[0] - y[0]);
      const merged = [];
      for (const [a, b] of rm) { if (merged.length && a <= merged[merged.length - 1][1] + 0.02) merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], b); else merged.push([a, b]); }
      let keep = [], t = 0;
      for (const [a, b] of merged) { if (a > t) keep.push([t, a]); t = Math.max(t, b); }
      if (t < dur) keep.push([t, dur]);
      const snap = (x) => Math.round(x * fps) / fps;
      keep = keep.map(([a, b]) => [snap(a), snap(b)]).filter(([a, b]) => b - a >= 2 / fps);
      if (!keep.length || (keep.length === 1 && keep[0][0] <= 0.001 && keep[0][1] >= snap(dur) - 0.001)) return null;
      return keep;
    }
    remap(t) { if (!this.keep) return t; let acc = 0; for (const [a, b] of this.keep) { if (t < a) return acc; if (t <= b) return acc + (t - a); acc += b - a; } return acc; }

    // ---- caption layout
    textWidth(text, family, italic, size) {
      const f = fontCss(this.cat.fonts, family, italic, size);
      this.measure.font = f.font;
      return this.measure.measureText(text).width;
    }
    layoutWords(texts, st, y, kwFlags) {
      const items = []; const size = st.size;
      if (st.stack) {
        const sizes = st.stack_sizes || [1.0];
        const rows = texts.map((_, i) => [i, size * sizes[Math.min(i, sizes.length - 1)]]);
        let top = y - rows.reduce((n, [, sz]) => n + sz * 0.98, 0) / 2;
        for (const [i, sz] of rows) {
          const w = this.textWidth(texts[i], st.font, !!st.italic, sz);
          items.push({ i, cx: OW / 2, cy: top + sz * 0.49, w, size: sz, line: i, font: st.font, italic: !!st.italic, line_w: w });
          top += sz * 0.98;
        }
        return items;
      }
      const maxw = OW - 2 * st.margin;
      const widths = [], fonts = [];
      texts.forEach((t, i) => {
        let fam = st.font, it = !!st.italic;
        if (st.shuffle) { fam = st.shuffle[i % st.shuffle.length]; it = fam === "DM Serif Display"; }
        if (kwFlags[i] && st.alt_font) { fam = st.alt_font; it = !!st.alt_italic; }
        fonts.push([fam, it]); widths.push(this.textWidth(t, fam, it, size));
      });
      let space = this.textWidth(" ", st.font, !!st.italic, size) + size * 0.10 + st.outline * 1.2;
      if (["pop", "grow", "elastic"].includes(st.active_fx) || st.appear === "pop") space += size * 0.10;
      if (st.active_fx === "grow") space += size * 0.12;
      if (st.chip) space += size * 0.28;
      const lines = []; let cur = [], curw = 0;
      widths.forEach((w, i) => { const add = cur.length ? space + w : w; if (cur.length && curw + add > maxw) { lines.push(cur); cur = [i]; curw = w; } else { cur.push(i); curw += add; } });
      if (cur.length) lines.push(cur);
      const lh = size * st.line_height + (st.chip ? size * 0.25 : 0);
      const top = y - lh * lines.length / 2 + lh / 2;
      lines.forEach((line, li) => {
        const lw = line.reduce((n, i) => n + widths[i], 0) + space * (line.length - 1);
        let x = OW / 2 - lw / 2;
        for (const i of line) { items.push({ i, cx: x + widths[i] / 2, cy: top + li * lh, w: widths[i], size, line: li, font: fonts[i][0], italic: fonts[i][1], line_w: lw }); x += widths[i] + space; }
      });
      return items;
    }
    buildGroups() {
      const st = this.cat.styles[this.cat.style_aliases?.[this.state.style] || this.state.style];
      if (!st || !st.font || !this.words.length) return [];
      const cap = (w) => st.upper ? w.w.toUpperCase() : w.w;
      const groups = groupWords(this.words, st.max_words, st.max_chars);
      const out = [];
      groups.forEach((g, gi) => {
        const gStart = g[0].s;
        const nxt = gi + 1 < groups.length ? groups[gi + 1][0].s : null;
        let gEnd = g[g.length - 1].e + 0.25;
        if (nxt !== null) gEnd = Math.min(nxt - g[g.length - 1].e > 0.35 ? gEnd : nxt, nxt);
        gEnd = Math.min(gEnd, this.outDur);
        const texts = g.map((w) => esc(cap(w)));
        const kwFlags = g.map((w) => this.kw.has(norm(w.w)));
        let items;
        if (st.reveal === "single") items = texts.map((t, i) => { const it = this.layoutWords([t], st, this.capY, [kwFlags[i]])[0]; it.i = i; return it; });
        else items = this.layoutWords(texts, st, this.capY, kwFlags);
        items.sort((a, b) => a.i - b.i);
        const starts = [gStart, ...g.slice(1).map((w) => w.s)];
        const ends = [...g.slice(1).map((w) => w.s), gEnd];
        out.push({ gi, gStart, gEnd, texts, kwFlags, items, starts, ends, st });
      });
      return out;
    }

    // ---- time
    curClip() { return this.video ? this.data.proxy_start + this.video.currentTime - this.state.start : 0; }
    seek(tClip) {
      tClip = clamp(tClip, 0, this.dur);
      if (this.video) this.video.currentTime = Math.max(0, this.state.start + tClip - this.data.proxy_start);
      this.sfxPlayed.clear();
      const once = () => this.draw(tClip);
      if (this.video) this.video.addEventListener("seeked", once, { once: true });
      this.draw(tClip);
    }
    async play() {
      if (!this.video) return;
      if (this.curClip() >= this.dur - 0.05) this.seek(0);
      this.playing = true;
      try { await this.video.play(); } catch (e) { this.playing = false; return; }
      const loop = () => {
        if (!this.playing) return;
        let t = this.curClip();
        if (this.keep) { // skip removed pauses
          const seg = this.keep.find(([a, b]) => t >= a - 0.001 && t < b);
          if (!seg) { const nx = this.keep.find(([a]) => a > t); if (nx) { this.video.currentTime += nx[0] - t; t = nx[0]; } else { this.stopAtEnd(); return; } }
        }
        if (t >= this.dur) { this.stopAtEnd(); return; }
        this.draw(t);
        if (this.onTime) this.onTime(t, this.remap(t));
        this.raf = requestAnimationFrame(loop);
      };
      this.raf = requestAnimationFrame(loop);
    }
    stopAtEnd() { this.pause(); this.draw(this.dur); if (this.onTime) this.onTime(this.dur, this.outDur); if (this.onEnded) this.onEnded(); }
    pause() { this.playing = false; cancelAnimationFrame(this.raf); if (this.video) this.video.pause(); for (const b of this.brolls.values()) b.pause(); }
    toggle() { this.playing ? this.pause() : this.play(); }
    destroy() { this.pause(); if (this.video) this.video.remove(); for (const b of this.brolls.values()) b.remove(); this.brolls.clear(); }

    // ---- drawing
    zoomAt(t) { let z = 1; for (const [t0, amp, r, h, f] of this.zev) { const end = t0 + r + h + f; z += amp * clamp((t - t0) / r, 0, 1) * clamp((end - t) / f, 0, 1); } return z; }

    drawBase(ctx) {
      const v = this.video, g = this.data.geom, d = this.data;
      ctx.fillStyle = "#000"; ctx.fillRect(0, 0, OW, OH);
      if (!v || v.readyState < 2) return;
      const sx = v.videoWidth / d.src_w, sy = v.videoHeight / d.src_h;
      const crop = (x, y, w, h, dx, dy, dw, dh) => ctx.drawImage(v, x * sx, y * sy, w * sx, h * sy, dx, dy, dw, dh);
      if (this.state.color_fix) ctx.filter = "contrast(1.07) saturate(1.22) brightness(1.012)";
      if (g.kind === "facecam") {
        const [cx, cy, cw, ch] = g.cam, [gx, gy, gw, gh] = g.game, bh = g.bar_h || 0;
        crop(cx, cy, cw, ch, 0, 0, OW, g.cam_h);
        if (bh) { const f = ctx.filter; ctx.filter = "none"; ctx.fillStyle = "#" + (g.bar || "000000"); ctx.fillRect(0, g.cam_h, OW, bh); ctx.filter = f; }
        if (this.state.game_fit) {
          const gh2 = OH - g.cam_h - bh, top = g.cam_h + bh;
          ctx.save(); ctx.beginPath(); ctx.rect(0, top, OW, gh2); ctx.clip();
          const f0 = ctx.filter; ctx.filter = (this.state.color_fix ? f0 + " " : "") + "blur(28px) brightness(.85) saturate(1.1)";
          const sc = Math.max(OW / d.src_w, gh2 / d.src_h), bw = d.src_w * sc, bhh = d.src_h * sc;
          crop(0, 0, d.src_w, d.src_h, (OW - bw) / 2 - 40, top + (gh2 - bhh) / 2 - 40, bw + 80, bhh + 80);
          ctx.filter = f0;
          const fh = OW * d.src_h / d.src_w; crop(0, 0, d.src_w, d.src_h, 0, top + (gh2 - fh) / 2, OW, fh);
          ctx.restore();
        } else crop(gx, gy, gw, gh, 0, g.cam_h + bh, OW, OH - g.cam_h - bh);
      } else if (g.kind === "fill") {
        const s = Math.max(OW / d.src_w, OH / d.src_h), w = d.src_w * s, h = d.src_h * s;
        crop(0, 0, d.src_w, d.src_h, (OW - w) / 2, (OH - h) / 2, w, h);
      } else if (g.kind === "stack") {
        const [a, b] = g.parts;
        crop(a[2], a[3], a[0], a[1], 0, 0, OW, g.half); crop(b[2], b[3], b[0], b[1], 0, g.half, OW, OH - g.half);
      } else if (g.kind === "pan") {
        const T = d.proxy_start + v.currentTime; let x = g.keys.length ? g.keys[0][1] : (g.W - g.crop_w) / 2;
        for (let i = 0; i < g.keys.length; i++) {
          if (g.keys[i][0] <= T) { x = g.keys[i][1]; if (!g.step && i + 1 < g.keys.length && g.keys[i + 1][0] > T) x = lerp(T, g.keys[i][0], g.keys[i + 1][0], g.keys[i][1], g.keys[i + 1][1]); } else break;
        }
        crop(x, 0, g.crop_w, g.H, 0, 0, OW, OH);
      } else if (g.kind === "crop") {
        crop(g.x, 0, g.cw, g.H, 0, 0, OW, OH);
      } else { // fit with blurred background
        const s = Math.max(OW / d.src_w, OH / d.src_h), w = d.src_w * s, h = d.src_h * s;
        ctx.save(); ctx.filter = (this.state.color_fix ? ctx.filter + " " : "") + "blur(28px) brightness(0.8) saturate(1.15)";
        crop(0, 0, d.src_w, d.src_h, (OW - w) / 2 - 40, (OH - h) / 2 - 40, w + 80, h + 80); ctx.restore();
        if (this.state.color_fix) ctx.filter = "contrast(1.07) saturate(1.22) brightness(1.012)";
        const fh = OW * d.src_h / d.src_w; crop(0, 0, d.src_w, d.src_h, 0, (OH - fh) / 2, OW, fh);
      }
      ctx.filter = "none";
    }

    draw(tClip) {
      const ctx = this.ctx, s = this.state, d = this.data;
      const tOut = this.remap(tClip);
      this.drawBase(this.bctx);
      const z = this.zoomAt(tClip);
      ctx.save();
      if (z > 1.0005) {
        const fy = this.layout.startsWith("facecam") ? this.camH / 2 / OH : (["track", "podcast"].includes(this.layout) ? 0.42 : 0.5);
        ctx.translate(OW / 2, fy * OH); ctx.scale(z, z); ctx.translate(-OW / 2, -fy * OH);
      }
      ctx.drawImage(this.base, 0, 0); ctx.restore();
      // B-roll
      if (s.broll) for (const b of d.broll) {
        const t0 = this.remap(b.t - s.start); const dd = Math.min(b.duration, Math.max(0, this.outDur - t0 - 0.3));
        if (dd < 1 || b.t < s.start) continue;
        const bv = this.brolls.get(b.url); const lt = tOut - t0;
        if (lt >= 0 && lt < dd && bv) {
          if (this.playing && bv.paused) { bv.currentTime = lt % (bv.duration || 1e9); bv.play().catch(() => {}); }
          if (!this.playing && Math.abs(bv.currentTime - lt) > 0.3) bv.currentTime = lt;
          const top = this.layout.startsWith("facecam") ? this.camH + (this.data.geom.bar_h || 0) : 0;
          const rh = OH - top, ry = top;
          const a = Math.min(clamp(lt / 0.18, 0, 1), clamp((dd - lt) / 0.2, 0, 1));
          if (bv.readyState >= 2) {
            const sc = Math.max(OW / bv.videoWidth, rh / bv.videoHeight), w = bv.videoWidth * sc, h = bv.videoHeight * sc;
            ctx.save(); ctx.globalAlpha = a; ctx.beginPath(); ctx.rect(0, ry, OW, rh); ctx.clip();
            ctx.drawImage(bv, (OW - w) / 2, ry + (rh - h) / 2, w, h); ctx.restore();
          }
          this.sfx("whoosh", Math.max(0, t0 - 0.15), tOut);
        } else if (bv && !bv.paused) bv.pause();
      }
      // emojis
      if (s.emojis) d.emojis.forEach((e, k) => {
        const img = this.emojiImgs[k]; if (!img || e.t < s.start) return;
        const t0 = this.remap(e.t - s.start); const dd = Math.min(1.6, Math.max(0, this.outDur - t0 - 0.1));
        if (dd < 0.5) return; const lt = tOut - t0; if (lt < 0 || lt >= dd) return;
        const ex = OW / 2 - 75 + (k % 2 ? 120 : -120), ey = this.capY - 230 + 40 * Math.max(0, 1 - lt / 0.2);
        ctx.save(); ctx.globalAlpha = Math.min(clamp(lt / 0.12, 0, 1), clamp((dd - lt) / 0.25, 0, 1)); ctx.drawImage(img, ex, ey, 150, 150); ctx.restore();
        this.sfx("pop", t0, tOut);
      });
      // captions, hook, graphics
      this.drawCaptions(ctx, tOut);
      if (s.hookOn && s.hookText.trim()) this.drawHook(ctx, tOut);
      if (s.graphics) for (const g of d.graphics) {
        if (g.t < s.start) continue; const t0 = this.remap(g.t - s.start);
        if (t0 < this.outDur - 0.8) { this.drawGfx(ctx, g.text, t0, Math.min(1.5, this.outDur - t0), tOut); this.sfx("ding", t0, tOut); }
      }
      if (s.zoom && s.sfx) for (const t of d.zooms) if (t >= s.start) this.sfx("boom", this.remap(t - s.start), tOut);
      // logo
      if (s.logo && this.logoImg && d.logo) {
        const L = d.logo, lw = Math.round(OW * L.size), lh = lw * this.logoImg.height / this.logoImg.width, m = 40;
        const x = L.position.includes("left") ? m : OW - lw - m, y = L.position.includes("top") ? m : OH - lh - m;
        ctx.save(); ctx.globalAlpha = L.opacity; ctx.drawImage(this.logoImg, x, y, lw, lh); ctx.restore();
      }
      this.lastT = tOut;
    }

    sfx(name, t0, tOut) {
      if (!this.state.sfx || !this.playing) return;
      const key = `${name}@${t0.toFixed(2)}`;
      if (tOut >= t0 && tOut < t0 + 0.25 && !this.sfxPlayed.has(key)) {
        this.sfxPlayed.add(key);
        const a = new Audio(`/assets/sfx/${name}.wav`); a.volume = { whoosh: 0.55, pop: 0.45, ding: 0.35, boom: 0.3 }[name] || 0.4; a.play().catch(() => {});
      }
    }

    // text with ASS-like outline/shadow; (cx, cy) is the centre of the line box (\an5)
    text(ctx, txt, cx, cy, o) {
      const f = fontCss(this.cat.fonts, o.family, o.italic, o.size);
      ctx.save();
      ctx.translate(cx, cy);
      if (o.rot) ctx.rotate(-o.rot * Math.PI / 180);
      ctx.scale(o.sx ?? 1, o.sy ?? 1);
      ctx.font = f.font; ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
      ctx.lineJoin = "round"; ctx.lineCap = "round"; ctx.miterLimit = 2;
      if (o.alpha !== undefined) ctx.globalAlpha *= o.alpha;
      if (o.blur) ctx.filter = `blur(${o.blur}px)`;
      const by = -o.size / 2 + f.asc * o.size;
      const pass = (dx, dy, fill, stroke, lw) => {
        if (stroke && lw > 0) { ctx.strokeStyle = stroke; ctx.lineWidth = lw * 2; ctx.strokeText(txt, dx, by + dy); }
        if (fill) { ctx.fillStyle = fill; ctx.fillText(txt, dx, by + dy); }
      };
      if (o.deep) pass(o.deep[0], o.deep[1], o.deep[2], o.deep[2], o.outline);
      else if (o.shadow) pass(o.shadow, o.shadow, "rgba(0,0,0,0.75)", o.outline ? "rgba(0,0,0,0.75)" : null, o.outline);
      if (o.glow) { ctx.save(); ctx.filter = "blur(5px)"; pass(0, 0, null, o.outlineColor, o.outline + 2); ctx.restore(); }
      pass(0, 0, o.hollow ? null : o.fill, o.outlineColor, o.outline);
      ctx.restore();
    }

    drawCaptions(ctx, t) {
      const g = this.groups.find((x) => t >= x.gStart && t < x.gEnd);
      if (!g) { this.prevDot = null; return; }
      const st = g.st, size = st.size;
      const vis = (i) => {
        if (st.reveal === "group") return [g.gStart, g.gEnd];
        if (st.reveal === "single") return [g.starts[i], g.ends[i]];
        return [g.starts[i], g.gEnd];
      };
      // layer 0: line boxes
      if (st.line_box) {
        const seen = new Map(); for (const it of g.items) if (!seen.has(it.line)) seen.set(it.line, it);
        for (const it of seen.values()) {
          const bw = it.line_w + size * 0.7, bh = size * 1.28;
          ctx.fillStyle = hex(st.line_box, 1 - (st.line_box_alpha ?? 0x40) / 255);
          roundRect(ctx, OW / 2 - bw / 2, it.cy + size * 0.02 - bh / 2, bw, bh, size * 0.28); ctx.fill();
        }
      }
      const drawWord = (layer) => g.items.forEach((it, i) => {
        const [va, vb] = vis(i); if (t < va || t >= vb) return;
        const sI = g.starts[i], eI = g.ends[i];
        const isKw = g.kwFlags[i];
        let state, a; // segment state and its start
        if (t < sI) { state = "before"; a = va; } else if (t < eI) { state = "active"; a = Math.max(va, sI); } else { state = "after"; a = eI; }
        const first = (state === "before") || (state === "active" && va >= sI) ;
        const ms = (t - a) * 1000;
        const cx = it.cx, cy = it.cy, sz = it.size;
        const tilt = st.tilt ? ((g.gi + i) % 2 ? st.tilt : -st.tilt) : 0;
        let color;
        const stackCol = st.stack ? (st.stack_colors || ["FFFFFF"])[Math.min(i, (st.stack_colors || [1]).length - 1)] : null;
        if (state === "active" && st.active) color = st.active;
        else if (state === "after" && st.spoken) color = st.spoken;
        else if (isKw && st.keyword && state !== "active") color = st.keyword;
        else if (stackCol) color = stackCol;
        else if (st.dim && state !== "active") color = st.dim;
        else color = st.color;
        let sx = 1, sy = 1, alpha = 1, blur = 0, dy = 0, rot = tilt, anim = false;
        if (first && st.appear) {
          anim = true;
          const ap = st.appear;
          if (ap === "pop") { const v = ms < 90 ? lerp(ms, 0, 90, 55, 110) : lerp(ms, 90, 170, 110, 100); sx = sy = v / 100; }
          else if (ap === "fade") alpha = lerp(ms, 0, 160, 0, 1);
          else if (ap === "fast_fade") alpha = lerp(ms, 0, 60, 0, 1);
          else if (ap === "bounce") { dy = lerp(ms, 0, 160, 70, 0); sy = lerp(ms, 120, 220, 1.2, 1); sx = lerp(ms, 120, 220, 0.9, 1); }
          else if (ap === "blur") { blur = lerp(ms, 0, 220, 14, 0); alpha = lerp(ms, 0, 220, 1 - 0x90 / 255, 1); }
        }
        if (state === "active" && !anim) {
          const fx = st.active_fx;
          if (fx === "pop") { const v = ms < 70 ? lerp(ms, 0, 70, 100, 116) : lerp(ms, 70, 150, 116, 108); sx = sy = v / 100; }
          else if (fx === "grow") sx = sy = lerp(ms, 0, 120, 1, 1.32);
          else if (fx === "elastic") { if (ms < 90) { sx = lerp(ms, 0, 90, 1.4, 0.92); sy = lerp(ms, 0, 90, 0.82, 1.08); } else { sx = lerp(ms, 90, 190, 0.92, 1); sy = lerp(ms, 90, 190, 1.08, 1); } }
          else if (fx === "shake") { const seq = [6, -6, 4, -4, 2, 0]; const k = Math.min(5, Math.floor(ms / 45)); rot = lerp(ms, k * 45, k * 45 + 45, k ? seq[k - 1] : 0, seq[k]); }
        }
        if (layer === 3) { // chips + sweep
          if (st.chip) {
            const cc = state === "active" && st.chip_active ? st.chip_active : st.chip;
            const bw = it.w + sz * 0.42, bh = sz * 1.18;
            ctx.save(); ctx.translate(cx, cy + sz * 0.03); if (tilt) ctx.rotate(-tilt * Math.PI / 180);
            if (st.appear === "pop" && anim) ctx.scale(sx, sy);
            ctx.shadowColor = "rgba(0,0,0,0.45)"; ctx.shadowOffsetX = 3; ctx.shadowOffsetY = 3; ctx.fillStyle = hex(cc);
            roundRect(ctx, -bw / 2, -bh / 2, bw, bh, sz * 0.22); ctx.fill(); ctx.restore();
          }
          if (state === "active" && st.active_fx === "sweep") {
            const bw = it.w + sz * 0.36, bh = sz * 1.12, x1 = cx - bw / 2;
            const vw = lerp(ms, 0, 130, 1, bw);
            ctx.save(); ctx.beginPath(); ctx.rect(x1, cy - bh / 2 - 4, vw, bh + 8); ctx.clip(); ctx.fillStyle = hex(st.box);
            roundRect(ctx, x1, cy + sz * 0.03 - bh / 2, bw, bh, sz * 0.2); ctx.fill(); ctx.restore();
          }
          return;
        }
        if (layer === 4) { // underline, dot, glitch
          if (st.active_fx === "underline" && (state === "active" || isKw)) {
            const uw = it.w * 1.02, uh = sz * 0.13, ux1 = cx - uw / 2, uy = cy + sz * 0.5;
            const vw = lerp(ms, 0, 180, 1, uw);
            ctx.save(); ctx.beginPath(); ctx.rect(ux1, uy - 30, vw, 60); ctx.clip(); ctx.fillStyle = hex(st.underline);
            roundRect(ctx, ux1, uy - uh / 2, uw, uh, uh / 2); ctx.fill(); ctx.restore();
          }
          if (state === "active" && st.active_fx === "dot") {
            const dd = sz * 0.24, dyy = cy - sz * 0.72;
            const pd = this.prevDot;
            if (!pd || pd.gi !== g.gi || pd.i !== i) {
              const same = pd && pd.gi === g.gi;
              this.prevDot = { gi: g.gi, i, fx: same ? pd.x : cx, fy: same ? pd.y : dyy, x: cx, y: dyy };
            }
            const cur = this.prevDot;
            ctx.fillStyle = hex(st.dot); ctx.beginPath();
            ctx.arc(lerp(ms, 0, 120, cur.fx, cx), lerp(ms, 0, 120, cur.fy, dyy), dd / 2, 0, Math.PI * 2); ctx.fill();
          }
          if (state === "active" && st.active_fx === "glitch") {
            const k = Math.floor(ms / 70); const on = k < 1 || k >= 8 ? true : !(k % 2);
            if (on) for (const [off, gc] of [[-6, "FF2D55"], [6, "2DE1FF"]]) this.text(ctx, g.texts[i], cx + off, cy, { family: it.font, italic: it.italic, size: sz, fill: hex(gc), outline: 0, alpha: 1 - 0x50 / 255 });
          }
          return;
        }
        // layer 5: the word
        const deep = st.deep ? [st.deep[0], st.deep[1], hex(st.deep[2])] : null;
        this.text(ctx, g.texts[i], cx, cy + dy, { family: it.font, italic: it.italic, size: sz, fill: hex(color), outline: st.outline, outlineColor: hex(st.outline_color), shadow: st.shadow, sx, sy, rot, alpha, blur, glow: st.glow, hollow: st.hollow && state !== "active", deep });
      });
      // layer 2: cursor
      if (st.cursor) g.items.forEach((it, i) => {
        const a = g.starts[i], b = i < g.items.length - 1 ? g.ends[i] : g.gEnd;
        if (t < a || t >= b) return;
        const k = Math.floor((t - a) / 0.45); if (k % 2) return;
        ctx.fillStyle = hex(st.cursor); const cw = it.size * 0.09, ch = it.size * 0.82;
        roundRect(ctx, it.cx + it.w / 2 + it.size * 0.12 - cw / 2, it.cy - ch / 2, cw, ch, 2); ctx.fill();
      });
      drawWord(3); drawWord(4); drawWord(5);
    }

    drawHook(ctx, t) {
      const bar = this.data.geom.bar_h || 0;
      const hs = bar ? this.cat.hooks[this.data.geom.bar === "FFFFFF" ? "bar_light" : "bar_dark"]
        : (this.cat.hooks[this.cat.hook_aliases?.[this.state.hookStyle] || this.state.hookStyle] || this.cat.hooks.headline);
      const end = bar ? this.outDur : Math.min(this.data.hook_seconds, this.outDur);
      if (t >= end) return;
      const alpha = Math.min(clamp(t / 0.12, 0, 1), clamp((end - t) / 0.2, 0, 1));
      let txt = this.state.hookText.trim(); if (hs.upper) txt = txt.toUpperCase();
      if (bar && txt === txt.toUpperCase()) txt = txt[0] + txt.slice(1).toLowerCase();
      const f = fontCss(this.cat.fonts, hs.font, false, hs.size);
      ctx.save(); ctx.globalAlpha = alpha; ctx.font = f.font; ctx.textAlign = "center"; ctx.textBaseline = "alphabetic"; ctx.lineJoin = "round";
      const maxw = OW - 180; const lines = []; let cur = "";
      for (const w of txt.split(/\s+/)) { const tryS = cur ? cur + " " + w : w; if (cur && ctx.measureText(tryS).width > maxw) { lines.push(cur); cur = w; } else cur = tryS; }
      if (cur) lines.push(cur);
      let y = bar ? this.camH + bar / 2 - lines.length * hs.size / 2 : this.hookY;
      for (const ln of lines) {
        const w = ctx.measureText(ln).width;
        if (hs.border_style === 3) { ctx.fillStyle = hex(hs.edge); ctx.fillRect(OW / 2 - w / 2 - hs.outline, y - hs.outline, w + 2 * hs.outline, hs.size + 2 * hs.outline); }
        else { if (hs.shadow) { ctx.fillStyle = "rgba(0,0,0,0.75)"; ctx.strokeStyle = "rgba(0,0,0,0.75)"; ctx.lineWidth = hs.outline * 2; ctx.strokeText(ln, OW / 2 + hs.shadow, y + f.asc * hs.size + hs.shadow); ctx.fillText(ln, OW / 2 + hs.shadow, y + f.asc * hs.size + hs.shadow); }
          ctx.strokeStyle = hex(hs.edge); ctx.lineWidth = hs.outline * 2; ctx.strokeText(ln, OW / 2, y + f.asc * hs.size); }
        ctx.fillStyle = hex(hs.text); ctx.fillText(ln, OW / 2, y + f.asc * hs.size);
        y += hs.size;
      }
      ctx.restore();
    }

    drawGfx(ctx, text, t0, d, t) {
      if (t < t0 || t >= t0 + d) return;
      const txt = esc(String(text).toUpperCase()).slice(0, 28); if (!txt) return;
      const gy = this.layout.startsWith("facecam") ? this.camH + (this.data.geom.bar_h || 0) + 220 : Math.round(OH * 0.33);
      const tilt = Math.round(t0 * 10) % 2 ? -4 : 4;
      const ms = (t - t0) * 1000;
      const sc = (ms < 140 ? lerp(ms, 0, 140, 20, 112) : lerp(ms, 140, 240, 112, 100)) / 100;
      const alpha = clamp((t0 + d - t) / 0.18, 0, 1);
      const f = fontCss(this.cat.fonts, "Anton", false, 128);
      ctx.save(); ctx.globalAlpha = alpha; ctx.translate(OW / 2, gy); ctx.rotate(-tilt * Math.PI / 180); ctx.scale(sc, sc);
      ctx.font = f.font; ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
      const w = ctx.measureText(txt).width;
      ctx.fillStyle = hex("FF3B5C"); ctx.fillRect(-w / 2 - 22, -64 - 22, w + 44, 128 + 44);
      ctx.fillStyle = "#fff"; ctx.fillText(txt, 0, -64 + f.asc * 128);
      ctx.restore();
    }
  }

  return { Live, getCatalog };
})();
