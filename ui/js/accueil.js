/* Mosaïk — Accueil : état, initialisation, parcours en 3 étapes (disque, outil, réglages et lancement). */
/* ═══════════ État ═══════════ */
let info = {}, source = "", sourceLabel = "", sourceIsDevice = false, devices = [], tool = null, step = 1, lastHealth = null;

// Outils de l'accueil. `cat` : catégorie de la boîte à outils (mosaik_app/outils.py, GET /api/outils) :
// sauver, reparer, copier, formater, effacer, surveiller.
const TOOLS = [
  {k:"recup", cat:"sauver", icon:"puzzle", hero:true, name:"Récupérer mes fichiers", badge:"Recommandé",
   desc:"Tout en un : les fichiers supprimés avec leur nom, puis une recherche profonde sur tout le disque qui retrouve aussi les fichiers après un formatage et recolle ceux qui sont fragmentés.",
   caps:["Noms et dossiers d'origine","Plus de 40 formats","Fichiers fragmentés recollés","Doublons écartés"],
   tip:"Le choix le plus complet : combine la récupération par le système de fichiers et la recherche par signature. Idéal si vous ne savez pas quoi choisir."},
  {k:"undelete", cat:"sauver", icon:"trash", name:"Fichiers supprimés", desc:"Corbeille vidée, fichier effacé par erreur : retrouvés avec leur nom, leur dossier et leur date. Rapide.",
   tip:"Lit directement le système de fichiers (NTFS, FAT, exFAT ; autres avec The Sleuth Kit). Quelques minutes. Ne marche pas après un formatage complet : utilisez alors la recherche profonde."},
  {k:"deep", cat:"sauver", icon:"search", name:"Recherche profonde", desc:"Disque formaté, partition perdue, carte illisible : chaque secteur est examiné, les fichiers sont retrouvés par leur signature.",
   tip:"Parcourt tout le disque (carving) : photos dont RAW, vidéos, musique, Office, PDF, archives, mails Outlook… Long sur un gros disque, mais retrouve ce que les autres méthodes ne voient plus."},
  {k:"image", cat:"copier", icon:"copy", name:"Image disque", desc:"Disque qui faiblit : copie secteur par secteur, zones saines d'abord, reprise après coupure, empreintes et vérification.",
   tip:"Comme ddrescue / Clonezilla : lit le disque une seule fois, sans s'acharner sur les zones abîmées. Vous récupérez ensuite depuis l'image, le disque malade n'est plus sollicité. Il faut autant de place que la taille du disque.", device:true},
  {k:"parts", cat:"reparer", icon:"pie", name:"Partitions", desc:"Disque « non formaté » ou vide : analyse de la table MBR / GPT, recherche des partitions perdues, réparation sûre.",
   tip:"Comme TestDisk : contrôle la table de partitions et retrouve les partitions perdues. La réparation n'est jamais écrite sur le disque : sur une copie (image) ou exportée en fichiers."},
  {k:"health", cat:"surveiller", icon:"heart", name:"Santé du disque", desc:"Le disque va-t-il bien ? Lecture SMART expliquée simplement, avec un conseil clair.",
   tip:"Lit les compteurs internes du disque (secteurs réalloués, en attente, usure SSD, température…) et vous dit s'il faut faire une image avant tout. Rien n'est écrit.", device:true},
];

// Boîte à outils : toutes les fonctions visibles d'un coup, par catégorie (aucun menu à ouvrir).
const CATS = [["sauver copier reparer", "Sauver, copier, réparer"], ["effacer", "Effacer et détruire"],
  ["surveiller trier", "Surveiller, trier, rendre compte"]];
