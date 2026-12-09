/* Mosaïk — Effacement sécurisé. */
/* ═══════════ Effacement sécurisé ═══════════ */
let sPlan = null, sTimer = null, sWin = false;
function sShowErr(id, m){ alertBox(id, m || ""); }
async function sLoad(){
  sShowErr("sErr", "");
  let r; try{ r = await api("/api/sanitize/devices"); }catch(e){ return sShowErr("sErr", errMsg(e)); }
  if(!r.supported){ $("sDevs").innerHTML = '<div class="empty">' + esc(t("js.eff.unsupported")) + '</div>'; return; }
  sWin = !!r.windows; show("sWinInfo", sWin);
  if(!r.devices.length){ $("sDevs").innerHTML = '<div class="empty">' + esc(t("js.devs.none")) + '</div>'; return; }
  const clean = v => String(v || "").replace(/[\u0000-\u001f\u007f-\u009f\ufffd]/g, "").trim();  // n° de série illisible (cartes SD)
  $("sDevs").innerHTML = r.devices.map(d => `<button class="dev${d.problems.length ? " blocked" : ""}" data-p="${esc(d.path)}" data-tip="${esc(d.problems.length ? t("js.eff.forbidden", {p: d.problems.join(" ; ")}) : t("js.eff.plan.tip"))}">
    <span class="di">${svg("disk")}</span><span><b>${d.ssd ? "SSD" : "HDD"} · ${esc(d.model || d.path)}</b>
    <small>${esc([d.path, human(d.size), clean(d.serial), (d.tran||"").toUpperCase()].filter(Boolean).join(" · "))}</small>
    ${d.problems.length ? `<span class="w">${esc(t("js.eff.banned"))}</span><ul class="w">${[...new Set(d.problems)].map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</span></button>`).join("");
  if(r.status && ["effacement","verification"].includes(r.status.state)) sWatch();
}
$("sDevs").onclick = e => { const el = e.target.closest(".dev"); if(!el) return;
  document.querySelectorAll("#sDevs .dev").forEach(x => x.classList.toggle("sel", x === el)); sMakePlan(el.dataset.p); };
async function sMakePlan(dev, method){
  sShowErr("sErr", ""); $("sConfirm").value = ""; $("sAck").checked = false; $("sGo").disabled = true;
  try{ sPlan = await api("/api/sanitize/plan", {device: dev, method: method || null, init_gpt: $("sGpt").checked}); }
  catch(e){ show("sPlanBox", false); return sShowErr("sErr", errMsg(e)); }
  show("sPlanBox", true); show("sGptBox", sWin);
  $("sDev").textContent = sPlan.device; $("sModel").textContent = sPlan.model || "—"; $("sSerial").textContent = sPlan.serial;
  $("sSize").textContent = human(sPlan.size);
  const ch = sPlan.choices || sPlan.methods.map(m => ({id: m, label: m, guarantee: ""}));
  $("sMethod").innerHTML = ch.map(c => `<option value="${esc(c.id)}"${c.id === sPlan.method ? " selected" : ""}>${esc(c.label + (c.guarantee ? " — " + t("js.eff.guarantee") + " " + c.guarantee : ""))}</option>`).join("");
  $("sGuar").innerHTML = "<b>" + esc(sPlan.label) + "</b> — " + esc(t("js.eff.guarantee")) + " " + esc(sPlan.guarantee);
  $("sCmds").textContent = t("js.eff.ops") + "\n" + sPlan.commands.map(c => c.join(" ")).join("\n");
  $("sNotes").textContent = (sPlan.notes || []).join(" · ");
  sShowErr("sProblems", sPlan.problems.length ? t("js.eff.forbidden", {p: sPlan.problems.join(" ; ")}) : "");
  show("sConfirmBox", !sPlan.problems.length);
  $("sPhrase").textContent = sPlan.confirm_phrase;
}
$("sMethod").onchange = () => sPlan && sMakePlan(sPlan.device, $("sMethod").value);
$("sGpt").onchange = () => sPlan && sMakePlan(sPlan.device, $("sMethod").value);
function sCheck(){ $("sGo").disabled = !(sPlan && $("sAck").checked && $("sConfirm").value.trim() === sPlan.confirm_phrase); }
$("sAck").onchange = sCheck; $("sConfirm").oninput = sCheck;
$("sRefresh").onclick = sLoad;
$("sStop").onclick = async () => {
  if(!confirm(t("js.eff.stop.confirm"))) return;
  try{ await api("/api/sanitize/stop", {}); }catch(e){ sShowErr("sErr", errMsg(e)); }
  sPoll();
};
$("sGo").onclick = async () => {
  const plan = sPlan, phrase = $("sConfirm").value.trim();
  if(!plan || phrase !== plan.confirm_phrase || !$("sAck").checked) return;
  if(!await confirmerEcriture(t("js.eff.go.confirm", {d: plan.device, m: plan.model || ""}), plan.device)) return;
  if(sPlan !== plan || !$("sAck").checked || $("sConfirm").value.trim() !== phrase) return;
  $("sGo").disabled = true;
  try{ await api("/api/sanitize/start", {token: plan.token, confirm: phrase}); }
  catch(e){ sPlan = null; $("sGo").disabled = true; return sShowErr("sErr", errMsg(e) + " — " + t("js.eff.reselect")); }
  show("sPlanBox", false); sPlan = null; sWatch();
};
function sWatch(){ show("sRunBox", true); clearInterval(sTimer); sTimer = setInterval(sPoll, 1500); sPoll(); }
async function sPoll(){
  let s; try{ s = await api("/api/sanitize/status"); }catch(e){ return; }
  const names = {attente:t("js.eff.s.attente"), effacement:t("js.eff.s.effacement"), verification:t("js.eff.s.verification"), termine:t("js.eff.s.termine"), erreur:t("js.eff.s.erreur")};
  $("sPhase").textContent = (names[s.state] || s.state) + (s.elapsed ? " · " + dur(s.elapsed) : "");
  $("sPhase").className = "phase" + (s.state === "erreur" ? " bad" : s.state === "termine" ? " done" : "");
  const v = s.result && s.result.verification;
  const p = s.progress, run = s.state === "effacement" && p;
  show("sProg", !!run); show("sStop", !!s.stoppable);
  if(run){ $("sBar").style.width = (p.pct || 0) + "%";
    $("sProgTxt").textContent = t("js.eff.pass", {a: p.pass, b: p.passes, l: p.pass_label, p: p.pct || 0}) + (p.done != null ? ` · ${human(p.done)} / ${human(p.total)}` : "")
      + (p.speed ? ` · ${human(p.speed)}/s` : "") + (p.eta != null ? " · " + t("js.eff.left", {d: dur(p.eta)}) : ""); }
  const r = s.result || {}, lines = [];
  if(s.message) lines.push(s.message);
  if(r.executed) lines.push(t("js.eff.executed", {m: r.executed}));
  (r.steps || []).forEach(x => lines.push("• " + x.etape + " : " + x.statut + " — " + x.detail));
  if(v) lines.push(t("js.eff.samples", {a: v.changed, b: v.comparable, c: v.zeros_after, d: v.samples}));
  if(v && "edges_zero" in v) lines.push(t(v.edges_zero ? "js.eff.edges.ok" : "js.eff.edges.bad"));
  if(v && v.full_read) lines.push(t("js.eff.full", {a: human(v.full_read.read), b: v.full_read.nonzero_blocks, c: v.full_read.unreadable}));
  const st = x => x ? t("js.eff.state", {s: x.partition_style || "?", t: [x.mbr ? "MBR" : "", x.gpt ? "GPT" : "", x.gpt_backup ? t("js.eff.gpt2") : ""].filter(Boolean).join(", ") || "—", v: (x.volumes || []).join(", ") || "—"}) : "";
  if(r.state_before) lines.push(t("js.eff.before", {s: st(r.state_before)}));
  if(r.state_after) lines.push(t("js.eff.after", {s: st(r.state_after)}));
  if(r.certificate) lines.push(t("js.eff.cert", {c: r.certificate}));
  if(r.certificate_pdf) lines.push(t("js.eff.cert.pdf", {c: r.certificate_pdf}));
  $("sResult").textContent = lines.join("\n");
  if(["termine","erreur"].includes(s.state)){ clearInterval(sTimer); sLoad(); }
}
