/* Mosaïk 6 — Hub central : sélection du disque et santé en haut, toutes les options à gauche,
   carte des secteurs et fichiers trouvés au centre. Aucun menu caché. Réutilise les API existantes. */

function hubInit(){
  if(WEB) return;
  $("hOut").value = info.out || "";
  show("stop", false);
  hubTypes(); hubDevices(); hubToolsList();
}

async function hubDevices(){
  let list; try{ list = await api("/api/devices"); }catch(e){ list = []; }
  devices = list;
  const cur = $("hDev").value;
  $("hDev").innerHTML = '<option value="">' + t("js.hub.pick") + '</option>' + list.map(d => {
    const part = d.type !== "disk", name = part ? (d.label || d.name) : (d.model || d.name);
    const warn = d.mount ? " — " + t("js.hub.inuse") + (d.mount === "/" ? " (" + t("js.hub.system") + ")" : "") : "";
    return `<option value="${esc(d.path)}">${part ? "   ↳ " : ""}${esc(name)} · ${esc(d.path)} · ${human(d.size)}${esc(warn)}</option>`;
  }).join("");
  $("hDev").value = cur;
}

function hubSource(path, label, isDev){
  setSource(path, label, isDev);                                 // garde l'assistant guidé synchronisé
  $("hGo").disabled = !path;
  hubSmart(isDev ? path : "");
}

async function hubSmart(dev){
  const box = $("hSmart");
  if(!dev){ box.innerHTML = '<span class="kpi"><i class="dot"></i>' + esc(t("js.hub.smart.image")) + '</span>'; return; }
  box.innerHTML = '<span class="kpi"><i class="dot"></i>' + esc(t("js.hub.smart.read")) + '</span>';
  let h; try{ h = await api("/api/health?dev=" + encodeURIComponent(dev)); }catch(e){ h = null; }
  if($("hDev").value !== dev) return;
  if(!h || !h.available){ box.innerHTML = '<span class="kpi"><i class="dot"></i>' + esc(t("js.hub.smart.na")) + '</span>'; return; }
  const lv = {bon: "ok", surveiller: "warn", critique: "bad"}[h.verdict] || "";
  const pick = (h.items || []).filter(i => /temp|réallou|realloc|attente|usure|heures/i.test(i.label)).slice(0, 3);
  box.innerHTML = `<span class="kpi ${lv}" data-tip="${esc(h.advice || "")}"><i class="dot"></i><b>${esc(h.title || h.verdict)}</b></span>`
    + pick.map(i => `<span class="kpi ${i.level === "bad" ? "bad" : i.level === "warn" ? "warn" : ""}" data-tip="${esc(i.explain || "")}">${esc(i.label)} <b>${esc(String(i.value))}</b></span>`).join("");
  if(h.verdict === "critique" || h.verdict === "surveiller") $("hClone").checked = true;   // disque fragile : image d'abord
}

function hubTypes(){
  const fam = info.families || {};
  $("hTypes").innerHTML = Object.keys(fam).map(k => `<button class="chip on" data-k="${esc(k)}" aria-pressed="true" data-tip="${esc(fam[k])}">${esc(k)}</button>`).join("");
}
$("hTypes").onclick = e => { const c = e.target.closest(".chip"); if(c){ c.classList.toggle("on"); c.setAttribute("aria-pressed", c.classList.contains("on")); } };
document.querySelectorAll("[data-hp]").forEach(b => b.onclick = () => {
  const p = PRESETS[b.dataset.hp];
  document.querySelectorAll("#hTypes .chip").forEach(c => { const on = !p || p.includes(c.dataset.k); c.classList.toggle("on", on); c.setAttribute("aria-pressed", on); });
});
$("hExt").onchange = () => {
  const want = $("hExt").value.toLowerCase().split(/[\s,;.]+/).filter(Boolean);
  if(!want.length) return;
  document.querySelectorAll("#hTypes .chip").forEach(c => { const on = want.includes(c.dataset.k); c.classList.toggle("on", on); c.setAttribute("aria-pressed", on); });
};

$("hDev").onchange = () => {
  const v = $("hDev").value; if(!v) return;
  const d = devices.find(x => x.path === v) || {};
  $("hImg").value = ""; hubSource(v, d.model || d.label || d.name || v, true);
};
$("hImg").onchange = () => { const v = $("hImg").value.trim(); if(!v) return; $("hDev").value = ""; hubSource(v, v.split(/[\\/]/).pop(), false); };
$("hRefresh").onclick = hubDevices;

