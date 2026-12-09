const choiceDialog = $("choiceDialog");
let choixActif = false;

const choiceButton = (id, label) => `<button class="btn" type="button" id="${id}" data-tip="${esc(t(label))}">${esc(t(label))}</button>`;

function ouvrirChoix(contenu, initialiser){
  if(choixActif) return Promise.resolve("");
  choixActif = true;
  return new Promise(resolve => {
    choiceDialog.innerHTML = contenu;
    choiceDialog.returnValue = "";
    choiceDialog.showModal();
    const nettoyer = initialiser();
    choiceDialog.addEventListener("close", () => {
      nettoyer();
      choixActif = false;
      resolve(choiceDialog.returnValue);
    }, {once:true});
  });
}

function boutonParcourir(id, kind, ajouter = false){
  if(WEB) return;
  const champ = $(id);
  if(!champ) return;
  const label = kind === "folder" ? "js.choice.folder" : "js.choice.file";
  const ancre = champ.closest("label") || champ;
  ancre.insertAdjacentHTML("afterend", choiceButton(id + "Browse", label));
  const bouton = $(id + "Browse");
  bouton.classList.add("choix-parcourir");
  bouton.addEventListener("click", async () => {
    const chemin = await parcourir(kind, ajouter ? "" : champ.value, label);
    if(!chemin || !champ.isConnected) return;
    champ.value = ajouter && champ.value.trim() ? champ.value.trimEnd() + "\n" + chemin : chemin;
    champ.dispatchEvent(new Event("input", {bubbles:true}));
    champ.dispatchEvent(new Event("change", {bubbles:true}));
  });
}

function parcourir(kind, depart, label){
  return ouvrirChoix(`<h2 id="choiceTitle">${esc(t(label))}</h2>
    <div class="row">${choiceButton("choiceUp","js.choice.parent")}${choiceButton("choiceHome","js.choice.home")}<select id="choiceRoots" data-tip="${esc(t("js.choice.drive"))}" aria-label="${esc(t("js.choice.drive"))}"></select></div>
    <p id="choicePath" aria-live="polite"></p><div id="choiceEntries" class="choice-entries"></div>
    <div class="row">${choiceButton("choiceSelect","js.choice.select")}${choiceButton("choiceNo","js.choice.cancel")}</div>`, () => {
    let dossier = "", parent = "", demande = 0;
    const choix = $("choiceSelect"), liste = $("choiceEntries");
    choix.hidden = kind !== "folder";
    async function lister(path){
      const index = ++demande;
      choix.disabled = true;
      liste.replaceChildren();
      $("choicePath").textContent = t("js.choice.loading");
      let r;
      try{ r = await api("/api/selection?kind=" + kind + "&path=" + encodeURIComponent(path)); }
      catch(e){
        if(index === demande && choiceDialog.open) $("choicePath").textContent = errMsg(e);
        return;
      }
      if(index !== demande || !choiceDialog.open) return;
      dossier = r.dossier; parent = r.parent;
      $("choicePath").textContent = dossier;
      $("choiceUp").disabled = dossier === parent;
      $("choiceRoots").replaceChildren(new Option(t("js.choice.drive"), ""), ...r.racines.map(p => new Option(p,p)));
      choix.disabled = false;
      for(const entree of r.entrees){
        liste.insertAdjacentHTML("beforeend", `<button type="button" class="btn" data-tip="${esc(entree.nom)}">${svg(entree.dossier ? "disk" : "file")}<span>${esc(entree.nom)}</span></button>`);
        liste.lastElementChild.onclick = () => entree.dossier ? lister(entree.chemin) : choiceDialog.close(entree.chemin);
      }
    }
    $("choiceNo").onclick = () => choiceDialog.close("");
    $("choiceHome").onclick = () => lister("");
    $("choiceUp").onclick = () => lister(parent);
    $("choiceRoots").onchange = e => { if(e.target.value) lister(e.target.value); };
    choix.onclick = () => choiceDialog.close(dossier);
    lister(depart);
    return () => { demande++; };
  });
}

async function confirmerEcriture(operation, cible){
  const saisie = await ouvrirChoix(`<h2 id="choiceTitle">${esc(operation)}</h2>
    <p class="mono">${esc(cible)}</p>
    <label class="dest-f"><span>${esc(t("js.choice.type"))}</span>
    <input autofocus id="choicePhrase" data-tip="${esc(t("js.choice.type"))}" autocomplete="off" spellcheck="false"></label>
    <div class="row">${choiceButton("choiceNo","js.choice.cancel")}</div>`, () => {
    $("choicePhrase").oninput = e => { if(e.target.value === "POURSUIVRE") choiceDialog.close("saisi"); };
    $("choiceNo").onclick = () => choiceDialog.close("");
    return () => {};
  });
  if(saisie !== "saisi") return false;
  const decision = await ouvrirChoix(`<h2 id="choiceTitle">${esc(t("js.choice.verify"))}</h2>
    <p><strong>${esc(operation)}</strong></p><p class="mono">${esc(cible)}</p>
    <div class="row">${choiceButton("choiceNo","js.choice.no")}
    <button type="button" class="btn danger" id="choiceYes" data-tip="${esc(t("js.choice.verify"))}" disabled></button></div>`, () => {
    const oui = $("choiceYes"), echeance = performance.now() + 10000;
    function afficher(){
      const reste = Math.max(0, Math.ceil((echeance - performance.now()) / 1000));
      oui.disabled = reste > 0;
      oui.textContent = reste ? t("js.choice.wait", {n:reste}) : t("js.choice.yes");
    }
    oui.onclick = () => { if(performance.now() >= echeance) choiceDialog.close("oui"); };
    $("choiceNo").onclick = () => choiceDialog.close("");
    afficher();
    const minuterie = setInterval(afficher, 100);
    return () => clearInterval(minuterie);
  });
  return decision === "oui";
}
