/* Mosaïk — outils avancés (RAID, clonage, déverrouillage, destruction certifiée…) et mini-moniteur
   CPU / RAM / température. Tout est gratuit depuis la 6.0 : plus de licence ni de version Pro. */
let proLecture = false, proContenu = "";

function proInit(){
  if(WEB) return;
  const close = () => { $("proModal").classList.remove("show"); $("destBox").innerHTML = ""; clearInterval(dest.timer); };  // efface aussi une clé saisie
  $("proClose").addEventListener("click", close);
  document.addEventListener("keydown", e => { if(e.key === "Escape") close(); });
  proWatch(); setInterval(proWatch, 2000);
}

// Un outil s'ouvre dans la fenêtre « Outil ».
function proPane(){ $("proModal").classList.add("show"); $("proClose").focus(); }

async function proWatch(){
  if(document.hidden || proLecture) return;
  proLecture = true;
  let s;
  try{ s = await api("/api/pro/surveillance"); }catch(e){ show("proMon", false); return; }
  finally{ proLecture = false; }
  const n = v => v == null ? "–" : Math.round(v), m = $("proMon"), niv = s.niveau || "ok";
  const vit = t(s.en_pause ? "js.mon.pause" : niv === "critique" ? "js.mon.crit" : niv === "avertissement" ? "js.mon.warn" : "js.mon.full");
  m.className = "kpi promon " + niv;
  const contenu = `<span><i class="dot"></i><b class="t-${niv}">${esc(vit)}</b></span>`
    + `<span>CPU <b>${n(s.cpu)} %</b></span><span>RAM <b>${n(s.ram)} %</b></span>`
    + `<span>${esc(t("js.mon.cpu"))} <b class="t-${s.niv_cpu || "ok"}">${n(s.temp_cpu)} °C</b></span>`
    + `<span>${esc(t("js.mon.disk"))} <b class="t-${s.niv_disque || "ok"}">${n(s.temp_disque)} °C</b></span>`;
  if(proContenu !== contenu){ m.innerHTML = contenu; proContenu = contenu; }
  m.setAttribute("data-tip", (s.message || "") + " " + t("js.mon.legend"));
  show(m, true);
}

proInit();

/* Destruction certifiée (Pro) : 4 étapes guidées, données fournies par /api/pro/destruction/ecran. */
const METHODES_PHYS = ["perçage", "broyage", "démagnétisation", "désintégration", "autre"];
const PHYS_LBL = {"perçage":"js.phys.percage", "broyage":"js.phys.broyage", "démagnétisation":"js.phys.demagnetisation", "désintégration":"js.phys.desintegration", "autre":"js.phys.autre"};
let dest = {etapes: [], i: 0, dossier: "", token: "", timer: 0};

async function destOpen(){
  try{ dest.etapes = (await api("/api/pro/destruction/ecran")).etapes; }catch(e){ return; }
  Object.assign(dest, {i: 0, dossier: "", token: "", device: ""}); proPane(); destStep();
}

function destVal(k){ const e = $("dest_" + k); return e ? e.value.trim() : ""; }
function destNote(msg, kind){ alertBox("destNote", msg, kind || "warn"); }

function destStep(){
  const e = dest.etapes[dest.i];
  const field = ([k, l, a]) => k === "emetteur" ? "" : `<label class="dest-f" data-tip="${esc(a)}"><span>${esc(l)}</span>` +
    (k === "methode" ? `<select id="dest_methode" data-tip="${esc(a)}">${METHODES_PHYS.map(m => `<option value="${m}">${esc(t(PHYS_LBL[m]))}</option>`).join("")}</select>`
     : k === "method" ? `<select id="dest_method" data-tip="${esc(a)}"></select>` : `<input id="dest_${k}" data-tip="${esc(a)}" autocomplete="off" spellcheck="false">`) + `</label>`;
  $("destBox").innerHTML = `<h3>${esc(e.titre)}</h3><p>${esc(e.aide)}</p>${e.champs.map(field).join("")}
    <div class="alert" id="destNote"></div><pre class="dest-info" id="destInfo"></pre><div class="pro-acts" id="destActs"></div>`;
  boutonParcourir("dest_photo", "file");
  const acts = {
    identification: [["js.dest.a.read", destIdent]],
    purge: [["js.dest.a.plan", () => destPurge("plan")], ["js.dest.a.zones", () => destPurge("zones")], ["js.dest.a.start", () => destPurge("start")], ["js.dest.a.skip", () => destPurge("ignorer")]],
    physique: [["js.dest.a.save", destPhys]],
    certificat: [["js.dest.a.cert", destCert]],
  }[e.id];
  $("destActs").innerHTML = acts.map(([lbl], i) => `<button class="btn" data-i="${i}" data-tip="${esc(t(lbl))}">${esc(t(lbl))}</button>`).join("");
  $("destActs").querySelectorAll("button").forEach(b => b.addEventListener("click", acts[+b.dataset.i][1]));
}

