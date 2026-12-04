// Mosaïk en ligne — moteur Python (Pyodide) exécuté dans un Web Worker.
// L'image disque est lue directement sur l'ordinateur (WORKERFS) : rien n'est envoyé sur internet.
import { loadPyodide } from "../pyodide/pyodide.mjs";

const PY = `
import sys, json, time, os
sys.path.insert(0, "/app")
import mosaik, js
J = mosaik.JOB
J.reset()
J.running = True
J.source = IMG_PATH
_last = [0.0]

def _tick(force=False):
    now = time.time()
    if force or now - _last[0] > 0.25:
        _last[0] = now
        js.sendStatus(json.dumps(J.status(1 << 30)))

def _onfile(meta):
    m = dict(meta)
    js.sendFile(m["path"], json.dumps(m))
    _tick()

J.on_tick = _tick
J.on_file = _onfile
cfg = json.loads(CFG_JSON)
cfg.update(source=IMG_PATH, out="/out", tsk=False, clone=False, hashdb="")
mosaik.run_scan(cfg, J)
for n in ("rapport.csv", "LISEZMOI.txt"):
    p = os.path.join(J.out_dir, n)
    if os.path.exists(p):
        js.sendExtra(p, n)
J.on_tick = None
_tick(True)
`;

self.onmessage = async (e) => {
  const { file, cfg } = e.data;
  try {
    const py = await loadPyodide({ indexURL: new URL("../pyodide/", import.meta.url).href });
    // mosaik.py et les modules du moteur (paquet mosaik_app), listés par tools/build_web.py
    const PY_FILES = ["mosaik.py", "mosaik_app/__init__.py", "mosaik_app/carving/__init__.py", "mosaik_app/carving/archives.py", "mosaik_app/carving/documents.py", "mosaik_app/carving/fragments.py", "mosaik_app/carving/images.py", "mosaik_app/carving/multimedia.py", "mosaik_app/carving/octets.py", "mosaik_app/carving/signatures.py", "mosaik_app/clonage.py", "mosaik_app/config.py", "mosaik_app/disques.py", "mosaik_app/job.py", "mosaik_app/plateforme.py", "mosaik_app/recuperation.py", "mosaik_app/sleuthkit.py", "mosaik_app/source.py"];
    const codes = await Promise.all(PY_FILES.map(async (f) => {
      const r = await fetch(new URL(f, import.meta.url));
      if (!r.ok) throw new Error("Module introuvable : " + f);
      return r.text();
    }));
    PY_FILES.forEach((f, i) => {
      const path = "/app/" + f;
      py.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")));
      py.FS.writeFile(path, codes[i]);
    });
    py.FS.mkdirTree("/img");
    py.FS.mount(py.FS.filesystems.WORKERFS, { files: [file] }, "/img");
    self.sendStatus = (json) => postMessage({ type: "status", status: JSON.parse(json) });
    self.sendFile = (path, meta) => {
      const bytes = py.FS.readFile(path);
      postMessage({ type: "file", meta: JSON.parse(meta), bytes }, [bytes.buffer]);
      py.FS.unlink(path);
    };
    self.sendExtra = (path, name) => {
      const bytes = py.FS.readFile(path);
      postMessage({ type: "extra", name, bytes }, [bytes.buffer]);
    };
    postMessage({ type: "ready" });
    py.globals.set("IMG_PATH", "/img/" + file.name);
    py.globals.set("CFG_JSON", JSON.stringify(cfg));
    py.runPython(PY);
  } catch (err) {
    postMessage({ type: "error", message: String((err && err.message) || err) });
  }
};
