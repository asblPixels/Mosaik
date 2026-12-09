/* Mosaïk — Accueil : état, initialisation, parcours en 3 étapes (disque, outil, réglages et lancement). */
/* ═══════════ État ═══════════ */
let info = {}, source = "", sourceLabel = "", sourceIsDevice = false, devices = [], tool = null, step = 1, lastHealth = null;

// Outils de l'accueil. `cat` : catégorie de la boîte à outils (mosaik_app/outils.py, GET /api/outils) :
// sauver, reparer, copier, formater, effacer, surveiller.
const TOOLS = [
  {k:"recup", cat:"sauver", icon:"puzzle", hero:true, name:"js.tool.recup.name", badge:"js.tool.recup.badge",
   desc:"js.tool.recup.desc", caps:["js.tool.recup.cap1","js.tool.recup.cap2","js.tool.recup.cap3","js.tool.recup.cap4"], tip:"js.tool.recup.tip"},
  {k:"undelete", cat:"sauver", icon:"trash", name:"js.tool.undelete.name",
   desc:"js.tool.undelete.desc", tip:"js.tool.undelete.tip"},
  {k:"deep", cat:"sauver", icon:"search", name:"js.tool.deep.name",
   desc:"js.tool.deep.desc", tip:"js.tool.deep.tip"},
  {k:"image", cat:"copier", icon:"copy", device:true, name:"js.tool.image.name",
   desc:"js.tool.image.desc", tip:"js.tool.image.tip"},
  {k:"parts", cat:"reparer", icon:"pie", name:"js.tool.parts.name",
   desc:"js.tool.parts.desc", tip:"js.tool.parts.tip"},
  {k:"health", cat:"surveiller", icon:"heart", device:true, name:"js.tool.health.name",
   desc:"js.tool.health.desc", tip:"js.tool.health.tip"},
];

// Boîte à outils : toutes les fonctions visibles d'un coup, par catégorie (aucun menu à ouvrir).
const CATS = [["sauver", "js.cat.sauver"], ["copier", "js.cat.copier"], ["reparer", "js.cat.reparer"],
  ["surveiller trier", "js.cat.surveiller"], ["effacer", "js.cat.effacer"]];
const proOpenTool = fn => fn();
const EXTRA = [
  {k:"x-artefacts", cat:"sauver", icon:"search", name:"js.x.artefacts.name", desc:"js.x.artefacts.desc", tip:"js.x.artefacts.tip", run:() => outilOpen("artefacts")},
  {k:"x-tri", cat:"trier", icon:"sort", name:"js.x.tri.name", desc:"js.x.tri.desc", tip:"js.x.tri.tip", run:() => go("turbo")},
  {k:"x-sanit", cat:"effacer", icon:"erase", name:"js.x.sanit.name", desc:"js.x.sanit.desc", tip:"js.x.sanit.tip", run:() => go("sanit")},
  {k:"x-dest", cat:"effacer", icon:"erase", name:"js.x.dest.name", desc:"js.x.dest.desc", tip:"js.x.dest.tip", run:() => proOpenTool(destOpen)},
  {k:"x-unlock", cat:"sauver", icon:"disk", name:"js.x.unlock.name", desc:"js.x.unlock.desc", tip:"js.x.unlock.tip", run:() => proOpenTool(() => outilOpen("dechiffrement"))},
  {k:"x-clone", cat:"copier", icon:"copy", name:"js.x.clone.name", desc:"js.x.clone.desc", tip:"js.x.clone.tip", run:() => proOpenTool(() => outilOpen("clonage"))},
  {k:"x-parts", cat:"reparer", icon:"pie", name:"js.x.parts.name", desc:"js.x.parts.desc", tip:"js.x.parts.tip", run:() => proOpenTool(() => outilOpen("partitions"))},
  {k:"x-tel", cat:"sauver", icon:"usb", name:"js.x.tel.name", desc:"js.x.tel.desc", tip:"js.x.tel.tip", run:() => proOpenTool(() => outilOpen("telephones"))},
  {k:"x-repair", cat:"reparer", icon:"file", name:"js.x.repair.name", desc:"js.x.repair.desc", tip:"js.x.repair.tip", run:() => proOpenTool(() => outilOpen("reparation"))},
  {k:"x-usn", cat:"sauver", icon:"file", name:"js.x.usn.name", desc:"js.x.usn.desc", tip:"js.x.usn.tip", run:() => proOpenTool(() => outilOpen("journal_usn"))},
  {k:"x-raid", cat:"sauver", icon:"disk", name:"js.x.raid.name", desc:"js.x.raid.desc", tip:"js.x.raid.tip", run:() => proOpenTool(raidOpen)},
  {k:"x-outils", cat:"surveiller", icon:"refresh", name:"js.x.outils.name", desc:"js.x.outils.desc", tip:"js.x.outils.tip", run:() => proOpenTool(() => outilOpen("outils"))},
  {k:"x-atelier", cat:"effacer", icon:"report", name:"js.x.atelier.name", desc:"js.x.atelier.desc", tip:"js.x.atelier.tip", run:() => proOpenTool(() => outilOpen("certificat_logo"))},
  {k:"x-report", cat:"surveiller", icon:"report", name:"js.x.report.name", desc:"js.x.report.desc", tip:"js.x.report.tip", run:() => go("report")},
];
const ICONS = {disk:"disk", usb:"usb", file:"file"};
function svg(n){ return `<svg class="ic"><use href="#i-${n}"/></svg>`; }

