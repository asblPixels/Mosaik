/* Mosaïk — Progression commune : suivi de la tâche, mosaïque du disque, fichiers retrouvés, aperçu. */
/* ═══════════ Progression commune ═══════════ */
let files = [], filter = "Tous", lastMap = "", hl = -1, timer = null, cur = null, lastImage = "";
const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
let COLORS = {};
function mapColors(){ COLORS = {}; for(let i = 0; i < 10; i++) COLORS[String(i)] = cssVar("--m" + i); }
const COLS = 60, ROWS = 40;
const LEG = [["0","js.leg.0"],["1","js.leg.1"],["2","js.leg.2"],["4","js.leg.4"],["5","js.leg.5"],["6","js.leg.6"],["7","js.leg.7"],["8","js.leg.8"],["9","js.leg.9"],["3","js.leg.3"]];
function legend(){ $("legend").innerHTML = LEG.map(([k, l]) => `<span><i style="background:${COLORS[k]}"></i>${esc(t(l))}</span>`).join(""); }
let suiviSonore = false, lectureStatut = false, palierSonore = 0;
function startRun(kind){
  suiviSonore = !!kind;
  palierSonore = 0;
  if(kind) feedbackStart(kind);
  files = []; filter = "Tous"; lastMap = ""; $("gallery").innerHTML = '<div class="empty">' + esc(t("js.run.empty")) + '</div>';
  $("resultBox").innerHTML = ""; exMaj(); show("navRun", true); go("run"); startPolling();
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
const KIND = {recup:"js.kind.recup", image:"js.kind.image", partitions:"js.kind.partitions"};
const STEP = {lecture:"js.step.lecture", empreinte:"js.step.empreinte", compression:"js.step.compression", "vérification":"js.step.verif"};
async function poll(){
  if(lectureStatut) return;
  lectureStatut = true;
  let s;
  try{ s = await api("/api/status?since=" + files.length); }catch(e){ return; }
  finally{ lectureStatut = false; }
  cur = s;
  const pct = s.size ? Math.max(0, Math.min(100, 100 * s.pos / s.size)) : 0;
  if(suiviSonore && s.running && !s.paused && (s.phase === "analyse" || s.kind === "image" && s.step === "lecture")){
    const palier = Math.min(90, Math.floor(pct / 10) * 10);
    while(palierSonore < palier){
      palierSonore += 10;
      feedbackPercent(palierSonore);
    }
  }
  const names = {attente:t("js.phase.attente"), chargement:t("js.phase.chargement"), clonage:t("js.phase.clonage"), noms:t("js.phase.noms"), analyse:t("js.phase.analyse"), termine:t("js.phase.termine"), arrete:t("js.phase.arrete"), erreur:t("js.phase.erreur")};
  { const kn = KIND[s.kind] ? t(KIND[s.kind]) : t("js.kind.task"); $("runTitle").textContent = s.running ? t("js.run.ing", {k: kn}) : kn; }
  $("runSrc").textContent = s.source ? t("js.run.src", {s: s.source}) : "";
  $("phase").textContent = (names[s.phase] || s.phase) + (s.step && s.running ? " — " + (STEP[s.step] ? t(STEP[s.step]) : s.step) : "");
  $("phase").className = "phase" + (s.phase === "erreur" ? " bad" : s.phase === "termine" ? " done" : !s.running ? " idle" : "");
  $("pct").textContent = pctTxt(pct);
  $("barIn").style.width = pct + "%";
  $("kTaskTxt").textContent = s.running ? `${names[s.phase] || s.phase} · ${decimal(pct.toFixed(1))} %${s.speed ? " · " + human(s.speed) + "/s" : ""}${s.paused ? " · " + t("js.run.paused") : ""}`
    : ({termine: names.termine, arrete: names.arrete, erreur: names.erreur}[s.phase] || t("js.task.none"));
  $("kTask").classList.toggle("live", !!s.running);
  $("done").textContent = human(s.pos) + " / " + human(s.size);
  $("speed").textContent = s.speed && s.running ? human(s.speed) + "/s" : "–";
  $("eta").textContent = s.running ? dur(s.eta) : "–";
  $("nfiles").textContent = num(s.total_files);
  $("ndups").textContent = num(s.dups);
  $("nbad").textContent = num(s.bad);
  $("outPath").textContent = WEB ? t("js.run.webclick") : (s.out ? s.out : "");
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
    if(suiviSonore){
      if(s.phase === "termine") feedbackDone(s.kind, s.kind === "recup" || s.kind === "partitions");
      else if(window.speechSynthesis) speechSynthesis.cancel();
    }
    suiviSonore = false;
  }
}
function renderResult(s){
  const r = s.result;
  if(s.kind === "image" && r){
    const hs = r.hashes || {};
    lastImage = r.final || r.image;
    $("resultBox").innerHTML = `<div class="panel" style="margin-bottom:16px"><h3>${esc(t(r.interrupted ? "js.img.interrupted" : "js.img.done"))}</h3>
      <table class="t" style="margin-top:10px"><tr><th>${esc(t("js.img.file"))}</th><td class="mono">${esc(r.final || r.image)}</td></tr>
      <tr><th>${esc(t("js.img.read"))}</th><td>${esc(t("js.img.readof", {a: human(r.read), b: human(r.size)}))}</td></tr><tr><th>${esc(t("js.img.bad"))}</th><td>${human(r.bad_bytes)} (${esc(t("js.img.zones", {n: (r.bad_zones || []).length}))})</td></tr>
      ${hs.sha256 ? `<tr><th>SHA-256</th><td class="mono">${esc(hs.sha256)}</td></tr><tr><th>MD5</th><td class="mono">${esc(hs.md5)}</td></tr>` : ""}
      <tr><th>${esc(t("js.img.verif"))}</th><td>${r.verified === true ? '<span class="badge ok">' + esc(t("js.img.ok")) + '</span>' : r.verified === false ? '<span class="badge bad">' + esc(t("js.img.fail")) + '</span>' : '<span class="badge">' + esc(t("js.img.notdone")) + '</span>'}</td></tr>
      <tr><th>${esc(t("js.img.map"))}</th><td class="mono">${esc(r.map)}</td></tr></table>
      ${r.interrupted ? '<div class="alert info show">' + esc(t("js.img.resume")) + '</div>'
        : `<div class="row" style="margin-top:14px"><button class="btn primary" id="fromImage" data-path="${esc(r.final || r.image)}" data-tip="${esc(t("js.img.from.tip"))}">${esc(t("js.img.from"))}</button></div>`}</div>`;
  } else if(s.kind === "partitions" && r){
    pLast = r;
    $("resultBox").innerHTML = `<div class="panel" style="margin-bottom:16px"><h3>${esc(t("js.parts.result"))}</h3><div style="margin-top:10px">${partsHTML(r.analysis, r.candidates)}</div></div>`;
  }
}
document.addEventListener("click", e => {
  const b = e.target.closest("#fromImage"); if(!b) return;
  $("imgPath").value = b.dataset.path; setSource(b.dataset.path, b.dataset.path.split(/[\\/]/).pop(), false); go("home");
});
const PREVIEW = ["jpg","png","gif","bmp","webp","avif"], MEDIA = {mp3:"audio",wav:"audio",ogg:"audio",opus:"audio",flac:"audio",m4a:"audio",mp4:"video",m4v:"video",webm:"video",mov:"video",pdf:"pdf"};
const STATUS = {complet:"js.st.complet", reconstruit:"js.st.reconstruit", partiel:"js.st.partiel", intact:"js.st.intact", probable:"js.st.probable", "écrasé ?":"js.st.ecrase"};
const stl = s => STATUS[s] ? t(STATUS[s]) : s;
const FILTERS = {"Tous":"js.f.all", "Recollés":"js.f.glued", "À vérifier":"js.f.check", "Connus (base)":"js.f.known"};
const filterLbl = c => FILTERS[c] ? t(FILTERS[c]) : c;
function fileUrl(f){ return WEB ? f.url : "/api/file?id=" + f.id + "&t=" + TOKEN; }
function renderFiles(){
  if(EX.vue === "arbre") return exMaj();             // vue « Dossiers » (explorateur.js) : vignettes non dessinées
  const cats = ["Tous", ...new Set(files.map(f => f.cat)), "Recollés", "À vérifier"].concat(files.some(f => f.known) ? ["Connus (base)"] : []);
  $("tabs").innerHTML = cats.map(c => `<button class="tab ${c === filter ? "on" : ""}" data-c="${esc(c)}" data-tip="${esc(t("js.f.show.tip", {c: filterLbl(c)}))}">${esc(filterLbl(c))}</button>`).join("");
  const list = files.filter(f => filter === "Tous" || f.cat === filter || (filter === "Recollés" && f.status === "reconstruit")
    || (filter === "À vérifier" && ["partiel","probable","écrasé ?"].includes(f.status)) || (filter === "Connus (base)" && f.known)).filter(f => (!triJob || triJob.passe(String(f.id))) && exPasse(f));
  const shown = list.slice(-400).reverse();
  $("gallery").innerHTML = shown.length ? shown.map(f => {
    const th = PREVIEW.includes(f.ext) ? `<img loading="lazy" src="${fileUrl(f)}" alt="">` : esc(f.ext.toUpperCase());
    const fr = f.frags > 1 ? " · " + t("js.file.frags", {n: f.frags}) : "";
    const stc = f.status === "écrasé ?" ? "ecrase" : esc(f.status);
    const tip = t("js.file.tip", {n: f.origin || f.name, s: human(f.size) + fr, st: stl(f.status)}) + (f.note ? " (" + f.note + ")" : "") + (triJob ? triJob.tip(String(f.id)) : "") + " " + t("js.file.tip2");
    return `<button class="file" data-id="${f.id}" data-cell="${f.cell}" data-tip="${esc(tip)}"><span class="th">${th}</span>
      <span class="m"><span class="nm" style="display:block">${esc(f.origin ? f.origin.split("/").pop() : f.name)}</span>${human(f.size)}${fr}<br><span class="st ${stc}">${esc(stl(f.status))}</span>${f.known ? ' <span class="st">' + esc(t("js.file.known")) + '</span>' : ""}${triJob ? triJob.badges(String(f.id)) : ""}</span></button>`;
  }).join("") : '<div class="empty">' + esc(t("js.file.none")) + '</div>';
  $("gallery").querySelectorAll("img").forEach(i => i.onerror = () => { i.replaceWith(document.createTextNode(i.closest(".file") ? "IMG" : "")); });
}
$("tabs").onclick = e => { const b = e.target.closest(".tab"); if(b){ filter = b.dataset.c; renderFiles(); } };
$("gallery").onmouseover = e => { const f = e.target.closest(".file"); const c = f ? +f.dataset.cell : -1; if(c !== hl){ hl = c; drawMap(lastMap); } };
$("gallery").onmouseleave = () => { hl = -1; drawMap(lastMap); };
$("gallery").onclick = e => { const f = e.target.closest(".file"); if(f) openViewer(files.find(x => x.id === +f.dataset.id)); };
function openViewer(f){
  if(!f) return;
  const url = fileUrl(f), kind = PREVIEW.includes(f.ext) ? "img" : MEDIA[f.ext];
  $("vName").textContent = f.origin || f.name;
  $("vOpen").href = url; $("vOpen").textContent = t(WEB ? "js.v.download" : "js.v.open");
  if(WEB){ $("vOpen").onclick = ev => { ev.preventDefault(); window.MosaikWeb.download(f.id); }; } else $("vOpen").onclick = null;
  $("vBody").innerHTML = kind === "img" ? `<img src="${url}" alt="">` : kind === "audio" ? `<audio controls src="${url}" style="margin:40px" data-tip="${esc(t("js.v.audio.tip"))}"></audio>`
    : kind === "video" ? `<video controls src="${url}" data-tip="${esc(t("js.v.video.tip"))}"></video>` : kind === "pdf" && !WEB ? `<iframe src="${url}" title="${esc(t("js.v.pdf"))}"></iframe>`
    : `<div class="empty">${esc(t("js.v.nopreview", {e: f.ext.toUpperCase(), a: t(WEB ? "js.v.download" : "js.v.open")}))}</div>`;
  show("vRepair", !WEB && f.status === "partiel" && !!f.path);
  $("vRepair").onclick = () => { closeViewer(); outilOpen("reparation", {fichier: f.path}); };
  $("vMeta").textContent = [human(f.size), stl(f.status) + (f.note ? " — " + f.note : ""), f.frags > 1 ? t("js.file.frags", {n: f.frags}) : "", f.path || "", f.sha256 ? "SHA-256 " + f.sha256 : ""].filter(Boolean).join(" · ");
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
  Tip.at(t("js.map.zone", {a: human(i * per), b: human((i + 1) * per), l: t(lbl)}), e.clientX, e.clientY);
};
$("map").onmouseleave = () => Tip.hide();
$("stop").onclick = () => api("/api/stop", {});
$("again").onclick = () => { go("home"); setStep(2); loadDevices(); };
$("toReport").onclick = () => go("report");
function colorLog(lines){
  return lines.map(l => { const m = String(l).match(/\[(OK|FIX|DUP|WARN|ERR|INFO)\s*\]/); return '<span class="' + (m ? m[1] : "") + '">' + esc(l) + "</span>"; }).join("\n");
}
