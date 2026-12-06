/* Mosaïk — animation d'ouverture : des secteurs épars, d'abord abîmés, viennent se ranger en mosaïque.
   Du 1er décembre au 6 janvier, la mosaïque forme un sapin sous la neige.
   Une fois par session, ~4,5 s, un clic ou une touche la passe ; rien si « réduire les animations ». */
(function(){
  let vu = false;
  try{ vu = sessionStorage.getItem("mosaik-intro") === "1"; sessionStorage.setItem("mosaik-intro", "1"); }catch(e){}
  if(vu || !window.requestAnimationFrame || matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  const d = new Date(), h = location.hash;
  const NOEL = h === "#noel" || (h !== "#classique" && (d.getMonth() === 11 || (d.getMonth() === 0 && d.getDate() <= 6)));

  document.body.insertAdjacentHTML("beforeend", '<canvas id="mosaikIntro" aria-hidden="true" style="position:fixed;inset:0;'
    + 'width:100vw;height:100vh;z-index:9999;cursor:pointer;transition:opacity .6s ease"></canvas>');
  const cv = document.getElementById("mosaikIntro"), ctx = cv.getContext("2d");
  if(!ctx) return cv.remove();

  const CASSES = ["#EF4444", "#F59E0B", "#6B7685", "#3A4350"];       // secteurs abîmés au départ
  const VERTS = ["#26EFC5", "#1FD3AE", "#5FF5D6", "#17B896", "#9AF9E6"];
  const SAPIN = ["#1E9E5A", "#16804A", "#2BBF6E", "#0F6B3A", "#26EFC5"], BOULES = ["#E11D48", "#F5C542", "#F8FAFC"];
  const DUREE = 4600, FONDU = 3950, VOL = 1200, TITRE = 2100, REFLET = 2300;
  const rnd = (a, b) => a + Math.random() * (b - a);
  const ease = x => 1 - Math.pow(1 - x, 4);
  const FONT = "-apple-system,'Segoe UI Variable Display','Segoe UI',system-ui,sans-serif";

  // Forme : rectangle de secteurs, ou sapin (rangées qui s'élargissent + tronc) à Noël.
  const cases = [];
  let COLS, ROWS;
  if(NOEL){
    const larg = [1, 3, 3, 5, 5, 7, 7, 9, 9, 11, 13, 15, 17];
    COLS = 17; ROWS = larg.length + 2;
    larg.forEach((n, y) => { for(let i = 0; i < n; i++) cases.push({x: (COLS - n) / 2 + i, y, k: y === 0 ? "etoile" : "sapin"}); });
    for(let y = larg.length; y < ROWS; y++) for(let i = 0; i < 3; i++) cases.push({x: 7 + i, y, k: "tronc"});
  } else {
    COLS = 18; ROWS = 9;
    for(let y = 0; y < ROWS; y++) for(let x = 0; x < COLS; x++) cases.push({x, y, k: "mosaique"});
  }

  let W, H, T, G, X0, Y0, YT, tuiles = [], flocons = [], t0 = 0, fini = false;
  function taille(){
    const r = devicePixelRatio || 1;
    W = innerWidth; H = innerHeight; cv.width = W * r; cv.height = H * r; ctx.setTransform(r, 0, 0, r, 0, 0);
    T = Math.max(9, Math.min(26, Math.floor(Math.min(W * 0.5 / COLS, H * 0.42 / ROWS))));
    G = Math.max(2, Math.round(T / 6));
    const gw = COLS * (T + G) - G, gh = ROWS * (T + G) - G, texte = T * 1.6 + T * 2.2 + T * 1.6 + T * 1.8;
    X0 = (W - gw) / 2; Y0 = (H - (gh + texte)) / 2;              // bloc mosaïque + titre centré au pixel près
    YT = Y0 + gh + T * 1.6;
  }
  taille();
  const couleur = k => k === "etoile" ? "#F5C542" : k === "tronc" ? "#8B5A2B"
    : k === "sapin" ? (Math.random() < 0.16 ? BOULES[(Math.random() * 3) | 0] : SAPIN[(Math.random() * SAPIN.length) | 0])
    : VERTS[(Math.random() * VERTS.length) | 0];
  for(const c of cases){
    const a = rnd(0, Math.PI * 2), dist = rnd(0.45, 0.85) * Math.max(W, H);
    tuiles.push(Object.assign({}, c, {sx: W / 2 + Math.cos(a) * dist, sy: H / 2 + Math.sin(a) * dist, rot: rnd(-3, 3),
      de: CASSES[(Math.random() * CASSES.length) | 0], vers: couleur(c.k), p: rnd(0, 6),
      retard: (NOEL ? (ROWS - c.y) * 70 : (c.x + c.y) * 34) + rnd(0, 220)}));
  }
  if(NOEL) for(let i = 0; i < 140; i++) flocons.push({x: rnd(0, 1), y: rnd(-1, 1), r: rnd(0.8, 2.6), v: rnd(0.03, 0.09), p: rnd(0, 6)});

  function melange(c1, c2, k){
    const p = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16)), a = p(c1), b = p(c2);
    return "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * k)).join(",") + ")";
  }
  function arrondi(x, y, w, h, r){
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }
  function image(now){
    if(fini) return;
    if(!t0) t0 = now;
    const t = now - t0, cy0 = Y0 + ROWS * (T + G) / 2;
    const fond = ctx.createRadialGradient(W / 2, cy0, 0, W / 2, cy0, Math.max(W, H) * 0.75);
    fond.addColorStop(0, NOEL ? "#0F2A3A" : "#0E2A24"); fond.addColorStop(1, NOEL ? "#03070D" : "#05090A");
    ctx.fillStyle = fond; ctx.fillRect(0, 0, W, H);
    for(const f of flocons){                                          // neige qui tombe en se balançant
      const y = ((f.y + t * f.v / 1000) % 1.1 + 1.1) % 1.1 - 0.05;
      ctx.globalAlpha = 0.35 + f.r / 5; ctx.fillStyle = "#FFFFFF"; ctx.beginPath();
      ctx.arc((f.x + Math.sin(t / 900 + f.p) * 0.01) * W, y * H, f.r, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalAlpha = 1;
    const balayage = (t - REFLET) / 800;
    for(const u of tuiles){
      const k = ease(Math.min(1, Math.max(0, (t - u.retard) / VOL)));
      const px = X0 + u.x * (T + G), py = Y0 + u.y * (T + G);
      const cx = u.sx + (px - u.sx) * k + T / 2, cy = u.sy + (py - u.sy) * k + T / 2, s = 0.4 + 0.6 * k;
      ctx.save(); ctx.translate(cx, cy); ctx.rotate(u.rot * (1 - k)); ctx.scale(s, s);
      ctx.globalAlpha = 0.2 + 0.8 * Math.min(1, k * 1.5);
      let c = melange(u.de, u.vers, Math.min(1, Math.max(0, (k - 0.5) / 0.5)));
      const dd = balayage * (COLS + ROWS) - (u.x + u.y);
      if(dd > 0 && dd < 3) c = melange(u.vers, "#FFFFFF", 0.5 * (1 - Math.abs(dd - 1.5) / 1.5));
      else if(NOEL && k > 0.95 && BOULES.indexOf(u.vers) >= 0){          // guirlande : les boules scintillent
        const s2 = 0.5 + 0.5 * Math.sin(t / 170 + u.p * 3);
        c = melange(u.vers, "#FFFFFF", 0.4 * s2); ctx.shadowColor = u.vers; ctx.shadowBlur = T * 0.9 * s2;
      }
      if(u.k === "etoile" && k > 0.95){ ctx.shadowColor = "#F5C542"; ctx.shadowBlur = T * (1.2 + 0.6 * Math.sin(t / 180)); }
      ctx.fillStyle = c; arrondi(-T / 2, -T / 2, T, T, Math.max(2, T / 4)); ctx.fill(); ctx.restore();
      if(u.k === "etoile" && k > 0.95){                                 // rayons de l'étoile
        ctx.save(); ctx.translate(px + T / 2, py + T / 2); ctx.rotate(t / 2600);
        ctx.strokeStyle = "rgba(245,197,66,.55)"; ctx.lineWidth = 1.2;
        for(let i = 0; i < 8; i++){ const l = T * (i % 2 ? 1.1 : 1.9) * (0.85 + 0.15 * Math.sin(t / 220 + i));
          ctx.beginPath(); ctx.moveTo(0, -T * 0.7); ctx.lineTo(0, -T * 0.7 - l); ctx.stroke(); ctx.rotate(Math.PI / 4); }
        ctx.restore();
      }
    }
    // Ce que fait Mosaïk, en direct : secteurs vérifiés puis fichiers retrouvés
    const prog = Math.min(1, t / (TITRE + 300)), n = Math.round(ease(prog) * 1284);
    ctx.globalAlpha = 0.6 * Math.min(1, t / 400) * (t > FONDU - 300 ? Math.max(0, (FONDU - t) / 300) : 1);
    ctx.textAlign = "center"; ctx.textBaseline = "bottom"; ctx.fillStyle = "#9FB3C8";
    ctx.font = "500 " + Math.max(11, Math.round(T * 0.6)) + "px " + FONT;
    ctx.fillText(prog < 1 ? "Remise en ordre des secteurs… " + Math.round(prog * 100) + " %" : n.toLocaleString("fr-BE") + " fichiers retrouvés",
                 W / 2, H - Math.max(24, T * 1.6));
    ctx.globalAlpha = 1;
    const txt = Math.min(1, Math.max(0, (t - TITRE) / 600));          // nom et sous-titre, centrés sous la mosaïque
    if(txt > 0){
      ctx.globalAlpha = txt; ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.font = "700 " + Math.round(T * 2.2) + "px " + FONT; ctx.fillStyle = "#FFFFFF";
      ctx.fillText("Mosaïk", W / 2, YT + (1 - txt) * 12);
      ctx.font = "500 " + Math.round(T * 0.8) + "px " + FONT; ctx.fillStyle = NOEL ? "#F5C542" : "#26EFC5";
      ctx.shadowBlur = 0;
      const lg = T * 6 * txt;                                         // filet doré
      ctx.fillRect(W / 2 - lg / 2, YT + T * 2.55, lg, 1);
      ctx.fillText(NOEL ? "Joyeuses fêtes · Pixel's ASBL" : "Pixel's ASBL", W / 2, YT + T * 2.85 + (1 - txt) * 12);
      ctx.font = "400 " + Math.round(T * 0.62) + "px " + FONT; ctx.fillStyle = "rgba(255,255,255,.62)";
      ctx.fillText("Récupération de données · Réparation · Effacement certifié", W / 2, YT + T * 4.1 + (1 - txt) * 12);
      ctx.globalAlpha = 1;
    }
    if(t >= FONDU && cv.style.opacity !== "0") cv.style.opacity = "0";
    if(t >= DUREE) return fin();
    requestAnimationFrame(image);
  }
  function fin(){
    if(fini) return; fini = true;
    cv.style.opacity = "0"; setTimeout(() => cv.remove(), 620);
    removeEventListener("keydown", fin); removeEventListener("resize", taille);
  }
  // Petit générique de fêtes : clochettes synthétisées (aucun fichier son), volume discret
  function carillon(){
    try{
      const A = window.AudioContext || window.webkitAudioContext; if(!A) return;
      const ac = new A(), out = ac.createGain(); out.gain.value = 0.16; out.connect(ac.destination);
      const cloche = (f, at, dur) => [1, 2.76, 5.4].forEach((m, i) => {
        const o = ac.createOscillator(), g = ac.createGain(), t1 = ac.currentTime + at;
        o.type = "sine"; o.frequency.value = f * m;
        g.gain.setValueAtTime(0.0001, t1); g.gain.exponentialRampToValueAtTime([0.6, 0.22, 0.08][i], t1 + 0.01);
        g.gain.exponentialRampToValueAtTime(0.0001, t1 + dur / (i + 1));
        o.connect(g); g.connect(out); o.start(t1); o.stop(t1 + dur + 0.1);
      });
      [[784, 0], [988, 0.18], [1175, 0.36], [1568, 0.54], [1319, 0.9], [1568, 1.08], [2093, 1.5]]
        .forEach(([f, at]) => cloche(f, at, at >= 1.5 ? 2.4 : 1.1));
      for(let i = 0; i < 10; i++) cloche(2600 + Math.random() * 1800, 1.7 + i * 0.07, 0.35);   // scintillement
      if(ac.state === "suspended"){                                     // son bloqué : il part au premier clic ou touche
        ac.resume().catch(() => {});
        const go = () => { ac.resume().catch(() => {}); removeEventListener("pointerdown", go); removeEventListener("keydown", go); };
        addEventListener("pointerdown", go); addEventListener("keydown", go);
      }
      setTimeout(() => ac.close().catch(() => {}), 9000);
    }catch(e){}
  }
  // Son joué par Windows (fiable dans l'application) ; sinon carillon du navigateur
  function son(){
    const t = (document.querySelector('meta[name="mosaik-token"]') || {}).content;
    if(!t) return carillon();
    fetch("/api/son/carillon", {method: "POST", headers: {"X-Mosaik-Token": t, "Content-Type": "application/json"}, body: "{}"})
      .then(r => r.json()).then(j => { if(!j.natif) carillon(); }).catch(carillon);
  }
  if(NOEL) son();
  cv.addEventListener("click", fin); addEventListener("keydown", fin); addEventListener("resize", taille);
  requestAnimationFrame(image);
})();
