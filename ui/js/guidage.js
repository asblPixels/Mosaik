/* Mosaïk — Guidage : « Que s'est-il passé ? » (six situations qui règlent tout), « Chances de récupération »
   (diagnostic rapide, lecture seule, avant toute analyse longue) et aide « ? » de chaque écran. */
let G = null;                                  // situation choisie : {k, voir, reverse, diag}
const CH = {n: 0};                             // numéro du dernier diagnostic demandé (ignore les réponses périmées)

/* ═══════════ Les six situations ═══════════
   tool : outil de l'accueil utilisé ; names/carve/live/clone : méthodes ; types : null = tous les formats.
   retries/scrape : relectures et temps max sur les zones abîmées (disque fragile : on l'use le moins possible). */
const SC_PHOTOS = ["jpg","png","gif","bmp","tiff","raf","x3f","mrw","psd","mp4","mov","mts","mpg","riff","mkv"];
const SCEN = [
  {k:"supprimes", icon:"trash", name:"js.sc.supprimes.name", desc:"js.sc.supprimes.desc", tip:"js.sc.supprimes.tip", plan:"js.sc.supprimes.plan", hint:"js.sc.supprimes.hint",
   tool:"recup", names:true, carve:true, live:false, clone:false, types:null},
  {k:"formate", icon:"format", name:"js.sc.formate.name", desc:"js.sc.formate.desc", tip:"js.sc.formate.tip", plan:"js.sc.formate.plan", hint:"js.sc.formate.hint",
   tool:"recup", names:true, carve:true, live:false, clone:false, types:null},
  {k:"illisible", icon:"diskx", name:"js.sc.illisible.name", desc:"js.sc.illisible.desc", tip:"js.sc.illisible.tip", plan:"js.sc.illisible.plan", hint:"js.sc.illisible.hint",
   tool:"recup", names:true, carve:true, live:true, clone:false, types:null},
  {k:"partition", icon:"pie", name:"js.sc.partition.name", desc:"js.sc.partition.desc", tip:"js.sc.partition.tip", plan:"js.sc.partition.plan", hint:"js.sc.partition.hint",
   tool:"parts"},
  {k:"bruit", icon:"wave", name:"js.sc.bruit.name", desc:"js.sc.bruit.desc", tip:"js.sc.bruit.tip", plan:"js.sc.bruit.plan", hint:"js.sc.bruit.hint",
   tool:"recup", names:true, carve:true, live:true, clone:true, types:null, retries:1, scrape:300},
  {k:"carte", icon:"sd", name:"js.sc.carte.name", desc:"js.sc.carte.desc", tip:"js.sc.carte.tip", plan:"js.sc.carte.plan", hint:"js.sc.carte.hint",
   tool:"recup", names:true, carve:true, live:false, clone:false, types:SC_PHOTOS},
];
const scen = k => SCEN.find(s => s.k === k);

function guideCartes(){
  $("gCartes").innerHTML = SCEN.map((s, i) => `<button class="scard" data-k="${s.k}" data-cat="${s.tool === "parts" ? "reparer" : "sauver"}" style="--i:${i}" data-tip="${esc(t(s.tip))}">
    <span class="scard-ic">${svg(s.icon)}</span><b>${esc(t(s.name))}</b><span class="d">${esc(t(s.desc))}</span><span class="scard-go" aria-hidden="true">→</span></button>`).join("");
}
$("gCartes").onclick = e => { const b = e.target.closest(".scard"); if(b) guideChoisir(b.dataset.k); };
$("gAvance").onclick = () => go("expert");
$("gChanger").onclick = () => guideQuitter();

function guideChoisir(k){
  const s = scen(k); if(!s) return;
  G = {k, voir: false, reverse: false, diag: null};
  tool = s.tool; renderTools();
  feedbackOutil(TOOLTXT[tool][0]);
  show("gScen", false); show("homeHead", false); show("gBar", true);
  $("gBarTxt").textContent = t(s.name); $("gBarIc").innerHTML = svg(s.icon);
  $("st2s").textContent = t(s.name);
  $("s1title").textContent = t("js.sc.pick");
  $("gHint").textContent = t(s.hint); show("gHint", true);
  prepareTool();
  setStep(1);                                           // directement au choix du disque
  scrollTo(0, 0);
}
function guideQuitter(){
  G = null; tool = null; CH.n++;
  show("gScen", true); show("homeHead", true); show("gBar", false); show("gHint", false);
  show("chBox", false); show("gRecap", false); $("s3").classList.remove("simple");
  $("st2s").textContent = t("home.st2s"); $("s1title").textContent = t("home.s1title");
  renderTools(); setStep(2);
}

