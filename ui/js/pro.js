/* Mosaïk — outils avancés (RAID, clonage, déverrouillage, destruction certifiée…) et mini-moniteur
   CPU / RAM / température. Tout est gratuit depuis la 6.0 : plus de licence ni de version Pro. */
let proTimer = 0;

function proInit(){
  if(WEB) return;
  const close = () => { $("proModal").classList.remove("show"); $("destBox").innerHTML = ""; clearInterval(dest.timer); };  // efface aussi une clé saisie
  $("proClose").addEventListener("click", close);
  document.addEventListener("keydown", e => { if(e.key === "Escape") close(); });
  proWatch(); proTimer = setInterval(proWatch, 2000);
}

// Un outil s'ouvre dans la fenêtre « Outil ».
function proPane(){ $("proModal").classList.add("show"); $("proClose").focus(); }

async function proWatch(){
  let s;
  try{ s = await api("/api/pro/surveillance"); }catch(e){ show("proMon", false); return; }
  const n = v => v == null ? "–" : Math.round(v), m = $("proMon"), niv = s.niveau || "ok";
  const vit = s.en_pause ? "En pause" : niv === "critique" ? "Bridé 40 %" : niv === "avertissement" ? "Vitesse 75 %" : "Pleine vitesse";
  m.className = "kpi promon " + niv;
  m.innerHTML = `<i class="dot"></i><b class="t-${niv}">${vit}</b> · CPU <b>${n(s.cpu)} %</b> · RAM <b>${n(s.ram)} %</b>`
    + ` · Proc. <b class="t-${s.niv_cpu || "ok"}">${n(s.temp_cpu)} °C</b> · Disque <b class="t-${s.niv_disque || "ok"}">${n(s.temp_disque)} °C</b>`;
  m.setAttribute("data-tip", (s.message || "") + " Vert : pleine vitesse. Orange : vitesse réduite à 75 %. Rouge : vitesse bridée à 40 % pour soulager processeur, mémoire et disque ; au-delà, pause jusqu'au refroidissement. « – » : capteur indisponible sur ce PC.");
  show(m, true);
}

proInit();

/* Destruction certifiée (Pro) : 4 étapes guidées, données fournies par /api/pro/destruction/ecran. */
const METHODES_PHYS = ["perçage", "broyage", "démagnétisation", "désintégration", "autre"];
let dest = {etapes: [], i: 0, dossier: "", token: "", timer: 0};

async function destOpen(){
  try{ dest.etapes = (await api("/api/pro/destruction/ecran")).etapes; }catch(e){ return; }
  Object.assign(dest, {i: 0, dossier: "", token: ""}); proPane(); destStep();
}

function destVal(k){ const e = $("dest_" + k); return e ? e.value.trim() : ""; }
function destNote(msg, kind){ alertBox("destNote", msg, kind || "warn"); }

function destStep(){
  const e = dest.etapes[dest.i];
  const field = ([k, l, a]) => k === "emetteur" ? "" : `<label class="dest-f" data-tip="${esc(a)}"><span>${esc(l)}</span>` +
    (k === "methode" ? `<select id="dest_methode" data-tip="${esc(a)}">${METHODES_PHYS.map(m => `<option>${m}</option>`).join("")}</select>`
     : k === "method" ? `<select id="dest_method" data-tip="${esc(a)}"></select>` : `<input id="dest_${k}" data-tip="${esc(a)}" autocomplete="off" spellcheck="false">`) + `</label>`;
  $("destBox").innerHTML = `<h3>${esc(e.titre)}</h3><p>${esc(e.aide)}</p>${e.champs.map(field).join("")}
    <div class="alert" id="destNote"></div><pre class="dest-info" id="destInfo"></pre><div class="pro-acts" id="destActs"></div>`;
  const acts = {
    identification: [["Lire le disque", destIdent]],
    purge: [["Préparer", () => destPurge("plan")], ["Lancer l'effacement", () => destPurge("start")], ["Purge impossible", () => destPurge("ignorer")]],
    physique: [["Enregistrer", destPhys]],
    certificat: [["Émettre le certificat", destCert]],
  }[e.id];
  $("destActs").innerHTML = acts.map(([t], i) => `<button class="btn" data-i="${i}" data-tip="${esc(t)}">${esc(t)}</button>`).join("");
  $("destActs").querySelectorAll("button").forEach(b => b.addEventListener("click", acts[+b.dataset.i][1]));
}

