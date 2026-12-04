/* Mosaïk — Effacement sécurisé. */
/* ═══════════ Effacement sécurisé ═══════════ */
let sPlan = null, sTimer = null;
function sShowErr(id, m){ alertBox(id, m || ""); }
async function sLoad(){
  sShowErr("sErr", "");
  let r; try{ r = await api("/api/sanitize/devices"); }catch(e){ return sShowErr("sErr", e.erreur || "Erreur"); }
  if(!r.supported){ $("sDevs").innerHTML = '<div class="empty">Effacement sécurisé indisponible ici : utilisez la version installée (Windows ou Linux).</div>'; return; }
  show("sWinInfo", !!r.windows);
  if(!r.devices.length){ $("sDevs").innerHTML = '<div class="empty">Aucun disque détecté.</div>'; return; }
  const clean = v => String(v || "").replace(/[\u0000-\u001f\u007f-\u009f\ufffd]/g, "").trim();  // n° de série illisible (cartes SD)
  $("sDevs").innerHTML = r.devices.map(d => `<button class="dev${d.problems.length ? " blocked" : ""}" data-p="${esc(d.path)}" data-tip="${esc(d.problems.length ? "Effacement interdit : " + d.problems.join(" ; ") : "Préparer le plan d'effacement de ce disque. Rien n'est effacé à cette étape.")}">
    <span class="di">${svg("disk")}</span><span><b>${d.ssd ? "SSD" : "HDD"} · ${esc(d.model || d.path)}</b>
    <small>${esc([d.path, human(d.size), clean(d.serial), (d.tran||"").toUpperCase()].filter(Boolean).join(" · "))}</small>
    ${d.problems.length ? `<span class="w">Interdit :</span><ul class="w">${[...new Set(d.problems)].map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</span></button>`).join("");
  if(r.status && ["effacement","verification"].includes(r.status.state)) sWatch();
}
$("sDevs").onclick = e => { const el = e.target.closest(".dev"); if(!el) return;
  document.querySelectorAll("#sDevs .dev").forEach(x => x.classList.toggle("sel", x === el)); sMakePlan(el.dataset.p); };
async function sMakePlan(dev, method){
  sShowErr("sErr", ""); $("sConfirm").value = ""; $("sAck").checked = false; $("sGo").disabled = true;
  try{ sPlan = await api("/api/sanitize/plan", {device: dev, method: method || null}); }
  catch(e){ show("sPlanBox", false); return sShowErr("sErr", e.erreur || "Erreur"); }
  show("sPlanBox", true);
  $("sDev").textContent = sPlan.device; $("sModel").textContent = sPlan.model || "—"; $("sSerial").textContent = sPlan.serial;
  $("sSize").textContent = human(sPlan.size);
  const ch = sPlan.choices || sPlan.methods.map(m => ({id: m, label: m, guarantee: ""}));
  $("sMethod").innerHTML = ch.map(c => `<option value="${esc(c.id)}"${c.id === sPlan.method ? " selected" : ""}>${esc(c.label + (c.guarantee ? " — garantie " + c.guarantee : ""))}</option>`).join("");
  $("sGuar").innerHTML = "<b>" + esc(sPlan.label) + "</b> — garantie " + esc(sPlan.guarantee);
  $("sCmds").textContent = "Opérations exécutées, dans l'ordre :\n" + sPlan.commands.map(c => c.join(" ")).join("\n");
  $("sNotes").textContent = (sPlan.notes || []).join(" · ");
  sShowErr("sProblems", sPlan.problems.length ? "Effacement interdit : " + sPlan.problems.join(" ; ") : "");
  show("sConfirmBox", !sPlan.problems.length);
  $("sPhrase").textContent = sPlan.confirm_phrase;
}
$("sMethod").onchange = () => sPlan && sMakePlan(sPlan.device, $("sMethod").value);
function sCheck(){ $("sGo").disabled = !(sPlan && $("sAck").checked && $("sConfirm").value.trim() === sPlan.confirm_phrase); }
$("sAck").onchange = sCheck; $("sConfirm").oninput = sCheck;
$("sRefresh").onclick = sLoad;
$("sStop").onclick = async () => {
  if(!confirm("Arrêter l'écrasement ? Le disque ne sera effacé qu'en partie.")) return;
  try{ await api("/api/sanitize/stop", {}); }catch(e){ sShowErr("sErr", e.erreur || "Erreur"); }
  sPoll();
};
$("sGo").onclick = async () => {
  if(!confirm("Dernière confirmation : effacer DÉFINITIVEMENT " + sPlan.device + " (" + (sPlan.model || "") + ") ?")) return;
  try{ await api("/api/sanitize/start", {token: sPlan.token, confirm: $("sConfirm").value.trim()}); }
  catch(e){ sPlan = null; $("sGo").disabled = true; return sShowErr("sErr", (e.erreur || "Erreur") + " — sélectionnez à nouveau le disque."); }
  show("sPlanBox", false); sPlan = null; sWatch();
};
function sWatch(){ show("sRunBox", true); clearInterval(sTimer); sTimer = setInterval(sPoll, 1500); sPoll(); }
async function sPoll(){
  let s; try{ s = await api("/api/sanitize/status"); }catch(e){ return; }
  const names = {attente:"En attente", effacement:"Effacement en cours — ne débranchez pas le disque", verification:"Vérification par échantillons", termine:"Terminé — effacement vérifié", erreur:"Erreur"};
  $("sPhase").textContent = (names[s.state] || s.state) + (s.elapsed ? " · " + dur(s.elapsed) : "");
  $("sPhase").className = "phase" + (s.state === "erreur" ? " bad" : s.state === "termine" ? " done" : "");
  const v = s.result && s.result.verification;
  const p = s.progress, run = s.state === "effacement" && p;
  show("sProg", !!run); show("sStop", !!s.stoppable);
  if(run){ $("sBar").style.width = (p.pct || 0) + "%";
    $("sProgTxt").textContent = `Passage ${p.pass}/${p.passes} (${p.pass_label}) · ${p.pct || 0} %` + (p.done != null ? ` · ${human(p.done)} / ${human(p.total)}` : "")
      + (p.speed ? ` · ${human(p.speed)}/s` : "") + (p.eta != null ? ` · reste ${dur(p.eta)}` : ""); }
  $("sResult").textContent = (s.message ? s.message + "\n" : "") + (v ? `Échantillons modifiés : ${v.changed}/${v.comparable} · à zéro après : ${v.zeros_after}/${v.samples}` : "")
    + (s.result && s.result.certificate ? "\nCertificat : " + s.result.certificate : "");
  if(["termine","erreur"].includes(s.state)){ clearInterval(sTimer); sLoad(); }
}