// Appelée à la fin de prepareTool() (accueil.js) : impose les réglages de la situation, puis le diagnostic.
function guideApres(){
  if(G){
    const s = scen(G.k);
    $("st2s").textContent = t(s.name);
    if(s.tool === "recup"){
      $("optNames").checked = s.names && !WEB; $("optCarve").checked = s.carve; $("optLive").checked = s.live;
      $("optClone").checked = s.clone && sourceIsDevice; $("deep").checked = false; $("optDedup").checked = true;
      document.querySelectorAll("#types .chip").forEach(c => { const on = !s.types || s.types.includes(c.dataset.k); c.classList.toggle("on", on); c.setAttribute("aria-pressed", on); });
      syncTypes();
    }
    if(s.tool === "parts"){ show("go", true); $("goLbl").textContent = t("expert.hParts"); }
    $("s3").classList.toggle("simple", !G.voir);
    checkGo();
  } else $("s3").classList.remove("simple");
  guideRecap();
  chancesLancer();
}

// Options transmises à /api/start en plus des cases (lecture inversée, ménagement d'un disque fragile).
function guideOptions(){
  if(!G) return {};
  const s = scen(G.k);
  return {reverse: !!G.reverse, retries: s.retries || 2, scrape: s.scrape || 600};
}

function guideRecap(){
  const box = $("gRecap");
  if(!G || !source){ show(box, false); return; }
  const s = scen(G.k), li = [t(s.plan)];
  if(s.tool === "recup"){
    if($("optClone").checked) li.push(t("js.sc.r.image"));
    if(G.reverse) li.push(t("js.sc.r.inverse"));
    li.push(t(s.types ? "js.sc.r.photos" : "js.sc.r.tous"));
    li.push(t("js.sc.r.sortie", {d: $("out").value || "—"}));
  }
  box.innerHTML = `<div class="row" style="justify-content:space-between"><h3>${esc(t("js.sc.r.titre"))}</h3>
    <button class="link" id="gVoir" data-tip="${esc(t("js.sc.r.voir.tip"))}">${esc(t(G.voir ? "js.sc.r.cacher" : "home.reglages_avances"))}</button></div>
    <ul class="gplan">${li.map(x => `<li>${esc(x)}</li>`).join("")}</ul>`;
  show(box, true);
}
$("gRecap").onclick = e => {
  if(!e.target.closest("#gVoir") || !G) return;
  G.voir = !G.voir; $("s3").classList.toggle("simple", !G.voir); guideRecap();
};

/* ═══════════ Chances de récupération ═══════════ */
const CH_N = {bonnes:"js.ch.n.bonnes", moyennes:"js.ch.n.moyennes", faibles:"js.ch.n.faibles"};
const CH_R = {supprimes:"js.ch.r.supprimes", formate:"js.ch.r.formate", illisible:"js.ch.r.illisible", partition:"js.ch.r.partition",
  bruit:"js.ch.r.bruit", carte:"js.ch.r.carte", trim:"js.ch.r.trim", trim_partition:"js.ch.r.trim_partition",
  structure_lisible:"js.ch.r.structure_lisible", fs_absent:"js.ch.r.fs_absent", debut_illisible:"js.ch.r.debut_illisible",
  zones_illisibles:"js.ch.r.zones_illisibles", sante_critique:"js.ch.r.sante_critique", sante_surveiller:"js.ch.r.sante_surveiller", lent:"js.ch.r.lent"};
const CH_C = {image:"js.ch.c.image", trim:"js.ch.c.trim", direct:"js.ch.c.direct"};
const CH_F = {
  sante: {bon:"js.ch.f.sante.bon", surveiller:"js.ch.f.sante.surveiller", critique:"js.ch.f.sante.critique", inconnu:"js.ch.f.sante.inconnu"},
  support: {ssd_trim:"js.ch.f.support.ssd_trim", ssd:"js.ch.f.support.ssd", hdd:"js.ch.f.support.hdd", inconnu:"js.ch.f.support.inconnu"},
  fs: {noms:"js.ch.f.fs.noms", reconnu:"js.ch.f.fs.reconnu", absent:"js.ch.f.fs.absent", erreur:"js.ch.f.fs.erreur", inconnu:"js.ch.f.fs.inconnu"},
  lecture: {ok:"js.ch.f.lecture.ok", lent:"js.ch.f.lecture.lent", illisible:"js.ch.f.lecture.illisible", inconnu:"js.ch.f.lecture.inconnu"}};
const CH_LV = {bon:"ok", noms:"ok", ok:"ok", hdd:"ok", reconnu:"ok", surveiller:"warn", lent:"warn", absent:"warn", ssd:"",
  critique:"bad", ssd_trim:"bad", illisible:"bad", erreur:"bad", inconnu:""};
const CH_CAS = {recup:"supprimes", undelete:"supprimes", deep:"formate"};

