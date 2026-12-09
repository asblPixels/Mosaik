/* Mosaïk — Outil Partitions : analyse, recherche, réparation sûre. */
/* ═══════════ Partitions ═══════════ */
let pDeep = false, pLast = null;
$("pDepth").onclick = e => { const b = e.target.closest("button[data-d]"); if(!b) return; pDeep = b.dataset.d === "1";
  document.querySelectorAll("#pDepth button").forEach(x => x.classList.toggle("on", x === b)); };
$("pAnalyze").onclick = async () => {
  alertBox("pErr", "");
  try{ const a = await api("/api/partitions/analyze", {source}); pLast = {analysis:a, candidates:[]}; $("pOut").innerHTML = partsHTML(a, []); }
  catch(e){ alertBox("pErr", errMsg(e)); }
};
$("pScan").onclick = async () => {
  alertBox("pErr", "");
  try{ await api("/api/partitions/scan", {source, deep:pDeep}); startRun("partitions"); }catch(e){ alertBox("pErr", errMsg(e)); }
};
function partsHTML(a, cands){
  const rows = a.partitions.map(p => `<tr><td>${esc(p.index)}</td><td>${esc(p.type)}${p.name ? " · " + esc(p.name) : ""}</td><td>${esc(p.fs || "—")} ${esc(p.label || "")}${p.fs_message ? `<div class="small muted">${esc(p.fs_message)}</div>` : ""}</td><td class="n">${human(p.start)}</td><td class="n">${human(p.size)}</td></tr>`).join("");
  let h = `<div class="row" style="margin-bottom:10px"><b>${esc(t("js.parts.table", {s: a.scheme}))}</b><span class="badge ${a.problems.length ? "bad" : "ok"}">${esc(a.problems.length ? t("js.parts.problems", {n: a.problems.length}) : t("js.parts.noproblem"))}</span>${a.gpt_backup ? '<span class="badge info">' + esc(t("js.parts.gptbackup")) + '</span>' : ""}</div>`;
  if(rows) h += `<table class="t"><tr><th>#</th><th>${esc(t("js.parts.type"))}</th><th>${esc(t("js.parts.fs"))}</th><th class="n">${esc(t("js.parts.start"))}</th><th class="n">${esc(t("js.parts.size"))}</th></tr>${rows}</table>`;
  h += a.problems.map(x => `<div class="alert warn show">${esc(x)}</div>`).join("") + a.notes.map(x => `<div class="alert info show">${esc(x)}</div>`).join("");
  const canBackup = a.scheme === "GPT" && a.gpt_backup && a.gpt_backup.header_ok && a.gpt_backup.entries_ok && a.problems.length;
  if(cands.length){
    h += `<h2 class="sec">${esc(t("js.parts.found"))}</h2><table class="t"><tr><th></th><th>${esc(t("js.parts.fs"))}</th><th class="n">${esc(t("js.parts.start"))}</th><th class="n">${esc(t("js.parts.size"))}</th><th>${esc(t("js.parts.foundby"))}</th></tr>` +
      cands.map((c, i) => `<tr><td><input type="checkbox" class="pc" data-i="${i}" ${c.overlaps ? "" : "checked"} data-tip="${esc(t("js.parts.include.tip"))}"></td><td>${esc(c.fs)} ${esc(c.label)}${c.overlaps ? ' <span class="badge warn">${esc(t("js.parts.overlap"))}</span>' : ""}</td><td class="n">${human(c.start)}</td><td class="n">${human(c.size)}</td><td class="small muted">${esc(c.found_by)}</td></tr>`).join("") + `</table>`;
  }
  if(cands.length || canBackup){
    const img = !sourceIsDevice;
    h += `<h2 class="sec">${esc(t("js.parts.repair"))}</h2><div class="grid2">
      <label class="f">${esc(t("js.parts.method"))}<select id="rpMode" data-tip="${esc(t("js.parts.method.tip"))}">
        ${canBackup ? `<option value="gpt-backup">${esc(t("js.parts.m.gptbackup"))}</option>` : ""}
        ${cands.length ? `<option value="mbr">${esc(t("js.parts.m.mbr"))}</option><option value="gpt">${esc(t("js.parts.m.gpt"))}</option>` : ""}</select></label>
      <label class="f">${esc(t("js.parts.target"))}<select id="rpTarget" data-tip="${esc(t("js.parts.target.tip"))}">
        <option value="export">${esc(t("js.parts.t.export"))}</option>${img ? '<option value="copy">' + esc(t("js.parts.t.copy")) + '</option>' : ""}<option value="image">${esc(t("js.parts.t.image"))}</option></select></label></div>
      <input type="text" id="rpImage" style="margin-top:10px" hidden placeholder="${esc(t("js.parts.imgpath"))}" data-tip="${esc(t("js.parts.imgpath.tip"))}">
      <div class="row" style="margin-top:12px"><button class="btn primary" id="rpGo" data-tip="${esc(t("js.parts.apply.tip"))}">${esc(t("js.parts.apply"))}</button></div>
      <div class="alert" id="rpMsg"></div>`;
  }
  return h;
}
document.addEventListener("change", e => {
  if(e.target.id !== "rpTarget") return;
  const choisirImage = e.target.value === "image";
  show("rpImage", choisirImage);
  if(choisirImage && !$("rpImageBrowse")) boutonParcourir("rpImage", "file");
  if($("rpImageBrowse")) show("rpImageBrowse", choisirImage);
});
document.addEventListener("click", async e => {
  if(!e.target.closest("#rpGo") || !pLast) return;
  const chosen = [...document.querySelectorAll(".pc:checked")].map(x => pLast.candidates[+x.dataset.i]);
  const requete = {source, mode:$("rpMode").value, target:$("rpTarget").value, image:($("rpImage")||{}).value || "", chosen};
  if(requete.target === "image" && requete.image &&
     !await confirmerEcriture(t("js.parts.apply"), requete.image)) return;
  try{
    const r = await api("/api/partitions/repair", requete);
    alertBox("rpMsg", r.summary + " " + r.message, "ok");
  }catch(err){ alertBox("rpMsg", errMsg(err)); }
});
