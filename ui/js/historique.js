/* Mosaïk — Historique des interventions : liste, recherche, ouverture du rapport, export CSV. */
let hTimer = null;
function hUrl(base){ return base + "?t=" + encodeURIComponent(TOKEN) + "&q=" + encodeURIComponent($("hQ").value); }
async function hLoad(){
  try{
    const r = await api("/api/historique?q=" + encodeURIComponent($("hQ").value));
    $("hRows").innerHTML = r.fiches.map(f => {
      const sp = f.support || {}, rs = f.resultat || {};
      return `<tr><td>${esc((f.date || "").replace("T", " ").slice(0, 16))}</td><td>${esc(f.client || "–")}</td>`
        + `<td>${esc(sp.modele || sp.source || "–")}${sp.serie ? "<br><span class='muted small mono'>" + esc(sp.serie) + "</span>" : ""}</td>`
        + `<td>${esc(f.outil || "–")}</td><td>${esc(rs.statut || "–")}<br><span class="muted small">${esc(rs.resume || "")}</span></td>`
        + `<td><a class="btn" target="_blank" rel="noopener" href="/api/historique/rapport?t=${encodeURIComponent(TOKEN)}&id=${encodeURIComponent(f.id)}" data-tip="Ouvrir le rapport de cette intervention dans un nouvel onglet (imprimable en PDF).">Ouvrir</a></td></tr>`;
    }).join("");
    show("hVide", !r.fiches.length);
    $("hDir").textContent = r.dossier || "";
    $("hCsv").href = hUrl("/api/historique/csv");
  }catch(e){ $("hRows").innerHTML = ""; $("hVide").hidden = false; }
}
$("hQ").oninput = () => { clearTimeout(hTimer); hTimer = setTimeout(hLoad, 250); };
