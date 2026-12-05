/* Mosaïk — Version en ligne, bouton Quitter et signe de vie de l'onglet. */
/* ═══════════ Version en ligne ═══════════ */
function setupWeb(){
  document.body.classList.add("web");
  ["devs","imgRow","quit","navTurbo","navSanit","navReport","navHisto","navToolsLbl"].forEach(id => show(id, false));
  show("webPick", true);
  $("s1title").textContent = "Quelle image disque voulez-vous analyser ?";
  $("s1lead").innerHTML = "Mosaïk lit l'image <b>sans jamais la modifier</b>, directement sur votre ordinateur : rien n'est envoyé sur internet.";
  const pick = f => { if(!f) return; window.MosaikWeb.file = f; $("drop").querySelector("b").textContent = "✔ " + f.name + " (" + human(f.size) + ")"; setSource(f.name, f.name, false); };
  $("imgFile").onchange = e => pick(e.target.files[0]);
  const d = $("drop");
  d.ondragover = e => { e.preventDefault(); d.classList.add("over"); };
  d.ondragleave = () => d.classList.remove("over");
  d.ondrop = e => { e.preventDefault(); d.classList.remove("over"); pick(e.dataTransfer.files[0]); };
  $("zipAll").onclick = () => window.MosaikWeb.zipAll();
  window.addEventListener("mosaik-demo", () => { setSource(window.MosaikWeb.file.name, window.MosaikWeb.file.name, false); tool = "deep"; prepareTool(); setStep(3); $("go").click(); });
}

$("quit").onclick = async () => {
  if(cur && cur.running && !confirm("Une tâche est en cours. Quitter quand même ?")) return;
  try{ await api("/api/quit", {}); }catch(e){}
  document.body.innerHTML = '<div class="closed"><div><h2>Mosaïk est fermé.</h2><p>Vous pouvez fermer cet onglet.</p></div></div>';
};
/* signale au programme que l'interface est ouverte : onglet fermé → Mosaïk s'arrête seul (mode navigateur) */
if(!WEB){ const ping = () => api("/api/ping").catch(()=>{}); ping(); setInterval(ping, 20000); }
