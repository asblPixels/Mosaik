/* Mosaïk — Explorateur des fichiers retrouvés : arbre de dossiers (chemin d'origine, sinon par type), filtres et
   recherche mis à jour en direct, aperçu dans un panneau latéral, récupération sélective (cases à cocher). */
const EX = {n: 0, racine: null, ouverts: new Set(["o", "t"]), sel: new Set(), cur: null, vue: "arbre", t: 0, minuteur: null, cats: ""};
const EX_MAX = 300;                              // fichiers affichés par dossier (au-delà : affiner la recherche)
const exNoeud = (nom, cle) => ({nom, cle, d: new Map(), f: []});
const exNom = f => f.origin ? f.origin.split("/").filter(Boolean).pop() || f.name : f.name;

function exIndexer(){
  if(!EX.racine || files.length < EX.n || (EX.n && files[0] !== EX.p0)){        // nouvelle tâche : on repart de zéro
    EX.racine = exNoeud("", ""); EX.n = 0; EX.sel.clear(); EX.cur = null;
    EX.racine.d.set("o", exNoeud(t("js.ex.origine"), "o")); EX.racine.d.set("t", exNoeud(t("js.ex.partype"), "t"));
    $("exApercu").innerHTML = '<div class="empty">' + esc(t("ex.apercu_vide")) + '</div>';
  }
  for(; EX.n < files.length; EX.n++){
    const f = files[EX.n];
    const dirs = f.origin ? f.origin.split("/").filter(Boolean).slice(0, -1) : [f.cat, (f.ext || "?").toUpperCase()];
    let n = EX.racine.d.get(f.origin ? "o" : "t");
    for(const d of dirs){
      if(!n.d.has(d)) n.d.set(d, exNoeud(d, n.cle + "/" + d));
      n = n.d.get(d);
    }
    n.f.push(f);
  }
  EX.p0 = files[0];
  const cats = [...new Set(files.map(f => f.cat))].sort().join("\n");
  if(cats !== EX.cats){
    EX.cats = cats; const v = $("exType").value;
    $("exType").innerHTML = '<option value="">' + esc(t("ex.type_tous")) + '</option>' + cats.split("\n").filter(Boolean)
      .map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    $("exType").value = v;
  }
}

// Filtres communs (arbre et vignettes).
function exPasse(f){
  const q = $("exCherche").value.trim().toLowerCase();
  if(q && !exNom(f).toLowerCase().includes(q)) return false;
  const ty = $("exType").value; if(ty && f.cat !== ty) return false;
  const ta = $("exTaille").value, mo = 1048576;
  if(ta && !(ta === "p" ? f.size < mo : ta === "m" ? f.size >= mo && f.size <= 100 * mo : f.size > 100 * mo)) return false;
  const da = $("exDate").value;
  if(da){
    if(!f.mtime) return da === "nd";
    const age = (Date.now() / 1000 - f.mtime) / 86400;
    if(da === "nd" || (da === "30" && age > 30) || (da === "365" && age > 365) || (da === "old" && age <= 365)) return false;
  }
  const st = $("exStatut").value;
  if(st === "ok" && !["complet", "intact"].includes(f.status)) return false;
  if(st === "rec" && f.status !== "reconstruit") return false;
  if(st === "verif" && !["partiel", "probable", "écrasé ?"].includes(f.status)) return false;
  return true;
}

// Fichiers visibles d'un dossier et de ses sous-dossiers (mis en cache pour un rendu).
function exCompter(n, cache){
  let c = 0, s = 0, ids = [];
  for(const f of n.f) if(exPasse(f)){ c++; s += f.size || 0; ids.push(f.id); }
  for(const sub of n.d.values()){ const r = exCompter(sub, cache); c += r.c; s += r.s; ids = ids.concat(r.ids); }
  const r = {c, s, ids}; cache.set(n.cle, r); return r;
}

