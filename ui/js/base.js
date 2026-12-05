/* Mosaïk — Socle : jeton, appels à l'API, utilitaires, info-bulle unique, thème, navigation entre les pages. */
// Jeton de la session : injecté par le serveur dans ui.html (balise meta), jamais dans un fichier .js.
const TOKEN = (document.querySelector('meta[name="mosaik-token"]') || {}).content || "";
const $ = id => document.getElementById(id);
const WEB = !!window.MosaikWeb;
const api = (p, body) => WEB ? window.MosaikWeb.api(p, body) : fetch(p, body ? {method:"POST", headers:{"X-Mosaik-Token":TOKEN,"Content-Type":"application/json"}, body:JSON.stringify(body)}
                                      : {headers:{"X-Mosaik-Token":TOKEN}}).then(r => r.json().then(j => (r.ok ? j : Promise.reject(j))));
const human = n => { n = +n || 0; const u=["o","Ko","Mo","Go","To"]; let i=0; while(Math.abs(n)>=1024&&i<4){n/=1024;i++} return (i?n.toFixed(1).replace(".",","):n)+" "+u[i]; };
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
const THEMES = ["auto", "light", "dark"], TLBL = {auto:"Auto", light:"Clair", dark:"Sombre"};
function applyTheme(t){
  const dark = t === "dark" || (t === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("themeLbl").textContent = TLBL[t]; mapColors(); if(lastMap) drawMap(lastMap);
}
let theme = "dark"; try{ theme = localStorage.getItem("mosaik-theme") || "dark"; }catch(e){}   // charte « Labo » sombre par défaut
$("themeBtn").onclick = () => { theme = THEMES[(THEMES.indexOf(theme) + 1) % 3]; try{ localStorage.setItem("mosaik-theme", theme); }catch(e){} applyTheme(theme); };
try{ matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => applyTheme(theme)); }catch(e){}

/* ═══════════ Navigation ═══════════ */
const PAGES = ["home","guide","turbo","sanit","report","about"];   // « run » vit dans le Hub (accueil)
function go(p){
  if(p === "run") p = "home";
  PAGES.forEach(x => show("p-" + x, x === p));
  document.querySelectorAll("#nav button[data-p]").forEach(b => b.classList.toggle("on", b.dataset.p === p));
  if(p === "turbo") tPoll(); if(p === "sanit") sLoad(); if(p === "report") rPrep();
  const nb = document.querySelector(`#nav button[data-p="${p}"]`); if(nb) $("crumb").textContent = nb.textContent.trim();
  Tip.hide(); scrollTo(0, 0);
}
$("kTask").onclick = () => { if(!$("navRun").hidden) go("run"); };
$("nav").onclick = e => { const b = e.target.closest("button[data-p]"); if(b) go(b.dataset.p); };