const proOpenTool = fn => fn();
const EXTRA = [
  {k:"x-tri", cat:"trier", icon:"sort", name:"Organiser & rechercher", desc:"Des milliers de fichiers récupérés triés par vrai type, doublons isolés, recherche instantanée.", tip:"Ouvre l'outil de tri.", run:() => go("turbo")},
  {k:"x-sanit", cat:"effacer", icon:"erase", name:"Effacement sécurisé", desc:"Avant de donner ou recycler un disque : effacement total, vérifié, avec certificat.", tip:"Irréversible : confirmation forte demandée.", run:() => go("sanit")},
  {k:"x-dest", cat:"effacer", icon:"erase", name:"Destruction certifiée", desc:"Purge, destruction physique déclarée et certificat PDF numéroté (NIST SP 800-88).", tip:"Outil avancé.", run:() => proOpenTool(destOpen)},
  {k:"x-unlock", cat:"sauver", icon:"disk", name:"Déverrouiller un disque chiffré", desc:"BitLocker, LUKS, VeraCrypt avec la clé connue ; recherche des clés de récupération.", tip:"Jamais de force brute.", run:() => proOpenTool(() => outilOpen("dechiffrement"))},
  {k:"x-clone", cat:"copier", icon:"copy", name:"Cloner un disque", desc:"Copie un disque sur un autre, secteur par secteur, zones saines d'abord.", tip:"Le disque de destination est entièrement remplacé : confirmation forte demandée.", run:() => proOpenTool(() => outilOpen("clonage"))},
  {k:"x-parts", cat:"copier", icon:"pie", name:"Découper, recoller, formater", desc:"Découpe une image en morceaux (clé FAT32), la recolle avec vérification, formate un volume en NTFS, exFAT ou FAT32.", tip:"Outil avancé.", run:() => proOpenTool(() => outilOpen("partitions"))},
  {k:"x-tel", cat:"sauver", icon:"usb", name:"Copier depuis un téléphone", desc:"Android (MTP) et iPhone/iPad : copie les photos, vidéos et documents que l'appareil expose. Pas les fichiers supprimés.", tip:"Lecture seule sur l'appareil ; copie reprenable avec empreintes SHA-256 et rapport.", run:() => proOpenTool(() => outilOpen("telephones"))},
  {k:"x-raid", cat:"sauver", icon:"disk", name:"RAID et NAS", desc:"RAID 0, 1, 5 et JBOD reconstruits en lecture seule, même avec un disque manquant ; Synology, QNAP, mdadm, LVM.", tip:"Outil avancé.", run:() => proOpenTool(() => outilOpen("raid_nas"))},
  {k:"x-outils", cat:"surveiller", icon:"refresh", name:"Gestionnaire d'outils", desc:"Outils externes détectés, téléchargés depuis les sites officiels et vérifiés avant installation.", tip:"Outil avancé.", run:() => proOpenTool(() => outilOpen("outils"))},
  {k:"x-atelier", cat:"effacer", icon:"report", name:"Mon atelier (logo des certificats)", desc:"Nom, adresse, TVA, signataire et logo imprimés sur vos certificats de destruction.", tip:"Outil avancé.", run:() => proOpenTool(() => outilOpen("certificat_logo"))},
  {k:"x-report", cat:"surveiller", icon:"report", name:"Rapport client", desc:"Une page claire à imprimer ou en PDF : santé du disque, image et fichiers récupérés.", tip:"Ouvre le rapport client.", run:() => go("report")},
];
const ICONS = {disk:"disk", usb:"usb", file:"file"};
function svg(n){ return `<svg class="ic"><use href="#i-${n}"/></svg>`; }