async function destPost(etape, body){
  try{ return await api("/api/pro/destruction/" + etape, Object.assign({dossier: dest.dossier}, body)); }
  catch(e){ destNote(errMsg(e, "js.err.unexpected")); return null; }
}
function destNext(){ dest.i++; destStep(); if(dest.etapes[dest.i] && dest.etapes[dest.i].id === "purge") destPurge("plan"); }  // méthodes proposées d'emblée


async function destIdent(){
  const device = destVal("device");
  const r = await destPost("identification", {device, inventaire: destVal("inventaire"), origine: destVal("origine"), photo: destVal("photo")});
  if(!r) return;
  dest.dossier = r.dossier; dest.device = device; const d = r.identification;
  destNext();
  $("destInfo").textContent = t("js.dest.disk", {m: d.modele, s: String(d.serie || "?").replace(/[\u0000-\u001f\u007f-\u009f\ufffd]/g, "").trim() || "?", c: human(d.capacite)}) + (d.ssd ? " · SSD" : "");
}

async function destPurge(action){
  const body = {action};
  if(action === "plan") body.method = destVal("method") || null;
  if(action === "zones") body.confirm = destVal("confirm");
  if(action === "start"){ body.token = dest.token; body.confirm = destVal("confirm"); }
  if(action === "ignorer") body.motif = destVal("motif");
  if(["zones", "start"].includes(action) &&
     !await confirmerEcriture(t(action === "zones" ? "js.dest.a.zones" : "js.dest.a.start"),
       dest.device || "")) return;
  const r = await destPost("purge", body);
  if(!r) return;
  if(action === "plan"){
    dest.token = r.token || "";
    const sel = $("dest_method"), cur = sel.value;
    sel.innerHTML = (r.choices || []).map(c => `<option value="${esc(c.id)}">${esc(c.label)}</option>`).join("");
    if(cur) sel.value = cur;
    $("destInfo").textContent = [r.label, r.guarantee, ...(r.problems || []).map(p => "⚠ " + p),
      r.confirm_phrase ? t("js.dest.phrase", {p: r.confirm_phrase}) : "", r.zones ? t("js.dest.zones", {a: r.zones.hpa, b: r.zones.dco}) : "", r.zones && r.zones.note || ""].filter(Boolean).join("\n");
    return;
  }
  if(action === "zones"){ $("destInfo").textContent = t("js.dest.zones", {a: r.zones.hpa, b: r.zones.dco}) + (r.zones.note ? "\n" + r.zones.note : ""); return; }
  if(r.purge){ clearInterval(dest.timer); destNext(); return; }
  const p = r.progress;
  $("destInfo").textContent = (r.message || r.state || "") + (p ? ` · ${p.pct || 0} %` : "");
  clearInterval(dest.timer);
  if(r.state === "effacement") dest.timer = setInterval(() => destPurge("status"), 2000);
}

async function destPhys(){
  const r = await destPost("physique", {methode: destVal("methode"), precision: destVal("precision"), photo: destVal("photo"),
    operateur: destVal("operateur"), temoin: destVal("temoin"), date: destVal("date") || undefined});
  if(r) destNext();
}

async function destCert(){
  const r = await destPost("certificat", {destination: destVal("destination")});
  if(!r) return;
  destNote(t("js.dest.issued", {n: r.numero}), "ok");
  $("destInfo").textContent = t("js.dest.certinfo", {n: r.numero, h: r.sha256, f: r.pdf});
  try{
    const f = await api("/api/pro/destruction/pdf?numero=" + encodeURIComponent(r.numero));
    const bin = Uint8Array.from(atob(f.pdf_base64), c => c.charCodeAt(0));
    $("destActs").innerHTML = `<a class="btn" id="destPdf" data-tip="${esc(t("js.dest.pdf.tip"))}">${esc(t("js.dest.pdf"))}</a>`;
    $("destPdf").href = URL.createObjectURL(new Blob([bin], {type: "application/pdf"})); $("destPdf").download = f.nom;
  }catch(e){}
}

