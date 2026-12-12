// The page side of `spider`. spider.py evaluates this in the tab and awaits the result.
// Extraction reads the DOM; the creature is the visible half: a link is caught when a foot lands on it.
(async function spider(opts) {
  const decode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };

  // Identifier kinds, matched against a link's decoded href.
  const IDS = [
    ['doi', /(?:doi\.org\/|[?&]doi=)(10\.\d{4,9}\/[^\s?#&]+)/i],
    ['pmc', /ncbi\.nlm\.nih\.gov\/.*?PMC(\d+)/i],
    ['pmid', /pubmed[^/]*\/(\d+)/i],
    ['arxiv', /arxiv\.org\/(?:abs|pdf)\/([^?#]+)/i],
    ['bibcode', /(?:adsabs\.harvard\.edu|scixplorer\.org)\/abs\/([^?#/]+)/i],
    ['hdl', /hdl\.handle\.net\/([^?#]+)/i],
    ['oclc', /worldcat\.org\/oclc\/(\d+)/i],
    ['isbn', /(?:BookSources\/|isbn[=/:])([\dXx-]{10,17})/i],
    ['issn', /issn[=/:](\d{4}-\d{3}[\dXx])/i],
    ['s2cid', /CorpusID:(\d+)/i],
    ['email', /^mailto:([^?]+)/i],
  ];

  function classify(href) {
    const h = decode(href);
    for (const [kind, re] of IDS) {
      const m = h.match(re);
      if (m) return { kind, id: kind === 'pmc' ? 'PMC' + m[1] : m[1] };
    }
    return { kind: 'link' };
  }

  const visible = (el) => (el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : true);
  const docRect = (el) => {
    const r = el.getClientRects()[0];
    if (!r || r.width < 2 || r.height < 2) return null;
    return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height };
  };
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();

  // ---------- extraction ----------
  const main = document.querySelector('main, article, [role=main]') || document.body;
  const links = [], headings = [], images = [], targets = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href;
    if (!/^(https?:|mailto:)/i.test(href)) continue;
    const text = clean(a.textContent).slice(0, 300);
    const c = classify(href);
    const key = href + '\n' + text;
    let rec = null;
    if (!seen.has(key)) {
      seen.add(key);
      rec = { text, href, kind: c.kind };
      if (c.id) rec.id = c.id;
      else { rec.internal = a.host === location.host; rec.main = main.contains(a); }
      links.push(rec);
    }
    if (!opts.quick && visible(a)) {
      const r = docRect(a);
      if (r) targets.push({ ...r, kind: c.kind, label: c.id || text, rec });
    }
  }
  for (const h of document.querySelectorAll('h1, h2, h3')) {
    const text = clean(h.textContent);
    if (!text) continue;
    headings.push({ level: +h.tagName[1], text });
    if (!opts.quick && visible(h)) {
      const r = docRect(h);
      if (r) targets.push({ ...r, kind: 'heading', label: text });
    }
  }
  for (const im of document.querySelectorAll('img[src]')) {
    if ((im.naturalWidth || im.width) < 80 || !/^https?:/i.test(im.currentSrc || im.src)) continue;
    images.push({ src: im.currentSrc || im.src, alt: im.alt || '' });
    if (!opts.quick && visible(im)) {
      const r = docRect(im);
      if (r) targets.push({ ...r, kind: 'image', label: '' });
    }
  }
  const text = (main.innerText || '').slice(0, opts.maxText || 200000);
  // The opening: the first few real paragraphs, for the digest.
  const lead = [...main.querySelectorAll('p')].map((p) => clean(p.innerText)).filter((t) => t.length > 120).slice(0, 3);

  function result(touched) {
    const ids = {};
    for (const l of links) if (l.id) (ids[l.kind] ||= new Set()).add(l.id);
    for (const k in ids) ids[k] = [...ids[k]];
    return {
      url: location.href, title: document.title, lead, headings, links, ids, images, text,
      spider: { targets: targets.length, touched },
    };
  }
  if (opts.quick) return result(0);

  // ---------- the creature ----------
  document.getElementById('__spider_root')?.remove();
  const root = document.createElement('div');
  root.id = '__spider_root';
  root.style.cssText = 'position:fixed;inset:0;z-index:2147483647;pointer-events:none;';
  // Darkens the page without touching its DOM or layout.
  const dark = document.createElement('div');
  dark.style.cssText = 'position:absolute;inset:0;backdrop-filter:invert(1) hue-rotate(180deg);';
  const cv = document.createElement('canvas');
  cv.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;';
  root.append(dark, cv);
  document.documentElement.append(root);
  const ctx = cv.getContext('2d');
  let W = 0, H = 0;
  function fit() {
    const d = devicePixelRatio || 1;
    W = innerWidth; H = innerHeight;
    cv.width = W * d; cv.height = H * d;
    ctx.setTransform(d, 0, 0, d, 0, 0);
  }
  fit();
  addEventListener('resize', fit);

  const INK = { leg: '#ff5a3c', joint: '#e9e4d4', link: '#3f6bff', id: '#ff2fb0', heading: '#ff8a2a', image: '#58d68d' };
  const colour = (k) => INK[k] || INK.id;

  // Reading order, plus rows of 200px so a leg only looks at targets near it.
  targets.sort((a, b) => a.y - b.y || a.x - b.x);
  const ROW = 200, rows = new Map();
  for (const t of targets) {
    t.cx = t.x + t.w / 2; t.cy = t.y + t.h / 2;
    const k = Math.floor(t.cy / ROW);
    (rows.get(k) || rows.set(k, []).get(k)).push(t);
  }

  const L1 = 62, L2 = 80, REACH = (L1 + L2) * 0.93;
  const REST = [[0.6, 100], [1.1, 112], [1.65, 112], [2.25, 100]]; // angle from heading, distance
  const body = { x: innerWidth / 2, y: scrollY + 120, vx: 0, vy: 0, a: Math.PI / 2 };
  if (targets.length) { body.x = targets[0].cx; body.y = Math.max(40, targets[0].cy - 160); }
  const legs = [];
  for (const side of [-1, 1]) REST.forEach(([ang, dist], i) => {
    const a = body.a + side * ang;
    const f = { x: body.x + Math.cos(a) * dist, y: body.y + Math.sin(a) * dist };
    legs.push({ side, i, ang: side * ang, dist, x: f.x, y: f.y, fx: f.x, fy: f.y, tx: f.x, ty: f.y, t: 1, hold: null, rest: 0 });
  });

  const lifted = [];        // identifiers pulled off the page: enlarged, dragged on a thread, then dropped
  let head = 0, caught = 0, goal = null, done = false, finish;
  // The frontier is a line that moves down the page so the last target is reached as the time runs out.
  // The spider hunts just ahead of it; whatever falls well behind it uncaught is swept in.
  const firstY = targets.length ? targets[0].cy : 0;
  const span = targets.length ? targets[targets.length - 1].cy - firstY + 3 * REACH : 0;
  const finished = new Promise((r) => (finish = r));
  const t0 = performance.now(), budget = (opts.time || 45) * 1000;
  const mouse = { x: null, y: null };
  addEventListener('mousemove', (e) => { mouse.x = e.clientX + scrollX; mouse.y = e.clientY + scrollY; });

  function catchIt(t, byFoot) {
    if (t.caught) return;
    t.caught = performance.now();
    caught++;
    if (byFoot && t.kind !== 'link' && t.kind !== 'heading' && t.kind !== 'image' && t.label) {
      // Longer identifiers are heavier: they are dragged for less time before the thread lets go.
      const hold = Math.max(0.5, 1.8 - t.label.length * 0.04);
      lifted.push({ t, x: t.cx, y: t.cy, vx: 0, vy: 0, rot: 0, scale: 1, born: t.caught, hold, free: false });
      if (lifted.length > 40) lifted.shift();
    }
  }

  function nextGoal(frontier) {
    let best = null, bd = Infinity;
    for (let i = head; i < targets.length && targets[i].cy < frontier + REACH; i++) {
      const t = targets[i];
      if (t.caught || t.claimed) continue;
      const d = Math.hypot(t.cx - body.x, t.cy - body.y);
      if (d < bd) { bd = d; best = t; }
    }
    return best;
  }

  function reachable(leg) {
    // The nearest uncaught, unclaimed target inside this leg's own sector.
    const a0 = body.a + leg.ang;
    let best = null, bd = Infinity;
    const k0 = Math.floor((body.y - REACH) / ROW), k1 = Math.floor((body.y + REACH) / ROW);
    for (let k = k0; k <= k1; k++) for (const t of rows.get(k) || []) {
      if (t.caught || t.claimed) continue;
      const dx = t.cx - body.x, dy = t.cy - body.y, d = Math.hypot(dx, dy);
      if (d < 25 || d > REACH) continue;
      let da = Math.atan2(dy, dx) - a0;
      da = Math.atan2(Math.sin(da), Math.cos(da));
      if (Math.abs(da) > 0.35) continue;
      if (d < bd) { bd = d; best = t; }
    }
    return best;
  }

  function step(leg, x, y, target) {
    leg.fx = leg.x; leg.fy = leg.y; leg.tx = x; leg.ty = y; leg.t = 0;
    leg.hold = target || null;
    if (target) target.claimed = true;
  }

  function update(dt, now) {
    const rate = Math.max(span / (budget / 1000), 110);
    const frontier = firstY + rate * (now - t0) / 1000;
    if (!done) {
      while (head < targets.length && (targets[head].caught || targets[head].cy < frontier - 2 * REACH)) catchIt(targets[head++], false);
      if (head >= targets.length) { done = true; finish(); }
      else if (!goal || goal.caught || goal.claimed) goal = nextGoal(frontier);
    }
    let gx = body.x, gy = body.y;
    if (!done && goal) { gx = goal.cx; gy = goal.cy; }
    else if (!done) gy = frontier;
    else if (done && mouse.x !== null) { gx = mouse.x; gy = mouse.y; }
    const dx = gx - body.x, dy = gy - body.y, d = Math.hypot(dx, dy);
    const want = done ? Math.min(220, d * 1.5) : Math.min(1400, Math.max(300, rate * 1.8));
    const stop = done ? 70 : 20;
    const k = d > stop ? want / d : 0;
    body.vx += (dx * k - body.vx) * Math.min(1, dt * 5);
    body.vy += (dy * k - body.vy) * Math.min(1, dt * 5);
    body.x += body.vx * dt; body.y += body.vy * dt;
    const v = Math.hypot(body.vx, body.vy);
    if (v > 12) {
      let da = Math.atan2(body.vy, body.vx) - body.a;
      da = Math.atan2(Math.sin(da), Math.cos(da));
      body.a += da * Math.min(1, dt * 6);
    }

    const stepTime = Math.min(0.16, Math.max(0.05, 0.16 * 260 / Math.max(v, 1)));
    let inAir = legs.filter((l) => l.t < 1).length;
    for (const leg of legs) {
      if (leg.t < 1) {
        leg.t = Math.min(1, leg.t + dt / stepTime);
        const e = leg.t * leg.t * (3 - 2 * leg.t);
        leg.x = leg.fx + (leg.tx - leg.fx) * e;
        leg.y = leg.fy + (leg.ty - leg.fy) * e;
        if (leg.t === 1) {
          if (leg.hold) catchIt(leg.hold, true);
          leg.rest = now + 60;
        }
        continue;
      }
      const far = Math.hypot(leg.x - body.x, leg.y - body.y) > REACH;
      if (!far && (inAir >= 3 || now < leg.rest)) continue;
      const a = body.a + leg.ang;
      const ix = body.x + Math.cos(a) * leg.dist + body.vx * 0.12;
      const iy = body.y + Math.sin(a) * leg.dist + body.vy * 0.12;
      const t = done || far ? null : reachable(leg);
      if (t) { step(leg, t.cx, t.cy, t); inAir++; continue; }
      const off = Math.hypot(leg.x - ix, leg.y - iy);
      if (off > 58 || far) { step(leg, ix, iy, null); inAir++; }
    }
    // The goal sits in a gap between sectors (dead ahead, or under the body): the nearest free leg takes it.
    if (!done && goal && !goal.claimed && !goal.caught && d < REACH * 0.8) {
      const ga = Math.atan2(dy, dx);
      let best = null, bd = Infinity;
      for (const leg of legs) {
        if (leg.t < 1) continue;
        let da = ga - (body.a + leg.ang);
        da = Math.abs(Math.atan2(Math.sin(da), Math.cos(da)));
        if (da < bd) { bd = da; best = leg; }
      }
      if (best) step(best, goal.cx, goal.cy, goal);
    }

    for (const p of lifted) {
      const age = (now - p.born) / 1000;
      p.scale += ((p.free ? 1.7 : 2.3) - p.scale) * Math.min(1, dt * 8);
      if (!p.free) {
        if (age > p.hold) p.free = true;
        const px = body.x - Math.cos(body.a) * 90 - p.x, py = body.y - Math.sin(body.a) * 90 - p.y;
        p.vx += px * 14 * dt; p.vy += py * 14 * dt;
        const drag = Math.atan2(p.vy, p.vx);
        const lean = Math.max(-1, Math.min(1, Math.atan2(Math.sin(drag), Math.abs(Math.cos(drag))))) * Math.min(1, Math.hypot(p.vx, p.vy) / 300);
        p.rot += (lean - p.rot) * Math.min(1, dt * 4);
      }
      const damp = Math.exp(-dt * (p.free ? 7 : 3));
      p.vx *= damp; p.vy *= damp;
      p.x += p.vx * dt; p.y += p.vy * dt;
    }

    if (!done) {
      const top = Math.max(0, body.y - H / 2);
      scrollTo({ top: scrollY + (top - scrollY) * Math.min(1, dt * 4), behavior: 'instant' });
    }
  }

  function knee(hx, hy, fx, fy, bend) {
    const dx = fx - hx, dy = fy - hy;
    const d = Math.min(Math.hypot(dx, dy), L1 + L2 - 1) || 1;
    const a = Math.acos(Math.min(1, Math.max(-1, (L1 * L1 + d * d - L2 * L2) / (2 * L1 * d))));
    const b = Math.atan2(dy, dx) + bend * a;
    return [hx + Math.cos(b) * L1, hy + Math.sin(b) * L1];
  }

  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    ctx.save();
    ctx.translate(-scrollX, -scrollY);
    const y0 = scrollY - 60, y1 = scrollY + H + 60;

    ctx.lineWidth = 1;
    for (let k = Math.floor(y0 / ROW); k <= Math.floor(y1 / ROW); k++) for (const t of rows.get(k) || []) {
      if (!t.caught) continue;
      const fresh = Math.max(0, 1 - (now - t.caught) / 500);
      ctx.strokeStyle = colour(t.kind);
      ctx.globalAlpha = 0.55 + 0.45 * fresh;
      ctx.lineWidth = t.kind === 'heading' ? 2 : 1;
      ctx.strokeRect(t.x - 2.5, t.y - 1.5, t.w + 5, t.h + 3);
      if (fresh > 0) { ctx.globalAlpha = 0.5 * fresh; ctx.fillStyle = colour(t.kind); ctx.fillRect(t.x - 2.5, t.y - 1.5, t.w + 5, t.h + 3); }
    }
    ctx.globalAlpha = 1;

    for (const p of lifted) {
      if (p.y < y0 - 200 || p.y > y1 + 200) continue;
      const size = Math.max(11, p.t.h * 0.72) * p.scale;
      ctx.font = `${size}px ui-monospace, Menlo, monospace`;
      const w = ctx.measureText(p.t.label).width;
      if (!p.free) {
        ctx.strokeStyle = INK.heading; ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.moveTo(body.x, body.y); ctx.lineTo(p.x, p.y); ctx.stroke();
      }
      ctx.save();
      ctx.translate(p.x, p.y); ctx.rotate(p.rot);
      ctx.fillStyle = INK.id;
      ctx.fillRect(-w / 2 - 6, -size * 0.7, w + 12, size * 1.4);
      ctx.fillStyle = '#12060e';
      ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
      ctx.fillText(p.t.label, 0, 1);
      ctx.restore();
    }

    // Legs: hip on the body's edge, knee by two-bone IK, a dot at each joint.
    const ca = Math.cos(body.a), sa = Math.sin(body.a);
    ctx.strokeStyle = INK.leg; ctx.lineWidth = 1.6; ctx.lineJoin = 'round';
    const dots = [];
    for (const leg of legs) {
      const along = 14 - leg.i * 9;
      const hx = body.x + ca * along - sa * leg.side * 7, hy = body.y + sa * along + ca * leg.side * 7;
      const [kx, ky] = knee(hx, hy, leg.x, leg.y, leg.side * (leg.i < 2 ? -1 : 1));
      ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(kx, ky); ctx.lineTo(leg.x, leg.y); ctx.stroke();
      dots.push(kx, ky, leg.x, leg.y);
    }
    ctx.fillStyle = INK.joint;
    for (let i = 0; i < dots.length; i += 2) { ctx.beginPath(); ctx.arc(dots[i], dots[i + 1], 3, 0, 6.2832); ctx.fill(); }

    ctx.save();
    ctx.translate(body.x, body.y); ctx.rotate(body.a);
    ctx.fillStyle = '#0b0b0f'; ctx.strokeStyle = INK.link; ctx.lineWidth = 1.6;
    ctx.fillRect(-22, -8, 44, 16); ctx.strokeRect(-22, -8, 44, 16);
    ctx.fillStyle = INK.id; ctx.beginPath(); ctx.arc(10, 0, 3.5, 0, 6.2832); ctx.fill();
    ctx.restore();
    ctx.restore();

    ctx.font = '11px ui-monospace, Menlo, monospace';
    ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left';
    const line = `spider  ${caught}/${targets.length}` + (done ? '  done' : '');
    ctx.fillStyle = '#0b0b0f'; ctx.fillRect(10, H - 30, ctx.measureText(line).width + 14, 20);
    ctx.fillStyle = INK.joint; ctx.fillText(line, 17, H - 16);
  }

  let last = performance.now();
  function frame(now) {
    if (!root.isConnected) return;
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    update(dt, now);
    draw(now);
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  // A hidden tab gets no animation frames; the data must still come back.
  const fallback = setTimeout(() => { done = true; finish(); }, budget + 4000);
  await finished;
  clearTimeout(fallback);
  return result(targets.filter((t) => t.claimed).length);
})