async function destPost(etape, body){
  try{ return await api("/api/pro/destruction/" + etape, Object.assign({dossier: dest.dossier}, body)); }
  catch(e){ destNote((e && e.erreur) || "Erreur inattendue."); return null; }
}
function destNext(){ dest.i++; destStep(); if(dest.etapes[dest.i] && dest.etapes[dest.i].id === "purge") destPurge("plan"); }  // méthodes proposées d'emblée


async function destIdent(){
  const r = await destPost("identification", {device: destVal("device"), inventaire: destVal("inventaire"), origine: destVal("origine"), photo: destVal("photo")});
  if(!r) return;
  dest.dossier = r.dossier; const d = r.identification;
  destNext();
  $("destInfo").textContent = `Disque : ${d.modele} · n° ${String(d.serie || "?").replace(/[\u0000-\u001f\u007f-\u009f\ufffd]/g, "").trim() || "?"} · ${human(d.capacite)}${d.ssd ? " · SSD" : ""}`;
}

async function destPurge(action){
  const body = {action};
  if(action === "plan") body.method = destVal("method") || null;
  if(action === "start"){ body.token = dest.token; body.confirm = destVal("confirm"); }
  if(action === "ignorer") body.motif = destVal("motif");
  const r = await destPost("purge", body);
  if(!r) return;
  if(action === "plan"){
    dest.token = r.token || "";
    const sel = $("dest_method"), cur = sel.value;
    sel.innerHTML = (r.choices || []).map(c => `<option value="${esc(c.id)}">${esc(c.label)}</option>`).join("");
    if(cur) sel.value = cur;
    $("destInfo").textContent = [r.label, r.guarantee, ...(r.problems || []).map(p => "⚠ " + p),
      r.confirm_phrase ? "Phrase à taper : " + r.confirm_phrase : "", r.zones ? `Zones cachées : HPA ${r.zones.hpa} · DCO ${r.zones.dco}` : ""].filter(Boolean).join("\n");
    return;
  }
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
  destNote("Certificat " + r.numero + " émis et inscrit au registre.", "ok");
  $("destInfo").textContent = `N° ${r.numero}\nSHA-256 : ${r.sha256}\nFichier : ${r.pdf}`;
  try{
    const f = await api("/api/pro/destruction/pdf?numero=" + encodeURIComponent(r.numero));
    const bin = Uint8Array.from(atob(f.pdf_base64), c => c.charCodeAt(0));
    $("destActs").innerHTML = `<a class="btn" id="destPdf" data-tip="Enregistre le certificat PDF sur ce PC.">Télécharger le PDF</a>`;
    $("destPdf").href = URL.createObjectURL(new Blob([bin], {type: "application/pdf"})); $("destPdf").download = f.nom;
  }catch(e){}
}

/* Écran générique d'un outil Pro : champs et actions décrits par le module Pro (aucun HTML venu de lui). */
// Liste des disques proposée dans les champs « volume », « source », « destination »… (on choisit ou on tape).
function devList(){
  return `<datalist id="devList">${(devices || []).map(d => `<option value="${esc(d.path)}">${esc((d.model || d.label || d.name) + " · " + human(d.size))}</option>`).join("")}</datalist>`;
}
async function outilOpen(id){
  let e;
  try{ e = await api("/api/pro/outil/ecran?id=" + encodeURIComponent(id)); }catch(x){ return; }
  proPane();
  $("destBox").innerHTML = devList() + `<h3>${esc(e.titre)}</h3><p>${esc(e.aide)}</p>` + e.champs.map(c =>
    `<label class="dest-f" data-tip="${esc(c.aide || "")}"><span>${esc(c.label)}</span><input id="out_${esc(c.id)}" type="${c.type === "password" ? "password" : "text"}"${/^(volume|source|destination|disque|membres?)$/.test(c.id) ? ' list="devList"' : ""} data-tip="${esc(c.aide || "")}" autocomplete="off" spellcheck="false"></label>`).join("")
    + `<div class="alert" id="destNote"></div><pre class="dest-info" id="destInfo"></pre><div class="pro-acts">`
    + e.actions.map(a => `<button class="btn" data-act="${esc(a.id)}" data-tip="${esc(a.aide || "")}">${esc(a.label)}</button>`).join("") + `</div>`;
  $("destBox").querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", async () => {
    const valeurs = {};
    e.champs.forEach(c => valeurs[c.id] = $("out_" + c.id).value);
    b.disabled = true;
    let r;
    try{ r = await api("/api/pro/outil/action", {id, action: b.dataset.act, valeurs}); }catch(x){ r = {ok: false, message: (x && x.erreur) || "Erreur inattendue."}; }
    b.disabled = false;
    alertBox("destNote", r.message || "", r.ok ? "ok" : "warn");
    $("destInfo").textContent = (r.lignes || []).join("\n");
  }));
}
