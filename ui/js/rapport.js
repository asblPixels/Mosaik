/* Mosaïk — Rapport client. */
/* ═══════════ Rapport client ═══════════ */
function rPrep(){
  alertBox("rErr", "");
  $("rHealthS").textContent = lastHealth && lastHealth.available ? lastHealth.title : t("js.rap.health.none");
  $("rPartsS").textContent = pLast ? t("js.rap.parts.table", {s: pLast.analysis.scheme}) + (pLast.candidates.length ? ", " + t("js.rap.parts.found", {n: pLast.candidates.length}) : "") : t("js.rap.parts.none");
  $("rImageS").textContent = lastImage || t("js.rap.image.none");
}
$("rDevis").onchange = () => show("rDevisBox", $("rDevis").checked);
// « description ; quantité ; prix » par ligne (le serveur valide et calcule les montants)
function rDevisLignes(){
  return $("rDevisL").value.split("\n").map(l => l.split(";")).filter(p => p.join("").trim())
    .map(p => ({desc:(p[0] || "").trim(), qte:(p[1] || "").trim(), pu:(p[2] || "").trim()}));
}
$("rGo").onclick = async () => {
  alertBox("rErr", "");
  try{
    const r = await api("/api/report/client", {client:$("rClient").value, technicien:$("rTech").value, notes:$("rNotes").value,
      health:$("rHealth").checked, partitions:$("rParts").checked, image:$("rImage").checked,
      historique:$("rHisto").checked, devis:$("rDevis").checked ? {lignes:rDevisLignes(), tva:$("rTva").checked} : null});
    $("rPath").textContent = r.path;
    window.open("/api/report/client?t=" + TOKEN, "_blank");
  }catch(e){ alertBox("rErr", errMsg(e)); }
};
