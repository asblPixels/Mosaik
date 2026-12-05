/* Mosaïk — Rapport client. */
/* ═══════════ Rapport client ═══════════ */
function rPrep(){
  alertBox("rErr", "");
  $("rHealthS").textContent = lastHealth && lastHealth.available ? lastHealth.title : t("js.rap.health.none");
  $("rPartsS").textContent = pLast ? t("js.rap.parts.table", {s: pLast.analysis.scheme}) + (pLast.candidates.length ? ", " + t("js.rap.parts.found", {n: pLast.candidates.length}) : "") : t("js.rap.parts.none");
  $("rImageS").textContent = lastImage || t("js.rap.image.none");
}
$("rGo").onclick = async () => {
  alertBox("rErr", "");
  try{
    const r = await api("/api/report/client", {client:$("rClient").value, technicien:$("rTech").value, notes:$("rNotes").value,
      health:$("rHealth").checked, partitions:$("rParts").checked, image:$("rImage").checked});
    $("rPath").textContent = r.path;
    window.open("/api/report/client?t=" + TOKEN, "_blank");
  }catch(e){ alertBox("rErr", errMsg(e)); }
};