/* ═══════════ Initialisation ═══════════ */
async function init(){
  applyTheme(theme);
  info = await api("/api/info");
  const rb = $("rootBadge");
  if(WEB){ rb.textContent = "En ligne · rien n'est envoyé"; rb.className = "pill ok"; }
  else if(info.root){ rb.textContent = "Administrateur ✓"; rb.className = "pill ok"; }
  else { rb.textContent = "Sans droits admin : images seulement"; rb.className = "pill warn"; }
  rb.setAttribute("data-tip", WEB ? "Version en ligne : l'image disque est lue dans votre navigateur, rien n'est envoyé sur internet."
    : info.root ? "Mosaïk a les droits nécessaires pour lire les disques (toujours en lecture seule)."
    : "Sans droits administrateur, Mosaïk ne peut analyser que des images disque. Relancez-le pour lire un disque.");
  $("out").value = info.out || ""; $("imgDest").value = (info.out || "") + (info.out ? (info.windows ? "\\" : "/") + "Images" : "");
  $("tDest").placeholder = "Dossier de destination — par défaut : " + (info.out || "") + "/Tri";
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
async function loadDevices(){
  if(WEB) return;
  $("devs").innerHTML = '<div class="empty">Recherche des disques…</div>';
  try{ devices = await api("/api/devices"); }catch(e){ devices = []; }
  if(!devices.length){ $("devs").innerHTML = '<div class="empty">Aucun disque détecté.' + (info.root ? "" : " Sans droits administrateur, indiquez une image disque ci-dessous.") + '</div>'; return; }
  $("devs").innerHTML = devices.map(d => {
    const isPart = d.type !== "disk";
    const ic = d.tran === "usb" || d.removable ? "usb" : "disk";
    const title = isPart ? (d.label || d.name) : (d.model || d.name);
    const sub = [d.path, human(d.size), d.fs, isPart ? "partition" : (d.tran||"").toUpperCase()].filter(Boolean).join(" · ");
    const warn = d.mount ? `<div class="w">⚠ En cours d'utilisation (${esc(d.mount)})${d.mount === "/" ? " — c'est le système !" : ""}</div>` : "";
    const fsm = d.fs_message ? `<div class="fsmsg">${esc(d.fs_message)}</div>` : "";
    const tip = (isPart ? "Partition " : "Disque entier ") + title + " (" + human(d.size) + "). " + (d.fs_message ? d.fs_message + ". " : "") + (isPart ? "Choisissez plutôt le disque entier si la partition a été supprimée ou reformatée." : "Analyse tout le disque, y compris les partitions supprimées.") + (d.mount ? " Attention : il est utilisé, évitez d'y écrire pendant la récupération." : "");
    return `<button class="dev ${isPart ? "part" : ""}" data-p="${esc(d.path)}" data-l="${esc(title)}" data-tip="${esc(tip)}"><span class="di">${svg(ic)}</span><span><b>${esc(title)}</b><small>${esc(sub)}</small>${fsm}${warn}</span></button>`;
  }).join("");
}
$("devs").onclick = e => {
  const el = e.target.closest(".dev"); if(!el) return;
  document.querySelectorAll("#devs .dev").forEach(x => x.classList.toggle("sel", x === el));
  $("imgPath").value = ""; setSource(el.dataset.p, el.dataset.l, true);
};
$("refresh").onclick = loadDevices;
$("imgPath").onchange = $("imgPath").onkeydown = e => {
  if(e.type === "keydown" && e.key !== "Enter") return;
  const v = $("imgPath").value.trim(); if(!v) return;
  document.querySelectorAll("#devs .dev").forEach(x => x.classList.remove("sel"));
  setSource(v, v.split(/[\\/]/).pop(), false);
};
function setSource(p, label, isDev){
  source = p; sourceLabel = label; sourceIsDevice = isDev;
  $("st1s").textContent = label + (isDev ? "" : " (image)");
  $("st2").disabled = false; $("st1").classList.add("done");
  if(tool) $("st3").disabled = false;
  miniHealth();
  renderTools();
  if(tool && TOOLS.some(t => t.k === tool)){ prepareTool(); setStep(3); } else setStep(2);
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
function renderTools(){
  const avail = t => !WEB || t.k === "deep";
  const bad = lastHealth && (lastHealth.verdict === "critique" || lastHealth.verdict === "surveiller");
  const tiles = TOOLS.filter(avail).map(t => {
    let badge = t.badge || "";
    if(bad && t.k === "image") badge = "Conseillé : disque fragile";
    if(bad && t.k === "recup") badge = "";
    if(t.k === "health" && lastHealth) badge = lastHealth.title;
    const caps = t.caps ? `<span class="caps">${t.caps.map(c => `<i>${esc(c)}</i>`).join("")}</span>` : "";
    const cls = (t.hero ? "tool hero" : "tool") + (tool === t.k ? " sel" : "");
    const b = badge ? `<span class="badge ${t.k === "health" && lastHealth ? ({bon:"ok",surveiller:"warn",critique:"bad"}[lastHealth.verdict] || "") : (bad && t.k === "image" ? "warn" : "brand")}">${esc(badge)}</span>` : "";
    return [t.cat, `<button class="${cls}" data-k="${t.k}" data-tip="${esc(t.tip)}"><span class="ti">${svg(t.icon)}</span><b>${esc(t.name)}</b><span class="d">${esc(t.desc)}</span>${caps}${b}</button>`];
  }).concat(WEB ? [] : EXTRA.map(t => [t.cat, `<button class="tool" data-k="${t.k}" data-tip="${esc(t.tip)}"><span class="ti">${svg(t.icon)}</span><b>${esc(t.name)}</b><span class="d">${esc(t.desc)}</span></button>`]));
  $("tools").innerHTML = CATS.map(([c, title]) => {
    const h = tiles.filter(x => c.split(" ").includes(x[0])).map(x => x[1]).join("");
    return h ? `<h3 class="tbx">${esc(title)}</h3><div class="tools">${h}</div>` : "";
  }).join("");
  const soon = [];
  if(WEB) soon.push("Image disque, partitions, santé du disque, effacement et rapport client : disponibles dans la version installée (Windows ou Linux).");
  $("soonBox").innerHTML = soon.map(s => `<div class="soon">${svg("info")}<span>${esc(s)}</span></div>`).join("");
}
$("tools").onclick = e => {
  const b = e.target.closest(".tool"); if(!b) return;
  const x = EXTRA.find(t => t.k === b.dataset.k);
  if(x){ x.run(); return; }
  tool = b.dataset.k; renderTools(); prepareTool();
  $("st2s").textContent = (TOOLS.find(t => t.k === tool) || {}).name || "";
  if(source){ setStep(3); } else { $("s1title").textContent = "Sur quel disque ?"; setStep(1); }
};

/* ═══════════ Étape 3 : réglages et lancement ═══════════ */
const TOOLTXT = {
  recup:["Récupérer mes fichiers","Fichiers supprimés avec leur nom, puis recherche profonde par signature sur tout le disque.","Lancer la récupération"],
  undelete:["Fichiers supprimés","Lecture directe du système de fichiers : noms, dossiers et dates d'origine.","Lancer la récupération"],
  deep:["Recherche profonde","Tout le disque est examiné ; les fichiers sont reconnus par leur signature, même après un formatage.","Lancer la recherche"],
  image:["Image disque","","Créer l'image"], parts:["Partitions","","Analyser la table"], health:["Santé du disque","","Lire la santé"]};
function prepareTool(){
  ["recup","image","parts","health"].forEach(k => show("o-" + k, false));
  const rec = ["recup","undelete","deep"].includes(tool);
  show(rec ? "o-recup" : "o-" + tool, true);
  const T = TOOLTXT[tool];
  $("st2s").textContent = T[0]; $("st3").disabled = false;
  $("goLbl").textContent = T[2];
  show("go", tool !== "parts" && tool !== "health");
  if(rec){
    $("oRecupTitle").textContent = T[0]; $("oRecupLead").textContent = T[1];
    $("optNames").checked = tool !== "deep" && !WEB; $("optCarve").checked = tool !== "undelete";
    show("namesRow", !WEB); show("cloneRow", !WEB && sourceIsDevice); show("liveRow", !WEB); show("hashRow", !WEB); show("outBox", !WEB);
    syncTypes();
    $("namesHint").textContent = info.tsk ? "Avec The Sleuth Kit : NTFS, FAT, exFAT, ext2/3/4, HFS+, APFS… et une chronologie." : "Moteur intégré : NTFS, FAT12/16/32, exFAT, HFS, HFS+, MFS, iPod. Installez The Sleuth Kit pour ext2/3/4, HFS+, APFS.";
  }
  if(tool === "parts"){ $("pOut").innerHTML = ""; alertBox("pErr", ""); }
  if(tool === "health"){ $("hOut").innerHTML = ""; show("hRead", sourceIsDevice); if(!sourceIsDevice) $("hOut").innerHTML = '<div class="alert info show">La santé se lit sur un disque branché, pas sur une image. Revenez à l\'étape 1 et choisissez un disque.</div>'; else if(lastHealth) renderHealth(lastHealth); }
  if(tool === "image" && !sourceIsDevice) alertBox("err", "Astuce : vous avez choisi une image. L'outil « Image disque » sert surtout à copier un disque branché.", "info");
  else alertBox("err", "");
  $("st3s").textContent = sourceLabel;
  checkGo();
}
function checkGo(){
  let ok = !!source;
  if(["recup","undelete","deep"].includes(tool)) ok = ok && ($("optNames").checked || $("optCarve").checked);
  $("go").disabled = !ok;
  $("goHint").textContent = !source ? "Choisissez d'abord un disque." : ok ? "Source : " + source + " — lecture seule." : "Cochez au moins une méthode.";
}
["optNames","optCarve"].forEach(id => $(id).addEventListener("change", () => { syncTypes(); checkGo(); }));
function syncTypes(){ show("typesWrap", $("optCarve").checked); show("liveRow", !WEB && $("optNames").checked); }
function setStep(n){
  if(n === 3 && !tool) n = 2;
  step = n; show("s1", n === 1); show("s2", n === 2); show("s3", n === 3);
  ["st1","st2","st3"].forEach((id, i) => { $(id).classList.toggle("on", i + 1 === n); $(id).setAttribute("aria-selected", i + 1 === n); });
}
document.querySelector(".stepper").onclick = e => { const b = e.target.closest("button[data-s]"); if(b && !b.disabled) setStep(+b.dataset.s); };
$("back3").onclick = () => setStep(2);

/* types de fichiers (groupes) */
const PRESETS = {photos:["jpg","png","gif","bmp","tiff","raf","x3f","mrw","psd","mp4"], docs:["pdf","zip","ole","rtf","sqlite","sqlwal","pst","eml","mbox"],
                 media:["mp3","mpa","flac","ogg","aiff","amr","midi","mp4","mov","mts","mpg","riff","mkv","asf","flv"], all:null};
function buildTypes(){
  const fam = info.families || {};
  let groups = info.groups && info.groups.length ? info.groups : [["Formats", Object.keys(fam)]];
  const known = new Set(groups.flatMap(g => g[1]));
  const rest = Object.keys(fam).filter(k => !known.has(k));
  if(rest.length) groups = groups.concat([["Autres", rest]]);
  $("types").innerHTML = groups.map(([g, keys]) => `<div class="grp"><div class="gh">${esc(g)}<button class="link" data-g="${esc(g)}" data-tip="Tout cocher ou tout décocher dans le groupe « ${esc(g)} ».">Tout / rien</button></div>
    <div class="chips">${keys.filter(k => fam[k]).map(k => `<button class="chip on" data-k="${k}" aria-pressed="true" data-tip="${esc(fam[k])} : cliquez pour inclure ou exclure ce format de la recherche.">${esc(fam[k])}</button>`).join("")}</div></div>`).join("");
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
      if($("optCarve").checked && !types.length) return alertBox("err", "Choisissez au moins un type de fichier.");
      await api("/api/start", {source, types, out:$("out").value, clone:$("optClone").checked && sourceIsDevice, aligned:!$("deep").checked,
        cluster:+$("cluster").value||4096, max_gap:+$("gap").value||1024, min_size:+$("minsize").value||0,
        tsk:$("optNames").checked, carve:$("optCarve").checked, dedup:$("optDedup").checked, include_live:$("optLive").checked,
        hashdb:$("hashdb").value.trim()});
    } else if(tool === "image"){
      const r = await api("/api/image/start", {source, dest:$("imgDest").value.trim(), compress:$("imgGz").checked, verify:$("imgVerify").checked});
      lastImage = r.image;
    } else return;
    startRun();
  }catch(e){ alertBox("err", e.erreur || "Erreur inconnue"); }
};