/* Écran générique d'un outil Pro : champs et actions décrits par le module Pro (aucun HTML venu de lui). */
// Liste des disques proposée dans les champs « volume », « source », « destination »… (on choisit ou on tape).
function devList(){
  return `<datalist id="devList">${(devices || []).map(d => `<option value="${esc(d.path)}">${esc((d.model || d.label || d.name) + " · " + human(d.size))}</option>`).join("")}</datalist>`;
}
const fichiersOutils = {
  reparation: ["fichier", "reference"], certificat_logo: ["logo"], clonage: ["fichier"],
  partitions: ["fichier"], journal_usn: ["source"], raid_nas: ["membres"], dechiffrement: ["volume"]
};
function choixDisque(champ, filtre){
  if(!champ) return;
  const ancre = champ.closest("label") || champ;
  const label = esc(t("js.choice.drive"));
  ancre.insertAdjacentHTML("afterend", `<select class="btn choix-parcourir" aria-label="${label}" data-tip="${label}"></select>`);
  const choix = ancre.nextElementSibling;
  choix.append(new Option(t("js.choice.drive"), ""));
  for(const d of devices.filter(filtre)){
    choix.append(new Option([d.model || d.label || d.name, d.path, human(d.size)].join(" · "), champ.id === "out_volume" && info.windows ? d.mount || d.path : d.path));
  }
  choix.onchange = () => {
    if(!choix.value) return;
    champ.value = champ.id === "out_volume" && info.windows ? choix.value.slice(0, 2) : choix.value;
    champ.dispatchEvent(new Event("input", {bubbles:true}));
  };
}
async function outilOpen(id, pre){
  let e;
  try{ e = await api("/api/pro/outil/ecran?id=" + encodeURIComponent(id)); }catch(x){ return; }
  proPane();
  $("destBox").innerHTML = devList() + `<h3>${esc(e.titre)}</h3><p>${esc(e.aide)}</p>` + e.champs.map(c =>
    `<label class="dest-f" data-tip="${esc(c.aide || "")}"><span>${esc(c.label)}</span><small class="muted">${esc(c.aide || "")}</small>${c.type === "textarea"
      ? `<textarea id="out_${esc(c.id)}" rows="4" data-tip="${esc(c.aide || "")}" spellcheck="false"></textarea>`
      : `<input id="out_${esc(c.id)}" type="${c.type === "password" ? "password" : "text"}"${/^(volume|source|destination|disque|membres?)$/.test(c.id) ? ' list="devList"' : ""} data-tip="${esc(c.aide || "")}" autocomplete="off" spellcheck="false">`}</label>`).join("")
    + `<div class="alert" id="destNote"></div><pre class="dest-info" id="destInfo"></pre><div class="pro-acts">`
    + e.actions.map(a => `<button class="btn" data-act="${esc(a.id)}" data-tip="${esc(a.aide || "")}">${esc(a.label)}</button>`).join("") + `</div>`;
  Object.keys(pre || {}).forEach(k => { const i = $("out_" + k); if(i) i.value = pre[k]; });
  for(const c of e.champs){
    if(id === "artefacts" && c.id === "source") boutonParcourir("out_source", "file");
    if(c.id === "dossier") boutonParcourir("out_dossier", "folder");
    if((fichiersOutils[id] || []).includes(c.id)) boutonParcourir("out_" + c.id, "file", c.id === "membres");
  }
  if(id === "clonage" || id === "partitions"){
    for(const nom of ["source", "destination"]) choixDisque($("out_" + nom), d => d.type === "disk");
    choixDisque($("out_volume"), d => d.type === "part" && (!info.windows || /^[A-Za-z]:[\\/]?$/.test(d.mount || d.path)));
  } else if(id === "journal_usn" || id === "dechiffrement"){
    choixDisque($("out_source"), () => true);
    choixDisque($("out_volume"), d => d.type === "part" && (!info.windows || /^[A-Za-z]:[\\/]?$/.test(d.mount || d.path)));
  }
  const systeme = $("out_systeme");
  if(systeme){
    const label = esc(t("js.choice.filesystem"));
    systeme.insertAdjacentHTML("afterend", `<select aria-label="${label}" data-tip="${label}"></select>`);
    const select = systeme.nextElementSibling;
    select.id = systeme.id;
    select.append(new Option(t("js.choice.filesystem"), ""), ...["NTFS", "exFAT", "FAT32"].map(fs => new Option(fs, fs)));
    select.value = select.options[0].value;
    systeme.remove();
  }
  $("destBox").querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", async () => {
    const valeurs = {};
    e.champs.forEach(c => valeurs[c.id] = $("out_" + c.id).value);
    b.disabled = true;
    if(["cloner", "formater"].includes(b.dataset.act) && valeurs.confirmation &&
       !await confirmerEcriture(b.textContent, valeurs.destination && b.dataset.act === "cloner"
         ? valeurs.source + " → " + valeurs.destination : valeurs.volume)){
      b.disabled = false;
      return;
    }
    let r;
    try{ r = await api("/api/pro/outil/action", {id, action: b.dataset.act, valeurs}); }catch(x){ r = {ok: false, message: errMsg(x, "js.err.unexpected")}; }
    b.disabled = false;
    alertBox("destNote", r.message || "", r.ok ? "ok" : "warn");
    $("destInfo").textContent = (r.lignes || []).join("\n");
    Object.entries(r.valeurs || {}).forEach(([k, v]) => { const f = $("out_" + k); if(f){ f.value = v; f.dispatchEvent(new Event("input")); } });
  }));
}
