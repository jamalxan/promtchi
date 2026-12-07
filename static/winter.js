/* promtchi — Yangi yil bezagi (2026/27).
   Qatlamlar:
   1. Qor: 3 ta chuqurlik qatlami (uzoq / o'rta / yaqin), shamol va chayqalish.
   2. Harflar ustidagi qor: sarlavhalardagi har bir harfning HAQIQIY shakli
      offscreen canvas'da o'lchanadi (ustun bo'yicha glif cho'qqisi), qor o'sha
      kontur bo'ylab o'tiradi va asta qalinlashadi. Hero harfiga sichqoncha
      olib borilsa, qor silkinib tushadi.
   3. Pastda to'planuvchi qor uyumi (sessionStorage — sahifalar orasida saqlanadi).
   4. Header ostida real girlyanda: sim + iliq LED, nur tarqalishi, miltillash.
   5. O'ng pastda aylanuvchi yorug'lik-konus archa (qorni yoqish/o'chirish tugmasi).
   6. Logo va intro (loader) "P" harfi ustida Santa qalpoqchasi; intro'da ham qor.
   Mavsum: 1-dekabr — 15-yanvar; ?winter=1 / ?winter=0 — majburan.
   prefers-reduced-motion: qor yog'maydi, chiroqlar va archa statik. */
