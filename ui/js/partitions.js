/* Mosaïk — Outil Partitions : analyse, recherche, réparation sûre. */
/* ═══════════ Partitions ═══════════ */
let pDeep = false, pLast = null;
$("pDepth").onclick = e => { const b = e.target.closest("button[data-d]"); if(!b) return; pDeep = b.dataset.d === "1";
  document.querySelectorAll("#pDepth button").forEach(x => x.classList.toggle("on", x === b)); };
$("pAnalyze").onclick = async () => {
  alertBox("pErr", "");
  try{ const a = await api("/api/partitions/analyze", {source}); pLast = {analysis:a, candidates:[]}; $("pOut").innerHTML = partsHTML(a, []); }
  catch(e){ alertBox("pErr", e.erreur || "Erreur"); }
};
$("pScan").onclick = async () => {
  alertBox("pErr", "");
  try{ await api("/api/partitions/scan", {source, deep:pDeep}); startRun(); }catch(e){ alertBox("pErr", e.erreur || "Erreur"); }
};
function partsHTML(a, cands){
  const rows = a.partitions.map(p => `<tr><td>${esc(p.index)}</td><td>${esc(p.type)}${p.name ? " · " + esc(p.name) : ""}</td><td>${esc(p.fs || "—")} ${esc(p.label || "")}${p.fs_message ? `<div class="small muted">${esc(p.fs_message)}</div>` : ""}</td><td class="n">${human(p.start)}</td><td class="n">${human(p.size)}</td></tr>`).join("");
  let h = `<div class="row" style="margin-bottom:10px"><b>Table : ${esc(a.scheme)}</b><span class="badge ${a.problems.length ? "bad" : "ok"}">${a.problems.length ? a.problems.length + " anomalie(s)" : "aucune anomalie"}</span>${a.gpt_backup ? '<span class="badge info">GPT de secours trouvée</span>' : ""}</div>`;
  if(rows) h += `<table class="t"><tr><th>#</th><th>Type</th><th>Système de fichiers</th><th class="n">Début</th><th class="n">Taille</th></tr>${rows}</table>`;
  h += a.problems.map(x => `<div class="alert warn show">${esc(x)}</div>`).join("") + a.notes.map(x => `<div class="alert info show">${esc(x)}</div>`).join("");
  const canBackup = a.scheme === "GPT" && a.gpt_backup && a.gpt_backup.header_ok && a.gpt_backup.entries_ok && a.problems.length;
  if(cands.length){
    h += `<h2 class="sec">Partitions retrouvées</h2><table class="t"><tr><th></th><th>Système de fichiers</th><th class="n">Début</th><th class="n">Taille</th><th>Trouvée par</th></tr>` +
      cands.map((c, i) => `<tr><td><input type="checkbox" class="pc" data-i="${i}" ${c.overlaps ? "" : "checked"} data-tip="Inclure cette partition dans la nouvelle table. Décochez les doublons ou les anciennes partitions qui se chevauchent."></td><td>${esc(c.fs)} ${esc(c.label)}${c.overlaps ? ' <span class="badge warn">chevauchement</span>' : ""}</td><td class="n">${human(c.start)}</td><td class="n">${human(c.size)}</td><td class="small muted">${esc(c.found_by)}</td></tr>`).join("") + `</table>`;
  }
  if(cands.length || canBackup){
    const img = !sourceIsDevice;
    h += `<h2 class="sec">Réparer (sans jamais écrire sur le disque)</h2><div class="grid2">
      <label class="f">Méthode<select id="rpMode" data-tip="GPT depuis la copie de secours : restaure la table principale à l'identique. Nouveau MBR / nouvelle GPT : reconstruit une table avec les partitions cochées.">
        ${canBackup ? '<option value="gpt-backup">Restaurer la GPT depuis sa copie de secours</option>' : ""}
        ${cands.length ? '<option value="mbr">Nouveau MBR avec les partitions cochées (max. 4, &lt; 2 Tio)</option><option value="gpt">Nouvelle GPT avec les partitions cochées</option>' : ""}</select></label>
      <label class="f">Où écrire la table réparée<select id="rpTarget" data-tip="Exporter : fichiers .bin et mode d'emploi, rien n'est modifié. Copie : Mosaïk duplique l'image puis répare la copie. Autre image : un clone que vous avez déjà fait.">
        <option value="export">Exporter en fichiers (.bin + mode d'emploi)</option>${img ? '<option value="copy">Réparer une copie de cette image</option>' : ""}<option value="image">Écrire dans une image (clone) existante</option></select></label></div>
      <input type="text" id="rpImage" style="margin-top:10px" hidden placeholder="Chemin du clone (.img) à réparer" data-tip="Fichier image (clone du disque) dans lequel écrire la table réparée. Jamais le disque lui-même.">
      <div class="row" style="margin-top:12px"><button class="btn primary" id="rpGo" data-tip="Préparer et appliquer la réparation sur la cible choisie. Le disque analysé n'est jamais modifié.">Appliquer la réparation</button></div>
      <div class="alert" id="rpMsg"></div>`;
  }
  return h;
}
document.addEventListener("change", e => { if(e.target.id === "rpTarget") show("rpImage", e.target.value === "image"); });
document.addEventListener("click", async e => {
  if(!e.target.closest("#rpGo") || !pLast) return;
  const chosen = [...document.querySelectorAll(".pc:checked")].map(x => pLast.candidates[+x.dataset.i]);
  try{
    const r = await api("/api/partitions/repair", {source, mode:$("rpMode").value, target:$("rpTarget").value, image:($("rpImage")||{}).value || "", chosen});
    alertBox("rpMsg", r.summary + " " + r.message, "ok");
  }catch(err){ alertBox("rpMsg", err.erreur || "Erreur"); }
});
