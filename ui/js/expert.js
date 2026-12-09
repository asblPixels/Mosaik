/* Mosaïk — Mode avancé : zone du disque à analyser, propriétés du disque et des volumes, sessions d'analyse
   (.mosaik) et grille visuelle du RAID. Tout est en lecture seule sur le disque analysé. */

// Zone à analyser en octets ({debut, taille}, 0 = tout) ; null si une valeur est invalide.
function hubZone(){
  const u = +$("hZoneUnite").value || 1048576, d = $("hZoneDebut").value.trim(), n = $("hZoneTaille").value.trim();
  const debut = d === "" ? 0 : Math.floor(+d * u), taille = n === "" ? 0 : Math.floor(+n * u);
  if(!isFinite(debut) || !isFinite(taille) || debut < 0 || taille < 0) return null;
  return {debut, taille};
}

/* ═══════════ Propriétés du disque / des volumes ═══════════ */
const exTable = lignes => `<table class="t props">${lignes.map(([k, v]) => `<tr><th>${esc(k)}</th><td class="mono">${esc(v)}</td></tr>`).join("")}</table>`;
$("hProps").onclick = async () => {
  if(!source) return alertBox("hErr", t("js.hub.err.pick"));
  proPane();
  $("destBox").innerHTML = `<h3>${esc(t("js.props.title"))}</h3><p>${esc(t("js.props.lead", {s: sourceLabel}))}</p><div id="propsOut" class="muted">${esc(t("js.props.read"))}</div>`;
  let r;
  try{ r = await api("/api/proprietes?src=" + encodeURIComponent(source)); }
  catch(e){ $("propsOut").textContent = errMsg(e, "js.props.fail"); return; }
  $("propsOut").className = "";
  $("propsOut").innerHTML = `<h4>${esc(t("js.props.disk"))}</h4>` + exTable(r.disque)
    + r.volumes.map(v => `<h4>${esc(v.titre)}</h4>` + exTable(v.lignes)).join("")
    + (r.problemes.length ? `<h4>${esc(t("js.props.problems"))}</h4><pre class="dest-info">${esc(r.problemes.join("\n"))}</pre>` : "");
};

/* ═══════════ Sessions d'analyse (.mosaik) ═══════════ */
$("hSessSave").onclick = async () => {
  try{ const r = await api("/api/session/enregistrer", {}); alertBox("hErr", t("js.sess.saved", {p: r.chemin}), "ok"); }
  catch(e){ alertBox("hErr", errMsg(e, "js.err.unexpected")); }
};
$("hSessOpen").onclick = () => {
  proPane();
  $("destBox").innerHTML = `<h3>${esc(t("js.sess.title"))}</h3><p>${esc(t("js.sess.lead"))}</p>
    <label class="dest-f" data-tip="${esc(t("js.sess.path.tip"))}"><span>${esc(t("js.sess.path"))}</span><input id="sessPath" spellcheck="false" autocomplete="off" placeholder="analyse-….mosaik" data-tip="${esc(t("js.sess.path.tip"))}"></label>
    <div class="alert" id="destNote"></div><div class="pro-acts"><button class="btn primary" id="sessGo" data-tip="${esc(t("js.sess.go.tip"))}">${esc(t("js.sess.go"))}</button></div>`;
  boutonParcourir("sessPath", "file");
  $("sessGo").onclick = async () => {
    let r;
    try{ r = await api("/api/session/ouvrir", {chemin: $("sessPath").value}); }
    catch(e){ return alertBox("destNote", errMsg(e, "js.err.unexpected"), "warn"); }
    $("proModal").classList.remove("show"); $("destBox").innerHTML = "";
    alertBox("hErr", t("js.sess.opened", {n: num(r.fichiers)}), "ok");
    startRun();
  };
};

/* ═══════════ RAID : écran de l'outil + grille des blocs ═══════════ */
const RG_LEG = [["d", "js.rg.d"], ["m", "js.rg.m"], ["p", "js.rg.p"], ["q", "js.rg.q"]];
let raidMinuteur = 0;
async function raidOpen(){
  await outilOpen("raid_nas");
  if(!$("out_niveau")) return;
  $("destBox").insertAdjacentHTML("beforeend", `<h4>${esc(t("js.rg.title"))}</h4><div class="rgrid" id="raidGrille" aria-live="polite"></div>`);
  ["membres", "niveau", "ordre", "parite", "delai"].forEach(k => { const f = $("out_" + k); if(f) f.addEventListener("input", () => { clearTimeout(raidMinuteur); raidMinuteur = setTimeout(raidGrille, 250); }); });
  raidGrille();
}
async function raidGrille(){
  const box = $("raidGrille"); if(!box) return;
  const valeurs = {};
  ["membres", "niveau", "ordre", "parite", "delai"].forEach(k => { const f = $("out_" + k); valeurs[k] = f ? f.value : ""; });
  let r;
  try{ r = await api("/api/pro/outil/action", {id: "raid_nas", action: "grille", valeurs}); }catch(e){ r = {ok: false, message: errMsg(e, "js.err.unexpected")}; }
  if(!r.ok){ box.innerHTML = `<div class="muted small">${esc(r.message || "")}</div>`; return; }
  const g = r.grille, n = g.membres.length;
  let h = `<div class="rg" style="--n:${n}"><span class="rg-h"></span>` + g.membres.map((m, i) =>
    `<span class="rg-h${g.absents.includes(i) ? " abs" : ""}"><b>${esc(t("js.rg.member", {n: i}))}</b><small>${esc(m)}</small></span>`).join("");
  g.rangees.forEach((row, s) => {
    h += `<span class="rg-n">${esc(t("js.rg.row", {n: s}))}</span>` + row.map((c, i) =>
      `<span class="rg-c rg-${esc(c.t.toLowerCase())}${g.absents.includes(i) ? " abs" : ""}">${c.b == null ? esc(c.t) : (c.t === "M" ? "⧉ " : "") + num(c.b)}</span>`).join("");
  });
  box.innerHTML = h + `</div><div class="rg-leg">` + RG_LEG.map(([k, l]) => `<span><i class="rg-${k}"></i>${esc(t(l))}</span>`).join("")
    + `<span><i class="abs"></i>${esc(t("js.rg.abs"))}</span></div>`;
}
