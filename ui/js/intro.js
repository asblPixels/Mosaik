/* Mosaïk — animation d'ouverture : des secteurs épars, d'abord abîmés, viennent se ranger en mosaïque.
   Une fois par session, ~2,4 s, un clic ou une touche la passe ; rien si « réduire les animations ». */
(function(){
  let vu = false;
  try{ vu = sessionStorage.getItem("mosaik-intro") === "1"; sessionStorage.setItem("mosaik-intro", "1"); }catch(e){}
  if(vu || !window.requestAnimationFrame || matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  document.body.insertAdjacentHTML("beforeend", '<canvas id="mosaikIntro" aria-hidden="true" style="position:fixed;inset:0;'
    + 'width:100vw;height:100vh;z-index:9999;cursor:pointer;transition:opacity .45s ease"></canvas>');
  const cv = document.getElementById("mosaikIntro"), ctx = cv.getContext("2d");
  if(!ctx) return cv.remove();

  const COLS = 18, ROWS = 9, VERTS = ["#26EFC5", "#1FD3AE", "#5FF5D6", "#17B896", "#9AF9E6"];
  const CASSES = ["#EF4444", "#F59E0B", "#6B7685", "#3A4350"];       // secteurs abîmés au départ
  const DUREE = 2400, VOL = 760, FONDU = 1950;
  const rnd = (a, b) => a + Math.random() * (b - a);
  const ease = x => 1 - Math.pow(1 - x, 3);
  let W, H, T, G, X0, Y0, tuiles = [], t0 = 0, fini = false;

  function taille(){
    const r = devicePixelRatio || 1;
    W = innerWidth; H = innerHeight; cv.width = W * r; cv.height = H * r; ctx.setTransform(r, 0, 0, r, 0, 0);
    T = Math.max(10, Math.min(24, Math.floor(Math.min(W * 0.62 / COLS, H * 0.4 / ROWS)))); G = Math.max(2, Math.round(T / 6));
    X0 = (W - (COLS * (T + G) - G)) / 2; Y0 = H * 0.44 - (ROWS * (T + G) - G) / 2;
  }
  taille();
  for(let y = 0; y < ROWS; y++) for(let x = 0; x < COLS; x++){
    const a = rnd(0, Math.PI * 2), d = rnd(0.35, 0.75) * Math.max(W, H);
    tuiles.push({x, y, sx: W / 2 + Math.cos(a) * d, sy: H / 2 + Math.sin(a) * d, rot: rnd(-2.5, 2.5),
                 de: CASSES[(Math.random() * CASSES.length) | 0], vers: VERTS[(Math.random() * VERTS.length) | 0],
                 retard: (x + y) * 22 + rnd(0, 120)});
  }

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
    const t = now - t0;
    const fond = ctx.createRadialGradient(W / 2, H * 0.44, 0, W / 2, H * 0.44, Math.max(W, H) * 0.7);
    fond.addColorStop(0, "#0E2A24"); fond.addColorStop(1, "#05090A");
    ctx.fillStyle = fond; ctx.fillRect(0, 0, W, H);
    const balayage = (t - 1250) / 600;                                // reflet qui parcourt la mosaïque rangée
    for(const u of tuiles){
      const k = ease(Math.min(1, Math.max(0, (t - u.retard) / VOL)));
      const px = X0 + u.x * (T + G), py = Y0 + u.y * (T + G);
      const cx = u.sx + (px - u.sx) * k + T / 2, cy = u.sy + (py - u.sy) * k + T / 2, s = 0.45 + 0.55 * k;
      ctx.save(); ctx.translate(cx, cy); ctx.rotate(u.rot * (1 - k)); ctx.scale(s, s);
      ctx.globalAlpha = 0.25 + 0.75 * Math.min(1, k * 1.6);
      let c = melange(u.de, u.vers, Math.min(1, Math.max(0, (k - 0.55) / 0.45)));
      const d = balayage * (COLS + ROWS) - (u.x + u.y);
      if(d > 0 && d < 3) c = melange(u.vers, "#FFFFFF", 0.55 * (1 - Math.abs(d - 1.5) / 1.5));
      ctx.fillStyle = c; arrondi(-T / 2, -T / 2, T, T, Math.max(2, T / 5)); ctx.fill(); ctx.restore();
    }
    const txt = Math.min(1, Math.max(0, (t - 1150) / 450));            // nom et sous-titre
    if(txt > 0){
      const yb = Y0 + ROWS * (T + G) + Math.max(28, T * 1.6);
      ctx.globalAlpha = txt; ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.font = "700 " + Math.round(T * 1.9) + "px -apple-system,'Segoe UI Variable Display','Segoe UI',system-ui,sans-serif";
      ctx.fillStyle = "#FFFFFF"; ctx.fillText("Mosaïk", W / 2, yb + (1 - txt) * 10);
      ctx.font = "500 " + Math.round(T * 0.75) + "px -apple-system,'Segoe UI',system-ui,sans-serif";
      ctx.fillStyle = "#26EFC5"; ctx.fillText("Pixel's ASBL", W / 2, yb + T * 2.5 + (1 - txt) * 10);
      ctx.globalAlpha = 1;
    }
    if(t >= FONDU && cv.style.opacity !== "0") cv.style.opacity = "0";
    if(t >= DUREE) return fin();
    requestAnimationFrame(image);
  }
  function fin(){
    if(fini) return; fini = true;
    cv.style.opacity = "0"; setTimeout(() => cv.remove(), 460);
    removeEventListener("keydown", fin); removeEventListener("resize", taille);
  }
  cv.addEventListener("click", fin); addEventListener("keydown", fin); addEventListener("resize", taille);
  requestAnimationFrame(image);
})();
