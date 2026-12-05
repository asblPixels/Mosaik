/* Mosaïk — Progression commune : suivi de la tâche, mosaïque du disque, fichiers retrouvés, aperçu. */
/* ═══════════ Progression commune ═══════════ */
let files = [], filter = "Tous", lastMap = "", hl = -1, timer = null, cur = null, lastImage = "";
const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
let COLORS = {};
function mapColors(){ COLORS = {}; for(let i = 0; i < 10; i++) COLORS[String(i)] = cssVar("--m" + i); }
const COLS = 60, ROWS = 40;
const LEG = [["0","pas encore lu"],["1","vide"],["2","données"],["4","images"],["5","documents"],["6","audio"],["7","vidéos"],["8","archives"],["9","fichier recollé"],["3","zone illisible"]];
function legend(){ $("legend").innerHTML = LEG.map(([k, l]) => `<span><i style="background:${COLORS[k]}"></i>${l}</span>`).join(""); }
function startRun(){
  files = []; filter = "Tous"; lastMap = ""; $("gallery").innerHTML = '<div class="empty">Les fichiers apparaîtront ici au fur et à mesure.</div>';
  $("resultBox").innerHTML = ""; show("navRun", true); go("run"); startPolling();
}
function startPolling(){ show("stop", true); show("again", false); show("toReport", false); show("navLive", true); clearInterval(timer); timer = setInterval(poll, 800); poll(); }
function drawMap(m){
  const cv = $("map"), cx = cv.getContext("2d");
  const w = cv.width / COLS, h = cv.height / ROWS;
  cx.fillStyle = cssVar("--mapbg"); cx.fillRect(0, 0, cv.width, cv.height);
  for(let i = 0; i < m.length; i++){
    const x = (i % COLS) * w, y = Math.floor(i / COLS) * h;
    cx.fillStyle = COLORS[m[i]] || "#888";
    cx.beginPath(); (cx.roundRect ? cx.roundRect(x + 1.5, y + 1.5, w - 3, h - 3, 3) : cx.rect(x + 1.5, y + 1.5, w - 3, h - 3)); cx.fill();
  }
  if(hl >= 0){ cx.strokeStyle = cssVar("--fg"); cx.lineWidth = 2.5; cx.strokeRect((hl % COLS) * w + 1, Math.floor(hl / COLS) * h + 1, w - 2, h - 2); }
  legend();
}
const KIND = {recup:"Récupération", image:"Image disque", partitions:"Recherche de partitions"};
const STEP = {lecture:"lecture du disque", empreinte:"calcul de l'empreinte SHA-256", compression:"compression", "vérification":"vérification de l'image"};
async function poll(){
  let s; try{ s = await api("/api/status?since=" + files.length); }catch(e){ return; }
  cur = s;
  const pct = s.size ? 100 * s.pos / s.size : 0;
  const names = {attente:"En attente", chargement:"Chargement du moteur…", clonage:"Copie du disque", noms:"Fichiers supprimés (noms d'origine)", analyse:"Analyse du disque", termine:"Terminé", arrete:"Arrêté", erreur:"Erreur"};
  $("runTitle").textContent = (KIND[s.kind] || "Tâche") + (s.running ? " en cours" : "");
  $("runSrc").textContent = s.source ? "Source : " + s.source + " · lecture seule" : "";
  $("phase").textContent = (names[s.phase] || s.phase) + (s.step && s.running ? " — " + (STEP[s.step] || s.step) : "");
  $("phase").className = "phase" + (s.phase === "erreur" ? " bad" : s.phase === "termine" ? " done" : !s.running ? " idle" : "");
  $("pct").textContent = pct.toFixed(1).replace(".0", "").replace(".", ",") + " %";
  $("barIn").style.width = pct + "%";
  $("kTaskTxt").textContent = s.running ? `${names[s.phase] || s.phase} · ${pct.toFixed(1).replace(".", ",")} %${s.speed ? " · " + human(s.speed) + "/s" : ""}${s.paused ? " · en pause" : ""}`
    : ({termine: "Terminé", arrete: "Arrêté", erreur: "Erreur"}[s.phase] || "Aucune tâche");
  $("kTask").classList.toggle("live", !!s.running);
  $("done").textContent = human(s.pos) + " / " + human(s.size);
  $("speed").textContent = s.speed && s.running ? human(s.speed) + "/s" : "–";
  $("eta").textContent = s.running ? dur(s.eta) : "–";
  $("nfiles").textContent = (s.total_files || 0).toLocaleString("fr-BE");
  $("ndups").textContent = (s.dups || 0).toLocaleString("fr-BE");
  $("nbad").textContent = (s.bad || 0).toLocaleString("fr-BE");
  $("outPath").textContent = WEB ? "Cliquez sur un fichier pour le télécharger" : (s.out ? s.out : "");
  if(WEB) show("zipAll", !!s.total_files);
  show("filesPanel", s.kind !== "image" && s.kind !== "partitions");
  $("cats").innerHTML = Object.entries(s.counts || {}).map(([k, v]) => `<span class="badge">${esc(k)} : ${v}</span>`).join("");
  $("log").innerHTML = colorLog((s.log || []).concat(s.message && s.phase === "erreur" ? ["[ERR ] " + s.message] : []));
  $("log").scrollTop = 1e9;
  if(s.map !== lastMap){ lastMap = s.map; drawMap(s.map); }
  if(s.files && s.files.length){ files = files.concat(s.files); renderFiles(); }
  if(!s.running && ["termine","arrete","erreur"].includes(s.phase)){
    clearInterval(timer); timer = null; show("stop", false); show("again", true); show("toReport", !WEB); show("navLive", false);
    renderResult(s);
  }
}
function renderResult(s){
  const r = s.result;
  if(s.kind === "image" && r){
    const hs = r.hashes || {};
    lastImage = r.final || r.image;
    $("resultBox").innerHTML = `<div class="panel" style="margin-bottom:16px"><h3>Image disque ${r.interrupted ? "interrompue" : "terminée"}</h3>
      <table class="t" style="margin-top:10px"><tr><th>Fichier</th><td class="mono">${esc(r.final || r.image)}</td></tr>
      <tr><th>Lu correctement</th><td>${human(r.read)} sur ${human(r.size)}</td></tr><tr><th>Illisible</th><td>${human(r.bad_bytes)} (${(r.bad_zones || []).length} zone(s))</td></tr>
      ${hs.sha256 ? `<tr><th>SHA-256</th><td class="mono">${esc(hs.sha256)}</td></tr><tr><th>MD5</th><td class="mono">${esc(hs.md5)}</td></tr>` : ""}
      <tr><th>Vérification</th><td>${r.verified === true ? '<span class="badge ok">conforme</span>' : r.verified === false ? '<span class="badge bad">échec</span>' : '<span class="badge">non faite</span>'}</td></tr>
      <tr><th>Carte des secteurs</th><td class="mono">${esc(r.map)}</td></tr></table>
      ${r.interrupted ? '<div class="alert info show">Relancez « Image disque » avec la même source et la même destination : la copie reprendra où elle s\'est arrêtée.</div>'
        : `<div class="row" style="margin-top:14px"><button class="btn primary" id="fromImage" data-path="${esc(r.final || r.image)}" data-tip="Récupérer les fichiers depuis cette image plutôt que depuis le disque malade : choisissez ensuite l'outil.">Récupérer depuis cette image</button></div>`}</div>`;
  } else if(s.kind === "partitions" && r){
    pLast = r;
    $("resultBox").innerHTML = `<div class="panel" style="margin-bottom:16px"><h3>Résultat de la recherche</h3><div style="margin-top:10px">${partsHTML(r.analysis, r.candidates)}</div></div>`;
  }
}
document.addEventListener("click", e => {
  const b = e.target.closest("#fromImage"); if(!b) return;
  $("imgPath").value = b.dataset.path; setSource(b.dataset.path, b.dataset.path.split(/[\\/]/).pop(), false); go("home");
});
const PREVIEW = ["jpg","png","gif","bmp","webp","avif"], MEDIA = {mp3:"audio",wav:"audio",ogg:"audio",opus:"audio",flac:"audio",m4a:"audio",mp4:"video",m4v:"video",webm:"video",mov:"video",pdf:"pdf"};
const STATUS = {complet:"complet", reconstruit:"reconstruit", partiel:"partiel", intact:"intact", probable:"probable", "écrasé ?":"écrasé ?"};
function fileUrl(f){ return WEB ? f.url : "/api/file?id=" + f.id + "&t=" + TOKEN; }
function renderFiles(){
  const cats = ["Tous", ...new Set(files.map(f => f.cat)), "Recollés", "À vérifier"].concat(files.some(f => f.known) ? ["Connus (base)"] : []);
  $("tabs").innerHTML = cats.map(c => `<button class="tab ${c === filter ? "on" : ""}" data-c="${esc(c)}" data-tip="Afficher : ${esc(c)}.">${esc(c)}</button>`).join("");
  const list = files.filter(f => filter === "Tous" || f.cat === filter || (filter === "Recollés" && f.status === "reconstruit")
    || (filter === "À vérifier" && ["partiel","probable","écrasé ?"].includes(f.status)) || (filter === "Connus (base)" && f.known)).filter(f => !triJob || triJob.passe(String(f.id)));
  const shown = list.slice(-400).reverse();
  $("gallery").innerHTML = shown.length ? shown.map(f => {
    const th = PREVIEW.includes(f.ext) ? `<img loading="lazy" src="${fileUrl(f)}" alt="">` : esc(f.ext.toUpperCase());
    const fr = f.frags > 1 ? ` · ${f.frags} fragments` : "";
    const stc = f.status === "écrasé ?" ? "ecrase" : esc(f.status);
    const tip = (f.origin || f.name) + " — " + human(f.size) + fr + ". État : " + (STATUS[f.status] || f.status) + (f.note ? " (" + f.note + ")" : "") + "." + (triJob ? triJob.tip(String(f.id)) : "") + " Cliquez pour l'aperçu.";
    return `<button class="file" data-id="${f.id}" data-cell="${f.cell}" data-tip="${esc(tip)}"><span class="th">${th}</span>
      <span class="m"><span class="nm" style="display:block">${esc(f.origin ? f.origin.split("/").pop() : f.name)}</span>${human(f.size)}${fr}<br><span class="st ${stc}">${esc(f.status)}</span>${f.known ? ' <span class="st">connu</span>' : ""}${triJob ? triJob.badges(String(f.id)) : ""}</span></button>`;
  }).join("") : '<div class="empty">Aucun fichier dans cette catégorie.</div>';
  $("gallery").querySelectorAll("img").forEach(i => i.onerror = () => { i.replaceWith(document.createTextNode(i.closest(".file") ? "IMG" : "")); });
}
$("tabs").onclick = e => { const t = e.target.closest(".tab"); if(t){ filter = t.dataset.c; renderFiles(); } };
$("gallery").onmouseover = e => { const f = e.target.closest(".file"); const c = f ? +f.dataset.cell : -1; if(c !== hl){ hl = c; drawMap(lastMap); } };
$("gallery").onmouseleave = () => { hl = -1; drawMap(lastMap); };
$("gallery").onclick = e => { const f = e.target.closest(".file"); if(f) openViewer(files.find(x => x.id === +f.dataset.id)); };
function openViewer(f){
  if(!f) return;
  const url = fileUrl(f), kind = PREVIEW.includes(f.ext) ? "img" : MEDIA[f.ext];
  $("vName").textContent = f.origin || f.name;
  $("vOpen").href = url; $("vOpen").textContent = WEB ? "Télécharger" : "Ouvrir";
  if(WEB){ $("vOpen").onclick = ev => { ev.preventDefault(); window.MosaikWeb.download(f.id); }; } else $("vOpen").onclick = null;
  $("vBody").innerHTML = kind === "img" ? `<img src="${url}" alt="">` : kind === "audio" ? `<audio controls src="${url}" style="margin:40px" data-tip="Écouter le fichier retrouvé pour vérifier qu'il est complet."></audio>`
    : kind === "video" ? `<video controls src="${url}" data-tip="Lire la vidéo retrouvée pour vérifier qu'elle est complète."></video>` : kind === "pdf" && !WEB ? `<iframe src="${url}" title="Aperçu PDF"></iframe>`
    : `<div class="empty">Pas d'aperçu pour ce format (${esc(f.ext.toUpperCase())}). Utilisez « ${WEB ? "Télécharger" : "Ouvrir"} ».</div>`;
  $("vMeta").textContent = [human(f.size), f.status + (f.note ? " — " + f.note : ""), f.frags > 1 ? f.frags + " fragments" : "", f.path || "", f.sha256 ? "SHA-256 " + f.sha256 : ""].filter(Boolean).join(" · ");
  $("viewer").classList.add("show"); $("vClose").focus();
}
function closeViewer(){ $("viewer").classList.remove("show"); $("vBody").innerHTML = ""; }
$("vClose").onclick = closeViewer;
$("viewer").onclick = e => { if(e.target.id === "viewer") closeViewer(); };
document.addEventListener("keydown", e => { if(e.key === "Escape" && $("viewer").classList.contains("show")) closeViewer(); });
$("map").onmousemove = e => {
  if(!cur || !cur.size || !lastMap) return;
  const r = e.target.getBoundingClientRect();
  const c = Math.floor((e.clientX - r.left) / r.width * COLS), rr = Math.floor((e.clientY - r.top) / r.height * ROWS);
  const i = rr * COLS + c, total = cur.size, per = total / (COLS * ROWS);
  const lbl = (LEG.find(x => x[0] === lastMap[i]) || ["", ""])[1];
  Tip.at(`Zone ${human(i * per)} → ${human((i + 1) * per)} : ${lbl}`, e.clientX, e.clientY);
};
$("map").onmouseleave = () => Tip.hide();
$("stop").onclick = () => api("/api/stop", {});
$("again").onclick = () => { go("home"); setStep(2); loadDevices(); };
$("toReport").onclick = () => go("report");
function colorLog(lines){
  return lines.map(l => { const m = String(l).match(/\[(OK|FIX|DUP|WARN|ERR|INFO)\s*\]/); return '<span class="' + (m ? m[1] : "") + '">' + esc(l) + "</span>"; }).join("\n");
}
