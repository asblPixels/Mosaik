/* Page À propos : liste complète des formats retrouvés par signature (aucun « … »). */
async function formatsListe(){
  const box = document.getElementById("fmtListe");
  if(!box || box.dataset.ok) return;
  try{
    const r = await (await api("/api/formats")).json();
    document.getElementById("fmtTotal").textContent = r.total;
    box.innerHTML = r.groupes.map(g => '<p><b>' + esc(g.nom) + '</b> (' + g.ext.length + ') : '
      + g.ext.map(e => esc(e.toUpperCase())).join(", ") + '</p>').join("");
    box.dataset.ok = "1";
  }catch(e){}
}
addEventListener("load", formatsListe);
