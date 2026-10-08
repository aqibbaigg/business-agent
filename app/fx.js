/* =====================================================================
   Business Agent — interface motion (loaded once per tab by common.inject_fx)

   * rolling numbers: number tiles count up when they appear and roll to the new
     value when it changes (filters, sliders, another customer)
   * reveal: page blocks rise in as they scroll into view; charts draw themselves
     at that moment (style.css hooks into data-ba-reveal)
   * spotlight: cards and tiles light up under the pointer; the page banner moves
     a little with the pointer
   * ripple: buttons answer a press with a ripple
   * running bar: a thin animated bar at the top while the app is working

   It never changes text or structure that Streamlit owns: it only sets data-ba-*
   attributes and CSS variables, so Streamlit can re-render anything at any time.
   prefers-reduced-motion turns everything except the spotlight off.
   ===================================================================== */
(() => {
  if (window.__baFx) return;
  window.__baFx = true;

  const doc = document;
  const root = doc.documentElement;
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
  const TOP = '.stMainBlockContainer > [data-testid="stVerticalBlock"] > *';
  const METRIC = '[data-testid="stMetricValue"]';
  const STAGGER = 70;                                    // ms between blocks / columns arriving together

  /* ---------- rolling numbers ---------------------------------------- */
  // "$4.19M", "2,451", "21.0%", "+1.2%", "−$4.6K", "9.2": prefix, sign, currency, number, suffix
  const NUM = /^([^\d+\-−]*)([+\-−]?)([^\d]*?)(\d[\d,]*(?:\.\d+)?)([^\d]*)$/;

  function parse(text) {
    const m = NUM.exec((text || '').trim());
    if (!m) return null;
    const [, pre, sign, cur, num, suf] = m;
    const v = parseFloat(num.replace(/,/g, ''));
    if (!isFinite(v)) return null;
    return {pre, cur, suf, sign, v: sign && sign !== '+' ? -v : v,
            dec: (num.split('.')[1] || '').length, group: num.includes(','),
            minus: sign && sign !== '+' ? sign : '−'};
  }

  function format(p, v, opts) {
    const tiny = 0.5 * Math.pow(10, -p.dec);
    const neg = v < 0 && Math.abs(v) >= tiny;
    let s = Math.abs(v).toFixed(p.dec);
    if (opts.group) {
      const [i, d] = s.split('.');
      s = i.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (d !== undefined ? '.' + d : '');
    }
    const sign = neg ? opts.minus : (opts.signed ? '+' : '');
    return p.pre + sign + p.cur + s + p.suf;
  }

  // the element that holds the visible text (Streamlit renders the value as a markdown paragraph)
  function textHost(mv) {
    const w = doc.createTreeWalker(mv, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) if (n.nodeValue.trim()) return n.parentElement;
    return null;
  }
  const textOf = (mv) => (mv.textContent || '').trim();
  const seen = new WeakMap();                            // metric value element -> {text, shown, job, pending}

  // Show the number counting from `from` to `to` in an overlay (style.css: [data-ba-roll]); the real text
  // stays in place underneath, so layout never jumps and screen readers read the final value.
  function roll(mv, from, to, dur, delay, opts) {
    const s = seen.get(mv);
    const job = (s.job || 0) + 1;
    s.job = job;
    const t0 = performance.now() + delay;
    let host = textHost(mv);
    if (host) host.setAttribute('data-ba-roll', format(to, from, opts));
    const frame = (now) => {
      if (s.job !== job) return;
      const h = textHost(mv);
      if (!h) return;
      if (h !== host) { if (host) host.removeAttribute('data-ba-roll'); host = h; }
      const k = Math.min(Math.max((now - t0) / dur, 0), 1);
      const v = from + (to.v - from) * (1 - Math.pow(1 - k, 4));
      s.shown = v;
      if (k < 1) {
        h.setAttribute('data-ba-roll', format(to, v, opts));
        requestAnimationFrame(frame);
      } else {
        h.removeAttribute('data-ba-roll');
        s.shown = to.v;
      }
    };
    requestAnimationFrame(frame);
  }

  function stop(mv) {
    const s = seen.get(mv);
    if (s) s.job = (s.job || 0) + 1;
    const h = textHost(mv);
    if (h) h.removeAttribute('data-ba-roll');
  }

  function flip(mv) {                                    // text that is not a number: a short slide instead
    mv.setAttribute('data-ba-flip', mv.getAttribute('data-ba-flip') === 'a' ? 'b' : 'a');
  }

  const colIndex = (el) => {
    const col = el.closest('[data-testid="stColumn"]');
    return col ? Array.prototype.indexOf.call(col.parentElement.children, col) : 0;
  };
  const revealedAt = new WeakMap();                      // block -> time it was revealed

  function countUp(mv, extraDelay) {
    const s = seen.get(mv);
    const p = parse(s.text);
    if (!p || calm.matches) return;
    roll(mv, 0, p, 1150, extraDelay, {group: p.group, minus: p.minus, signed: p.sign === '+'});
  }

  function meet(mv) {                                    // first time this tile is on the page
    const text = textOf(mv);
    const p = parse(text);
    seen.set(mv, {text, shown: p ? p.v : null});
    const block = mv.closest(TOP);
    const state = block && block.getAttribute('data-ba-reveal');
    if (state === 'wait') { seen.get(mv).pending = true; return; }
    const since = block && revealedAt.has(block) ? performance.now() - revealedAt.get(block) : 1e9;
    const d = since < 450 ? Number(block.getAttribute('data-ba-d') || 0) * STAGGER + colIndex(mv) * STAGGER + 120 : 0;
    countUp(mv, d);
  }

  function changed(mv) {
    const s = seen.get(mv);
    const text = textOf(mv);
    if (text === s.text) return;
    const from = parse(s.text), to = parse(text);
    s.text = text;
    if (s.pending) return;                               // still hidden: it will count up when revealed
    if (!to || calm.matches) { stop(mv); s.shown = to ? to.v : null; return; }
    if (from && from.pre === to.pre && from.cur === to.cur && from.suf === to.suf) {
      const start = typeof s.shown === 'number' ? s.shown : from.v;
      roll(mv, start, to, 700, 0, {group: to.group || from.group, minus: from.sign && from.sign !== '+' ? from.minus : to.minus,
                                   signed: to.sign === '+' || from.sign === '+'});
    } else {
      stop(mv);
      s.shown = to.v;
      flip(mv);
    }
  }

  /* ---------- reveal on scroll ----------------------------------------- */
  const io = 'IntersectionObserver' in window ? new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (e.isIntersecting) { io.unobserve(e.target); reveal(e.target, 0); }
    }
  }, {threshold: 0.06, rootMargin: '0px 0px -6% 0px'}) : null;

  function reveal(el, i) {
    const d = Math.min(i, 8);
    el.setAttribute('data-ba-d', String(d));
    el.setAttribute('data-ba-reveal', 'in');
    revealedAt.set(el, performance.now());
    el.querySelectorAll(METRIC).forEach((mv) => {
      const s = seen.get(mv);
      if (s && s.pending) {
        s.pending = false;
        countUp(mv, d * STAGGER + colIndex(mv) * STAGGER + 150);
      }
    });
  }

  function setup(el, i) {
    if (el.hasAttribute('data-ba-reveal')) return;
    const r = el.getBoundingClientRect();
    if (calm.matches || !io || r.height < 2) { el.setAttribute('data-ba-reveal', 'skip'); return; }
    if (r.top < window.innerHeight * 0.94) reveal(el, i);
    else { el.setAttribute('data-ba-reveal', 'wait'); io.observe(el); }
  }

  // printing or saving as PDF: show everything
  window.addEventListener('beforeprint', () => {
    doc.querySelectorAll('[data-ba-reveal="wait"]').forEach((el) => { io && io.unobserve(el); reveal(el, 0); });
  });

  /* ---------- watch the page ------------------------------------------- */
  function scan(recs) {
    const blocks = new Set(), fresh = new Set(), touched = new Set();
    for (const r of recs) {
      if (r.type === 'characterData') {
        const mv = r.target.parentElement && r.target.parentElement.closest(METRIC);
        if (mv) touched.add(mv);
        continue;
      }
      const host = r.target.closest ? r.target.closest(METRIC) : null;
      if (host) touched.add(host);
      for (const n of r.addedNodes) {
        if (n.nodeType !== 1 || n instanceof SVGElement) continue;
        if (n.matches(TOP)) blocks.add(n);
        n.querySelectorAll(TOP).forEach((b) => blocks.add(b));
        if (n.matches(METRIC)) fresh.add(n);
        n.querySelectorAll(METRIC).forEach((m) => fresh.add(m));
      }
    }
    let i = 0;
    blocks.forEach((b) => setup(b, i++));                // blocks first: tiles inside may have to wait
    fresh.forEach((mv) => { if (!seen.has(mv)) meet(mv); });
    touched.forEach((mv) => { if (seen.has(mv)) changed(mv); else meet(mv); });
  }

  new MutationObserver(scan).observe(doc.body, {childList: true, subtree: true, characterData: true});
  let i0 = 0;
  doc.querySelectorAll(TOP).forEach((b) => setup(b, i0++));
  doc.querySelectorAll(METRIC).forEach((mv) => { if (!seen.has(mv)) meet(mv); });

  /* ---------- spotlight and banner parallax ----------------------------- */
  let pending = 0, lastMove = null, lastHero = null;
  const LIT = '[data-testid="stMetric"], [class*="st-key-card"]';

  function onMove() {
    pending = 0;
    const e = lastMove;
    const t = e && e.target instanceof Element ? e.target : null;
    if (!t) return;
    const card = t.closest(LIT);
    if (card) {
      const r = card.getBoundingClientRect();
      card.style.setProperty('--mx', `${Math.round(e.clientX - r.left)}px`);
      card.style.setProperty('--my', `${Math.round(e.clientY - r.top)}px`);
    }
    const hero = calm.matches ? null : t.closest('.ba-hero');
    if (lastHero && lastHero !== hero) { lastHero.style.setProperty('--px', '0'); lastHero.style.setProperty('--py', '0'); }
    if (hero) {
      const r = hero.getBoundingClientRect();
      hero.style.setProperty('--px', ((e.clientX - r.left) / r.width - 0.5).toFixed(3));
      hero.style.setProperty('--py', ((e.clientY - r.top) / r.height - 0.5).toFixed(3));
    }
    lastHero = hero;
  }

  doc.addEventListener('pointermove', (e) => {
    lastMove = e;
    if (!pending) pending = requestAnimationFrame(onMove);
  }, {passive: true});
  doc.addEventListener('pointerleave', () => {
    if (lastHero) { lastHero.style.setProperty('--px', '0'); lastHero.style.setProperty('--py', '0'); lastHero = null; }
  });

  /* ---------- ripple on buttons ------------------------------------------ */
  doc.addEventListener('pointerdown', (e) => {
    if (calm.matches || !(e.target instanceof Element)) return;
    const b = e.target.closest('button');
    if (!b || b.disabled || !b.closest('[data-testid="stMain"], [data-testid="stSidebarUserContent"]')) return;
    if (!b.hasAttribute('data-ba-rip') && getComputedStyle(b).position !== 'static') return;  // never move a button
    const r = b.getBoundingClientRect();
    b.style.setProperty('--rx', `${Math.round(e.clientX - r.left)}px`);
    b.style.setProperty('--ry', `${Math.round(e.clientY - r.top)}px`);
    b.setAttribute('data-ba-rip', b.getAttribute('data-ba-rip') === 'a' ? 'b' : 'a');
  }, {passive: true});

  /* ---------- "working" bar ---------------------------------------------- */
  setInterval(() => {
    const w = doc.querySelector('[data-testid="stStatusWidget"]');
    const busy = !!w && /running|stop/i.test(w.textContent || '');
    if (busy !== root.hasAttribute('data-ba-running')) root.toggleAttribute('data-ba-running', busy);
  }, 300);
})();