async function chancesLancer(){
  const box = $("chBox"), cas = G ? G.k : CH_CAS[tool];
  if(WEB || !source || !cas){ show(box, false); return; }
  const n = ++CH.n, src = source;
  box.className = "chances wait";
  box.innerHTML = `<div class="ch-meter"><i></i><i></i><i></i></div><div class="ch-txt"><small>${esc(t("js.ch.titre"))}</small>
    <b>${esc(t("js.ch.attente"))}</b><p>${esc(t("js.ch.attente2"))}</p></div>`;
  show(box, true); $("go").disabled = true;
  let r = null, err = null;
  try{ r = await api("/api/chances?src=" + encodeURIComponent(src) + "&cas=" + encodeURIComponent(cas)); }
  catch(e){ err = e; }
  if(n !== CH.n || source !== src) return;                         // une autre demande a pris le relais
  checkGo();
  if(!r){ box.className = "chances"; box.innerHTML = `<div class="ch-txt"><small>${esc(t("js.ch.titre"))}</small><p>${esc(t("js.ch.echec", {e: errMsg(err)}))}</p></div>`; return; }
  if(G) G.diag = r;
  if(r.image && sourceIsDevice && ["recup","undelete","deep"].includes(tool)) $("optClone").checked = true;
  if(G) G.reverse = !!r.inverse;
  guideRecap();
  const fact = (r.image_source ? `<span class="badge info">${esc(t("js.ch.f.image"))}</span>` : "") + (r.facteurs || []).map(([k, v]) => {
    if(r.image_source && (k === "sante" || k === "support")) return "";     // fichier image : ni S.M.A.R.T. ni TRIM
    const key = (CH_F[k] || {})[v]; if(!key) return "";
    const txt = k === "fs" && r.fs_nom && (v === "noms" || v === "reconnu") ? t(key) + " : " + r.fs_nom : t(key);
    return `<span class="badge ${CH_LV[v] || ""}">${esc(txt)}</span>`;
  }).join("");
  box.className = "chances " + r.niveau;
  box.innerHTML = `<div class="ch-meter" role="img" aria-label="${esc(t(CH_N[r.niveau]))}"><i></i><i></i><i></i></div>
    <div class="ch-txt"><small>${esc(t("js.ch.titre"))}</small><b>${esc(t(CH_N[r.niveau]))}</b>
    <p>${esc(t(CH_R[r.raison] || "js.ch.r.supprimes"))}</p><p class="ch-conseil">${esc(t(CH_C[r.conseil]))}</p>
    <div class="ch-fact">${fact}${(r.incomplet || []).length ? `<span class="badge">${esc(t("js.ch.incomplet"))}</span>` : ""}</div></div>`;
}

/* ═══════════ Aide « ? » de chaque écran ═══════════ */
const AIDE = {
  home: ["js.aide.home.t", "js.aide.home.x", "js.aide.home.s"],
  expert: ["js.aide.expert.t", "js.aide.expert.x", "js.aide.expert.s"],
  run: ["js.aide.run.t", "js.aide.run.x", "js.aide.run.s"],
  turbo: ["js.aide.turbo.t", "js.aide.turbo.x", "js.aide.turbo.s"],
  sanit: ["js.aide.sanit.t", "js.aide.sanit.x", "js.aide.sanit.s"],
  report: ["js.aide.report.t", "js.aide.report.x", "js.aide.report.s"],
  histo: ["js.aide.histo.t", "js.aide.histo.x", "js.aide.histo.s"],
  about: ["js.aide.about.t", "js.aide.about.x", "js.aide.about.s"]};
function aideOuvrir(){
  const p = PAGES.find(x => !$("p-" + x).hidden) || "home", a = AIDE[p] || AIDE.home;
  $("aideTitre").textContent = t(a[0]); $("aideTexte").textContent = t(a[1]); $("aideSur").textContent = t(a[2]);
  $("aideSur").classList.toggle("warn", p === "sanit");                // le seul écran qui écrit
  show("aidePanel", true); $("aideBtn").setAttribute("aria-expanded", "true"); Tip.hide();
}
function aideFermer(){ show("aidePanel", false); $("aideBtn").setAttribute("aria-expanded", "false"); }
$("aideBtn").onclick = () => $("aidePanel").hidden ? aideOuvrir() : aideFermer();
$("aideFermer").onclick = aideFermer;
document.addEventListener("keydown", e => { if(e.key === "Escape" && !$("aidePanel").hidden) aideFermer(); });
document.addEventListener("mousedown", e => { if(!$("aidePanel").hidden && !e.target.closest("#aidePanel, #aideBtn")) aideFermer(); });
$("nav").addEventListener("click", aideFermer);

guideCartes();