function toolCard(x, {selected = false, details = ""} = {}){
  const cls = "tool" + (x.hero ? " hero" : "") + (selected ? " sel" : "");
  return `<button type="button" class="${cls}" data-k="${esc(x.k)}" data-voice="${esc(x.name)}" data-cat="${esc(x.cat)}"${x.run ? "" : ` aria-pressed="${selected}"`} data-tip="${esc(t(x.tip))}"><span class="ti" aria-hidden="true">${svg(x.icon)}</span><span class="tool-copy"><b>${esc(t(x.name))}</b><span class="d">${esc(t(x.desc))}</span>${details}</span></button>`;
}

/* ═══════════ Initialisation ═══════════ */
async function init(){
  applyTheme(theme);
  info = await api("/api/info");
  const rb = $("rootBadge");
  if(WEB){ rb.textContent = t("js.root.web"); rb.className = "pill ok"; }
  else if(info.root){ rb.textContent = t("js.root.admin"); rb.className = "pill ok"; }
  else { rb.textContent = t("js.root.noadmin"); rb.className = "pill warn"; }
  rb.setAttribute("data-tip", WEB ? t("js.root.web.tip")
    : info.root ? t("js.root.admin.tip")
    : t("js.root.noadmin.tip"));
  $("out").value = info.out || ""; $("imgDest").value = (info.out || "") + (info.out ? (info.windows ? "\\" : "/") + "Images" : "");
  $("tDest").placeholder = t("js.tri.dest_default", {p: (info.out || "") + "/Tri"});
  if(info.tools && info.tools.ddrescue) show("ddrBadge", true);
  buildTypes();
  if(WEB) setupWeb();
  else{
    loadDevices();
  }
  renderTools(); setStep(2);
  hubInit();                           // Hub central (accueil)
  setTimeout(tCmd, 0);
  const st = await api("/api/status");
  if(st.running || st.phase !== "attente"){ show("navRun", true); if(st.running){ startPolling(); go("run"); } }
}

/* ═══════════ Étape 1 : disque ═══════════ */
let inventaireEnCours;
function inventaireDisques(){
  if(!inventaireEnCours){
    inventaireEnCours = api("/api/devices").finally(() => { inventaireEnCours = null; });
  }
  return inventaireEnCours;
}

