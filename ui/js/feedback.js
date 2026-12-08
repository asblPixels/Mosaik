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

function feedbackVoix(){
  const locales = speechSynthesis.getVoices?.() || [];
  const langue = LOCALES[LANG].toLowerCase();
  const compatibles = locales.filter(v => v.localService && v.lang.toLowerCase().split(/[-_]/)[0] === LANG);
  const naturelle = v => /natural|enhanced|premium|neural/i.test(v.name);
  return compatibles.find(v => naturelle(v) && v.lang.toLowerCase() === langue)
    || compatibles.find(naturelle)
    || compatibles.find(v => v.lang.toLowerCase() === langue)
    || compatibles[0];
}

function feedbackParler(texte, remplacer = false){
  if(!feedbackOn || !window.speechSynthesis || !window.SpeechSynthesisUtterance) return;
  try{
    const annonce = new SpeechSynthesisUtterance(texte);
    const voix = feedbackVoix();
    if(voix) annonce.voice = voix;
    annonce.lang = voix ? voix.lang : LOCALES[LANG];
    annonce.rate = .94;
    annonce.volume = .65;
    if(remplacer) speechSynthesis.cancel();
    speechSynthesis.speak(annonce);
  }catch(e){}
}

function feedbackStart(kind){
  feedbackBip(440);
  feedbackBip(660, .09);
  feedbackParler(t(kind === "recup" ? "js.feedback.analysis_start" : "js.feedback.test"), true);
}

function feedbackPercent(palier){
  feedbackParler(t("js.feedback.percent", {n: palier}));
}

function feedbackDone(kind, scan = false){
  if(scan) feedbackPercent(100);
  feedbackBip(590);
  feedbackBip(790, .09);
  feedbackParler(t(scan ? "js.feedback.scan_done" : "js.feedback.analysis_done"));
}

feedbackToggle.onclick = () => {
  feedbackOn = !feedbackOn;
  feedbackToggle.setAttribute("aria-pressed", feedbackOn);
  try{ localStorage.setItem("mosaik-feedback", feedbackOn ? "on" : "off"); }catch(e){}
  if(feedbackOn) feedbackBip(620);
  else if(window.speechSynthesis) speechSynthesis.cancel();
};
document.addEventListener("click", e => {
  if(e.target.closest(".tool:not(:disabled), .scard:not(:disabled), .dev:not(:disabled)")){
    feedbackBip(620);
    feedbackBip(830, .055);
  }
}, true);
