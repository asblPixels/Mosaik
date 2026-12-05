/* Mosaïk — Organiser & rechercher. */
/* ═══════════ Organiser & rechercher ═══════════ */
let tTimer = null, tExpert = false, tDestLast = "";
$("tMode").onclick = e => { const b = e.target.closest("button[data-x]"); if(!b) return; tExpert = b.dataset.x === "1";
  document.querySelectorAll("#tMode button").forEach(x => x.classList.toggle("on", x === b)); show("tXp", tExpert); tCmd(); };
function parseOff(t){ t = String(t||"").trim(); if(!t) return null; let m;
  if((m = t.match(/^0x([0-9a-f]+)$/i)) || (m = t.match(/^([0-9a-f]+)h$/i))) return parseInt(m[1],16);
  if((m = t.match(/^(\d+(?:\.\d+)?)\s*([kmgt])?$/i))) return Math.round(parseFloat(m[1]) * Math.pow(1024, " kmgt".indexOf((m[2]||" ").toLowerCase())));
  return NaN; }
function offInfo(id){ const v = parseOff($(id).value); $(id+"v").textContent = v === null ? "" : isNaN(v) ? t("js.tri.invalid") : num(v) + " " + t(UNITS[0]) + " · 0x" + v.toString(16).toUpperCase(); }
const q1 = s => /[\s"'$`\\]/.test(s) ? '"' + s.replace(/(["$`\\])/g, "\\$1") + '"' : s;
function tCfg(){ return { source:$("tSrc").value.trim(), dest:$("tDest").value.trim(), key:$("tKey").value, move:$("tMove").checked,
  include_deleted:$("tDeleted").checked, check:tExpert && ($("tCheck").checked || $("tRepair").checked), repair:tExpert && $("tRepair").checked,
  force_sectors:tExpert && ($("tSectors").checked || $("tRetryBad").checked), sector_size:tExpert ? +$("tSector").value : 512,
  offset_start:tExpert ? $("tOff0").value : "0", offset_end:tExpert ? $("tOff1").value : "", retries:tExpert ? +$("tRetries").value : 1,
  map_path:tExpert ? $("tMap").value.trim() : "", retry_bad_only:tExpert && $("tRetryBad").checked, carve:!tExpert || $("tCarve").checked,
  workers:tExpert ? $("tWorkers").value : "" }; }
function tCmd(){
  ["tOff0","tOff1"].forEach(offInfo);
  const c = tCfg(), a = ["mosaik","turbo","run","--source",q1(c.source||"SOURCE"),"--dest",q1(c.dest||"DESTINATION")];
  if(c.move) a.push("--deplacer"); if(!c.include_deleted) a.push("--sans-supprimes");
  if(c.key) a.push("--cle","••••••");
  if(tExpert){ if(c.force_sectors && !c.retry_bad_only) a.push("--secteurs"); if(c.sector_size !== 512) a.push("--taille-secteur",c.sector_size);
    if(c.offset_start && c.offset_start !== "0") a.push("--offset-debut",c.offset_start); if(c.offset_end) a.push("--offset-fin",c.offset_end);
    if(c.retries !== 1) a.push("--essais",c.retries); if(c.map_path) a.push("--map",q1(c.map_path)); if(c.retry_bad_only) a.push("--relancer-hs");
    if(!c.carve) a.push("--sans-signatures"); if(c.repair) a.push("--reparer"); else if(c.check) a.push("--verifier"); if(c.workers) a.push("--taches",c.workers); }
  $("tCmd").textContent = t("js.tri.cmd") + "\n" + (info.root && !WEB && !info.windows ? "sudo " : "") + a.join(" ");
}
document.querySelectorAll("#p-turbo input, #p-turbo select").forEach(el => { el.addEventListener("input", tCmd); el.addEventListener("change", tCmd); });
$("tGo").onclick = async () => {
  alertBox("tErr", "");
  try{ const r = await api("/api/turbo/start", tCfg()); tDestLast = r.dest; if(!$("tDest").value) $("tDest").value = r.dest; $("tKey").value = ""; tCmd();
       clearInterval(tTimer); tTimer = setInterval(tPoll, 800); tPoll(); }
  catch(e){ alertBox("tErr", errMsg(e)); }
};
$("tStop").onclick = () => api("/api/turbo/stop", {});
const T_PHASE = {"attente":"js.tphase.attente", "lecture secteurs":"js.tphase.lecture_secteurs", "recherche par signature":"js.tphase.recherche_par_signature", "tri et dédoublonnage":"js.tphase.tri_et_dedoublonnage", "indexation":"js.tphase.indexation", "vérification":"js.tphase.verification", "accès lecture seule":"js.tphase.acces_lecture_seule", "rapport":"js.tphase.rapport", "arrêté":"js.tphase.arrete", "erreur":"js.tphase.erreur", "terminé":"js.tphase.termine"};
async function tPoll(){
  if(WEB) return;
  let s; try{ s = await api("/api/turbo/status"); }catch(e){ return; }
  $("tPhase").textContent = T_PHASE[s.phase] ? t(T_PHASE[s.phase]) : s.phase.charAt(0).toUpperCase() + s.phase.slice(1);
  $("tPhase").className = "phase" + (s.running ? "" : s.error ? " bad" : (s.phase === "termine" || s.phase === "terminé") ? " done" : " idle");
  $("tCount").textContent = s.files_total ? num(s.files_done) + " / " + num(s.files_total) + " " + t("js.tri.files") + " · " + human(s.bytes_done) : "";
  const c = s.counters || {}, lab = {OK:t("js.tri.k.ok"), FIX:t("js.tri.k.fix"), DUP:t("js.tri.k.dup"), WARN:t("js.tri.k.warn"), ERR:t("js.tri.k.err")};
  $("tKpis").innerHTML = ["OK","FIX","DUP","WARN","ERR"].map(k => `<div class="kpi"><span>${lab[k]}</span><b>${num(c[k])}</b></div>`).join("");
  $("tLog").innerHTML = colorLog(s.log || []); $("tLog").scrollTop = 1e9;
  show("tGo", !s.running); show("tStop", s.running);
  if(s.error) alertBox("tErr", s.error);
  show("tReport", !!(s.reports && s.reports.html));
  $("tReport").href = "/api/turbo/report?t=" + TOKEN;
  if(!s.running){ clearInterval(tTimer); tTimer = null; if(s.db) tSearch(); }
}
let tQTimer = null;
$("tQ").oninput = () => { clearTimeout(tQTimer); tQTimer = setTimeout(tSearch, 250); };
async function tSearch(){
  const dest = $("tDest").value.trim() || tDestLast;
  let r; try{ r = await api("/api/turbo/search?q=" + encodeURIComponent($("tQ").value) + "&dest=" + encodeURIComponent(dest)); }
  catch(e){ $("tRes").innerHTML = '<div class="empty">' + esc(errMsg(e, "js.tri.noindex")) + '</div>'; return; }
  const list = r.results || [];
  $("tRes").innerHTML = list.length ? list.map((f,i) => `<div class="res"><div class="nm"><div>${esc(f.filename)}</div>
      <small class="mono">${esc(f.category)} · ${human(f.size||0)} · ${esc(f.current_path)}</small></div>
      ${f.exists ? `<button class="pill2 ok" data-i="${i}" data-tip="${esc(t("js.tri.exists.tip"))}">${esc(t("js.tri.exists"))}</button>` : `<span class="pill2 ko">${esc(t("js.tri.missing"))}</span>`}</div>`).join("")
    + `<div class="muted small" style="margin-top:8px">${esc(t("js.tri.results", {n: list.length}))}</div>` : '<div class="empty">' + esc(t("js.tri.nores")) + '</div>';
  $("tRes").onclick = e => { const b = e.target.closest(".pill2.ok"); if(b) api("/api/turbo/open", {path: list[+b.dataset.i].current_path}); };
}