$("hGo").onclick = async () => {
  show("p-run", true); $("hHint").hidden = true;
  alertBox("hErr", "");
  const types = [...document.querySelectorAll("#hTypes .chip.on")].map(c => c.dataset.k);
  if(!$("hNames").checked && !$("hCarve").checked) return alertBox("hErr", t("js.hub.err.method"));
  if($("hCarve").checked && !types.length) return alertBox("hErr", t("js.err.notype"));
  const zone = hubZone(); if(!zone) return alertBox("hErr", t("js.zone.err"));
  try{
    await api("/api/start", {source, types, out: $("hOut").value, clone: $("hClone").checked && sourceIsDevice, aligned: !$("hDeep").checked,
      tsk: $("hNames").checked, carve: $("hCarve").checked, dedup: $("hDedup").checked, include_live: $("hLive").checked,
      retries: +$("hRetries").value || 2, chunk: +$("hChunk").value, scrape: +$("hScrape").value, reverse: $("hReverse").checked,
      zone_debut: zone.debut, zone_taille: zone.taille});
    startRun();
  }catch(e){ alertBox("hErr", errMsg(e, "js.err.unknown")); }
};

// Tous les autres outils, visibles en permanence (aucun menu).
function guided(k){ return () => { if(!source) return alertBox("hErr", t("js.hub.err.pick")); tool = k; renderTools(); prepareTool(); go("home"); setStep(3); }; }
const HUB_TOOLS = [
  ["js.hub.t1.name", "js.hub.t1.desc", guided("image")],
  ["js.hub.t2.name", "js.hub.t2.desc", guided("health")],
  ["js.hub.t3.name", "js.hub.t3.desc", () => outilOpen("clonage")],
  ["js.hub.t4.name", "js.hub.t4.desc", () => outilOpen("partitions")],
  ["js.hub.t5.name", "js.hub.t5.desc", () => go("sanit")],
  ["js.hub.t6.name", "js.hub.t6.desc", () => destOpen()],
  ["js.hub.t7.name", "js.hub.t7.desc", () => outilOpen("certificat_logo")],
  ["js.hub.t8.name", "js.hub.t8.desc", () => go("turbo")],
  ["js.hub.t9.name", "js.hub.t9.desc", () => go("report")],
  ["js.hub.t10.name", "js.hub.t10.desc", () => outilOpen("outils")],
  ["js.hub.t11.name", "js.hub.t11.desc", () => outilOpen("reparation")],
];
function hubToolsList(){
  $("hTools").innerHTML = HUB_TOOLS.map((x, i) => `<button class="xt" data-i="${i}" data-tip="${esc(t(x[1]))}"><b>${esc(t(x[0]))}</b><small>${esc(t(x[1]))}</small></button>`).join("");
  $("hTools").onclick = e => { const b = e.target.closest(".xt"); if(b) HUB_TOOLS[+b.dataset.i][2](); };
}
$("hParts").onclick = guided("parts");
$("hRaid").onclick = () => raidOpen();
$("hUnlock").onclick = () => outilOpen("dechiffrement");

// Analyse hexadécimale (lecture seule) du disque ou de l'image choisi.
async function hexShow(off){
  let r;
  try{ r = await api("/api/hex?src=" + encodeURIComponent(source) + "&off=" + Math.max(0, off)); }
  catch(e){ $("hexOut").textContent = errMsg(e, "js.hex.fail"); return; }
  $("hexOff").value = r.offset; $("hexOut").textContent = r.lines.join("\n");
  $("hexPos").textContent = t("js.hex.pos", {a: num(r.offset / 512), b: num(Math.ceil(r.size / 512))});
}
$("hHex").onclick = () => {
  if(!source) return alertBox("hErr", t("js.hub.err.pick"));
  proPane();
  $("destBox").innerHTML = `<h3>${esc(t("js.hex.title"))}</h3><p>${esc(t("js.hex.lead", {s: sourceLabel}))}</p>
    <div class="pro-acts"><button class="btn" id="hexPrev" data-tip="${esc(t("js.hex.prev"))}">◀</button>
    <input id="hexOff" type="number" min="0" step="512" value="0" data-tip="${esc(t("js.hex.off"))}">
    <button class="btn" id="hexNext" data-tip="${esc(t("js.hex.next"))}">▶</button><span class="muted" id="hexPos"></span></div>
    <pre class="dest-info hex" id="hexOut"></pre>`;
  $("hexPrev").onclick = () => hexShow(+$("hexOff").value - 512);
  $("hexNext").onclick = () => hexShow(+$("hexOff").value + 512);
  $("hexOff").onchange = () => hexShow(+$("hexOff").value);
  hexShow(0);
};
