/* Mosaïk — Rapport client. */
/* ═══════════ Rapport client ═══════════ */
function rPrep(){
  alertBox("rErr", "");
  $("rHealthS").textContent = lastHealth && lastHealth.available ? lastHealth.title : "non lue pendant cette session";
  $("rPartsS").textContent = pLast ? "table " + pLast.analysis.scheme + (pLast.candidates.length ? ", " + pLast.candidates.length + " partition(s) retrouvée(s)" : "") : "non analysées";
  $("rImageS").textContent = lastImage || "aucune image";
}
$("rGo").onclick = async () => {
  alertBox("rErr", "");
  try{
    const r = await api("/api/report/client", {client:$("rClient").value, technicien:$("rTech").value, notes:$("rNotes").value,
      health:$("rHealth").checked, partitions:$("rParts").checked, image:$("rImage").checked});
    $("rPath").textContent = r.path;
    window.open("/api/report/client?t=" + TOKEN, "_blank");
  }catch(e){ alertBox("rErr", e.erreur || "Erreur"); }
};