(function () {
  'use strict';
  var q = location.search.match(/[?&]winter=([01])/);
  var now0 = new Date(), mo = now0.getMonth(), dd = now0.getDate();
  var season = mo === 11 || (mo === 0 && dd <= 15);
  if (q ? q[1] === '0' : !season) return;

  var reduced = !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
  var KEY = 'promtchi-snow-off', PILE = 'promtchi-snow-pile';
  var snowOff = false;
  try { snowOff = localStorage.getItem(KEY) === '1'; } catch (e) {}

  var lang = (document.documentElement.lang || 'uz').slice(0, 2);
  var LBL = ({
    uz: ['Qorni o\'chirish', 'Qorni yoqish'],
    ru: ['Выключить снег', 'Включить снег'],
    en: ['Turn snow off', 'Turn snow on']
  })[lang] || ['Qorni o\'chirish', 'Qorni yoqish'];

  /* Qor parchasi (kursor uchun): 6 shoxli, har shoxda 2 juft novda */
  function flakeSVG(outline) {
    var d = '';
    for (var i = 0; i < 6; i++) {
      var a = i * Math.PI / 3, ca = Math.cos(a), sa = Math.sin(a);
      function P(r, off) { var aa = a + off; return (12 + Math.cos(aa) * r).toFixed(2) + ' ' + (12 + Math.sin(aa) * r).toFixed(2); }
      d += 'M12 12L' + P(10, 0);
      d += 'M' + P(5.2, 0) + 'L' + P(7.6, 0.42) + 'M' + P(5.2, 0) + 'L' + P(7.6, -0.42);
      d += 'M' + P(7.6, 0) + 'L' + P(9.4, 0.3) + 'M' + P(7.6, 0) + 'L' + P(9.4, -0.3);
    }
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">' +
      (outline ? '<path d="' + d + '" stroke="#16263B" stroke-width="3.2" stroke-linecap="round" fill="none"/>' : '') +
      '<path d="' + d + '" stroke="#FFFFFF" stroke-width="1.5" stroke-linecap="round" fill="none"/>' +
      '<circle cx="12" cy="12" r="1.6" fill="#FFFFFF"/></svg>';
    return 'data:image/svg+xml,' + encodeURIComponent(svg).replace(/'/g, '%27');
  }
  var FLAKE_W = flakeSVG(false), FLAKE_N = flakeSVG(true);

  var css =
    '#w-snow{position:fixed;inset:0;width:100%;height:100%;z-index:940;pointer-events:none}' +
    '#w-snow.top{z-index:2001}' +
    '.w-cap{position:absolute;pointer-events:none;z-index:3}' +
    '#w-lights{position:fixed;left:0;top:0;width:100%;height:48px;z-index:999;pointer-events:none;transition:opacity .3s}' +
    '.w-hat{position:fixed;top:0;left:0;z-index:1001;pointer-events:none;opacity:0;transition:opacity .35s;will-change:transform}' +
    '.w-hat.on{opacity:1}#w-hat2{z-index:2002;transition:opacity .2s}' +
    '.w-hat svg{display:block;width:100%;height:100%;transform-origin:28% 88%;animation:w-sway 3.6s ease-in-out infinite}' +
    '@keyframes w-sway{0%,100%{transform:rotate(-14deg)}50%{transform:rotate(-7deg)}}' +
    'body.menu-open .w-hat,body.modal-open .w-hat,body.menu-open #w-lights,body.modal-open #w-lights{opacity:0!important}' +
    '#w-tree{position:fixed;right:clamp(6px,1.6vw,20px);bottom:0;z-index:941;width:92px;height:138px;padding:0;' +
      'border:0;background:none;cursor:pointer;-webkit-tap-highlight-color:transparent}' +
    '#w-tree canvas{display:block;width:100%;height:100%}' +
    '#w-tree:focus-visible{outline:2px solid #D9FF3F;outline-offset:2px;border-radius:12px}' +
    'body.menu-open #w-tree,body.modal-open #w-tree{display:none}' +
    '@media (max-width:600px){#w-tree{width:64px;height:96px}}' +
    '.w-on .crumbs{padding-top:30px}' +
    /* JS kursori bor sahifalarda: nuqta o'rniga aylanuvchi qor parchasi */
    '.w-on .cur-dot{width:24px;height:24px;background:none;border-radius:0}' +
    '.w-on .cur-dot::before{content:"";position:absolute;inset:0;background:url("' + FLAKE_W + '") center/contain no-repeat;animation:w-spin 7s linear infinite}' +
    '@keyframes w-spin{to{transform:rotate(360deg)}}' +
    /* JS kursori yo'q joylarda — tizim kursori qor parchasi (konturli, oq fonda ham ko'rinadi) */
    '@media (hover:hover) and (pointer:fine){html.w-on body:not(.cur-on){cursor:url("' + FLAKE_N + '") 12 12,auto}}' +
    '@media print{#w-snow,#w-lights,.w-hat,#w-tree{display:none!important}}' +
    '@media (prefers-reduced-motion:reduce){.w-hat svg{animation:none}}';

  /* Qalpoq: baxmal gradient, momiq mo'yna cheti, popushka */
  var HAT =
    '<svg viewBox="0 0 64 56" aria-hidden="true"><defs>' +
      '<linearGradient id="whR" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#F2493E"/><stop offset=".5" stop-color="#C9161E"/><stop offset="1" stop-color="#6E0710"/></linearGradient>' +
      '<radialGradient id="whF" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".65" stop-color="#EEF2F7"/><stop offset="1" stop-color="#BFCBD8"/></radialGradient>' +
    '</defs>' +
      '<path d="M9 42C11 25 22 8 39 6c11-1 18 6 19 17 .3 4-1 7-3 9-1-6-5-10-10-9-5 1-6 6-4 11 1 3 3 6 5 8Z" fill="url(#whR)"/>' +
      '<path d="M20 38c3-12 10-23 20-27" stroke="#fff" stroke-opacity=".16" stroke-width="3" fill="none" stroke-linecap="round"/>' +
      '<path d="M46 23c-5 1-6 6-4 11" stroke="#4A040A" stroke-opacity=".45" stroke-width="2" fill="none" stroke-linecap="round"/>' +
      '<g fill="url(#whF)">' +
        '<rect x="3" y="38" width="48" height="12" rx="6"/>' +
        '<circle cx="7" cy="40" r="4"/><circle cx="13" cy="38.5" r="4"/><circle cx="19.5" cy="38" r="4"/><circle cx="26" cy="38" r="4"/><circle cx="32.5" cy="38" r="4"/><circle cx="39" cy="38.5" r="4"/><circle cx="45" cy="39.5" r="4"/>' +
        '<circle cx="8" cy="48.5" r="3.6"/><circle cx="15" cy="49.5" r="3.6"/><circle cx="22" cy="50" r="3.6"/><circle cx="29" cy="50" r="3.6"/><circle cx="36" cy="49.8" r="3.6"/><circle cx="43" cy="49" r="3.6"/><circle cx="48" cy="46" r="3.4"/>' +
        '<circle cx="55" cy="32" r="6.5"/><circle cx="51.5" cy="29" r="3"/><circle cx="58.5" cy="29.5" r="3"/><circle cx="55" cy="37" r="3"/>' +
      '</g>' +
    '</svg>';

  /* ---------- umumiy yordamchilar ---------- */
  function mkCanvas(id) { var c = document.createElement('canvas'); if (id) c.id = id; c.setAttribute('aria-hidden', 'true'); return c; }
  function sprite(size, stops) {
    var c = document.createElement('canvas'); c.width = c.height = size;
    var g = c.getContext('2d'), r = size / 2, gr = g.createRadialGradient(r, r, 0, r, r, r);
    for (var i = 0; i < stops.length; i++) gr.addColorStop(stops[i][0], stops[i][1]);
    g.fillStyle = gr; g.fillRect(0, 0, size, size); return c;
  }
  var SPR_FLAKE = sprite(32, [[0, 'rgba(255,255,255,1)'], [0.35, 'rgba(255,255,255,.95)'], [0.6, 'rgba(255,255,255,.35)'], [1, 'rgba(255,255,255,0)']]);
  var SPR_SOFT = sprite(64, [[0, 'rgba(255,255,255,.9)'], [0.4, 'rgba(255,255,255,.4)'], [1, 'rgba(255,255,255,0)']]);
  var SPR_GLOW = sprite(64, [[0, 'rgba(255,236,200,1)'], [0.12, 'rgba(255,214,150,.85)'], [0.35, 'rgba(255,170,80,.28)'], [1, 'rgba(255,140,40,0)']]);
  var SPR_GOLD = sprite(64, [[0, 'rgba(255,250,225,1)'], [0.15, 'rgba(255,220,120,.8)'], [0.4, 'rgba(255,190,60,.22)'], [1, 'rgba(255,170,40,0)']]);

  function init() {
    var st = document.createElement('style');
    st.id = 'w-style'; st.textContent = css;
    document.head.appendChild(st);
    document.documentElement.classList.add('w-on');

    var header = document.querySelector('header');
    var logo = header && header.querySelector('.brand img, .brand');
    var loader = document.getElementById('loader');
    if (loader && getComputedStyle(loader).display === 'none') loader = null;

    var dprC = Math.min(window.devicePixelRatio || 1, 1.5);
    var VW = innerWidth, VH = innerHeight;

    /* =================== QALPOQLAR =================== */
    function mkHat(id) {
      var h = document.createElement('div');
      h.className = 'w-hat'; h.id = id; h.setAttribute('aria-hidden', 'true'); h.innerHTML = HAT;
      document.body.appendChild(h); return h;
    }
    var hat = logo ? mkHat('w-hat') : null, hatKey = '';
    function placeHat() {
      if (!hat) return;
      var r = logo.getBoundingClientRect();
      var vis = r.width > 0 && r.bottom > 0;
      var h = Math.max(19, r.height * 1.1), w = h * 64 / 56;
      var x = Math.round(r.left - w * 0.2), y = Math.round(r.top - h * 0.6);
      var k = x + ',' + y + ',' + w + vis;
      if (k === hatKey) return; hatKey = k;
      hat.style.width = w + 'px'; hat.style.height = h + 'px';
      hat.style.transform = 'translate(' + x + 'px,' + y + 'px)';
      hat.classList.toggle('on', vis);
    }
    var hat2 = null, loaderP = null;
    if (loader) {
      loaderP = loader.querySelector('.l-mark b');
      if (loaderP) hat2 = mkHat('w-hat2');
    }
    var hat2Gone = false, hat2DoneAt = 0;
    function placeHat2() {
      if (!hat2 || hat2Gone) return;
      var done = loader.classList.contains('done');
      if (done) {
        if (!hat2DoneAt) hat2DoneAt = performance.now();
        hat2.classList.remove('on');
        if (performance.now() - hat2DoneAt > 600) { hat2Gone = true; hat2.remove(); }
        return;
      }
      var r = loaderP.getBoundingClientRect(), m = loaderP.parentNode.getBoundingClientRect();
      var settled = r.height > 0 && r.top - m.top < r.height * 0.12;
      hat2.classList.toggle('on', settled);
      if (!settled) return;
      var fs = hat2.fs || (hat2.fs = parseFloat(getComputedStyle(loaderP).fontSize) || 100);
      var h = fs * 0.5, w = h * 64 / 56;
      hat2.style.width = w + 'px'; hat2.style.height = h + 'px';
      hat2.style.transform = 'translate(' + Math.round(r.left - w * 0.12) + 'px,' + Math.round(r.top + fs * 0.02 - h * 0.45) + 'px) rotate(-6deg)';
    }

    /* =================== GIRLYANDA =================== */
    var lc = mkCanvas('w-lights'), lx = lc.getContext('2d');
    document.body.appendChild(lc);
    var LH = 48, bulbs = [], wire = [], lightsTop = -1;
    function buildLights() {
      lc.width = Math.round(VW * dprC); lc.height = Math.round(LH * dprC);
      lx.setTransform(dprC, 0, 0, dprC, 0, 0);
      var small = VW < 600;
      var span = small ? 128 : 190, n = Math.max(2, Math.round(VW / span)); span = VW / n;
      var sag = small ? 9 : 13, gap = small ? 24 : 30, top = 1.5;
      bulbs = []; wire = [];
      for (var i = 0; i < n; i++) {
        var x0 = i * span, seg = [];
        for (var s = 0; s <= 24; s++) { var u = s / 24; seg.push([x0 + span * u, top + sag * 4 * u * (1 - u)]); }
        wire.push(seg);
        var cnt = Math.max(3, Math.round(span / gap));
        for (var j = 0; j < cnt; j++) {
          var t = (j + 0.5) / cnt, bx = x0 + span * t, by = top + sag * 4 * t * (1 - t);
          var slope = sag * 4 * (1 - 2 * t) / span;          // simning qiyaligi
          bulbs.push({
            x: bx, y: by, ang: Math.atan(slope) * 0.6 + (Math.random() - 0.5) * 0.35,
            p1: Math.random() * 6.28, p2: Math.random() * 6.28,
            f1: 0.6 + Math.random() * 0.9, f2: 1.7 + Math.random() * 2.2,
            warm: Math.random() < 0.18 ? 1 : 0,                 // bir qismi oltinrang
            s: small ? 0.8 : 1
          });
        }
      }
    }
    function placeLights() {
      var t = header ? Math.round(header.getBoundingClientRect().bottom) - 1 : 0;
      if (t < 0) t = 0;
      if (t !== lightsTop) { lightsTop = t; lc.style.top = t + 'px'; }
    }
    function drawLights(time) {
      lx.clearRect(0, 0, VW, LH);
      // sim: qorong'i, ustida nozik yaltiroq
      lx.lineCap = 'round';
      for (var w = 0; w < wire.length; w++) {
        var seg = wire[w];
        lx.beginPath(); lx.moveTo(seg[0][0], seg[0][1]);
        for (var s = 1; s < seg.length; s++) lx.lineTo(seg[s][0], seg[s][1]);
        lx.strokeStyle = 'rgba(8,12,9,.95)'; lx.lineWidth = 1.6; lx.stroke();
        lx.strokeStyle = 'rgba(255,255,255,.07)'; lx.lineWidth = 0.6; lx.stroke();
      }
      var tt = time / 1000, wave = tt * 0.9;
      for (var i = 0; i < bulbs.length; i++) {
        var b = bulbs[i], s = b.s;
        // tabiiy miltillash: ikki sinus + girlyanda bo'ylab yuguruvchi sekin to'lqin
        var k = reduced ? 0.9 : 0.72 + 0.14 * Math.sin(tt * b.f1 + b.p1) + 0.08 * Math.sin(tt * b.f2 + b.p2) + 0.1 * Math.sin(wave - b.x * 0.012);
        lx.save();
        lx.translate(b.x, b.y); lx.rotate(b.ang);
        // patron
        lx.fillStyle = '#0F1A12';
        lx.fillRect(-1.6 * s, 0, 3.2 * s, 4.2 * s);
        lx.fillStyle = 'rgba(255,255,255,.12)';
        lx.fillRect(-1.6 * s, 0, 0.8 * s, 4.2 * s);
        // nur (additive)
        lx.globalCompositeOperation = 'lighter';
        lx.globalAlpha = Math.max(0, Math.min(1, k));
        var gs = (26 + 10 * k) * s;
        lx.drawImage(b.warm ? SPR_GOLD : SPR_GLOW, -gs / 2, 8 * s - gs / 2, gs, gs);
        lx.globalAlpha = 1;
        lx.globalCompositeOperation = 'source-over';
        // lampochka shishasi
        lx.beginPath();
        lx.ellipse(0, 8.2 * s, 2.3 * s, 4 * s, 0, 0, 6.2832);
        lx.fillStyle = b.warm ? 'rgba(255,226,150,' + (0.55 + 0.45 * k) + ')' : 'rgba(255,240,214,' + (0.55 + 0.45 * k) + ')';
        lx.fill();
        lx.beginPath();
        lx.ellipse(-0.7 * s, 6.8 * s, 0.6 * s, 1.5 * s, 0, 0, 6.2832);
        lx.fillStyle = 'rgba(255,255,255,.9)'; lx.fill();
        lx.restore();
      }
    }

    /* =================== ARCHA (yorug'lik konusi) =================== */
    var tree = document.createElement('button');
    tree.id = 'w-tree'; tree.type = 'button';
    var tc = mkCanvas(), tx = tc.getContext('2d');
    tree.appendChild(tc);
    document.body.appendChild(tree);
    function label() {
      var t = snowOff ? LBL[1] : LBL[0];
      tree.setAttribute('aria-label', t); tree.title = t;
      tree.setAttribute('aria-pressed', snowOff ? 'false' : 'true');
    }
    label();
    var TW = 0, TH = 0, treePts = [];
    function buildTree() {
      var r = tree.getBoundingClientRect();
      TW = r.width || 92; TH = r.height || 138;
      tc.width = Math.round(TW * dprC); tc.height = Math.round(TH * dprC);
      tx.setTransform(dprC, 0, 0, dprC, 0, 0);
      treePts = [];
      var N = TW < 80 ? 70 : 96;
      for (var st2 = 0; st2 < 2; st2++) {
        for (var i = 0; i < N; i++) {
          var u = (i + 0.5) / N;
          treePts.push({ u: u, a: u * 6.2832 * 4.2 + st2 * Math.PI, gold: st2 === 1, ph: Math.random() * 6.28 });
        }
      }
    }
    function drawTree(time) {
      var tt = reduced ? 0 : time / 1000;
      tx.clearRect(0, 0, TW, TH);
      var cx = TW / 2, top = TH * 0.2, bot = TH * 0.88, R = TW * 0.4, rot = tt * 0.55;
      // markaziy o'q (ustun) — juda xira
      tx.strokeStyle = 'rgba(255,220,170,.10)'; tx.lineWidth = 1;
      tx.beginPath(); tx.moveTo(cx, top); tx.lineTo(cx, bot); tx.stroke();
      // nuqtalarni chuqurlik bo'yicha tartiblab chizamiz
      var pts = [];
      for (var i = 0; i < treePts.length; i++) {
        var p = treePts[i], a = p.a + rot, r = R * p.u;
        pts.push({ x: cx + Math.cos(a) * r, y: top + (bot - top) * p.u + Math.sin(a) * r * 0.12, z: Math.sin(a), gold: p.gold, ph: p.ph });
      }
      pts.sort(function (a, b) { return a.z - b.z; });
      tx.globalCompositeOperation = 'lighter';
      for (var j = 0; j < pts.length; j++) {
        var q2 = pts[j], depth = (q2.z + 1) / 2;                       // 0 = orqa, 1 = old
        var tw = reduced ? 1 : 0.8 + 0.2 * Math.sin(tt * 3 + q2.ph);
        var a2 = (0.25 + 0.75 * depth) * tw;
        var gs = (TW < 80 ? 9 : 12) * (0.6 + 0.6 * depth);
        tx.globalAlpha = a2;
        tx.drawImage(q2.gold ? SPR_GOLD : SPR_GLOW, q2.x - gs / 2, q2.y - gs / 2, gs, gs);
        tx.globalAlpha = Math.min(1, a2 * 1.2);
        tx.fillStyle = q2.gold ? '#FFE3A0' : '#FFF4E2';
        tx.beginPath(); tx.arc(q2.x, q2.y, 0.8 + 0.6 * depth, 0, 6.2832); tx.fill();
      }
      // yulduz: nur + 5 burchakli yulduz + aylanuvchi nurlar
      var sx = cx, sy = top - 1, sr = TW < 80 ? 5 : 7;
      tx.globalAlpha = 0.9 + (reduced ? 0 : 0.1 * Math.sin(tt * 2));
      var gl = Math.min(sr * 3.2, sy - 1);
      tx.drawImage(SPR_GOLD, sx - gl, sy - gl, gl * 2, gl * 2);
      tx.globalAlpha = 0.35;
      tx.save(); tx.translate(sx, sy); tx.rotate(tt * 0.4);
      tx.strokeStyle = '#FFE9B0'; tx.lineWidth = 0.8;
      for (var rr = 0; rr < 4; rr++) { tx.rotate(Math.PI / 4); tx.beginPath(); tx.moveTo(-gl * 0.9, 0); tx.lineTo(gl * 0.9, 0); tx.stroke(); }
      tx.restore();
      tx.globalCompositeOperation = 'source-over';
      tx.globalAlpha = 1;
      tx.beginPath();
      for (var k = 0; k < 10; k++) {
        var ang = -Math.PI / 2 + k * Math.PI / 5, rad = k % 2 ? sr * 0.45 : sr;
        tx[k ? 'lineTo' : 'moveTo'](sx + Math.cos(ang) * rad, sy + Math.sin(ang) * rad);
      }
      tx.closePath();
      var sg = tx.createLinearGradient(sx, sy - sr, sx, sy + sr);
      sg.addColorStop(0, '#FFF6D8'); sg.addColorStop(1, '#F5B935');
      tx.fillStyle = sg; tx.fill();
      // poydevordagi yorug'lik qorga tushadi
      tx.globalCompositeOperation = 'lighter';
      tx.globalAlpha = 0.35;
      tx.drawImage(SPR_GLOW, cx - R * 1.4, bot - R * 0.5, R * 2.8, R * 1.2);
      tx.globalAlpha = 1;
      tx.globalCompositeOperation = 'source-over';
    }

    /* =================== layout =================== */
    function layout() {
      VW = innerWidth; VH = innerHeight;
      buildLights(); placeLights(); placeHat(); buildTree();
      if (snow) snow.resize();
      if (reduced) { drawLights(0); drawTree(0); }
    }
    var snow = null;
    var rz;
    addEventListener('resize', function () { clearTimeout(rz); rz = setTimeout(layout, 120); }, { passive: true });
    addEventListener('load', function () { placeLights(); placeHat(); });

    if (!reduced) snow = makeSnow();
    layout();

    tree.addEventListener('click', function () {
      snowOff = !snowOff;
      try { localStorage.setItem(KEY, snowOff ? '1' : '0'); } catch (e) {}
      label();
      if (snow) snow.toggle(!snowOff);
    });

    if (reduced) {
      var chk = 0, iv0 = setInterval(function () { placeLights(); placeHat(); if (++chk > 20) clearInterval(iv0); }, 300);
      return;
    }

    /* =================== ASOSIY SIKL =================== */
    var raf = 0, last = 0, last0 = 0, slow = 0, fpsN = 0, fpsT0 = 0, quality = 2, deco = 2;
    function frame(t) {
      raf = requestAnimationFrame(frame);
      var dt = last ? Math.min((t - last) / 1000, 0.05) : 0.016;
      last = t;
      ++slow;
      // moslashuvchan sifat: kuchsiz qurilmada FPS tushsa — bezakni yengillashtiramiz
      if (!fpsT0 || (hat2 && !hat2Gone) || t - last0 > 250) { fpsT0 = t; fpsN = 0; }
      last0 = t;   // intro va tab almashish hisobga olinmaydi
      fpsN++;
      if (t - fpsT0 > 3000) {
        var fps = fpsN * 1000 / (t - fpsT0); fpsN = 0; fpsT0 = t;
        if (fps < 45 && quality > 0 && !document.hidden) { quality--; deco = quality ? 3 : 4; snow.degrade(); }
      }
      if (slow < 240 ? slow % 15 === 0 : slow % 120 === 0) setTimeout(function () { placeLights(); placeHat(); }, 0);
      if (hat2) placeHat2();
      if (slow % deco === 0) { drawLights(t); drawTree(t); }
      snow.frame(t, dt);
    }
    function run() { if (!raf && !document.hidden) { last = 0; raf = requestAnimationFrame(frame); } }
    function halt() { if (raf) cancelAnimationFrame(raf); raf = 0; snow.save(); }
    document.addEventListener('visibilitychange', function () { document.hidden ? halt() : run(); });
    addEventListener('pagehide', function () { snow.save(); });
    run();

    /* =================== QOR =================== */
    function makeSnow() {
      var cv = mkCanvas('w-snow'), cx = cv.getContext('2d');
      document.body.appendChild(cv);
      var W = 0, H = 0, dpr = 1, flakes = [], debris = [], wind = 0;
      var CELL = 5, pile = new Float32Array(0), maxPile = 36, saveT = 0, density = 1;
      var on = !snowOff;
      if (!on) cv.style.display = 'none';

      /* ---- glif profillari: har harfning ustun bo'yicha yuqori chegarasi ---- */
      var oc = document.createElement('canvas'), ox = oc.getContext('2d', { willReadFrequently: true });
      var PCACHE = {}, MCACHE = {}, GC = 2;   // GC — profil ustuni kengligi (px)
      function fontOf(cs) { return cs.fontStyle + ' ' + cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily; }
      // shrift hali yuklanmagan bo'lsa canvas zaxira shriftda o'lchaydi — keshlamaymiz
      function fontReady(font) { try { return !document.fonts || document.fonts.check(font); } catch (e) { return true; } }
      function ascentOf(font, fs) {
        if (MCACHE[font] != null) return MCACHE[font];
        if (!fontReady(font)) return null;
        ox.font = font;
        var m = ox.measureText('Hg');
        var a = m.fontBoundingBoxAscent != null ? m.fontBoundingBoxAscent : fs * 0.9;
        return (MCACHE[font] = a);
      }
      function profile(font, fs, ch) {
        var key = font + '|' + ch;
        if (PCACHE[key] !== undefined) return PCACHE[key];
        if (!fontReady(font) || ascentOf(font, fs) == null) return null;
        var pad = Math.ceil(fs * 0.35), base = Math.ceil(fs * 1.25);
        ox.font = font;
        var w = Math.ceil(ox.measureText(ch).width + pad * 2), h = Math.ceil(fs * 1.7);
        if (w < 2 || h < 2) return (PCACHE[key] = null);
        oc.width = w; oc.height = h;
        ox.font = font; ox.textBaseline = 'alphabetic'; ox.fillStyle = '#000';
        ox.fillText(ch, pad, base);
        var data = ox.getImageData(0, 0, w, h).data, n = Math.ceil(w / GC);
        var tops = new Float32Array(n), any = false;
        for (var c = 0; c < n; c++) {
          var best = -1;
          for (var y = 0; y < h && best < 0; y++) {
            for (var xx = c * GC; xx < Math.min(w, c * GC + GC); xx++) {
              if (data[(y * w + xx) * 4 + 3] > 110) { best = y; break; }
            }
          }
          tops[c] = best < 0 ? NaN : best - base;   // baseline'ga nisbatan (manfiy = yuqori)
          if (best >= 0) any = true;
        }
        if (!any) return (PCACHE[key] = null);
        // har ustun uchun chetgacha masofa → qor qalpog'ining yumaloq uchlari
        var lim = new Float32Array(n);
        for (var c2 = 0; c2 < n; c2++) {
          if (isNaN(tops[c2])) continue;
          var dl = 0, dr = 0;
          while (c2 - dl - 1 >= 0 && !isNaN(tops[c2 - dl - 1]) && Math.abs(tops[c2 - dl - 1] - tops[c2 - dl]) < 3) dl++;
          while (c2 + dr + 1 < n && !isNaN(tops[c2 + dr + 1]) && Math.abs(tops[c2 + dr + 1] - tops[c2 + dr]) < 3) dr++;
          lim[c2] = Math.min(dl, dr) * GC;
        }
        var c0 = 0, c1 = n - 1, minTop = 0;
        while (c0 < n && isNaN(tops[c0])) c0++;
        while (c1 > 0 && isNaN(tops[c1])) c1--;
        for (var c3 = c0; c3 <= c1; c3++) if (!isNaN(tops[c3]) && tops[c3] < minTop) minTop = tops[c3];
        return (PCACHE[key] = { pad: pad, n: n, tops: tops, edge: lim, c0: c0, c1: c1, minTop: minTop });
      }

      /* ---- nishonlar: sarlavhalar va intro harflari ---- */
      var SEL = '.hero h1, h1, h2, .h-xl, .f-word, .ft-word';
      var targets = [];
      var letters = [];             // barcha faol harflar
      var STORE = new WeakMap();    // el -> {sig, stableN, list}
      function okChar(ch) { return /[0-9A-Za-zÀ-ɏЀ-ӿ'’ʻʼ]/.test(ch); }
      function effOpacity(el) {
        var o = 1, n = 0;
        while (el && el !== document.body && n++ < 12) {
          var cs = getComputedStyle(el);
          if (cs.visibility === 'hidden' || cs.display === 'none') return 0;
          o *= parseFloat(cs.opacity);
          el = el.parentElement;
        }
        return o;
      }
      function collectTargets() {
        var els = document.querySelectorAll(SEL), out = [];
        for (var i = 0; i < els.length; i++) {
          var el = els[i];
          if (out.indexOf(el) >= 0) continue;
          if (el.closest('header,#loader,#menu,.modal,nav')) continue;
          var fs = parseFloat(getComputedStyle(el).fontSize);
          if (fs < 26) continue;
          if (out.some(function (o) { return o.contains(el); })) continue;
          out.push(el);
        }
        targets = out;
      }
      function lastCharRect(el) {
        var w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), n, lastN = null;
        while ((n = w.nextNode())) if (n.data.trim()) lastN = n;
        if (!lastN) return null;
        var r = document.createRange(), i = lastN.data.replace(/\s+$/, '').length;
        r.setStart(lastN, Math.max(0, i - 1)); r.setEnd(lastN, i);
        var b = r.getBoundingClientRect(), pe = lastN.parentElement;
        return { left: b.left, top: b.top, hov: !!(pe && pe.classList.contains('ch') && pe.matches(':hover')) };
      }
      function buildLetters(el, fixed) {
        var res = [], sy = fixed ? 0 : scrollY, sx = fixed ? 0 : scrollX;
        var w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), node, range = document.createRange();
        var csCache = new Map();
        while ((node = w.nextNode())) {
          var pe = node.parentElement; if (!pe) continue;
          var cs = csCache.get(pe);
          if (!cs) { var c0 = getComputedStyle(pe); cs = { font: fontOf(c0), fs: parseFloat(c0.fontSize), up: c0.textTransform === 'uppercase', low: c0.textTransform === 'lowercase' }; csCache.set(pe, cs); }
          var s = node.data;
          for (var i = 0; i < s.length; i++) {
            var ch = s[i];
            if (!okChar(ch)) continue;
            if (cs.up) ch = ch.toUpperCase(); else if (cs.low) ch = ch.toLowerCase();
            var pf = profile(cs.font, cs.fs, ch); if (!pf) continue;
            range.setStart(node, i); range.setEnd(node, i + 1);
            var rr = range.getClientRects()[0];
            if (!rr || rr.width < 1) continue;
            var maxH = Math.max(4, Math.min(14, cs.fs * 0.1));
            res.push({
              x: rr.left + sx - pf.pad, base: rr.top + sy + ascentOf(cs.font, cs.fs),
              pf: pf, maxH: maxH, h: new Float32Array(pf.n), src: pe, fixed: !!fixed, cool: 0, alpha: 1
            });
          }
        }
        return res;
      }
      function seed(list, frac) {
        for (var i = 0; i < list.length; i++) {
          var L = list[i], pf = L.pf;
          for (var c = 0; c < pf.n; c++) {
            if (isNaN(pf.tops[c])) continue;
            var lim = Math.min(L.maxH, pf.edge[c] * 0.55 + 0.6);
            L.h[c] = lim * frac * (0.75 + 0.25 * Math.sin(c * 0.7 + i));
          }
        }
      }
      /* Har sarlavhaning ICHIDA o'z canvas'i bor: qor matn bilan bitta qatlamda
         scroll bo'ladi va transform/opacity animatsiyalariga birga ergashadi —
         fixed canvas'dagidek bir kadr kechikib "uzilib qolmaydi". Faqat qor
         o'zgarganda qayta chiziladi. */
      var PADX = 10, PADT = 18, CDPR = Math.min(window.devicePixelRatio || 1, 1.5);
      function ensureCanvas(el, S) {
        if (!S.cv) {
          S.cv = document.createElement('canvas');
          S.cv.className = 'w-cap'; S.cv.setAttribute('aria-hidden', 'true');
          S.cx = S.cv.getContext('2d');
        }
        if (getComputedStyle(el).position === 'static') el.style.position = 'relative';
        if (S.cv.parentNode !== el) el.appendChild(S.cv);
        var w = Math.ceil(el.offsetWidth + PADX * 2), h = Math.ceil(el.offsetHeight + PADT);
        if (S.cw !== w || S.ch !== h) {
          S.cw = w; S.ch = h;
          S.cv.width = Math.round(w * CDPR); S.cv.height = Math.round(h * CDPR);
          S.cv.style.cssText = 'left:' + (-PADX - el.clientLeft) + 'px;top:' + (-PADT - el.clientTop) + 'px;width:' + w + 'px;height:' + h + 'px';
        }
        S.cv.style.visibility = '';
      }
      function hideCanvas(S) { if (S.cv) { S.cv.style.visibility = 'hidden'; } }
      function paint(S) {
        S.dirty = false;
        if (!S.cv || !S.list) return;
        var c = S.cx;
        c.setTransform(CDPR, 0, 0, CDPR, 0, 0);
        c.clearRect(0, 0, S.cw, S.ch);
        for (var i = 0; i < S.list.length; i++) drawCap(c, S.list[i], S.list[i].lx, S.list[i].lb);
      }
      function measure() {
        var changed = false;
        for (var i = 0; i < targets.length; i++) {
          var el = targets[i], S = STORE.get(el);
          if (!S) { S = { sig: '', stableN: 0, list: null, active: false }; STORE.set(el, S); }
          var r = el.getBoundingClientRect();
          // ekrandan uzoq sarlavhalar: holati o'zgarmaydi, o'lchanmaydi
          if (r.bottom < -VH || r.top > VH * 2) continue;
          // harflab chiqadigan sarlavha (hero .split): harflar joyiga chiqib bo'lguncha kutamiz
          if (el.querySelector('[data-split]')) {
            if (el.querySelector('[data-split]:not(.go)')) { S.goAt = 0; S.sig = ''; continue; }
            if (!S.goAt) S.goAt = performance.now();
            if (performance.now() - S.goAt < 1600) continue;
          }
          var vis = r.width > 0 && r.height > 0 && effOpacity(el) > 0.02;
          // Imzo: joy (transform bilan) + transformsiz o'lcham + matn. Harflarning o'z hover
          // transformlari (hero .ch, footer span) imzoga kirmaydi — aks holda har hover
          // qatlamni qayta qurib, qorni "tiklab" yuborardi.
          var txt = el.textContent, th = txt.length + ':' + txt.charCodeAt(0) + ':' + txt.charCodeAt(txt.length >> 1) + ':' + txt.charCodeAt(txt.length - 1);
          var sig = vis ? [Math.round(r.left + scrollX), Math.round(r.top + scrollY), el.offsetWidth, el.offsetHeight, th].join(',') : 'x';
          if (sig !== S.sig) {
            var prev = S.sig; S.sig = sig; S.stableN = 0;
            // faqat siljish (masalan reveal animatsiyasi) — qor canvas bilan birga yuradi, qayta qurish shart emas.
            // O'lcham yoki matn ichidagi joylashuv o'zgarsa — qayta quramiz.
            var p0 = prev.split(','), p1 = sig.split(',');
            var onlyMoved = S.active && p0.length === 5 && p1.length === 5 && p0[2] === p1[2] && p0[3] === p1[3] && p0[4] === p1[4];
            if (!onlyMoved && S.active) { S.active = false; hideCanvas(S); changed = true; }
            if (!onlyMoved) continue;
            var ddx = +p1[0] - +p0[0], ddy = +p1[1] - +p0[1];
            for (var m = 0; m < S.list.length; m++) { S.list[m].x += ddx; S.list[m].base += ddy; }
          }
          if (!vis || S.active) continue;
          if (++S.stableN < 2) continue;
          // kursor ostidagi harf ko'tarilgan bo'lishi mumkin — o'lchashni keyinga qoldiramiz
          if (el.querySelector(':hover')) { S.stableN = 1; continue; }
          var fresh = buildLetters(el, false);
          var ox0 = r.left + scrollX, oy0 = r.top + scrollY;
          for (var f = 0; f < fresh.length; f++) {
            fresh[f].lx = fresh[f].x - ox0 + PADX; fresh[f].lb = fresh[f].base - oy0 + PADT; fresh[f].S = S;
          }
          if (S.list && S.list.length === fresh.length) {
            for (var k = 0; k < fresh.length; k++) if (S.list[k].h.length === fresh[k].h.length) fresh[k].h = S.list[k].h;
          } else seed(fresh, 0.18);
          S.list = fresh; S.active = true; changed = true;
          ensureCanvas(el, S); paint(S);
        }
        if (changed) rebuildActive();
      }
      function rebuildActive() {
        letters = [];
        for (var i = 0; i < targets.length; i++) {
          var S = STORE.get(targets[i]);
          if (S && S.active && S.list) letters = letters.concat(S.list);
        }
      }

      /* ---- intro (loader) harflari: har kadrda o'lchanadi ---- */
      var LL = null, loaderGone = !loader;
      if (loader) {
        var bs = loader.querySelectorAll('.l-mark b');
        LL = [];
        for (var bi = 1; bi < bs.length; bi++) LL.push({ el: bs[bi], list: null, grow: 0 });   // "P"da qalpoq
        cv.classList.add('top');
      }
      function loaderFrame(dt) {
        if (loaderGone) return null;
        var done = loader.classList.contains('done');
        if (done) {
          if (!LL.doneAt) LL.doneAt = performance.now();
          if (performance.now() - LL.doneAt > 1300) { loaderGone = true; cv.classList.remove('top'); return null; }
        }
        var out = [];
        for (var i = 0; i < LL.length; i++) {
          var it = LL[i], b = it.el, r = b.getBoundingClientRect(), m = b.parentNode.getBoundingClientRect();
          var settled = r.height > 0 && r.top - m.top < r.height * 0.12;   // harf niqob ichida joyiga chiqib bo'ldi
          if (!it.list) {
            if (!settled || done) continue;
            it.list = buildLetters(b, true);
            if (!it.list.length) { it.list = null; continue; }
            seed(it.list, 0.05);
          }
          for (var k = 0; k < it.list.length; k++) {
            var L = it.list[k];
            // harf qayerda bo'lsa, qor ham o'sha yerda (chiqish animatsiyasida ham)
            if (it.dx == null) { it.dx = L.x - r.left; it.dy = L.base - r.top; }
            L.x = r.left + it.dx; L.base = r.top + it.dy;
            L.alpha = done ? Math.max(0, L.alpha - dt * 5) : 1;
            // tez o'sadi — intro qisqa
            if (!done && it.grow < 1) {
              it.grow = Math.min(1, it.grow + dt * 0.8);
              for (var c = 0; c < L.h.length; c++) {
                if (isNaN(L.pf.tops[c])) continue;
                var lim = Math.min(L.maxH, L.pf.edge[c] * 0.55 + 0.6);
                L.h[c] = Math.max(L.h[c], lim * 0.9 * it.grow * (0.8 + 0.2 * Math.sin(c * 0.9 + i)));
              }
            }
            out.push(L);
          }
        }
        return out;
      }

      /* ---- uyum ---- */
      function loadPile() {
        try {
          var s = JSON.parse(sessionStorage.getItem(PILE) || 'null');
          if (s && s.length) for (var i = 0; i < pile.length; i++) pile[i] = Math.min(maxPile, s[Math.floor(i * s.length / pile.length)] || 0);
        } catch (e) {}
        var empty = true;
        for (var z = 0; z < pile.length; z++) if (pile[z] > 0) { empty = false; break; }
        if (empty) for (var y = 0; y < pile.length; y++) pile[y] = Math.max(2, 6 + Math.sin(y * 0.17) * 2.2 + Math.sin(y * 0.05 + 1) * 3.5);
      }
      function save() {
        try {
          var out = [];
          for (var i = 0; i < pile.length; i++) out.push(Math.round(pile[i] * 10) / 10);
          sessionStorage.setItem(PILE, JSON.stringify(out));
        } catch (e) {}
      }

      /* ---- parchalar ---- */
      var LAYERS = [
        { r: [0.5, 1.1], v: [14, 26], a: [0.25, 0.5], sw: [4, 10], spr: SPR_FLAKE, wind: 0.35, land: false },
        { r: [1.1, 2.4], v: [30, 52], a: [0.55, 0.9], sw: [8, 20], spr: SPR_FLAKE, wind: 0.7, land: true },
        { r: [3.5, 7], v: [60, 95], a: [0.25, 0.55], sw: [14, 30], spr: SPR_SOFT, wind: 1.1, land: false }
      ];
      function rnd(a) { return a[0] + Math.random() * (a[1] - a[0]); }
      function mk(layer, anyY) {
        var L = LAYERS[layer];
        return { l: layer, x: Math.random() * (W + 120) - 60, y: anyY ? Math.random() * H : -12 - Math.random() * 40,
          r: rnd(L.r), vy: rnd(L.v), o: rnd(L.a), sw: rnd(L.sw), a: Math.random() * 6.28, va: 0.5 + Math.random() * 1.1, py: 0 };
      }
      function resize() {
        W = innerWidth; H = innerHeight;
        dpr = Math.min(window.devicePixelRatio || 1, W * H > 900000 ? 1 : 1.5);
        cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
        cx.setTransform(dpr, 0, 0, dpr, 0, 0);
        maxPile = Math.round(Math.min(42, Math.max(22, H * 0.045)));
        var cols = Math.ceil(W / CELL) + 1;
        if (pile.length !== cols) { pile = new Float32Array(cols); loadPile(); }
        var area = W * H, lowEnd = (navigator.hardwareConcurrency || 8) <= 4 && W < 700;
        var counts = [Math.round(area / 9000 * density), Math.round(area / 13000 * density), Math.round(area / 90000 * density)];
        if (lowEnd) counts = counts.map(function (c) { return Math.round(c * 0.6); });
        counts = [Math.min(160, counts[0]), Math.min(110, Math.max(30, counts[1])), Math.min(14, counts[2])];
        var next = [];
        for (var l = 0; l < 3; l++) {
          var have = flakes.filter(function (f) { return f.l === l; });
          while (have.length < counts[l]) have.push(mk(l, true));
          next = next.concat(have.slice(0, counts[l]));
        }
        flakes = next;
        collectTargets();
        for (var i = 0; i < targets.length; i++) { var S = STORE.get(targets[i]); if (S) { S.sig = ''; S.active = false; hideCanvas(S); } }
        rebuildActive();
      }

      function landPile(x, amt) {
        var c = Math.round(x / CELL);
        for (var k = -3; k <= 3; k++) {
          var i = c + k; if (i < 0 || i >= pile.length) continue;
          pile[i] = Math.min(maxPile, pile[i] + amt * Math.exp(-k * k / 4));
        }
        for (var j = Math.max(1, c - 5); j < Math.min(pile.length - 1, c + 6); j++) {
          var avg = (pile[j - 1] + pile[j + 1]) / 2;
          if (pile[j] - avg > 1.4) pile[j] = avg + 1.4;
        }
      }
      function landLetter(L, col, amt) {
        var pf = L.pf, n = pf.n;
        if (L.S) L.S.dirty = true;
        for (var k = -2; k <= 2; k++) {
          var c = col + k; if (c < 0 || c >= n || isNaN(pf.tops[c])) continue;
          var lim = Math.min(L.maxH, pf.edge[c] * 0.55 + 0.6);
          L.h[c] = Math.min(lim, L.h[c] + amt * Math.exp(-k * k / 2.5));
        }
        // qiyalik: qor baland ustundan qo'shni pastroq ustunga siljiydi
        for (var j = Math.max(1, col - 4); j < Math.min(n - 1, col + 5); j++) {
          if (isNaN(pf.tops[j])) continue;
          for (var d = -1; d <= 1; d += 2) {
            var o = j + d; if (isNaN(pf.tops[o])) continue;
            var sj = pf.tops[j] - L.h[j], so = pf.tops[o] - L.h[o];
            if (so - sj > 1.6) { var mv = (so - sj - 1.6) / 2; L.h[j] -= mv; L.h[o] += mv; }
          }
        }
      }
      function shed(L, sy) {
        var pf = L.pf, cnt = 0;
        for (var c = 0; c < pf.n; c++) {
          if (L.h[c] < 0.4 || cnt > 46) continue;
          var k = Math.max(1, Math.round(L.h[c] / 4));
          for (var z = 0; z < k && cnt <= 46; z++, cnt++) {
            debris.push({ x: L.x + c * GC + (Math.random() - 0.5) * 2, y: L.base - (L.fixed ? 0 : sy) + pf.tops[c] - L.h[c] * Math.random(),
              vx: (Math.random() - 0.5) * 70 + mvx * 0.15, vy: -30 - Math.random() * 60, r: 0.7 + Math.random() * 1.6, o: 0.85 + Math.random() * 0.15 });
          }
          c += 1;
        }
        L.h.fill(0);
        if (L.S) { L.S.dirty = true; L.S.urgent = true; }
      }
      // kursor (yoki barmoq) har qanday sarlavha harfiga tegsa — qor silkinib tushadi
      var mxp = -1, myp = -1, mmoved = false, mvx = 0, mlastX = 0;
      // kadrlar orasidagi butun kursor yo'li yig'iladi — tez siltashda oradagi harflar o'tkazib yuborilmaydi
      var mpath = [];
      function pointer(x, y) {
        mvx = (x - mlastX) * 30; mlastX = x;
        if (mxp >= 0 && mpath.length < 200) mpath.push([mxp, myp, x, y]);
        mxp = x; myp = y; mmoved = true;
      }
      addEventListener('mousemove', function (e) { pointer(e.clientX, e.clientY); }, { passive: true });
      addEventListener('touchmove', function (e) { var t0 = e.touches[0]; if (t0) pointer(t0.clientX, t0.clientY); }, { passive: true });
      addEventListener('touchstart', function (e) { var t0 = e.touches[0]; if (t0) { mlastX = t0.clientX; pointer(t0.clientX, t0.clientY); } }, { passive: true });
      function pointerGone() { mxp = myp = -1; mpath.length = 0; }
      addEventListener('touchend', pointerGone, { passive: true });
      addEventListener('touchcancel', pointerGone, { passive: true });
      addEventListener('blur', pointerGone);
      document.addEventListener('mouseleave', pointerGone);
      document.documentElement.addEventListener('mouseleave', pointerGone);
      // Har kadr: kursor qaysi harf ustida bo'lsa — qorni silkitib tushiramiz va kursor
      // o'sha harf ustida turgan ekan, u yerda qor qayta o'smaydi (hover'da harf ko'tariladi,
      // qor esa havoda qolib ketmasligi kerak). Kursor ketgach 2.5 s kutib, sekin qaytadan.
      function hitAt(px, py, sy, lnow) {
        var cell = grid[Math.floor(px / GRID)]; if (!cell) return;
        for (var i = 0; i < cell.length; i++) {
          var L = cell[i], pf = L.pf;
          if (px < L.x + pf.c0 * GC - 4 || px > L.x + (pf.c1 + 1) * GC + 4) continue;
          var yb = L.base - sy;
          if (py < yb + pf.minTop - L.maxH - 10 || py > yb + 4) continue;
          var mx0 = 0; for (var c = 0; c < pf.n; c++) if (L.h[c] > mx0) mx0 = L.h[c];
          if (mx0 > 0.05) shed(L, sy);
          L.cool = lnow + 2500;
        }
      }
      function cursorShed(sy, lnow) {
        // 1) oxirgi kadrdan beri bosib o'tilgan yo'l (har ~5 px)
        for (var k = 0; k < mpath.length; k++) {
          var s0 = mpath[k], dx = s0[2] - s0[0], dy = s0[3] - s0[1];
          var steps = Math.min(80, Math.ceil(Math.sqrt(dx * dx + dy * dy) / 5));
          for (var j = 0; j <= steps; j++) hitAt(s0[0] + dx * j / steps, s0[1] + dy * j / steps, sy, lnow);
        }
        mpath.length = 0;
        // 2) kursor turgan joy (scroll paytida ham harf kursor ostiga kelishi mumkin)
        if (mxp >= 0) hitAt(mxp, myp, sy, lnow);
      }

      /* ---- chizish ---- */
      function drawCap(cx, L, bx, by) {
        var pf = L.pf, n = pf.n, h = L.h, tops = pf.tops;
        var c = 0;
        while (c < n) {
          while (c < n && (isNaN(tops[c]) || h[c] < 0.3)) c++;
          if (c >= n) break;
          var s0 = c;
          while (c < n && !isNaN(tops[c]) && h[c] >= 0.3 && (c === s0 || Math.abs(tops[c] - tops[c - 1]) < 4)) c++;
          var s1 = c - 1;
          if (s1 - s0 < 1) continue;
          for (var pass = 0; pass < 2; pass++) {
            // 0: qalpoq ostidagi yumshoq soya (harf ustida chuqurlik beradi), 1: qorning o'zi
            var oy = pass ? 0 : 1.3;
            cx.beginPath();
            cx.moveTo(bx + s0 * GC, by + tops[s0] + 0.6 + oy);
            for (var i = s0; i <= s1; i++) cx.lineTo(bx + i * GC + GC / 2, by + tops[i] - h[i] + oy);
            cx.lineTo(bx + s1 * GC + GC, by + tops[s1] + 0.6 + oy);
            for (var j = s1; j >= s0; j--) cx.lineTo(bx + j * GC + GC / 2, by + tops[j] + 1 + oy);
            cx.closePath();
            cx.fillStyle = pass ? '#F4F8FD' : 'rgba(40,66,100,.26)'; cx.fill();
          }
          // yuqori yaltiroq chegara
          cx.beginPath();
          for (var m = s0; m <= s1; m++) cx[m === s0 ? 'moveTo' : 'lineTo'](bx + m * GC + GC / 2, by + tops[m] - h[m] + 0.5);
          cx.strokeStyle = 'rgba(255,255,255,.95)'; cx.lineWidth = 0.8; cx.stroke();
        }
      }
      var pileGrad = null, pileGradH = 0;
      function drawPile(t) {
        if (!pile.length) return;
        if (!pileGrad || pileGradH !== H) {
          pileGradH = H;
          pileGrad = cx.createLinearGradient(0, H - maxPile - 6, 0, H);
          pileGrad.addColorStop(0, '#FFFFFF'); pileGrad.addColorStop(0.35, '#F1F6FB'); pileGrad.addColorStop(1, '#C9D8E8');
        }
        cx.beginPath();
        cx.moveTo(0, H); cx.lineTo(0, H - pile[0]);
        for (var i = 1; i < pile.length; i++) {
          var x0 = (i - 1) * CELL, x1 = i * CELL;
          cx.quadraticCurveTo(x0, H - pile[i - 1], (x0 + x1) / 2, H - (pile[i - 1] + pile[i]) / 2);
        }
        cx.lineTo(W, H - pile[pile.length - 1]); cx.lineTo(W, H); cx.closePath();
        cx.fillStyle = pileGrad; cx.fill();
        // qor yaltirashi (uchqunlar)
        var tt = t / 1000;
        cx.fillStyle = '#fff';
        for (var s = 3; s < pile.length; s += 7) {
          var tw = Math.sin(Math.floor(tt * 1.5 + s * 0.37) * 12.9898 + s * 78.233) * 43758.5453; tw = tw - Math.floor(tw);
          if (tw < 0.82 || pile[s] < 5) continue;
          cx.globalAlpha = (tw - 0.82) / 0.18;
          var gx = s * CELL, gy = H - pile[s] * 0.55;
          cx.fillRect(gx - 0.5, gy - 2, 1, 4); cx.fillRect(gx - 2, gy - 0.5, 4, 1);
        }
        cx.globalAlpha = 1;
      }

      /* ================= QOR TOZALOVCHI MASHINA (promtchi) =================
         Real cab-over samosval + old pichoq, yon ko'rinish. Rasm SVG'dan BIR MARTA
         (3× aniqlikda) tayyorlanadi, har kadr faqat drawImage — tez.
         Fizika (1D, 1 m ≈ 55 px):
         • Pichoq o'tgan ustunlardagi qor (qoldiq ~0.5 px) pichoq oldidagi VALga
           qo'shiladi (B, px² — massa saqlanadi).
         • Val botiq pichoq yuzasi bo'ylab o'raladi; to'lgani va tezlikka mos ravishda
           yuqori labdan ballistik yoy bo'ylab otiladi (havo qarshiligi bilan),
           kukun buluti ko'tariladi; tushgan qor yana pichoq oldiga — ekrandan surib chiqariladi.
         • Yuk ortsa sekinlashadi (≥80% tezlik), kuzov prujina-amortizator bilan tebranadi.
         • Orqa g'ildiraklar qoldiq qorni orqaga sachratadi, tuz sepgich diski aylanadi,
           tomda LED mayoq "ikki chaqnash" rejimida yerni sariq yoritadi.
         ?plow=1 — test uchun darhol. */
      var plow = null, plowChkT = 0, plowEnd = performance.now() - 62000, plowForce = /[?&]plow=1/.test(location.search);
      var spray = [], puffs = [], dust = [], salt = [];
      var BRAND_FONT = (getComputedStyle(document.documentElement).getPropertyValue('--anton') || '').trim() || 'Impact, sans-serif';
      var SITE_FONT = getComputedStyle(document.body).fontFamily || 'sans-serif';
      var G = 600;                       // tortishish, px/s²
      var PR = 3, plowArt = null, artBusy = false;

      function svgImg(svg) {
        return new Promise(function (res, rej) {
          var im = new Image(); im.onload = function () { res(im); }; im.onerror = rej;
          im.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
        });
      }
      // yumshoq qor qatlami (qirralarda ingichkalashadi)
      function snowPath(x0, x1, y, a0, a1, seed) {
        var d = 'M' + x0 + ' ' + (y + 0.8);
        for (var x = x0; x <= x1 + 0.01; x += 1.5) {
          var e = Math.min(1, (x - x0) / 4, (x1 - x) / 4);
          var h = (a0 + (a1 - a0) * (0.5 + 0.5 * Math.sin(x * 0.19 + seed)) * (0.75 + 0.25 * Math.sin(x * 0.63 + seed * 3))) * Math.max(0.25, e);
          d += ' L' + x.toFixed(1) + ' ' + (y - h).toFixed(2);
        }
        return '<path d="' + d + ' L' + x1 + ' ' + (y + 0.8) + 'Z" fill="url(#sn)"/>' +
               '<path d="M' + x0 + ' ' + (y + 0.6) + ' L' + x1 + ' ' + (y + 0.6) + '" stroke="#9fb3c9" stroke-width=".7" opacity=".55"/>';
      }
      var SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" width="' + 344 * PR + '" height="' + 160 * PR + '" viewBox="-14 -150 344 160">';
      var SVG_DEFS = '<defs>' +
        '<linearGradient id="b" x1="0" y1="-105" x2="0" y2="-42" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#3a3d45"/><stop offset=".14" stop-color="#26282e"/><stop offset=".7" stop-color="#17181c"/><stop offset="1" stop-color="#0e0f12"/></linearGradient>' +
        '<linearGradient id="c" x1="0" y1="-127" x2="0" y2="-40" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#454952"/><stop offset=".1" stop-color="#2d3036"/><stop offset=".55" stop-color="#1b1c21"/><stop offset="1" stop-color="#0e0f12"/></linearGradient>' +
        '<linearGradient id="g" x1="220" y1="-118" x2="262" y2="-90" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#4b6688"/><stop offset=".42" stop-color="#1b2a40"/><stop offset=".44" stop-color="#2d405c"/><stop offset="1" stop-color="#0a101a"/></linearGradient>' +
        '<linearGradient id="bl" x1="0" y1="-53" x2="0" y2="-2" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#EEFB8C"/><stop offset=".22" stop-color="#D3EC3C"/><stop offset=".7" stop-color="#AFC72C"/><stop offset="1" stop-color="#6E7E1E"/></linearGradient>' +
        '<linearGradient id="ch" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5e656e"/><stop offset=".35" stop-color="#e6eaee"/><stop offset=".6" stop-color="#99a1aa"/><stop offset="1" stop-color="#454b53"/></linearGradient>' +
        '<linearGradient id="chv" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e6eaee"/><stop offset=".5" stop-color="#8e959e"/><stop offset="1" stop-color="#4b5159"/></linearGradient>' +
        '<linearGradient id="al" x1="0" y1="-47" x2="0" y2="-27" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#b9bfc6"/><stop offset=".28" stop-color="#eef1f4"/><stop offset=".55" stop-color="#8e959d"/><stop offset="1" stop-color="#565c63"/></linearGradient>' +
        '<linearGradient id="sn" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#cfdbe9"/></linearGradient>' +
        '<linearGradient id="spec" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".09"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>' +
        '<pattern id="chev" width="10" height="6" patternUnits="userSpaceOnUse"><rect width="10" height="6" fill="#D9FF3F"/><path d="M0 6 L5 0 L7.5 0 L2.5 6Z" fill="#101114"/></pattern>' +
        '</defs>';
      function plowBodySVG() {
        var s = SVG_HEAD + SVG_DEFS;
        // g'ildirak bo'shliqlari (orqasi qorong'i)
        s += '<rect x="28" y="-44" width="80" height="22" fill="#070708"/><circle cx="250" cy="-18" r="22" fill="#060607"/>';
        // rama, ressor, baklar
        s += '<rect x="4" y="-45" width="270" height="11" rx="1.5" fill="#111215"/><rect x="4" y="-45" width="270" height="1.1" fill="#2c2e34"/>' +
             '<path d="M42 -31 Q68 -24 94 -31" stroke="#25272c" stroke-width="3" fill="none"/>' +
             '<rect x="112" y="-42" width="22" height="9" rx="4.5" fill="url(#al)" opacity=".7"/>' +
             '<rect x="140" y="-48" width="50" height="21" rx="7" fill="url(#al)"/><path d="M153 -48v21M177 -48v21" stroke="#3b4046" stroke-width="1.8"/>' +
             '<rect x="143" y="-44" width="44" height="1" fill="#fff" opacity=".35"/>';
        // sepgich qutisi (orqa)
        s += '<path d="M-7 -47 h19 v10 l-4 6 h-11 z" fill="#18191d"/><rect x="-7" y="-47" width="19" height="1" fill="#34373e"/>';
        // bunker-kuzov
        s += '<path d="M9 -45 L4 -101 L197 -101 L196 -45 Z" fill="url(#b)"/>';
        for (var i = 0; i < 8; i++) {
          var x = 18 + i * 24;
          s += '<rect x="' + x + '" y="-100" width="3.4" height="54" fill="#2e3138"/><rect x="' + (x + 3.4) + '" y="-100" width="1.1" height="54" fill="#07080a"/>';
        }
        s += '<rect x="2" y="-106" width="197" height="6" rx="1" fill="#2c2e34"/><rect x="2" y="-106" width="197" height="1.2" fill="#636871"/>' +
             '<rect x="6" y="-57" width="190" height="6" fill="url(#chev)"/>' +
             '<rect x="6" y="-48" width="190" height="3" fill="#0b0c0e"/>' +
             '<rect x="0.5" y="-104" width="6" height="59" fill="#1b1c20"/><circle cx="3.5" cy="-101" r="1.9" fill="#3d4047"/><circle cx="3.5" cy="-50" r="1.9" fill="#3d4047"/>' +
             '<rect x="1" y="-64" width="3.4" height="8" rx="1" fill="#6a0d0d"/>' +
             '<circle cx="62" cy="-46.5" r="1.3" fill="#a5600f"/><circle cx="124" cy="-46.5" r="1.3" fill="#a5600f"/><circle cx="186" cy="-46.5" r="1.3" fill="#a5600f"/>';
        s += snowPath(2, 199, -106, 1.6, 4.6, 1.3);
        // kuzov va kabina orasidagi bo'shliq, mo'ri
        s += '<rect x="196" y="-101" width="8" height="57" fill="#09090b"/>' +
             '<rect x="196.5" y="-137" width="5" height="93" fill="url(#ch)"/>' +
             '<rect x="195.6" y="-114" width="6.8" height="32" rx="1.2" fill="url(#ch)"/>';
        for (var k = 0; k < 7; k++) s += '<rect x="196.2" y="' + (-111 + k * 4) + '" width="5.6" height=".8" fill="#2a2e33" opacity=".7"/>';
        s += '<path d="M196.5 -137 q0 -4 6.5 -5.2 l.4 3.2 q-3.6 .9 -3.9 2z" fill="#5d636b"/>';
        // kabina
        s += '<path d="M203 -40 L203 -119 Q203 -127 211 -127 L259 -127 Q267 -127 269 -119 L272 -100 L275 -62 Q276 -46 278 -40 Z" fill="url(#c)"/>' +
             '<path d="M205 -124 Q236 -129 267 -122 L268.5 -114 Q236 -120 205 -117Z" fill="url(#spec)"/>' +
             '<path d="M207 -117 h11 v22 h-11z" fill="url(#g)"/>' +
             '<path d="M222 -117 L259 -117 Q262.4 -117 262.8 -114 L265.4 -92 L222 -92 Z" fill="url(#g)"/>' +
             '<path d="M233 -117 L239 -117 L229 -92 L223 -92 L223 -99 Z" fill="#fff" opacity=".09"/>' +
             '<path d="M243 -92 v-7 q0 -6.5 7.5 -7.2 q7.5 .7 7.5 7.2 v7z" fill="#03060b" opacity=".6"/><circle cx="250.5" cy="-109" r="4.3" fill="#03060b" opacity=".6"/>' +
             '<path d="M266 -119 L269.6 -119 L272.4 -95 L268.2 -95 Z" fill="#20304a"/>' +
             '<path d="M220 -119 L263.5 -119 L268.6 -90 L270.6 -47 L220 -47 Z" fill="none" stroke="#06070a" stroke-width="1"/>' +
             '<path d="M221 -118.2 L262.7 -118.2" stroke="#4a4e57" stroke-width=".5"/>' +
             '<rect x="252" y="-86" width="9" height="2.3" rx="1.1" fill="url(#chv)"/>' +
             '<rect x="270.3" y="-80" width="6.4" height="26" fill="#0a0b0d"/>';
        for (var q = 0; q < 6; q++) s += '<rect x="270.6" y="' + (-78 + q * 4) + '" width="6" height="1.2" fill="#2a2c31"/>';
        s += '<rect x="270" y="-57" width="7.6" height="9" rx="1.6" fill="#1b1d22"/><rect x="273" y="-55.8" width="4.4" height="6.4" rx="1" fill="#d7dce2"/>' +
             '<rect x="271" y="-46" width="7" height="2.4" rx=".8" fill="#b86a10"/>';
        // ko'zgular
        s += '<path d="M265 -113 L281 -117.5" stroke="#121316" stroke-width="2"/><path d="M266 -101 L281 -104.5" stroke="#121316" stroke-width="1.6"/>' +
             '<rect x="279.2" y="-125" width="6.6" height="25" rx="2" fill="#141518"/><rect x="284.6" y="-123" width="1.2" height="21" fill="#6a737e"/>';
        // tom mayog'i asosi
        s += '<rect x="212" y="-131.5" width="46" height="4.5" rx="1.5" fill="#0f1013"/><rect x="214" y="-137.5" width="42" height="6.2" rx="2.2" fill="#4a3008"/>' +
             '<rect x="215" y="-137" width="40" height="1.2" fill="#fff" opacity=".18"/>';
        s += snowPath(204, 212, -127, 1.2, 2.6, 2.4) + snowPath(258, 266, -127, 1, 2.2, 3.1);
        // itaruvchi rama, gidravlika, pichoq chiroqlari
        s += '<path d="M276 -46 L297 -44 L297 -19 L281 -19 Z" fill="#141518"/>' +
             '<path d="M277 -30 L295 -11" stroke="#17181c" stroke-width="5" stroke-linecap="round"/>' +
             '<path d="M276 -60 L293 -41" stroke="#1b1c20" stroke-width="5" stroke-linecap="round"/><path d="M284.5 -50.5 L294 -39.5" stroke="#c3c9d0" stroke-width="2.1" stroke-linecap="round"/>' +
             '<path d="M276 -53 Q287 -47 293 -30" stroke="#0a0a0c" stroke-width="1.4" fill="none"/>' +
             '<path d="M282 -58 L285 -96" stroke="#141518" stroke-width="2.4"/>' +
             '<rect x="280.5" y="-105" width="12" height="9.5" rx="2.2" fill="#16171b"/><rect x="289.6" y="-103.8" width="3" height="7.2" rx="1" fill="#e9edf2"/>' +
             '<rect x="282" y="-95.4" width="7" height="2.4" rx=".8" fill="#b86a10"/>';
        // pichoq
        s += '<path d="M294 -2 L295 -48 L300.5 -49 L299.5 -2Z" fill="#1a1b1f"/>' +
             '<path d="M297 -2 L298 -45 Q300 -52.5 308 -53.5 Q317 -53.5 320.5 -47.5 Q307 -31 320.5 -4 L297 -2Z" fill="url(#bl)"/>' +
             '<path d="M320.5 -47.5 Q307 -31 320.5 -4 L314.5 -4 Q302.5 -28 316.5 -48.5Z" fill="#000" opacity=".2"/>' +
             '<path d="M299 -46.5 Q301 -51.6 308 -52.6 Q315.5 -52.6 318.6 -48.6" stroke="#F8FFC4" stroke-width="1" fill="none" opacity=".85"/>' +
             '<path d="M300 -22 l5 -1.2 M301 -15 l7 -.6 M299.5 -31 l3 -1 M302 -9 l4 .4" stroke="#4c5560" stroke-width=".7" opacity=".7"/>' +
             '<path d="M296 -6.2 L321.5 -6.2 L322.6 -1.4 L296 -1.4Z" fill="#8b929a"/><rect x="296" y="-6.2" width="26" height=".8" fill="#d0d6dc"/>' +
             '<path d="M300.5 -51 L302.4 -99" stroke="#202227" stroke-width="1.1"/><circle cx="302.5" cy="-100" r="1.9" fill="#FF4B2E"/>';
        s += snowPath(299, 317, -52.5, 1, 2.6, 4.2);
        return s + '</svg>';
      }
      function plowFrontSVG() {
        var s = SVG_HEAD + SVG_DEFS;
        // orqa tandem qanoti
        s += '<path d="M25 -29 Q25 -42 34 -42 L103 -42 Q112 -42 112 -29 L108.6 -29 Q108.6 -38.4 101.5 -38.4 L35.5 -38.4 Q28.4 -38.4 28.4 -29Z" fill="#111215"/>' +
             '<rect x="31" y="-42" width="75" height="1" fill="#3a3d44"/>';
        s += snowPath(30, 106, -42, 1, 2.6, 5.5);
        // loydon-qopqoqlar
        s += '<path d="M19.5 -38 h4.4 v34.5 h-4.4z" fill="#0b0b0d"/><rect x="19.5" y="-38" width="4.4" height="1" fill="#2a2c31"/>' +
             '<path d="M221.5 -36 h3.8 v30 h-3.8z" fill="#0b0b0d"/>';
        // old qanot
        s += '<path d="M226 -18 A24 24 0 0 1 274 -18 L270.5 -18 A20.5 20.5 0 0 0 229.5 -18Z" fill="#121316"/>' +
             '<path d="M227.5 -24 A23 23 0 0 1 272.5 -24" stroke="#3a3d44" stroke-width=".6" fill="none"/>';
        // zinapoyalar
        s += '<rect x="205" y="-40" width="2" height="18" fill="#141518"/><rect x="221" y="-40" width="2" height="18" fill="#141518"/>' +
             '<rect x="204" y="-37" width="20" height="3" rx=".6" fill="url(#chv)"/><rect x="204" y="-26" width="20" height="3" rx=".6" fill="url(#chv)"/>';
        s += snowPath(205, 222, -37, .6, 1.4, 6.1) + snowPath(205, 222, -26, .6, 1.6, 7.3);
        return s + '</svg>';
      }
      function livery(b) {
        b.save();
        b.fillStyle = '#D9FF3F';
        b.beginPath(); b.moveTo(31, -89); b.lineTo(37, -89); b.lineTo(47, -79); b.lineTo(37, -69); b.lineTo(31, -69); b.lineTo(41, -79); b.closePath(); b.fill();
        b.fillRect(46, -72.5, 11, 3.5);
        b.fillStyle = '#EEEEE6'; b.textBaseline = 'alphabetic';
        b.font = '25px ' + BRAND_FONT; b.fillText('PROMTCHI', 62, -69);
        b.font = '600 5.6px ' + SITE_FONT; b.fillStyle = 'rgba(238,238,230,.72)';
        try { b.letterSpacing = '1px'; } catch (e) {}
        b.fillText('QISHKI XIZMAT  ·  PROMTCHI.UZ', 62.5, -61.6);
        try { b.letterSpacing = '0px'; } catch (e) {}
        b.fillStyle = '#D9FF3F'; b.font = '8.5px ' + BRAND_FONT; b.fillText('>_ P-01', 226, -62);
        b.restore();
      }
      function weather(b) {
        // yo'l kiri va tuz: pastki qismda, faqat mavjud piksellar ustiga (source-atop)
        b.save(); b.globalCompositeOperation = 'source-atop';
        var g = b.createLinearGradient(0, -80, 0, -36);
        g.addColorStop(0, 'rgba(128,118,100,0)'); g.addColorStop(1, 'rgba(128,118,100,.4)');
        b.fillStyle = g; b.fillRect(-14, -80, 308, 46);
        for (var i = 0; i < 420; i++) {
          var x = -10 + Math.random() * 302, y = -36 - Math.pow(Math.random(), 2) * 40;
          b.fillStyle = 'rgba(' + (140 + Math.random() * 40 | 0) + ',' + (130 + Math.random() * 30 | 0) + ',112,' + (0.12 + Math.random() * 0.28).toFixed(2) + ')';
          var z = 0.4 + Math.random() * 0.9; b.fillRect(x, y, z, z);
        }
        var gb = b.createLinearGradient(0, -24, 0, -2);
        gb.addColorStop(0, 'rgba(50,52,40,0)'); gb.addColorStop(1, 'rgba(50,52,40,.4)');
        b.fillStyle = gb; b.fillRect(294, -24, 30, 22);
        b.restore();
      }
      function mkWheel(rear) {
        var S = 19 * PR, cv = document.createElement('canvas'); cv.width = cv.height = Math.ceil(S * 2);
        var w = cv.getContext('2d'); w.translate(S, S); w.scale(PR, PR);
        var T = 6.2832, g = w.createRadialGradient(0, 0, 10, 0, 0, 17.6);
        g.addColorStop(0, '#2b2c31'); g.addColorStop(0.55, '#18191c'); g.addColorStop(1, '#0b0b0c');
        w.fillStyle = g; w.beginPath(); w.arc(0, 0, 17.6, 0, T); w.fill();
        for (var i = 0; i < 30; i++) {
          w.save(); w.rotate(i / 30 * T);
          w.fillStyle = '#0d0d0f'; w.fillRect(16.3, -1.15, 2.2, 2.3);
          if (Math.random() < 0.5) { w.fillStyle = 'rgba(236,242,249,' + (0.45 + Math.random() * 0.4).toFixed(2) + ')'; w.fillRect(17.2, 1.15, 1.2, 1); }
          w.restore();
        }
        w.lineWidth = 0.5; w.strokeStyle = 'rgba(255,255,255,.07)'; w.beginPath(); w.arc(0, 0, 14.6, 0, T); w.stroke();
        w.lineWidth = 3; w.strokeStyle = 'rgba(150,140,120,.13)'; w.beginPath(); w.arc(0, 0, 16, 0, T); w.stroke();
        var rg = w.createRadialGradient(-3, -3.5, 1, 0, 0, 11);
        if (rear) { rg.addColorStop(0, '#9aa1a9'); rg.addColorStop(0.6, '#5b6169'); rg.addColorStop(1, '#2a2e33'); }
        else { rg.addColorStop(0, '#dde2e7'); rg.addColorStop(0.6, '#8f969e'); rg.addColorStop(1, '#3f444b'); }
        w.fillStyle = rg; w.beginPath(); w.arc(0, 0, 11, 0, T); w.fill();
        w.lineWidth = 0.8; w.strokeStyle = '#1e2024'; w.beginPath(); w.arc(0, 0, 10.6, 0, T); w.stroke();
        w.lineWidth = 0.5; w.strokeStyle = 'rgba(0,0,0,.5)'; w.beginPath(); w.arc(0, 0, 8.3, 0, T); w.stroke();
        for (var k = 0; k < 8; k++) {
          var a = k / 8 * T + 0.2; w.save(); w.translate(Math.cos(a) * 6.6, Math.sin(a) * 6.6); w.rotate(a);
          w.fillStyle = '#08090a'; w.beginPath(); w.ellipse(0, 0, 1.5, 1.05, 0, 0, T); w.fill(); w.restore();
        }
        var hg = w.createRadialGradient(-1, -1, 0.5, 0, 0, 4.6);
        hg.addColorStop(0, '#8a919a'); hg.addColorStop(1, '#2a2e33');
        w.fillStyle = hg; w.beginPath(); w.arc(0, 0, 4.6, 0, T); w.fill();
        w.fillStyle = '#d2d7dd';
        for (var n = 0; n < 10; n++) { var b2 = n / 10 * T; w.beginPath(); w.arc(Math.cos(b2) * 3.6, Math.sin(b2) * 3.6, 0.55, 0, T); w.fill(); }
        w.fillStyle = '#15161a'; w.beginPath(); w.arc(0, 0, 1.6, 0, T); w.fill();
        w.lineWidth = 0.45; w.strokeStyle = 'rgba(217,255,63,.8)'; w.beginPath(); w.arc(0, 0, 2.2, 0, T); w.stroke();
        w.fillStyle = 'rgba(120,110,92,.17)'; w.beginPath(); w.arc(0, 0, 11, 0, T); w.fill();
        return cv;
      }
      function mkBeam() {
        var L = 420, Hh = 140, cv = document.createElement('canvas'); cv.width = L; cv.height = Hh;
        var b = cv.getContext('2d');
        for (var k = 0; k < 7; k++) {
          var sp = 5 + k * 8, g = b.createLinearGradient(0, 0, L, 0);
          g.addColorStop(0, 'rgba(255,242,215,.15)'); g.addColorStop(0.45, 'rgba(255,242,215,.05)'); g.addColorStop(1, 'rgba(255,242,215,0)');
          b.fillStyle = g; b.beginPath();
          b.moveTo(0, 70 - 1.6); b.lineTo(L, 70 - sp); b.lineTo(L, 70 + sp * 1.2); b.lineTo(0, 70 + 1.6); b.closePath(); b.fill();
        }
        return cv;
      }
      function mkShadow() {
        var cv = document.createElement('canvas'); cv.width = cv.height = 64;
        var b = cv.getContext('2d'), g = b.createRadialGradient(32, 32, 0, 32, 32, 32);
        g.addColorStop(0, 'rgba(0,0,0,.6)'); g.addColorStop(0.6, 'rgba(0,0,0,.28)'); g.addColorStop(1, 'rgba(0,0,0,0)');
        b.fillStyle = g; b.fillRect(0, 0, 64, 64); return cv;
      }
      function buildPlowArt() {
        if (plowArt || artBusy) return; artBusy = true;
        var fp = (document.fonts && document.fonts.load) ? document.fonts.load('25px ' + BRAND_FONT).catch(function () {}) : Promise.resolve();
        Promise.all([svgImg(plowBodySVG()), svgImg(plowFrontSVG()), fp]).then(function (r) {
          function sheet(img, deco) {
            var cv = document.createElement('canvas'); cv.width = 344 * PR; cv.height = 160 * PR;
            var b = cv.getContext('2d'); b.drawImage(img, 0, 0);
            b.setTransform(PR, 0, 0, PR, 14 * PR, 150 * PR);
            if (deco) { livery(b); weather(b); }
            return cv;
          }
          plowArt = { body: sheet(r[0], true), front: sheet(r[1], false), wR: mkWheel(true), wF: mkWheel(false), beam: mkBeam(), sh: mkShadow() };
        }).catch(function () { artBusy = false; });
      }
      setTimeout(function () { idle(buildPlowArt); }, 3000);

      function pileAvg() { var s0 = 0; for (var i = 0; i < pile.length; i++) s0 += pile[i]; return s0 / Math.max(1, pile.length); }
      function plowTick(t, dt) {
        if (!plow) {
          if ((loader && !loaderGone) || t - plowChkT < 1000) return;
          plowChkT = t;
          if (!plowArt) { buildPlowArt(); return; }
          // birinchi marta — ochilgandan ~30 s keyin (qor yetarli bo'lsa); keyin uyum o'sganda
          var avg = pileAvg();
          if (plowForce || (t - plowEnd > 20000 && avg > maxPile * 0.42) || (t - plowEnd > 90000 && avg > maxPile * 0.12)) {
            plowForce = false;
            // o'lcham: desktop ~150–200 px uzunlik, mobil ~110 px (saytni to'sib qo'ymasin)
            var sc = W < 600 ? 0.32 : Math.max(0.44, Math.min(0.58, W / 3300));
            plow = { x: -340 * sc, s: sc, v: 0, v0: W < 600 ? 70 : 110, dist: 0, B: 0, Bp: 0, bx: -1,
                     th: 0, om: 0, puffT: 0, saltT: 0, kickT: 0, spin: 0, t0: t };
          }
          return;
        }
        var P = plow, s0 = P.s;
        // tezlik: tortish kuchi vs val qarshiligi
        var vt = P.v0 * Math.max(0.8, 1 / (1 + P.B / (9000 * s0 * s0)));
        P.v += (vt - P.v) * Math.min(1, dt * 0.9);
        P.x += P.v * dt; P.dist += P.v * dt;
        // pichoq qirrasi
        var lip = P.x + 322 * s0;
        var cEnd = Math.min(pile.length - 1, Math.floor(lip / CELL)), gained = 0;
        for (var c = Math.max(0, P.bx + 1); c <= cEnd; c++) {
          var res = 0.45 + Math.random() * 0.2;
          if (pile[c] > res) { gained += (pile[c] - res) * CELL; pile[c] = res; }
        }
        P.bx = Math.max(P.bx, cEnd);
        P.B += gained;
        var bladeH = 50 * s0, cap = bladeH * bladeH * 0.9;
        var castRate = (0.35 + 1.8 * Math.max(0, P.B - cap) / cap) * (P.v / P.v0);
        var cast = Math.min(P.B, P.B * castRate * dt);
        P.B -= cast;
        var budget = cast, sp = Math.sqrt(P.v / P.v0);
        while (budget > 0 && spray.length < 420) {
          var r = 0.5 + Math.pow(Math.random(), 2) * 1.9, a = Math.PI * r * r * 2.7;
          budget -= a;
          spray.push({ x: lip - (1 + Math.random() * 5) * s0, y: H - bladeH * (0.86 + Math.random() * 0.18),
            vx: P.v * (1.0 + Math.random() * 0.55) + 25 * Math.random(), vy: -(110 + Math.random() * 180) * sp,
            r: r, m: a, o: 0.85 + Math.random() * 0.15 });
          if (Math.random() < 0.3 && dust.length < 70)
            dust.push({ x: lip + 4 * s0, y: H - bladeH * 0.9, vx: P.v * 0.8 + Math.random() * 40, vy: -18 - Math.random() * 30,
              r: (6 + Math.random() * 10) * s0, a: 0.15, life: 0 });
        }
        // orqa g'ildiraklar qoldiq qorni sachratadi
        P.kickT -= dt;
        while (P.kickT <= 0 && spray.length < 420) {
          P.kickT += 0.045;
          spray.push({ x: P.x + (34 + Math.random() * 68) * s0, y: H - 3, vx: -(30 + Math.random() * 60), vy: -(40 + Math.random() * 70),
            r: 0.4 + Math.random() * 0.7, m: 0.3, o: 0.75 });
        }
        // kuzov tebranishi: θ'' = −kθ − cθ' + yuk o'zgarishi + motor titrashi
        var dB = (P.B - P.Bp) / Math.max(dt, 1e-3); P.Bp = P.B;
        var acc = -60 * P.th - 7 * P.om - dB * 0.0000025 / (s0 * s0) + (Math.random() - 0.5) * 0.3;
        P.om += acc * dt; P.th += P.om * dt;
        P.th = Math.max(-0.025, Math.min(0.025, P.th));
        // mo'ridan bug' (sovuqda kondensatsiya)
        P.puffT -= dt;
        if (P.puffT <= 0) {
          P.puffT = vt - P.v > 10 ? 0.06 : 0.12;
          puffs.push({ x: P.x + 201 * s0, y: H - 142 * s0, r: 3 * s0, vx: -8 - Math.random() * 10, vy: -26 - Math.random() * 14, a: 0.26, life: 0 });
        }
        // tuz sepgich
        P.spin += dt * 22;
        P.saltT -= dt;
        while (P.saltT <= 0 && salt.length < 90) {
          P.saltT += 0.014;
          var ang = Math.PI + (Math.random() - 0.5) * 1.2, spd = 110 + Math.random() * 130;
          salt.push({ x: P.x - 1 * s0, y: H - 31 * s0, vx: Math.cos(ang) * spd + P.v * 0.6, vy: Math.sin(ang) * spd * 0.35 - 25, life: 0 });
        }
        if (P.x > W + 40) { plow = null; plowEnd = t; save(); }
      }
      function drawParticles(dt) {
        var c = cx;
        for (var d = dust.length - 1; d >= 0; d--) {
          var u = dust[d]; u.life += dt; u.vx *= Math.exp(-dt * 2.2); u.x += (u.vx + wind) * dt; u.y += u.vy * dt; u.r += 20 * dt;
          var al = u.a * (1 - u.life / 1.5); if (al <= 0) { dust.splice(d, 1); continue; }
          c.globalAlpha = al; c.drawImage(SPR_SOFT, u.x - u.r, u.y - u.r, u.r * 2, u.r * 2);
        }
        // otilgan qor: ballistik + havo qarshiligi (mayda zarra tezroq sekinlashadi)
        for (var i = spray.length - 1; i >= 0; i--) {
          var p = spray[i], drag = 1.6 / p.r;
          p.vx += (wind - p.vx) * Math.min(1, drag * 0.18 * dt); p.vy += G * dt - p.vy * drag * 0.08 * dt;
          p.x += p.vx * dt; p.y += p.vy * dt;
          var ci = Math.round(p.x / CELL), g = H - (ci >= 0 && ci < pile.length ? pile[ci] : 0);
          if (p.vy > 0 && p.y >= g) {
            if (ci >= 0 && ci < pile.length) landPile(p.x, p.m / (CELL * 3.5));
            spray.splice(i, 1); continue;
          }
          if (p.x > W + 60 || p.x < -60) { spray.splice(i, 1); continue; }
          c.globalAlpha = p.o; var ds = p.r * 3;
          c.drawImage(SPR_FLAKE, p.x - ds / 2, p.y - ds / 2, ds, ds);
        }
        c.fillStyle = 'rgba(225,230,236,.85)';
        for (var k = salt.length - 1; k >= 0; k--) {
          var q = salt[k]; q.life += dt; q.vy += G * dt; q.x += q.vx * dt; q.y += q.vy * dt;
          if (q.y > H - 1 || q.life > 1.2) { salt.splice(k, 1); continue; }
          c.globalAlpha = 0.75; c.fillRect(q.x, q.y, 1.2, 1.2);
        }
        for (var j = puffs.length - 1; j >= 0; j--) {
          var f = puffs[j];
          f.life += dt; f.x += (f.vx + wind * 0.5) * dt; f.y += f.vy * dt; f.r += 13 * dt;
          var a = f.a * (1 - f.life / 1.8);
          if (a <= 0) { puffs.splice(j, 1); continue; }
          c.globalAlpha = a; c.drawImage(SPR_SOFT, f.x - f.r * 2, f.y - f.r * 2, f.r * 4, f.r * 4);
        }
        c.globalAlpha = 1;
      }
      function lg(c, x0, y0, x1, y1, stops) { var g = c.createLinearGradient(x0, y0, x1, y1); for (var i = 0; i < stops.length; i++) g.addColorStop(stops[i][0], stops[i][1]); return g; }
      function strobe(t, phase) {
        // LED mayoq "ikki chaqnash": 0–70 ms yoniq, 70–140 o'chiq, 140–210 yoniq, keyin pauza (sikl 900 ms)
        var m = ((t + phase) % 900);
        return (m < 70 || (m > 140 && m < 210)) ? 1 : 0;
      }
      function drawPlow(t) {
        var P = plow, A = plowArt; if (!P || !A) return;
        var c = cx, ang = P.dist / (18 * P.s);
        c.save();
        c.translate(P.x, H); c.scale(P.s, P.s);
        // soyalar
        c.drawImage(A.sh, -8, -6, 342, 12);
        c.drawImage(A.sh, 30, -4, 40, 8); c.drawImage(A.sh, 66, -4, 40, 8); c.drawImage(A.sh, 230, -4, 40, 8);
        // kuzov (orqa o'q atrofida tebranadi)
        function bodyT() { c.translate(68, -18); c.rotate(P.th); c.translate(-68, 18); }
        c.save(); bodyT();
        c.drawImage(A.body, -14, -150, 344, 160);
        // tuz sepgich diski
        c.save(); c.translate(2.5, -30); c.scale(1, 0.3); c.rotate(P.spin);
        c.fillStyle = '#3e434b'; c.beginPath(); c.arc(0, 0, 8, 0, 6.2832); c.fill();
        c.strokeStyle = '#9aa2ab'; c.lineWidth = 1.4;
        for (var f = 0; f < 4; f++) { c.rotate(1.5708); c.beginPath(); c.moveTo(1, 0); c.lineTo(7.5, 0); c.stroke(); }
        c.restore();
        c.restore();
        // g'ildiraklar
        function wh(x, img) { c.save(); c.translate(x, -18); c.rotate(ang); c.drawImage(img, -19, -19, 38, 38); c.restore(); }
        wh(50, A.wR); wh(86, A.wR); wh(250, A.wF);
        c.save(); bodyT();
        c.drawImage(A.front, -14, -150, 344, 160);
        c.restore();

        // ---- val va pichoq bo'ylab o'ralayotgan qor ----
        if (P.B > 4) {
          var hb = Math.min(48, Math.sqrt(P.B) / P.s * 0.9), lb = hb * 1.3, x0 = 318;
          c.fillStyle = lg(c, 0, -hb, 0, 0, [[0, '#FFFFFF'], [0.7, '#E3EBF4'], [1, '#BFCDDD']]);
          c.beginPath(); c.moveTo(x0 - 4, -1);
          c.bezierCurveTo(x0 - 8, -hb * 0.6, x0 - 2, -hb, x0 + 6, -hb);
          c.bezierCurveTo(x0 + lb * 0.45, -hb, x0 + lb * 0.7, -hb * 0.35, x0 + lb, -1);
          c.closePath(); c.fill();
          c.fillStyle = 'rgba(80,110,150,.16)';
          c.beginPath(); c.moveTo(x0 + lb * 0.4, -1); c.bezierCurveTo(x0 + lb * 0.55, -hb * 0.5, x0 + lb * 0.75, -hb * 0.3, x0 + lb, -1); c.closePath(); c.fill();
          if (P.v > 5) {
            var ph = (t * 0.0022 * (P.v / P.v0)) % 1;
            for (var k = 0; k < 6; k++) {
              var u = (k / 6 + ph) % 1, rx = x0 - 2 + Math.sin(u * 3.0) * 6 + u * 10, ry = -Math.min(hb + 8, 50) * Math.sin(u * 1.9);
              var rs = (9 + 7 * Math.sin(u * 3.14)) * Math.min(1, hb / 20);
              c.globalAlpha = 0.55 * Math.sin(u * 3.14); c.drawImage(SPR_SOFT, rx - rs, ry - rs, rs * 2, rs * 2);
            }
            c.globalAlpha = 1;
          }
        }

        // ---- yorug'lik (additive) ----
        c.globalCompositeOperation = 'lighter';
        c.save(); bodyT();
        c.save(); c.translate(292.5, -100); c.rotate(0.14); c.globalAlpha = 0.6; c.drawImage(A.beam, 0, -70); c.restore();
        c.save(); c.translate(277.5, -52.5); c.rotate(0.08); c.globalAlpha = 0.35; c.drawImage(A.beam, 0, -70, 300, 140); c.restore();
        c.globalAlpha = 0.95; c.drawImage(SPR_GLOW, 292.5 - 15, -100 - 15, 30, 30); c.drawImage(SPR_GLOW, 277.5 - 11, -52.5 - 11, 22, 22);
        c.globalAlpha = 0.5; c.drawImage(SPR_GLOW, 2.7 - 9, -60 - 9, 18, 18);
        var sL = strobe(t, 0), sR = strobe(t, 450);
        c.globalAlpha = 1;
        if (sL) { c.fillStyle = '#FFC94A'; c.fillRect(215, -137, 19, 5.4); c.drawImage(SPR_GOLD, 224 - 55, -134 - 55, 110, 110); }
        if (sR) { c.fillStyle = '#FFC94A'; c.fillRect(236, -137, 19, 5.4); c.drawImage(SPR_GOLD, 246 - 55, -134 - 55, 110, 110); }
        c.restore();
        // yerdagi yorug'lik: fara dog'i va mayoqning sariq yorug'i
        c.globalAlpha = 0.22; c.drawImage(SPR_GLOW, 360, -12, 240, 20);
        if (sL || sR) { c.globalAlpha = 0.2; c.drawImage(SPR_GOLD, -40, -22, 420, 34); }
        c.globalAlpha = 1;
        c.globalCompositeOperation = 'source-over';
        c.restore();
      }

      var measT = 0, growN = 0, GRID = 40, grid = [], NOGRID = [], measPending = false;
      function idle(fn) { if (window.requestIdleCallback) requestIdleCallback(fn, { timeout: 400 }); else setTimeout(fn, 0); }
      function sizeGrid() { grid = []; for (var i = 0; i <= Math.ceil(W / GRID) + 1; i++) grid.push([]); }
      function frame(t, dt) {
        if (grid.length !== Math.ceil(W / GRID) + 2) sizeGrid();
        if (!on) return;
        // O'lchash (getBoundingClientRect/getComputedStyle) kadr ichida bajarilsa, saytning
        // o'z animatsiyalari tufayli majburiy layout bo'ladi (25–70 ms). Shuning uchun —
        // kadr chizilgandan keyingi bo'sh vaqtda, layout toza bo'lganida.
        if (t - measT > 450 && !measPending) { measT = t; measPending = true; idle(function () { measPending = false; measure(); }); }
        cx.clearRect(0, 0, W, H);
        var tt = t / 1000, sy = scrollY;
        wind = 10 * Math.sin(tt * 0.11) + 7 * Math.sin(tt * 0.043 + 1.3) + 5 * Math.max(0, Math.sin(tt * 0.31)) * Math.sin(tt * 1.7);

        // faol, ko'rinib turgan harflar
        var lnow = performance.now(), vis = [], grow = ++growN % 8 === 0;
        for (var gi = 0; gi < grid.length; gi++) grid[gi].length = 0;
        for (var i = 0; i < letters.length; i++) {
          var L = letters[i], y = L.base - sy;
          if (y < -40 || y > H + 40) continue;
          // gorizontal to'r: parcha va kursor faqat o'z ustunidagi harflar bilan solishtiriladi
          var g0 = Math.max(0, Math.floor(L.x / GRID)), g1 = Math.min(grid.length - 1, Math.floor((L.x + L.pf.n * GC) / GRID));
          for (var gg = g0; gg <= g1; gg++) grid[gg].push(L);
          if (L.cool > lnow) continue;
          vis.push(L);
          if (!grow) continue;
          // atrof-muhitdan sekin qalinlashish (doim qor yog'yapti)
          var pf = L.pf, gr = dt * 8 * 0.0028;   // ~5 daqiqada to'ladi
          for (var c = (Math.random() * 3) | 0; c < pf.n; c += 3) {
            if (isNaN(pf.tops[c])) continue;
            var lim = Math.min(L.maxH, pf.edge[c] * 0.55 + 0.6);
            if (L.h[c] < lim) { L.h[c] = Math.min(lim, L.h[c] + lim * gr * (0.5 + Math.random())); if (L.S) L.S.dirty = true; }
          }
        }
        cursorShed(sy, lnow);
        var lv = loaderFrame(dt);

        // parchalar
        for (var f = 0; f < flakes.length; f++) {
          var p = flakes[f], ly = LAYERS[p.l];
          p.py = p.y;
          p.y += p.vy * dt;
          p.a += p.va * dt;
          p.x += wind * ly.wind * dt;
          var x = p.x + Math.sin(p.a) * p.sw;
          if (ly.land) {
            var landed = false;
            var cell = grid[Math.floor(x / GRID)] || NOGRID;
            for (var v = 0; v < cell.length && !landed; v++) {
              var Lt = cell[v], col = Math.floor((x - Lt.x) / GC);
              if (Lt.cool > lnow) continue;
              if (col < 0 || col >= Lt.pf.n || isNaN(Lt.pf.tops[col])) continue;
              var surf = Lt.base - sy + Lt.pf.tops[col] - Lt.h[col];
              if (p.py < surf && p.y >= surf) { landLetter(Lt, col, p.r * 0.1); landed = true; }
            }
            if (lv) for (var w2 = 0; w2 < lv.length && !landed; w2++) {
              var Lw = lv[w2], c2 = Math.floor((x - Lw.x) / GC);
              if (c2 < 0 || c2 >= Lw.pf.n || isNaN(Lw.pf.tops[c2])) continue;
              var s2 = Lw.base + Lw.pf.tops[c2] - Lw.h[c2];
              if (p.py < s2 && p.y >= s2) { landLetter(Lw, c2, p.r * 0.4); landed = true; }
            }
            if (!landed) {
              var pc = Math.round(x / CELL), g = H - (pc >= 0 && pc < pile.length ? pile[pc] : 0);
              if (p.y + p.r * 0.5 >= g) { landPile(x, p.r * 0.6); landed = true; }
            }
            if (landed) { flakes[f] = mk(p.l, false); continue; }
          } else if (p.y > H + 20) { flakes[f] = mk(p.l, false); continue; }
          if (p.x < -80) p.x += W + 140; else if (p.x > W + 80) p.x -= W + 140;
          var sz = p.r * (p.l === 2 ? 4 : 3.2);
          cx.globalAlpha = p.o;
          cx.drawImage(ly.spr, x - sz / 2, p.y - sz / 2, sz, sz);
        }
        // silkinib tushgan qor
        for (var d = debris.length - 1; d >= 0; d--) {
          var q3 = debris[d];
          q3.vy += 320 * dt; q3.x += (q3.vx + wind * 0.6) * dt; q3.y += q3.vy * dt; q3.vx *= 0.98;
          var dc = Math.round(q3.x / CELL), dg = H - (dc >= 0 && dc < pile.length ? pile[dc] : 0);
          if (q3.y >= dg) { landPile(q3.x, q3.r * 0.6); debris.splice(d, 1); continue; }
          cx.globalAlpha = q3.o;
          var ds = q3.r * 3;
          cx.drawImage(SPR_FLAKE, q3.x - ds / 2, q3.y - ds / 2, ds, ds);
        }
        cx.globalAlpha = 1;

        // harflar ustidagi qor
        for (var a = 0; a < targets.length; a++) {
          var St = STORE.get(targets[a]);
          if (St && St.active && St.dirty && (St.urgent || growN % 6 === 3)) { St.urgent = false; paint(St); }
        }
        if (lv) for (var b2 = 0; b2 < lv.length; b2++) {
          if (lv[b2].alpha <= 0) continue;
          cx.globalAlpha = lv[b2].alpha; drawCap(cx, lv[b2], lv[b2].x, lv[b2].base);
        }
        cx.globalAlpha = 1;

        plowTick(t, dt);
        drawPile(t);
        drawParticles(dt);
        drawPlow(t);
        if (t - saveT > 2500) { saveT = t; save(); }
      }

      function toggle(v) {
        on = v;
        if (!v) {
          pile.fill(0); debris = []; spray = []; puffs = []; dust = []; salt = []; plow = null;
          for (var i = 0; i < letters.length; i++) letters[i].h.fill(0);
          for (var i2 = 0; i2 < targets.length; i2++) { var S0 = STORE.get(targets[i2]); if (S0) paint(S0); }
          cx.clearRect(0, 0, W, H); cv.style.display = 'none';
          try { sessionStorage.removeItem(PILE); } catch (e) {}
        } else {
          cv.style.display = ''; loadPile();
          for (var j = 0; j < targets.length; j++) { var S = STORE.get(targets[j]); if (S) { S.sig = ''; S.active = false; S.list = null; hideCanvas(S); } }
          rebuildActive();
        }
      }
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () {
        PCACHE = {}; MCACHE = {}; collectTargets();
        for (var i = 0; i < targets.length; i++) { var S = STORE.get(targets[i]); if (S) { S.sig = ''; S.active = false; S.list = null; hideCanvas(S); } }
        rebuildActive();
      });
      function degrade() {
        density *= 0.6;
        var keep = []; for (var i = 0; i < flakes.length; i++) if (Math.random() < 0.6 || flakes[i].l === 1) keep.push(flakes[i]);
        flakes = keep;
      }
      if (/[?&]wdebug/.test(location.search)) window.__wsnow = { letters: function () { return letters; }, pile: function () { return pile; }, plow: function () { return plow; }, maxPile: function () { return maxPile; } };
      return { degrade: degrade, frame: frame, resize: resize, save: function () { if (on) save(); }, toggle: toggle };
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