async function loadDevices(liste){
  if(WEB) return;
  $("devs").innerHTML = '<div class="empty">' + t("js.devs.search") + '</div>';
  try{ devices = liste || await inventaireDisques(); }catch(e){ devices = []; }
  if(!devices.length){ $("devs").innerHTML = '<div class="empty">' + t("js.devs.none") + (info.root ? "" : " " + t("js.devs.noadmin")) + '</div>'; return; }
  $("devs").innerHTML = devices.map(d => {
    const isPart = d.type !== "disk";
    const ic = d.tran === "usb" || d.removable ? "usb" : "disk";
    const title = isPart ? (d.label || d.name) : (d.model || d.name);
    const sub = [d.path, human(d.size), d.fs, isPart ? t("js.dev.partition") : (d.tran||"").toUpperCase()].filter(Boolean).join(" · ");
    const warn = d.mount ? `<div class="w">⚠ ${esc(t("js.dev.inuse", {m: d.mount}))}${d.mount === "/" ? " " + esc(t("js.dev.system")) : ""}</div>` : "";
    const fsm = d.fs_message ? `<div class="fsmsg">${esc(d.fs_message)}</div>` : "";
    const tip = t(isPart ? "js.dev.tip_part" : "js.dev.tip_disk", {n: title, s: human(d.size), f: d.fs_message ? d.fs_message + ". " : ""}) + (d.mount ? " " + t("js.dev.tip_used") : "");
    return `<button class="dev ${isPart ? "part" : ""}" data-p="${esc(d.path)}" data-l="${esc(title)}" data-tip="${esc(tip)}"><span class="di">${svg(ic)}</span><span><b>${esc(title)}</b><small>${esc(sub)}</small>${fsm}${warn}</span></button>`;
  }).join("");
}
$("devs").onclick = e => {
  const el = e.target.closest(".dev"); if(!el) return;
  document.querySelectorAll("#devs .dev").forEach(x => x.classList.toggle("sel", x === el));
  $("imgPath").value = ""; setSource(el.dataset.p, el.dataset.l, true);
};
$("refresh").onclick = () => loadDevices();
$("imgPath").onchange = $("imgPath").onkeydown = e => {
  if(e.type === "keydown" && e.key !== "Enter") return;
  const v = $("imgPath").value.trim(); if(!v) return;
  document.querySelectorAll("#devs .dev").forEach(x => x.classList.remove("sel"));
  setSource(v, v.split(/[\\/]/).pop(), false);
};
function setSource(p, label, isDev){
  source = p; sourceLabel = label; sourceIsDevice = isDev;
  $("st1s").textContent = label + (isDev ? "" : " " + t("js.src.image"));
  $("st2").disabled = false; $("st1").classList.add("done");
  $("st3").disabled = !tool || !source;
  miniHealth();
  renderTools();
  if(tool && TOOLS.some(x => x.k === tool)){ prepareTool(); setStep(3); } else setStep(2);
}
async function miniHealth(){
  const el = $("healthMini"); el.style.display = "none"; lastHealth = null;
  if(WEB || !sourceIsDevice) return;
  const dev = source;
  let h; try{ h = await api("/api/health?dev=" + encodeURIComponent(dev)); }catch(e){ return; }
  if(source !== dev || !h || !h.available) return;
  lastHealth = h;
  if(h.verdict === "critique" || h.verdict === "surveiller"){ $("optClone").checked = true; }
  renderTools();
}

/* ═══════════ Étape 2 : outil ═══════════ */
function filtrerOutils(){
  const recherche = $("toolSearch").value.trim().toLocaleLowerCase();
  let visibles = 0;
  document.querySelectorAll("#tools .tool").forEach(carte => {
    carte.hidden = !carte.textContent.toLocaleLowerCase().includes(recherche);
    if(!carte.hidden) visibles++;
  });
  document.querySelectorAll("#tools .tools").forEach(groupe => {
    const vide = ![...groupe.children].some(carte => !carte.hidden);
    groupe.hidden = vide;
    groupe.previousElementSibling.hidden = vide;
  });
  $("toolEmpty").hidden = visibles > 0;
}

