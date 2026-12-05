/* Mosaïk — Aide au tri des photos : doublons visuels, photos floues, date et appareil, rangement en copie. */
/* ═══════════ Aide au tri des photos ═══════════ */
const MOIS_FR = ["janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"];
function triAide(source, p, onChange, destDefaut){
  const S = {items: new Map(), n: 0, final: false, groupes: {}, reg: {}, timer: null, total: 0};
  const el = id => $(p + id);
  el("Barre").innerHTML = `<div class="row" style="flex-wrap:wrap;gap:8px;align-items:center">
    <button class="btn" id="${p}Go" data-tip="Analyse les photos JPEG et PNG : doublons visuels (même image à une taille ou une compression différente), photos très floues, date de prise de vue et appareil. Lecture seule : rien n'est modifié ni supprimé.">Analyser les photos</button>
    <select id="${p}Filtre" style="width:auto;min-width:150px" data-tip="Ne montrer que : les photos à vérifier (floues ou en doublon visuel), les floues, les doublons visuels ou celles qui n'ont pas pu être analysées."><option value="toutes">Toutes les photos</option><option value="verifier">À vérifier</option><option value="floues">Floues</option><option value="doublons">Doublons visuels</option><option value="non_analysees">Non analysées</option></select>
    <select id="${p}An" style="width:auto;min-width:120px" data-tip="Ne montrer que les photos prises pendant cette année (date EXIF de prise de vue)."><option value="">Toutes les années</option></select>
    <select id="${p}Mois" style="width:auto;min-width:130px" data-tip="Ne montrer que les photos prises pendant ce mois."><option value="">Tous les mois</option>${MOIS_FR.map((m, i) => `<option value="${i + 1}">${m}</option>`).join("")}</select>
    <select id="${p}App" style="width:auto;min-width:150px" data-tip="Ne montrer que les photos prises avec cet appareil (marque et modèle lus dans l'EXIF)."><option value="">Tous les appareils</option></select>
  </div>
  <div class="row" style="flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px">
    <input type="text" class="grow" id="${p}Dest" placeholder="Dossier de destination du rangement (vide = « Photos par date » dans le dossier de sortie)" data-tip="Où copier les photos rangées en Année/Mois. Choisissez de préférence un autre disque. Laissez vide pour utiliser le dossier « Photos par date » à côté des fichiers retrouvés.">
    <button class="btn primary" id="${p}Ranger" disabled data-tip="Copie les photos affichées (selon le filtre) dans des dossiers Année/Mois. Les originaux ne sont jamais déplacés ni supprimés, et aucun fichier existant n'est écrasé. Les photos sans date vont dans « Date inconnue ».">Ranger dans des dossiers Année/Mois</button>
    <button class="btn danger" id="${p}Stop" hidden data-tip="Interrompre l'analyse ou le rangement. Ce qui est déjà copié est conservé.">Arrêter</button>
  </div>
  <div class="muted small" id="${p}Etat" style="margin-top:8px"></div><div class="alert" id="${p}Err"></div>`;
  const sel = () => ({filtre: el("Filtre").value, annee: el("An").value, mois: el("Mois").value, app: el("App").value});
  const g = k => S.groupes[k] || 0;
  function passe(k){
    const f = sel();
    if(f.filtre === "toutes" && !f.annee && !f.mois && !f.app) return true;
    const it = S.items.get(k); if(!it) return false;
    if(f.filtre === "floues" && !it.flou) return false;
    if(f.filtre === "doublons" && !g(k)) return false;
    if(f.filtre === "verifier" && !(it.flou || g(k))) return false;
    if(f.filtre === "non_analysees" && it.ok) return false;
    const d = it.date || "";
    if(f.annee && d.slice(0, 4) !== f.annee) return false;
    if(f.mois && d.slice(5, 7) !== String(f.mois).padStart(2, "0")) return false;
    if(f.app && (it.appareil || "") !== f.app) return false;
    return true;
  }
  function opts(id, tous, valeurs, label){
    const s = el(id), v = s.value;
    s.innerHTML = `<option value="">${tous}</option>` + valeurs.map(x => `<option value="${esc(x)}">${esc(label ? label(x) : x)}</option>`).join("");
    if(valeurs.includes(v)) s.value = v;
  }
  function selects(){
    opts("An", "Toutes les années", Object.keys(S.reg.annees || {}).sort().reverse(), a => a + " (" + S.reg.annees[a] + ")");
    opts("App", "Tous les appareils", Object.keys(S.reg.appareils || {}).sort(), a => a + " (" + S.reg.appareils[a] + ")");
  }
  function resume(){
    const t = [...S.items.values()], fl = t.filter(i => i.flou).length, na = t.filter(i => !i.ok).length;
    const gr = new Set(Object.values(S.groupes)).size, dp = Object.keys(S.groupes).length;
    const raisons = [...new Set(t.filter(i => !i.ok).map(i => i.raison))].slice(0, 3).join(" ; ");
    el("Etat").textContent = t.length.toLocaleString("fr-BE") + " photo(s) · " + fl + " floue(s) · " + dp + " en doublon visuel (" + gr + " groupe(s)) · "
      + na + " non analysée(s)" + (na && raisons ? " (" + raisons + ")" : "") + ". Netteté mesurée sur une miniature : à confirmer à l'œil.";
  }
  function maj(){ el("Ranger").disabled = !S.final; onChange(); }
  async function poll(){
    let s; try{ s = await api("/api/tri/analyse/status?source=" + source + "&since=" + S.n); }catch(e){ return; }
    (s.items || []).forEach(i => S.items.set(i.k, i)); S.n = s.n || S.n; S.total = s.total;
    if(s.groupes){ S.groupes = s.groupes; S.reg = s.regroupement || {}; S.final = true; selects(); }
    const r = s.rangement;
    show(el("Stop"), s.running); el("Go").disabled = s.running; el("Ranger").disabled = s.running || !S.final;
    if(s.running){ el("Etat").textContent = (s.phase === "rangement" ? "Copie : " : "Analyse : ") + s.done.toLocaleString("fr-BE") + " / " + s.total.toLocaleString("fr-BE") + " photos…"; }
    else { clearInterval(S.timer); S.timer = null; if(S.final) resume();
      if(s.phase === "termine" && r && r.dossier){ el("Etat").textContent += " Rangement : " + r.copies + " photo(s) copiée(s) dans " + r.dossier
        + (r.erreurs.length ? " · " + r.erreurs.length + " erreur(s)" : "") + ". Originaux intacts."; }
      if(s.erreur) alertBox(p + "Err", s.erreur); maj(); }
    if(!s.running || S.items.size % 50 === 0) onChange();
  }
  const depart = () => { clearInterval(S.timer); S.timer = setInterval(poll, 700); poll(); };
  el("Go").onclick = async () => {
    alertBox(p + "Err", ""); S.items = new Map(); S.n = 0; S.final = false; S.groupes = {}; el("Ranger").disabled = true;
    try{ await api("/api/tri/analyse", {source, dest: destDefaut ? destDefaut() : ""}); depart(); }
    catch(e){ alertBox(p + "Err", e.erreur || "Erreur"); }
  };
  el("Ranger").onclick = async () => {
    alertBox(p + "Err", ""); const f = sel();
    try{ await api("/api/tri/ranger", {source, dossier: el("Dest").value.trim(), filtre: f.filtre, annee: f.annee, mois: f.mois, appareil: f.app}); depart(); }
    catch(e){ alertBox(p + "Err", e.erreur || "Erreur"); }
  };
  el("Stop").onclick = () => api("/api/tri/aide/stop", {});
  ["Filtre", "An", "Mois", "App"].forEach(id => el(id).onchange = onChange);
  function badges(k){
    const it = S.items.get(k); if(!it) return "";
    return (it.flou ? ' <span class="st">floue</span>' : "") + (g(k) ? ' <span class="st">doublon visuel</span>' : "") + (it.date ? ' <span class="st">' + esc(it.date.slice(0, 7)) + "</span>" : "");
  }
  function tip(k){
    const it = S.items.get(k); if(!it) return "";
    return (it.flou ? " Photo probablement floue (netteté " + it.nettete + ")." : "") + (g(k) ? " Doublon visuel (groupe " + g(k) + ")." : "")
      + (it.date ? " Prise le " + it.date + "." : "") + (it.appareil ? " Appareil : " + it.appareil + "." : "") + (!it.ok ? " Non analysée : " + it.raison + "." : "");
  }
  return {S, passe, badges, tip, g};
}
let triJob = null, triIdx = null;
if(!WEB){
  const rendreIdx = () => {
    const l = [...triIdx.S.items.values()].filter(i => triIdx.passe(i.k));
    $("triIListe").innerHTML = l.length ? l.slice(0, 300).map(i => `<div class="res"><div class="nm"><div>${esc(i.nom)}</div>
      <small class="mono">${esc([i.date, i.appareil, i.nettete != null ? "netteté " + i.nettete : "", i.ok ? "" : i.raison].filter(Boolean).join(" · "))}</small></div>
      ${triIdx.badges(i.k)}</div>`).join("") + (l.length > 300 ? `<div class="muted small" style="margin-top:8px">${l.length - 300} autre(s) non affichée(s) : affinez le filtre. Le rangement les copie tout de même.</div>` : "")
      : '<div class="empty">' + (triIdx.S.items.size ? "Aucune photo ne correspond." : "Lancez l'analyse pour trier vos photos.") + "</div>";
  };
  triJob = triAide("job", "triJ", () => renderFiles(), null);
  triIdx = triAide("index", "triI", rendreIdx, () => $("tDest").value.trim() || tDestLast);
  rendreIdx();
} else { show("triJBarre", false); show("triIPanel", false); }
