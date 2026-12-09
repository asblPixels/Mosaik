/* Retours de l’interface. Les annonces utilisent la voix du système, si disponible. */
const feedbackToggle = $("feedbackSound");
let feedbackOn = true, feedbackAudio;
try{ feedbackOn = localStorage.getItem("mosaik-feedback") !== "off"; }catch(e){}
feedbackToggle.setAttribute("aria-pressed", feedbackOn);

function feedbackBip(frequence, delai = 0){
  if(!feedbackOn) return;
  const Audio = window.AudioContext || window.webkitAudioContext;
  if(!Audio) return;
  try{
    feedbackAudio ||= new Audio();
    if(feedbackAudio.state === "suspended") feedbackAudio.resume().catch(() => {});
    const debut = feedbackAudio.currentTime + delai;
    const onde = feedbackAudio.createOscillator(), gain = feedbackAudio.createGain();
    onde.type = "sine"; onde.frequency.value = frequence;
    gain.gain.setValueAtTime(0.0001, debut);
    gain.gain.exponentialRampToValueAtTime(.035, debut + .012);
    gain.gain.exponentialRampToValueAtTime(.0001, debut + .085);
    onde.connect(gain); gain.connect(feedbackAudio.destination);
    onde.start(debut); onde.stop(debut + .09);
  }catch(e){}
}

const feedbackFile = [];
let feedbackPlayer = null;

function feedbackArreter(){
  feedbackFile.length = 0;
  if(feedbackPlayer){
    const player = feedbackPlayer;
    feedbackPlayer = null;
    player.pause();
    player.removeAttribute("src");
    player.load();
  }
}

function feedbackSuivant(){
  if(feedbackPlayer || !feedbackFile.length) return;
  const cle = feedbackFile.shift();
  const player = new Audio(`ui/voice/${LANG}/${cle}.mp3`);
  feedbackPlayer = player;
  player.volume = .65;
  const avancer = () => {
    if(feedbackPlayer !== player) return;
    feedbackPlayer = null;
    feedbackSuivant();
  };
  player.onended = avancer;
  player.onerror = avancer;
  player.play().catch(avancer);
}

function feedbackParler(cle, remplacer = false){
  if(!feedbackOn || typeof Audio !== "function") return;
  if(remplacer) feedbackArreter();
  feedbackFile.push(cle);
  feedbackSuivant();
}

function feedbackOutil(cle){
  if(cle) feedbackParler(cle, !suiviSonore);
}

function feedbackStart(kind){
  feedbackBip(440);
  feedbackBip(660, .09);
  const annonce = {recup:"analysis_start", partitions:"partitions_start", image:"image_start"}[kind] || "test";
  feedbackParler("js.feedback." + annonce, true);
}

function feedbackPercent(palier){
  feedbackParler("js.feedback.percent." + palier);
}

function feedbackDone(kind, phase = "termine"){
  if(phase !== "termine"){
    feedbackParler(phase === "arrete" ? "js.feedback.stopped" : "js.feedback.error", true);
    return;
  }
  if(kind !== "health") feedbackPercent(100);
  feedbackBip(590);
  feedbackBip(790, .09);
  const annonce = {image:"image_done", health:"analysis_done"}[kind] || "scan_done";
  feedbackParler("js.feedback." + annonce);
}

feedbackToggle.onclick = () => {
  feedbackOn = !feedbackOn;
  feedbackToggle.setAttribute("aria-pressed", feedbackOn);
  try{ localStorage.setItem("mosaik-feedback", feedbackOn ? "on" : "off"); }catch(e){}
  if(feedbackOn) feedbackBip(620);
  else feedbackArreter();
};
document.addEventListener("click", e => {
  const carte = e.target.closest(".tool:not(:disabled)");
  const raccourci = e.target.closest("#navTurbo, #navSanit, #navReport, #navHisto, #hParts, #hRaid, #hUnlock, #hHex");
  if(carte || raccourci || e.target.closest(".scard:not(:disabled), .dev:not(:disabled)")){
    feedbackBip(620);
    feedbackBip(830, .055);
  }
  feedbackOutil(carte?.dataset.voice || raccourci?.dataset.i18n || raccourci?.querySelector("[data-i18n]")?.dataset.i18n);
}, true);
