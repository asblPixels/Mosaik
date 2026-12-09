/* Mosaïk — Socle : jeton, appels à l'API, utilitaires, info-bulle unique, thème, navigation entre les pages. */
// Jeton de la session : injecté par le serveur dans ui.html (balise meta), jamais dans un fichier .js.
const TOKEN = (document.querySelector('meta[name="mosaik-token"]') || {}).content || "";
const $ = id => document.getElementById(id);
const WEB = !!window.MosaikWeb;

/* ═══════════ Langues : français, anglais, néerlandais ═══════════
   Dictionnaires ui/lang/<fr|en|nl>.json (clés stables, mêmes clés partout). t("clé", {param}) renvoie le texte dans la
   langue choisie ; repli sur le français, puis sur la clé elle-même. Le HTML garde le texte français (repli sans script)
   et porte data-i18n (texte), data-i18n-html (texte avec <b>), data-i18n-tip (aide au survol), data-i18n-ph, data-i18n-aria. */
const LANGS = ["fr", "en", "nl"], LOCALES = {fr: "fr-BE", en: "en-GB", nl: "nl-BE"};
const EMBEDDED_LANGS = (() => {
  const contenu = document.querySelector('meta[name="mosaik-languages"]')?.content;
  try{ return JSON.parse(contenu) || {}; }catch(e){ return {}; }
})();
function loadDict(l){
  if(EMBEDDED_LANGS[l]) return EMBEDDED_LANGS[l];
  try{ const x = new XMLHttpRequest(); x.open("GET", "ui/lang/" + l + ".json", false); x.send();
    if(x.status === 200 || (x.status === 0 && x.responseText)) return JSON.parse(x.responseText); }catch(e){}
  return {};
}
function pickLang(){
  let l = null; try{ l = localStorage.getItem("mosaik-lang"); }catch(e){}
  if(LANGS.includes(l)) return l;
  for(const x of (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""])){
    const c = String(x).slice(0, 2).toLowerCase(); if(LANGS.includes(c)) return c; }
  return "fr";
}
const LANG = pickLang(), FRD = loadDict("fr"), DICT = LANG === "fr" ? FRD : loadDict(LANG);
function t(k, p){
  let s = DICT[k] !== undefined ? DICT[k] : FRD[k] !== undefined ? FRD[k] : k;
  if(p) s = s.replace(/\{(\w+)\}/g, (m, n) => p[n] != null ? p[n] : m);
  return s;
}
function applyI18n(){
  document.documentElement.lang = LANG;
  document.querySelectorAll("[data-i18n]").forEach(el => { const k = el.getAttribute("data-i18n"); const texte = t(k); if(texte !== k) el.textContent = texte; });
  document.querySelectorAll("[data-i18n-html]").forEach(el => { const k = el.getAttribute("data-i18n-html"); const texte = t(k); if(texte !== k) el.innerHTML = texte; });   // dictionnaires du dépôt : <b> seulement
  document.querySelectorAll("[data-i18n-tip]").forEach(el => el.setAttribute("data-tip", t(el.getAttribute("data-i18n-tip"))));
  document.querySelectorAll("[data-i18n-ph]").forEach(el => el.setAttribute("placeholder", t(el.getAttribute("data-i18n-ph"))));
  document.querySelectorAll("[data-i18n-aria]").forEach(el => el.setAttribute("aria-label", t(el.getAttribute("data-i18n-aria"))));
}
applyI18n();
$("langSel").value = LANG;
$("langSel").onchange = () => { try{ localStorage.setItem("mosaik-lang", $("langSel").value); }catch(e){} location.reload(); };
const decimal = s => LANG === "en" ? s : s.replace(".", ",");
const num = n => (+n || 0).toLocaleString(LOCALES[LANG]);
const UNITS = ["js.unit.b", "js.unit.kb", "js.unit.mb", "js.unit.gb", "js.unit.tb"];
const api = (p, body) => WEB ? window.MosaikWeb.api(p, body) : fetch(p, body ? {method:"POST", headers:{"X-Mosaik-Token":TOKEN,"Content-Type":"application/json"}, body:JSON.stringify(body)}
                                      : {headers:{"X-Mosaik-Token":TOKEN}}).then(r => r.json().then(j => (r.ok ? j : Promise.reject(j))));
const human = n => { n = +n || 0; let i=0; while(Math.abs(n)>=1024&&i<4){n/=1024;i++} return (i?decimal(n.toFixed(1)):n)+" "+t(UNITS[i]); };
const pctTxt = x => t("js.pct", {n: decimal(x.toFixed(1).replace(/\.0$/, ""))});
// Message d'une erreur de l'API : le code (si présent) est traduit, sinon le texte français renvoyé par le serveur.
const errMsg = (e, d) => (e && e.code && FRD["js.err." + e.code] !== undefined ? t("js.err." + e.code) : e && e.erreur) || t(d || "js.err.generic");
const dur = s => { s=Math.round(s); if(!s || s < 0) return "–"; const h=Math.floor(s/3600), m=Math.floor(s%3600/60); return h? h+" h "+m+" min" : m? m+" min "+(s%60)+" s" : s+" s"; };
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const show = (el, on) => { (typeof el === "string" ? $(el) : el).hidden = !on; };
function alertBox(id, msg, kind){ const e = $(id); e.className = "alert" + (msg ? " show" : "") + (kind ? " " + kind : ""); e.textContent = msg || ""; e.style.display = ""; }