function renderTools(){
  $("p-home").prepend($("s2"));
  const avail = x => !WEB || x.k === "deep";
  const bad = lastHealth && (lastHealth.verdict === "critique" || lastHealth.verdict === "surveiller");
  const tiles = TOOLS.filter(avail).map(x => {
    let badge = x.badge ? t(x.badge) : "";
    if(bad && x.k === "image") badge = t("js.tool.image.badge_fragile");
    if(bad && x.k === "recup") badge = "";
    if(x.k === "health" && lastHealth) badge = lastHealth.title;
    const caps = x.caps ? `<span class="caps">${x.caps.map(c => `<i>${esc(t(c))}</i>`).join("")}</span>` : "";
    const b = badge ? `<span class="badge ${x.k === "health" && lastHealth ? ({bon:"ok",surveiller:"warn",critique:"bad"}[lastHealth.verdict] || "") : (bad && x.k === "image" ? "warn" : "brand")}">${esc(badge)}</span>` : "";
    return [x.cat, toolCard(x, {selected: tool === x.k, details: caps + b})];
  }).concat(WEB ? [] : EXTRA.map(x => [x.cat, toolCard(x)]));
  $("tools").innerHTML = CATS.map(([c, title]) => {
    const h = tiles.filter(x => c.split(" ").includes(x[0])).map(x => x[1]).join("");
    return h ? `<h3 class="tbx">${esc(t(title))}</h3><div class="tools">${h}</div>` : "";
  }).join("");
  const soon = [];
  if(WEB) soon.push(t("js.web.soon"));
  filtrerOutils();
  $("soonBox").innerHTML = soon.map(s => `<div class="soon">${svg("info")}<span>${esc(s)}</span></div>`).join("");
}
$("tools").onclick = e => {
  const b = e.target.closest(".tool"); if(!b) return;
  const x = EXTRA.find(e2 => e2.k === b.dataset.k);
  if(x){ x.run(); return; }
  tool = b.dataset.k;
  if(tool === "deep"){
    $("minsize").value = "0";
    document.querySelector('[data-preset="all"]').click();
  }
  renderTools(); prepareTool();
  $("st2s").textContent = t((TOOLS.find(e2 => e2.k === tool) || {}).name || "");
  if(source){ setStep(3); } else { $("s1title").textContent = t("js.s1.which"); setStep(1); }
};

/* ═══════════ Étape 3 : réglages et lancement ═══════════ */
const TOOLTXT = {
  recup:["js.tool.recup.name","js.go.recup.lead","js.go.recup.btn"],
  undelete:["js.tool.undelete.name","js.go.undelete.lead","js.go.recup.btn"],
  deep:["js.tool.deep.name","js.go.deep.lead","js.go.deep.btn"],
  image:["js.tool.image.name","","js.go.image.btn"], parts:["js.tool.parts.name","","js.go.parts.btn"], health:["js.tool.health.name","","js.go.health.btn"]};
function prepareTool(){
  ["recup","image","parts","health"].forEach(k => show("o-" + k, false));
  const rec = ["recup","undelete","deep"].includes(tool);
  show(rec ? "o-recup" : "o-" + tool, true);
  const T = TOOLTXT[tool];
  $("st2s").textContent = t(T[0]); $("st3").disabled = !source;
  $("goLbl").textContent = t(T[2]);
  show("go", tool !== "parts" && tool !== "health");
  if(rec){
    $("oRecupTitle").textContent = t(T[0]); $("oRecupLead").textContent = t(T[1]);
    $("optNames").checked = !WEB; $("optCarve").checked = tool !== "undelete";
    show("namesRow", !WEB); show("cloneRow", !WEB && sourceIsDevice); show("liveRow", !WEB); show("hashRow", !WEB); show("outBox", !WEB);
    syncTypes();
    $("namesHint").textContent = info.tsk ? t("js.names.tsk") : t("js.names.builtin");
  }
  if(tool === "image") $("imgSource").textContent = sourceLabel || source || "—";
  if(tool === "parts"){ $("pOut").innerHTML = ""; alertBox("pErr", ""); }
  if(tool === "health"){ $("hOut").innerHTML = ""; show("hRead", sourceIsDevice); if(!sourceIsDevice) $("hOut").innerHTML = '<div class="alert info show">' + t("js.health.needdisk") + '</div>'; else if(lastHealth) renderHealth(lastHealth); }
  if(tool === "image" && !sourceIsDevice) alertBox("err", t("js.image.hint"), "info");
  else alertBox("err", "");
  $("st3s").textContent = sourceLabel;
  checkGo();
  guideApres();                        // parcours « Que s'est-il passé ? » et chances de récupération (guidage.js)
}
function checkGo(){
  let ok = !!source;
  if(["recup","undelete","deep"].includes(tool)) ok = ok && ($("optNames").checked || $("optCarve").checked);
  $("go").disabled = !ok;
  $("goHint").textContent = !source ? t("js.hint.pick") : ok ? t("js.hint.source", {s: source}) : t("js.hint.method");
}
["optNames","optCarve"].forEach(id => $(id).addEventListener("change", () => { syncTypes(); checkGo(); }));
function syncTypes(){ show("typesWrap", $("optCarve").checked); show("liveRow", !WEB && $("optNames").checked); }
function setStep(n){
  $("p-home").classList.toggle("catalogue", n === 2);
  if(n === 3 && !tool) n = 2;
  step = n; show("s1", n === 1); show("s2", n === 2); show("s3", n === 3);
  ["st1","st2","st3"].forEach((id, i) => { $(id).classList.toggle("on", i + 1 === n); $(id).setAttribute("aria-selected", i + 1 === n); });
}
document.querySelector(".stepper").onclick = e => { const b = e.target.closest("button[data-s]"); if(b && !b.disabled) setStep(+b.dataset.s); };
$("back3").onclick = () => setStep(2);

