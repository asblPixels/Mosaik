/* Mosaïk — Outil Santé du disque (SMART). */
/* ═══════════ Santé ═══════════ */
$("hRead").onclick = async () => {
  const cible = source, bouton = $("hRead");
  if(bouton.disabled || !cible) return;
  bouton.disabled = true;
  feedbackStart("health");
  $("hOut").innerHTML = '<div class="empty">' + esc(t("js.health.reading")) + '</div>';
  try{
    const resultat = await api("/api/health?dev=" + encodeURIComponent(cible));
    if(cible !== source || tool !== "health") return;
    lastHealth = resultat; renderHealth(lastHealth); renderTools();
    if(resultat.available) feedbackDone("health");
  }catch(e){
    if(cible === source && tool === "health") $("hOut").innerHTML = '<div class="alert show">' + esc(errMsg(e)) + "</div>";
  }finally{ bouton.disabled = false; }
};
function renderHealth(h){
  const lvl = {ok:"ok", warn:"warn", bad:"bad", info:"info"};
  let html = `<div class="verdict ${esc(h.verdict)}"><svg class="ic" style="width:34px;height:34px"><use href="#i-heart"/></svg><div><div class="big">${esc(h.title)}</div><p>${esc(h.advice)}</p></div></div>`;
  if(h.model) html += `<p class="muted small">${esc(h.model)}${h.serial ? " · " + esc(t("js.health.serial")) + " " + esc(h.serial) : ""} · ${esc(t("js.health.source"))} ${esc(h.source)}</p>`;
  if(h.items && h.items.length) html += `<table class="t"><tr><th>${esc(t("js.health.th1"))}</th><th>${esc(t("js.health.th2"))}</th><th>${esc(t("js.health.th3"))}</th></tr>` +
    h.items.map(i => `<tr><td><b>${esc(i.label)}</b></td><td><span class="badge ${lvl[i.level]}">${esc(i.value)}</span></td><td class="muted">${esc(i.explain)}</td></tr>`).join("") + "</table>";
  if(h.verdict === "critique" || h.verdict === "surveiller")
    html += `<div class="row" style="margin-top:14px"><button class="btn primary" id="hToImage" data-tip="${esc(t("js.health.toimage.tip"))}">${esc(t("js.health.toimage"))}</button></div>`;
  $("hOut").innerHTML = html;
}
document.addEventListener("click", e => { if(e.target.closest("#hToImage")){ tool = "image"; renderTools(); prepareTool(); } });