/* ═══════════ Info-bulle unique, accessible (survol et focus clavier, ~400 ms, jamais hors écran) ═══════════ */
const Tip = (() => {
  const box = $("tipbox"); let timer = null, owner = null;
  function place(x, y, r){
    const m = 10, bw = box.offsetWidth, bh = box.offsetHeight, vw = innerWidth, vh = innerHeight;
    let left, top;
    if(r){ left = r.left + r.width / 2 - bw / 2; top = r.bottom + 8; if(top + bh > vh - m) top = r.top - bh - 8; }
    else { left = x + 14; top = y + 16; if(left + bw > vw - m) left = x - bw - 14; if(top + bh > vh - m) top = y - bh - 14; }
    box.style.left = Math.max(m, Math.min(left, vw - bw - m)) + "px";
    box.style.top = Math.max(m, Math.min(top, vh - bh - m)) + "px";
  }
  function open(el, text, pos){
    owner = el; box.textContent = text; box.classList.add("show");
    if(el){ el.setAttribute("aria-describedby", "tipbox"); }
    place(pos && pos.x, pos && pos.y, pos ? null : el.getBoundingClientRect());
  }
  function hide(){ clearTimeout(timer); timer = null; box.classList.remove("show"); if(owner) owner.removeAttribute("aria-describedby"); owner = null; }
  function arm(el){ clearTimeout(timer); const t = el.getAttribute("data-tip"); if(!t) return; timer = setTimeout(() => open(el, t), 400); }
  document.addEventListener("mouseover", e => { const el = e.target.closest("[data-tip]"); if(el === owner) return; hide(); if(el) arm(el); });
  document.addEventListener("focusin", e => { const el = e.target.closest("[data-tip]"); hide();
    let kb = true; try{ kb = e.target.matches(":focus-visible"); }catch(_){}
    if(el && kb) arm(el); });                       // au clavier seulement (pas après un clic)
  document.addEventListener("mousedown", hide);
  document.addEventListener("focusout", hide);
  document.addEventListener("keydown", e => { if(e.key === "Escape") hide(); });
  addEventListener("scroll", hide, true);
  return { hide, at: (text, x, y) => { clearTimeout(timer); open(null, text, {x, y}); } };
})();

/* ═══════════ Thème clair / sombre ═══════════ */
const THEMES = ["auto", "light", "dark"], TLBL = {auto:"js.theme.auto", light:"js.theme.light", dark:"js.theme.dark"};
function applyTheme(m){
  const dark = m === "dark" || (m === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("themeLbl").textContent = t(TLBL[m]); mapColors(); if(lastMap) drawMap(lastMap);
}
let theme = "auto"; try{ theme = localStorage.getItem("mosaik-theme") || "auto"; }catch(e){}
$("themeBtn").onclick = () => { theme = THEMES[(THEMES.indexOf(theme) + 1) % 3]; try{ localStorage.setItem("mosaik-theme", theme); }catch(e){} applyTheme(theme); };
try{ matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => applyTheme(theme)); }catch(e){}

/* ═══════════ Navigation ═══════════ */
const PAGES = ["home","expert","run","turbo","sanit","report","histo","about"];
function go(p){
  PAGES.forEach(x => show("p-" + x, x === p));
  document.querySelectorAll("#nav button[data-p]").forEach(b => b.classList.toggle("on", b.dataset.p === p));
  if(p === "turbo") tPoll(); if(p === "sanit") sLoad(); if(p === "report") rPrep(); if(p === "histo") hLoad();
  const nb = document.querySelector(`#nav button[data-p="${p}"]`); if(nb) $("crumb").textContent = nb.textContent.trim();
  Tip.hide(); scrollTo(0, 0);
}
$("aboutHome").onclick = () => go("home");
if(LANG === "en") $("aboutGuide").href = "https://github.com/asblPixels/Mosaik/blob/main/README.md#recovery-tutorial";
$("kTask").onclick = () => { if(!$("navRun").hidden) go("run"); };
$("nav").onclick = e => { const b = e.target.closest("button[data-p]"); if(b) go(b.dataset.p); };


// Retour au catalogue depuis toutes les pages et les fenêtres d'outils.
const retourHub = $("retourHub");
retourHub.onclick = () => {
  if($("proModal")?.classList.contains("show")) $("proClose").click();
  go("home");
  setStep(2);
  document.querySelector("#tools .tool")?.focus({preventScroll:true});
  scrollTo(0, 0);
};
$("retourOutil").onclick = retourHub.onclick;