function exLigne(n, prof, cache){
  const r = cache.get(n.cle); if(!r || !r.c) return "";
  const ouvert = EX.ouverts.has(n.cle) || $("exCherche").value.trim() !== "";
  const nsel = r.ids.reduce((a, id) => a + (EX.sel.has(id) ? 1 : 0), 0);
  const etat = nsel === 0 ? "" : nsel === r.c ? " checked" : " data-mixte";
  let h = `<div class="exr dir${ouvert ? " open" : ""}" role="treeitem" aria-expanded="${ouvert}" style="--p:${prof}">
    <input type="checkbox" class="exk" data-k="${esc(n.cle)}"${etat} data-tip="${esc(t("js.ex.chkdir.tip", {n: n.nom}))}">
    <button class="exd" data-k="${esc(n.cle)}" data-tip="${esc(t("js.ex.dir.tip", {n: n.nom, c: num(r.c), s: human(r.s)}))}"><i class="tw"></i><svg class="ic"><use href="#i-${prof ? "folder" : n.cle === "o" ? "disk" : "sort"}"/></svg><span>${esc(n.nom)}</span></button>
    <small>${num(r.c)} · ${human(r.s)}</small></div>`;
  if(!ouvert) return h;
  for(const sub of [...n.d.values()].sort((a, b) => a.nom.localeCompare(b.nom))) h += exLigne(sub, prof + 1, cache);
  const vis = exTrier(n.f.filter(exPasse));
  h += vis.slice(0, EX_MAX).map(f => {
    const stc = f.status === "écrasé ?" ? "ecrase" : esc(f.status);
    const date = f.mtime ? new Date(f.mtime * 1000).toLocaleDateString(LOCALES[LANG]) : "";
    return `<div class="exr fi${EX.cur === f.id ? " cur" : ""}" role="treeitem" style="--p:${prof + 1}">
      <input type="checkbox" class="exk" data-id="${f.id}"${EX.sel.has(f.id) ? " checked" : ""} data-tip="${esc(t("js.ex.chk.tip"))}">
      <button class="exf" data-id="${f.id}" data-tip="${esc(t("js.ex.file.tip", {n: exNom(f), s: human(f.size), st: stl(f.status)}))}"><span class="ext">${esc((f.ext || "?").toUpperCase())}</span><span>${esc(exNom(f))}</span></button>
      <span class="st ${stc}">${esc(stl(f.status))}</span><small>${esc(date)}</small><small>${human(f.size)}</small></div>`;
  }).join("");
  if(vis.length > EX_MAX) h += `<div class="exr more" style="--p:${prof + 1}">${esc(t("js.ex.plus", {n: num(vis.length - EX_MAX)}))}</div>`;
  return h;
}

// Tri des fichiers d'un dossier : ordre de découverte (par défaut), nom, extension, taille (gros d'abord) ou date (récents d'abord,
// date inconnue à la fin).
function exTrier(l){
  const k = $("exTri").value, nom = (a, b) => exNom(a).localeCompare(exNom(b));
  if(k === "ext") return l.sort((a, b) => (a.ext || "").localeCompare(b.ext || "") || nom(a, b));
  if(k === "size") return l.sort((a, b) => (b.size || 0) - (a.size || 0) || nom(a, b));
  if(k === "nom") return l.sort(nom);
  if(k) return l.sort((a, b) => (b[k] || -Infinity) - (a[k] || -Infinity) || nom(a, b));
  return l;
}

let exCache = new Map();
function exRendre(){
  EX.t = Date.now(); exIndexer();
  if(EX.vue !== "arbre") return;
  exCache = new Map(); exCompter(EX.racine, exCache);
  const top = [...EX.racine.d.values()].map(n => exLigne(n, 0, exCache)).join("");
  const box = $("exArbre"), y = box.scrollTop;
  box.innerHTML = top || '<div class="empty">' + esc(t(files.length ? "js.ex.vide" : "js.run.empty")) + '</div>';
  box.querySelectorAll("input[data-mixte]").forEach(c => { c.indeterminate = true; });
  box.scrollTop = y; exCompte();
}
// Appelé à chaque nouveau lot de fichiers (progression.js) : au plus un rendu par seconde.
function exMaj(){
  clearTimeout(EX.minuteur);
  const d = Date.now() - EX.t;
  if(d > 1000) exRendre(); else EX.minuteur = setTimeout(exRendre, 1000 - d);
}
function exCompte(){
  let s = 0; for(const id of EX.sel){ const f = files[id]; if(f) s += f.size || 0; }
  $("exCompte").textContent = EX.sel.size ? t("js.ex.compte", {n: num(EX.sel.size), s: human(s)}) : t("ex.exCompte");
  $("exGo").disabled = !EX.sel.size;
  if(!$("exDest").value && cur && cur.out) $("exDest").value = cur.out + (info.windows ? "\\" : "/") + t("js.ex.dossier");
}
function exFiltrer(){ if(EX.vue === "arbre") exRendre(); else renderFiles(); }
["exType", "exTaille", "exDate", "exStatut", "exTri"].forEach(id => { $(id).onchange = exFiltrer; });
$("exCherche").oninput = () => { clearTimeout(EX.minuteur); EX.minuteur = setTimeout(exFiltrer, 200); };

$("exArbre").onclick = e => {
  const k = e.target.closest(".exk");
  if(k){
    const ids = k.dataset.id != null ? [+k.dataset.id] : (exCache.get(k.dataset.k) || {ids: []}).ids;
    ids.forEach(id => k.checked ? EX.sel.add(id) : EX.sel.delete(id));
    return exRendre();
  }
  const d = e.target.closest(".exd");
  if(d){ EX.ouverts.has(d.dataset.k) ? EX.ouverts.delete(d.dataset.k) : EX.ouverts.add(d.dataset.k); return exRendre(); }
  const f = e.target.closest(".exf");
  if(f) exApercu(files[+f.dataset.id]);
};
$("exTout").onclick = () => { (exCache.get("") || {ids: []}).ids.forEach(id => EX.sel.add(id)); exRendre(); };
$("exAucun").onclick = () => { EX.sel.clear(); exRendre(); };