/* types de fichiers (groupes) */
const PRESETS = {photos:["jpg","png","gif","bmp","tiff","raf","x3f","mrw","psd","mp4","imagex","graphisme","rawx"],
                 docs:["pdf","zip","ole","rtf","sqlite","sqlwal","pst","eml","mbox","docsx","mailsx","bases","dbf"],
                 media:["mp3","mpa","flac","ogg","aiff","amr","midi","mp4","mov","mts","mpg","riff","mkv","asf","flv","videox","audiox"], all:null};
function buildTypes(){
  const fam = info.families || {};
  let groups = info.groups && info.groups.length ? info.groups : [[t("js.types.formats"), Object.keys(fam)]];
  const known = new Set(groups.flatMap(g => g[1]));
  const rest = Object.keys(fam).filter(k => !known.has(k));
  if(rest.length) groups = groups.concat([[t("js.types.others"), rest]]);
  $("types").innerHTML = groups.map(([g, keys]) => `<div class="grp"><div class="gh">${esc(g)}<button class="link" data-g="${esc(g)}" data-tip="${esc(t("js.types.toggle.tip", {g}))}">${esc(t("js.types.toggle"))}</button></div>
    <div class="chips">${keys.filter(k => fam[k]).map(k => `<button class="chip on" data-k="${k}" aria-pressed="true" data-tip="${esc(t("js.types.chip.tip", {f: fam[k]}))}">${esc(fam[k])}</button>`).join("")}</div></div>`).join("");
}
$("types").onclick = e => {
  const c = e.target.closest(".chip"); if(c){ c.classList.toggle("on"); c.setAttribute("aria-pressed", c.classList.contains("on")); return; }
  const g = e.target.closest("button[data-g]"); if(!g) return;
  const chips = [...g.closest(".grp").querySelectorAll(".chip")], on = !chips.every(x => x.classList.contains("on"));
  chips.forEach(x => { x.classList.toggle("on", on); x.setAttribute("aria-pressed", on); });
};
document.querySelectorAll("[data-preset]").forEach(b => b.onclick = () => {
  const p = PRESETS[b.dataset.preset];
  document.querySelectorAll("#types .chip").forEach(c => { const on = !p || p.includes(c.dataset.k); c.classList.toggle("on", on); c.setAttribute("aria-pressed", on); });
});

/* lancement */
$("go").onclick = async () => {
  alertBox("err", "");
  try{
    if(["recup","undelete","deep"].includes(tool)){
      const types = [...document.querySelectorAll("#types .chip.on")].map(c => c.dataset.k);
      if($("optCarve").checked && !types.length) return alertBox("err", t("js.err.notype"));
      await api("/api/start", {source, types, out:$("out").value, clone:$("optClone").checked && sourceIsDevice, aligned:!$("deep").checked,
        cluster:+$("cluster").value||4096, max_gap:+$("gap").value||1024, min_size:+$("minsize").value||0,
        tsk:$("optNames").checked, carve:$("optCarve").checked, dedup:$("optDedup").checked, include_live:$("optLive").checked,
        hashdb:$("hashdb").value.trim(), ...guideOptions()});
    } else if(tool === "image"){
      const r = await api("/api/image/start", {source, dest:$("imgDest").value.trim(), compress:$("imgGz").checked, verify:$("imgVerify").checked});
      lastImage = r.image;
    } else if(tool === "parts" && G){
      await api("/api/partitions/scan", {source, deep:false});   // situation « partition disparue » : recherche rapide
    } else return;
    startRun(tool === "parts" ? "partitions" : tool === "image" ? "image" : "recup");
  }catch(e){ alertBox("err", errMsg(e, "js.err.unknown")); }
};

$("toolSearch").addEventListener("input", filtrerOutils);
