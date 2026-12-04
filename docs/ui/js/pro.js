/* Mosaïk — Pro (facultatif) : licence, outils Pro et mini-moniteur CPU / RAM / température.
   En version Basic, /api/pro/status n'existe pas : rien de tout cela ne s'affiche. */
let pro = null, proTimer = 0;

async function proInit(){
  if(WEB) return;
  try{ pro = await api("/api/pro/status"); }catch(e){ return; }
  const close = () => $("proModal").classList.remove("show");
  $("proBadge").addEventListener("click", () => { $("proModal").classList.add("show"); $("proClose").focus(); });
  $("proClose").addEventListener("click", close);
  document.addEventListener("keydown", e => { if(e.key === "Escape") close(); });
  $("proTrial").addEventListener("click", () => proAct("/api/pro/trial"));
  $("proActivate").addEventListener("click", () => proAct("/api/pro/activate", {key: $("proKey").value.trim()}));
  $("proRelease").addEventListener("click", () => proAct("/api/pro/deactivate"));
  proRender();
}

async function proAct(path, body){
  let r;
  try{ r = await api(path, body || {}); }catch(e){ r = e || {}; }
  if(r.state) Object.assign(pro, r);
  alertBox("proNote", r.notice || "", r.ok ? "ok" : "warn");
  proRender();
}

function proRender(){
  const tier = pro.tier, buy = (pro.checkout_url || {}).pro || "";
  const b = $("proBadge");
  b.textContent = pro.state === "essai" ? "Pro · essai " + pro.days_left + " j" : tier ? "Pro ✓" : "Pro";
  b.className = "pill " + (tier ? "ok" : pro.state === "aucun" ? "" : "warn");
  b.setAttribute("data-tip", (pro.message || "") + " Cliquez pour gérer Mosaïk Pro.");
  show(b, true);
  $("proMsg").textContent = pro.message || "";
  show("proTrial", pro.state === "aucun");
  show("proRelease", tier === "pro" || tier === "technicien");
  $("proBuy").href = /^https:\/\//.test(buy) ? buy : "#";
  show("proBuy", !tier && /^https:\/\//.test(buy));
  const ok = c => tier === "essai" || tier === "technicien" || (tier && tier === c.tier);
  api("/api/outils").then(o => {
    $("proTools").innerHTML = (o.pro || []).map(c => {
      const lk = !ok(c), st = lk ? ["", "Verrouillé"] : c.ready ? ["ok", "Disponible"] : ["warn", "Bientôt"];
      return `<li data-tip="${esc(c.tooltip || "")}"><span>${esc(c.name)}</span><span class="badge ${st[0]}">${st[1]}</span></li>`;
    }).join("");
  }).catch(() => {});
  clearInterval(proTimer); show("proMon", false);
  if(tier){ proWatch(); proTimer = setInterval(proWatch, 2000); }
}

// Le relevé pilote aussi la pause automatique en cas de surchauffe (côté Pro).
async function proWatch(){
  let s;
  try{ s = await api("/api/pro/surveillance"); }catch(e){ show("proMon", false); return; }
  const n = v => v == null ? "–" : Math.round(v), m = $("proMon");
  m.className = "promon " + (s.niveau || "ok");
  m.innerHTML = `CPU <b>${n(s.cpu)} %</b> · RAM <b>${n(s.ram)} %</b> · Proc. <b>${n(s.temp_cpu)} °C</b> · Disque <b>${n(s.temp_disque)} °C</b>`
    + (s.niveau && s.niveau !== "ok" && s.message ? `<div>${esc(s.message)}</div>` : "");
  m.setAttribute("data-tip", "Surveillance Mosaïk Pro : en cas de surchauffe, la lecture se met en pause puis reprend toute seule une fois refroidie.");
  show(m, true);
}

proInit();