function exVue(v){
  EX.vue = v; show("exVue", v === "arbre"); show("galVue", v !== "arbre");
  $("exVueArbre").classList.toggle("on", v === "arbre"); $("exVueVign").classList.toggle("on", v !== "arbre");
  $("exVueArbre").setAttribute("aria-selected", v === "arbre"); $("exVueVign").setAttribute("aria-selected", v !== "arbre");
  if(v === "arbre") exRendre(); else renderFiles();
}
$("exVueArbre").onclick = () => exVue("arbre");
$("exVueVign").onclick = () => exVue("vign");

/* ═══════════ Aperçu dans le panneau latéral ═══════════ */
async function exApercu(f){
  if(!f) return;
  EX.cur = f.id;
  document.querySelectorAll("#exArbre .exr.fi").forEach(r => r.classList.toggle("cur", +r.querySelector(".exf").dataset.id === f.id));
  const url = fileUrl(f), kind = PREVIEW.includes(f.ext) ? "img" : MEDIA[f.ext];
  const meta = [human(f.size), stl(f.status) + (f.note ? " — " + f.note : ""), f.mtime ? new Date(f.mtime * 1000).toLocaleString(LOCALES[LANG]) : "",
    f.frags > 1 ? t("js.file.frags", {n: f.frags}) : "", f.origin || ""].filter(Boolean);
  const corps = kind === "img" ? `<img src="${url}" alt="">`
    : kind === "audio" ? `<audio controls src="${url}" data-tip="${esc(t("js.v.audio.tip"))}"></audio>`
    : kind === "video" ? `<video controls src="${url}" data-tip="${esc(t("js.v.video.tip"))}"></video>`
    : kind === "pdf" && !WEB ? `<iframe src="${url}" title="${esc(t("js.v.pdf"))}"></iframe>`
    : `<pre class="exhex" id="exPre">…</pre>`;
  $("exApercu").innerHTML = `<div class="exh"><b>${esc(exNom(f))}</b><span class="st ${f.status === "écrasé ?" ? "ecrase" : esc(f.status)}">${esc(stl(f.status))}</span></div>
    <div class="exb">${corps}</div><div class="exm">${meta.map(m => `<span>${esc(m)}</span>`).join("")}</div>
    <div class="row"><button class="btn" id="exGrand" data-tip="${esc(t("js.ex.agrandir.tip"))}">${esc(t("js.ex.agrandir"))}</button>
    <a class="btn ghost" href="${url}" target="_blank" rel="noopener" data-tip="${esc(t("visu.vOpen.tip"))}">${esc(t("visu.vOpen"))}</a></div>`;
  $("exGrand").onclick = () => openViewer(f);
  $("exApercu").querySelectorAll("img").forEach(i => { i.onerror = () => { i.replaceWith(document.createTextNode(t("js.ex.apercu_err"))); }; });
  if(kind || WEB) return;
  let r; try{ r = await api("/api/apercu?id=" + f.id); }catch(e){ r = null; }
  const pre = $("exPre"); if(!pre || EX.cur !== f.id) return;
  if(!r){ pre.textContent = t("js.ex.apercu_err"); return; }
  pre.className = r.mode === "texte" ? "extxt" : "exhex";
  pre.textContent = r.mode === "texte" ? r.texte : r.lignes.join("\n");
  const note = (r.mode === "hexa" ? t("js.ex.hexa") + " " : "") + (r.tronque ? t("js.ex.tronque") : "");
  if(note) pre.closest(".exb").insertAdjacentHTML("beforebegin", '<p class="exnote">' + esc(note) + '</p>');
}

/* ═══════════ Récupération sélective ═══════════ */
$("exGo").onclick = async () => {
  alertBox("exMsg", t("js.ex.encours"), "info"); $("exGo").disabled = true;
  try{
    const r = await api("/api/selection/recuperer", {ids: [...EX.sel].sort((a, b) => a - b), dest: $("exDest").value.trim()});
    alertBox("exMsg", t("js.ex.ok", {n: num(r.copies), d: r.dest, s: human(r.octets)})
      + (r.manquants.length ? " " + t("js.ex.manque", {n: num(r.manquants.length)}) : ""), r.manquants.length ? "warn" : "ok");
  }catch(e){ alertBox("exMsg", errMsg(e, "js.err.unknown")); }
  $("exGo").disabled = !EX.sel.size;
};
