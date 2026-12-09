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

function feedbackStart(){
  feedbackBip(440);
  feedbackBip(660, .09);
}

function feedbackDone(kind, phase = "termine"){
  if(phase !== "termine") return;
  feedbackBip(590);
  feedbackBip(790, .09);
}

feedbackToggle.onclick = () => {
  feedbackOn = !feedbackOn;
  feedbackToggle.setAttribute("aria-pressed", feedbackOn);
  try{ localStorage.setItem("mosaik-feedback", feedbackOn ? "on" : "off"); }catch(e){}
  if(feedbackOn) feedbackBip(620);
};
document.addEventListener("click", e => {
  const carte = e.target.closest(".tool:not(:disabled)");
  const raccourci = e.target.closest("#navTurbo, #navSanit, #navReport, #navHisto, #hParts, #hRaid, #hUnlock, #hHex");
  if(carte || raccourci || e.target.closest(".scard:not(:disabled), .dev:not(:disabled)")){
    feedbackBip(620);
    feedbackBip(830, .055);
  }
}, true);
