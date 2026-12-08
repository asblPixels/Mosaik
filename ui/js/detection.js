/* Mosaïk — Détection d'un support branché pendant que Mosaïk est ouvert. Toutes les 3 s, une empreinte légère
   (/api/devices/empreinte, sans PowerShell) ; la liste complète n'est relue que si elle change. Bandeau avec
   trois actions directes : récupérer, copier une image de sécurité, effacer. */
const ND = {emp: null, base: null, cur: null, enCours: false};

async function ndSonde(){
  if(WEB || ND.enCours || document.hidden) return;
  ND.enCours = true;
  try{
    const r = await api("/api/devices/empreinte");
    if(!r.empreinte || r.empreinte === ND.emp) return;
    const premier = ND.emp === null;
    const list = await inventaireDisques(), disques = list.filter(d => d.type === "disk");
    ND.emp = r.empreinte;
    const avant = ND.base; ND.base = new Set(disques.map(d => d.path));
    if(premier || !avant) return;                                 // premier passage : état de référence
    devices = list;
    if(step === 1 && !$("s1").hidden) loadDevices(list);
    if(!$("p-expert").hidden) hubDevices(list);
    if(ND.cur && !ND.base.has(ND.cur.path)) ndCacher();           // support retiré
    const neufs = disques.filter(d => !avant.has(d.path));
    if(neufs.length) ndMontrer(neufs[neufs.length - 1], list);
  }catch(e){ /* serveur occupé : on réessaiera */ }
  finally{ ND.enCours = false; }
}

function ndMontrer(d, list){
  const fs = [...new Set(list.filter(p => p.type !== "disk" && p.parent === d.name).map(p => p.fs_reconnu || p.fs).filter(Boolean))];
  if(!fs.length && (d.fs_reconnu || d.fs)) fs.push(d.fs_reconnu || d.fs);
  ND.cur = d;
  $("newDevInfo").textContent = [d.model || d.name || t("js.nd.sans_nom"), human(d.size), fs.length ? fs.join(" + ").toUpperCase() : t("js.nd.fs_inconnu")].join(" · ");
  show("newDev", true);
}
function ndCacher(){ ND.cur = null; show("newDev", false); }

function ndOutil(k){
  const d = ND.cur; if(!d) return;
  ndCacher(); go("home");
  tool = k; renderTools();
  setSource(d.path, d.model || d.name, true);                     // outil déjà choisi : va directement à l'étape « Lancer »
}
$("ndRecup").onclick = () => ndOutil("recup");
$("ndImage").onclick = () => ndOutil("image");
$("ndErase").onclick = () => {
  const d = ND.cur; if(!d) return;
  ndCacher(); go("sanit");
  let essais = 0;
  const viser = setInterval(() => {                               // la liste d'effacement arrive : on présélectionne le support
    const el = [...document.querySelectorAll("#sDevs .dev")].find(x => x.dataset.p === d.path);
    if(el || ++essais > 40){ clearInterval(viser); if(el && !el.classList.contains("blocked")) el.click(); }
  }, 250);
};
$("ndClose").onclick = ndCacher;
if(!WEB) setInterval(ndSonde, 3000);
