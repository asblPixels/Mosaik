/* Mosaïk — Outil Santé du disque (SMART). */
/* ═══════════ Santé ═══════════ */
$("hRead").onclick = async () => {
  $("hOut").innerHTML = '<div class="empty">Lecture des compteurs du disque…</div>';
  try{ lastHealth = await api("/api/health?dev=" + encodeURIComponent(source)); renderHealth(lastHealth); renderTools(); }
  catch(e){ $("hOut").innerHTML = '<div class="alert show">' + esc(e.erreur || "Erreur") + "</div>"; }
};
function renderHealth(h){
  const lvl = {ok:"ok", warn:"warn", bad:"bad", info:"info"};
  let html = `<div class="verdict ${esc(h.verdict)}"><svg class="ic" style="width:34px;height:34px"><use href="#i-heart"/></svg><div><div class="big">${esc(h.title)}</div><p>${esc(h.advice)}</p></div></div>`;
  if(h.model) html += `<p class="muted small">${esc(h.model)}${h.serial ? " · n° " + esc(h.serial) : ""} · source : ${esc(h.source)}</p>`;
  if(h.items && h.items.length) html += `<table class="t"><tr><th>Indicateur</th><th>Valeur</th><th>Ce que ça veut dire</th></tr>` +
    h.items.map(i => `<tr><td><b>${esc(i.label)}</b></td><td><span class="badge ${lvl[i.level]}">${esc(i.value)}</span></td><td class="muted">${esc(i.explain)}</td></tr>`).join("") + "</table>";
  if(h.verdict === "critique" || h.verdict === "surveiller")
    html += `<div class="row" style="margin-top:14px"><button class="btn primary" id="hToImage" data-tip="Passer directement à l'outil « Image disque » pour copier ce disque fragile avant toute récupération.">Faire une image disque maintenant</button></div>`;
  $("hOut").innerHTML = html;
}
document.addEventListener("click", e => { if(e.target.closest("#hToImage")){ tool = "image"; renderTools(); prepareTool(); } });
