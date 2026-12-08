"""Effacement sécurisé d'un SSD (« sanitize ») : définitif, irréversible.

Méthodes, de la plus sûre à la moins sûre, selon ce que le support annonce :
  NVMe  : sanitize « crypto erase » → sanitize « block erase » → format avec
          effacement cryptographique → format avec effacement des données (nvme-cli) ;
  SATA  : sanitize « crypto scramble » → sanitize « block erase » → ATA Secure
          Erase amélioré → ATA Secure Erase (hdparm) ;
  autre : discard sécurisé (blkdiscard --secure) → remplissage de zéros (blkdiscard -z).
Sous Windows 10/11 (turbo/sanitize_win.py, sans outil externe) : NVMe sanitize par
IOCTL_STORAGE_REINITIALIZE_MEDIA quand le contrôleur l'annonce, puis écrasement complet
(zéros, ou aléatoire puis zéros) de tout le disque physique (PhysicalDriveN).

Sur un SSD, un simple écrasement ne garantit rien (zones de réserve, remappage) :
seules les commandes intégrées au contrôleur effacent toutes les cellules.

Garde-fous (tous obligatoires, aucun contournement possible) :
  - droits administrateur (Linux, ou Windows : voir sanitize_win.py) ;
  - disque entier uniquement (jamais une partition) ;
  - aucune partition montée, aucune swap active, disque système refusé,
    aucun volume LVM / RAID / chiffré ouvert dessus ;
  - refus si un dossier protégé (destination d'une récupération…) est sur ce disque ;
  - plan préalable, puis phrase de confirmation exacte « EFFACER <numéro de série> »
    et jeton à usage unique valable 10 minutes, lié au disque et à la méthode ;
  - vérification après effacement : des échantillons relevés avant doivent tous
    avoir changé ; certificat d'effacement JSON + TXT.
"""
import datetime
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import threading
import time

TOKEN_TTL = 600            # secondes de validité d'un plan
ATA_PASSWORD = "mosaik"    # mot de passe ATA temporaire, documenté : si l'effacement est interrompu,
                           # le disque se déverrouille avec : hdparm --security-disable mosaik /dev/sdX
SAMPLES = 64               # échantillons de vérification
SAMPLE_SIZE = 4096

# méthode → (libellé, famille, garantie)
METHODS = {
    "nvme-sanitize-crypto": ("NVMe sanitize — effacement cryptographique", "nvme", "totale"),
    "nvme-sanitize-block": ("NVMe sanitize — effacement des blocs", "nvme", "totale"),
    "nvme-format-crypto": ("NVMe format — effacement cryptographique", "nvme", "élevée"),
    "nvme-format-user": ("NVMe format — effacement des données", "nvme", "élevée"),
    "ata-sanitize-crypto": ("ATA sanitize — brouillage cryptographique", "ata", "totale"),
    "ata-sanitize-block": ("ATA sanitize — effacement des blocs", "ata", "totale"),
    "ata-secure-erase-enhanced": ("ATA Secure Erase amélioré", "ata", "élevée"),
    "ata-secure-erase": ("ATA Secure Erase", "ata", "élevée"),
    "discard-secure": ("Discard sécurisé (blkdiscard --secure)", "generic", "moyenne"),
    "zero-fill": ("Remplissage de zéros (blkdiscard -z)", "generic", "limitée sur SSD"),
    # Windows (sanitize_win.py) ; la garantie de l'écrasement dépend du disque (élevée sur disque dur)
    "win-nvme-sanitize-crypto": ("NVMe sanitize — effacement cryptographique (Windows)", "win-nvme", "totale"),
    "win-nvme-sanitize-block": ("NVMe sanitize — effacement des blocs (Windows)", "win-nvme", "totale"),
    "win-nvme-sanitize-overwrite": ("NVMe sanitize — réécriture par le contrôleur (Windows)", "win-nvme", "totale"),
    "win-nvme-format-crypto": ("NVMe Format NVM — effacement cryptographique (Windows)", "win-nvme", "élevée"),
    "win-nvme-format-user": ("NVMe Format NVM — effacement des données (Windows)", "win-nvme", "élevée"),
    "win-ata-sanitize-crypto": ("ATA sanitize — brouillage cryptographique (Windows)", "win-ata", "totale"),
    "win-ata-sanitize-block": ("ATA sanitize — effacement des blocs (Windows)", "win-ata", "totale"),
    "win-ata-secure-erase-enhanced": ("ATA Secure Erase amélioré (Windows)", "win-ata", "élevée"),
    "win-ata-secure-erase": ("ATA Secure Erase (Windows)", "win-ata", "élevée"),
    "win-overwrite-zero": ("Écrasement complet — zéros (1 passage)", "win", "élevée"),
    "win-overwrite-random-zero": ("Écrasement complet — aléatoire puis zéros (2 passages)", "win", "élevée"),
    "win-overwrite-zero-verify": ("Écrasement complet — zéros puis relecture intégrale (2× plus long)", "win",
                                  "élevée"),
}


class SanitizeError(Exception):
    pass


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except FileNotFoundError:
        return 127, "", "outil absent : %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return -1, "", "délai dépassé (%d s)" % timeout


def _on_windows():
    return os.name == "nt"


def _win():
    from turbo import sanitize_win
    return sanitize_win


def _is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _name(device):
    return os.path.basename(os.path.realpath(device))


def _sys(name, rel, default=""):
    try:
        with open("/sys/class/block/%s/%s" % (name, rel)) as f:
            return f.read().strip()
    except OSError:
        return default


# ── analyse des sorties d'outils (testées avec des sorties réelles) ──────────

def parse_nvme_id_ctrl(text):
    """Capacités utiles de `nvme id-ctrl -o json`."""
    try:
        d = json.loads(text)
    except ValueError:
        return {}
    sanicap, fna, oacs = int(d.get("sanicap", 0)), int(d.get("fna", 0)), int(d.get("oacs", 0))
    return {"model": str(d.get("mn", "")).strip(), "serial": str(d.get("sn", "")).strip(),
            "sanitize_crypto": bool(sanicap & 0x1), "sanitize_block": bool(sanicap & 0x2),
            "sanitize_overwrite": bool(sanicap & 0x4), "format": bool(oacs & 0x2),
            "format_crypto": bool(fna & 0x4)}


def parse_hdparm_identify(text):
    """Capacités et état de sécurité de `hdparm -I`."""
    low = text.lower()
    sec = low.split("security:", 1)[1].split("\n\n", 1)[0] if "security:" in low else ""

    def field(label):
        m = re.search(r"^\s*%s:\s*(.+)$" % re.escape(label), text, re.M)
        return m.group(1).strip() if m else ""

    return {"model": field("Model Number"), "serial": field("Serial Number"),
            "security_supported": bool(re.search(r"^\s*supported\s*$", sec, re.M)),
            "enhanced_erase": bool(re.search(r"^\s*supported: enhanced erase", sec, re.M))
            and "not\tsupported: enhanced erase" not in sec and "not supported: enhanced erase" not in sec,
            "frozen": bool(re.search(r"^\s*frozen\s*$", sec, re.M)),
            "locked": bool(re.search(r"^\s*locked\s*$", sec, re.M)),
            "enabled": bool(re.search(r"^\s*enabled\s*$", sec, re.M)),
            "erase_minutes": max([int(x) for x in re.findall(r"(\d+)min for (?:enhanced )?security erase", sec)] or [0]),
            "sanitize_crypto": "crypto_scramble_ext command" in low,
            "sanitize_block": "block_erase_ext command" in low}


def nvme_controller(device):
    """/dev/nvme0n1 → /dev/nvme0 (sanitize s'applique au contrôleur)."""
    return re.sub(r"n\d+$", "", device)


# ── garde-fous ───────────────────────────────────────────────────────────────

def _lsblk_tree(device):
    rc, out, _ = _run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,MOUNTPOINT,FSTYPE,SIZE", device], 20)
    if rc != 0:
        return None
    try:
        return json.loads(out).get("blockdevices", [None])[0]
    except (ValueError, IndexError):
        return None


def _walk(node):
    yield node
    for c in node.get("children") or []:
        yield from _walk(c)


PARTITION_PROBLEM = "c'est une partition : seul un disque entier peut être effacé"


def safety_problems(device, protected_paths=(), deep=False):
    """Liste des raisons qui interdisent l'effacement (vide = autorisé).
    deep (Windows) : essaie aussi de verrouiller chaque volume du disque."""
    if _on_windows():
        return _win().safety_problems(device, protected_paths, deep=deep)
    probs = []
    if not _is_root():
        probs.append("droits administrateur nécessaires")
    real = os.path.realpath(device)
    name = _name(device)
    if not os.path.exists(real) or not os.path.exists("/sys/class/block/%s" % name):
        return probs + ["périphérique introuvable : %s" % device]
    if os.path.exists("/sys/class/block/%s/partition" % name):
        probs.append(PARTITION_PROBLEM)
    tree = _lsblk_tree(real)
    if not isinstance(tree, dict) or not tree.get("name"):
        return probs + ["impossible de vérifier la topologie du périphérique"]
    nodes = list(_walk(tree))
    for n in nodes:
        if n.get("mountpoint"):
            probs.append("%s est monté sur %s" % (n.get("path") or n.get("name"), n["mountpoint"]))
        if n is not tree and n.get("type") in ("lvm", "crypt", "raid0", "raid1", "raid5", "raid6", "raid10", "md"):
            probs.append("%s (%s) est ouvert sur ce disque" % (n.get("path") or n.get("name"), n["type"]))
    try:
        with open("/proc/swaps") as f:
            swaps = [ln.split()[0] for ln in f.read().splitlines()[1:] if ln.strip()]
    except OSError:
        swaps = []
    paths = {os.path.realpath(n.get("path") or "/dev/" + n.get("name", "")) for n in nodes} | {real}
    for s in swaps:
        if os.path.realpath(s) in paths:
            probs.append("zone d'échange (swap) active : %s" % s)
    rc, root_src, _ = _run(["findmnt", "-n", "-o", "SOURCE", "/"], 10)
    if rc == 0 and os.path.realpath(_mount_source(root_src)) in paths:
        probs.append("disque système (contient /)")
    for holder in os.listdir("/sys/class/block/%s/holders" % name) if os.path.isdir(
            "/sys/class/block/%s/holders" % name) else []:
        probs.append("utilisé par %s" % holder)
    for p in protected_paths or ():
        if p and _path_on_device(p, paths):
            probs.append("le dossier %s est sur ce disque" % p)
    return sorted(set(probs))


def _path_on_device(path, dev_paths):
    p = os.path.abspath(path)
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    rc, src, _ = _run(["findmnt", "-n", "-o", "SOURCE", "-T", p], 10)
    return rc == 0 and os.path.realpath(_mount_source(src)) in dev_paths


def _mount_source(text):
    """« /dev/sda2[/@home] » (sous-volume Btrfs) → « /dev/sda2 »."""
    return re.sub(r"\[.*\]$", "", text.strip().splitlines()[0] if text.strip() else "")


# ── inspection et plan ───────────────────────────────────────────────────────

def inspect(device, runner=None):
    """Identité du disque et méthodes possibles, de la plus sûre à la moins sûre."""
    if _on_windows() and runner is None:      # runner : sorties d'outils Linux simulées (tests)
        return _win().inspect(device)
    run = runner or _run
    real = os.path.realpath(device)
    name = _name(device)
    size = int(_sys(name, "size", "0") or 0) * 512
    info = {"device": real, "name": name, "size": size, "model": _sys(name, "device/model"),
            "serial": _sys(name, "device/serial"), "rotational": _sys(name, "queue/rotational") == "1",
            "transport": "nvme" if name.startswith("nvme") else "", "methods": [], "notes": []}
    if name.startswith("nvme"):
        rc, out, _ = run(["nvme", "id-ctrl", nvme_controller(real), "-o", "json"], 30)
        cap = parse_nvme_id_ctrl(out) if rc == 0 else {}
        if rc == 127:
            info["notes"].append("installez nvme-cli pour les méthodes NVMe intégrées au contrôleur")
        info["model"] = cap.get("model") or info["model"]
        info["serial"] = cap.get("serial") or info["serial"]
        for key, method in (("sanitize_crypto", "nvme-sanitize-crypto"), ("sanitize_block", "nvme-sanitize-block"),
                            ("format_crypto", "nvme-format-crypto"), ("format", "nvme-format-user")):
            if cap.get(key):
                info["methods"].append(method)
    elif shutil.which("hdparm") or runner:
        rc, out, _ = run(["hdparm", "-I", real], 30)
        cap = parse_hdparm_identify(out) if rc == 0 and "ATA device" in out else {}
        if cap:
            info["transport"] = "ata"
            info["model"] = cap.get("model") or info["model"]
            info["serial"] = cap.get("serial") or info["serial"]
            info["erase_minutes"] = cap.get("erase_minutes", 0)
            if cap.get("sanitize_crypto"):
                info["methods"].append("ata-sanitize-crypto")
            if cap.get("sanitize_block"):
                info["methods"].append("ata-sanitize-block")
            if cap.get("security_supported") and not cap.get("locked"):
                if cap.get("enhanced_erase"):
                    info["methods"].append("ata-secure-erase-enhanced")
                info["methods"].append("ata-secure-erase")
            if cap.get("frozen"):
                info["frozen"] = True
                info["notes"].append("sécurité ATA « frozen » : mettez l'ordinateur en veille puis réveillez-le, "
                                     "ou rebranchez le disque à chaud, puis relancez l'analyse")
                info["methods"] = [m for m in info["methods"] if not m.startswith("ata-secure")]
    if _sys(name, "queue/discard_max_bytes", "0") not in ("", "0"):
        info["methods"].append("discard-secure")
    info["methods"].append("zero-fill")
    if not info["rotational"] and info["methods"] == ["zero-fill"]:
        info["notes"].append("aucune commande d'effacement intégrée détectée : sur un SSD, le remplissage de "
                             "zéros n'atteint pas les zones de réserve")
    info["serial"] = info["serial"] or name
    return info


_PLANS = {}
_PLANS_LOCK = threading.Lock()


def make_plan(device, method=None, protected_paths=(), runner=None, init_gpt=False):
    """Prépare un effacement. Renvoie le plan avec la phrase de confirmation et un jeton.
    init_gpt (Windows) : après l'effacement, initialiser le disque en GPT vierge au lieu de le laisser
    « non initialisé »."""
    info = inspect(device, runner)
    info["init_gpt"] = bool(init_gpt)
    method = method or (info["methods"][0] if info["methods"] else None)
    if method not in info["methods"]:
        raise SanitizeError("méthode non disponible sur ce disque : %s" % method)
    plan = dict(info, method=method, label=METHODS[method][0],
                guarantee=(info.get("guarantees") or {}).get(method) or METHODS[method][2],
                choices=[{"id": m, "label": METHODS[m][0],
                          "guarantee": (info.get("guarantees") or {}).get(m) or METHODS[m][2]} for m in info["methods"]],
                problems=safety_problems(device, protected_paths, deep=True),
                confirm_phrase="EFFACER %s" % info["serial"], commands=commands(info, method),
                expires=time.time() + TOKEN_TTL)
    plan["token"] = secrets.token_urlsafe(16)
    with _PLANS_LOCK:
        _PLANS[plan["token"]] = plan
    return plan


def commands(info, method):
    """Commandes exactes (affichées avant exécution). Le mot de passe ATA est temporaire."""
    if method.startswith("win-"):
        return _win().commands(info, method)
    dev = info["device"]
    if method == "nvme-sanitize-crypto":
        return [["nvme", "sanitize", nvme_controller(dev), "--sanact=4"]]
    if method == "nvme-sanitize-block":
        return [["nvme", "sanitize", nvme_controller(dev), "--sanact=2"]]
    if method == "nvme-format-crypto":
        return [["nvme", "format", dev, "--ses=2", "--force"]]
    if method == "nvme-format-user":
        return [["nvme", "format", dev, "--ses=1", "--force"]]
    if method == "ata-sanitize-crypto":
        return [["hdparm", "--yes-i-know-what-i-am-doing", "--sanitize-crypto-scramble", dev]]
    if method == "ata-sanitize-block":
        return [["hdparm", "--yes-i-know-what-i-am-doing", "--sanitize-block-erase", dev]]
    if method in ("ata-secure-erase-enhanced", "ata-secure-erase"):
        flag = "--security-erase-enhanced" if method.endswith("enhanced") else "--security-erase"
        return [["hdparm", "--user-master", "u", "--security-set-pass", ATA_PASSWORD, dev],
                ["hdparm", "--user-master", "u", flag, ATA_PASSWORD, dev]]
    if method == "discard-secure":
        return [["blkdiscard", "--secure", "-f", dev]]
    if method == "zero-fill":
        return [["blkdiscard", "-z", "-f", dev]]
    raise SanitizeError("méthode inconnue : %s" % method)


# ── échantillons de vérification ─────────────────────────────────────────────

def sample_offsets(size, n=SAMPLES, seed=None):
    """Début, fin et positions réparties sur tout le disque (alignées sur 4 Kio)."""
    if size < SAMPLE_SIZE:
        return []
    last = (size - SAMPLE_SIZE) // SAMPLE_SIZE * SAMPLE_SIZE
    r = random.Random(seed)
    offs = {0, last}
    for i in range(n - 2):
        lo = size * i // (n - 2)
        offs.add(min(last, (lo + r.randrange(max(1, size // (n - 2)))) // SAMPLE_SIZE * SAMPLE_SIZE))
    return sorted(offs)


def read_samples(device, offsets):
    out = []
    fd = os.open(device, os.O_RDONLY)
    try:
        for off in offsets:
            try:
                data = os.pread(fd, SAMPLE_SIZE, off)
                out.append(hashlib.sha256(data).hexdigest() + (":z" if not data.strip(b"\x00") else ""))
            except OSError:
                out.append("illisible")
    finally:
        os.close(fd)
    return out


def verify(before, after):
    """Compare les échantillons. Un échantillon vide avant (zéros) ne prouve rien : ignoré."""
    usable = [(b, a) for b, a in zip(before, after) if not b.endswith(":z") and b != "illisible"]
    changed = sum(1 for b, a in usable if a != b)
    zeros_after = sum(1 for a in after if a.endswith(":z"))
    return {"samples": len(before), "comparable": len(usable), "changed": changed,
            "zeros_after": zeros_after,
            "ok": bool(usable) and changed == len(usable) or (not usable and zeros_after == len(after))}


# ── exécution ────────────────────────────────────────────────────────────────

class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "attente"      # attente | effacement | verification | termine | erreur
        self.plan = None
        self.message = ""
        self.result = None
        self.started = 0.0
        self.progress = None        # écrasement Windows : passage, octets, vitesse, temps restant
        self.stop_requested = False


JOB = Job()


def _wait_nvme_sanitize(ctrl, logger, timeout):
    """Attend la fin du sanitize NVMe (commande asynchrone) via le journal sanitize."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        rc, out, _ = _run(["nvme", "sanitize-log", ctrl, "-o", "json"], 30)
        try:
            d = json.loads(out) if rc == 0 else {}
            d = next(iter(d.values())) if d and isinstance(next(iter(d.values())), dict) else d
            sstat = int(d.get("sstat", d.get("SSTAT", 0)))
            sprog = int(d.get("sprog", d.get("SPROG", 0)))
        except (ValueError, StopIteration, AttributeError, TypeError):
            sstat, sprog = 0, 0
        status = sstat & 0x7
        if status in (1, 4) and time.time() - t0 > 5:   # 1, 4 = terminé avec succès
            return True
        if status == 3:                               # 3 = échec
            raise SanitizeError("le contrôleur NVMe signale un échec du sanitize")
        if logger and sprog:
            logger.info("SANITIZE", "effacement en cours", progression="%d %%" % (sprog * 100 // 65536))
        time.sleep(5)
    raise SanitizeError("délai dépassé en attendant la fin du sanitize")


def parse_ata_sanitize_status(text):
    """'en_cours' | 'ok' | 'echec' | 'inconnu' d'après `hdparm --sanitize-status`."""
    low = text.lower()
    if "in process" in low or "in progress" in low:
        return "en_cours"
    if "completed with error" in low or "failed" in low:
        return "echec"
    if "completed without error" in low:
        return "ok"
    return "inconnu"


def _wait_ata_sanitize(dev, logger, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        rc, out, _ = _run(["hdparm", "--sanitize-status", dev], 30)
        st = parse_ata_sanitize_status(out) if rc == 0 else "inconnu"
        if st == "ok":
            return True
        if st == "echec":
            raise SanitizeError("le disque signale un échec du sanitize ATA")
        if logger and st == "en_cours":
            m = re.search(r"progress:\s*(0x[0-9a-f]+)", out.lower())
            logger.info("SANITIZE", "effacement en cours",
                        progression="%d %%" % (int(m.group(1), 16) * 100 // 65536) if m else "?")
        time.sleep(5)
    raise SanitizeError("délai dépassé en attendant la fin du sanitize ATA")


def execute(token, confirm, logger=None, report_dir=None, protected_paths=()):
    """Lance l'effacement après contrôle du jeton, de la phrase et des garde-fous."""
    with _PLANS_LOCK:
        plan = _PLANS.pop(token, None)
    if not plan:
        raise SanitizeError("plan inconnu ou déjà utilisé : refaites l'analyse du disque")
    if time.time() > plan["expires"]:
        raise SanitizeError("plan expiré (10 minutes) : refaites l'analyse du disque")
    if (confirm or "").strip() != plan["confirm_phrase"]:
        raise SanitizeError("phrase de confirmation incorrecte : tapez exactement « %s »" % plan["confirm_phrase"])
    current = inspect(plan["device"])                  # le disque n'a pas été échangé entre-temps
    if current["serial"] != plan["serial"] or current["size"] != plan["size"]:
        raise SanitizeError("le disque a changé depuis l'analyse : effacement annulé")
    problems = safety_problems(plan["device"], protected_paths)
    if problems:
        raise SanitizeError("effacement refusé : " + " ; ".join(problems))
    with JOB.lock:
        if JOB.state in ("effacement", "verification"):
            raise SanitizeError("un effacement est déjà en cours")
        JOB.state, JOB.plan, JOB.message, JOB.result, JOB.started = "effacement", plan, "", None, time.time()
        JOB.progress, JOB.stop_requested = None, False
    target = _win().worker if plan["method"].startswith("win-") else _worker
    t = threading.Thread(target=target, args=(plan, logger, report_dir), daemon=True)
    t.start()
    return t


def _worker(plan, logger, report_dir):
    dev, method = plan["device"], plan["method"]
    try:
        offsets = sample_offsets(plan["size"], seed=plan["token"])
        before = read_samples(dev, offsets)
        if logger:
            logger.warn("SANITIZE", "effacement définitif lancé", disque=dev, modele=plan["model"],
                        serie=plan["serial"], methode=method)
        # délai : estimation du fabricant (x2) ou 25 Mo/s au pire, et au moins une heure
        timeout = int(max(3600, int(plan.get("erase_minutes") or 0) * 120 + 600, plan["size"] / 25e6 + 3600))
        for cmd in plan["commands"]:
            rc, out, err = _run(cmd, timeout)
            if rc != 0:
                hint = ""
                if method.startswith("ata-secure"):
                    hint = " — si le disque est verrouillé : hdparm --security-disable %s %s" % (ATA_PASSWORD, dev)
                raise SanitizeError("%s a échoué (code %s) : %s%s" % (cmd[0], rc, (err or out).strip()[-300:], hint))
        if method.startswith("nvme-sanitize"):
            _wait_nvme_sanitize(nvme_controller(dev), logger, timeout)
        elif method.startswith("ata-sanitize"):
            _wait_ata_sanitize(dev, logger, timeout)
        _run(["blockdev", "--flushbufs", dev], 30)
        with JOB.lock:
            JOB.state = "verification"
        after = read_samples(dev, offsets)
        check = verify(before, after)
        result = {"device": dev, "model": plan["model"], "serial": plan["serial"], "size": plan["size"],
                  "method": method, "label": plan["label"], "guarantee": plan["guarantee"],
                  "started": datetime.datetime.fromtimestamp(JOB.started).isoformat(timespec="seconds"),
                  "finished": datetime.datetime.now().isoformat(timespec="seconds"),
                  "duration_s": round(time.time() - JOB.started, 1), "verification": check}
        result["certificate"] = write_certificate(result, report_dir) if report_dir else None
        with JOB.lock:
            JOB.result = result
            JOB.state = "termine" if check["ok"] else "erreur"
            JOB.message = "" if check["ok"] else "vérification incomplète : des échantillons n'ont pas changé"
        if logger:
            (logger.ok if check["ok"] else logger.err)(
                "SANITIZE", "effacement terminé" if check["ok"] else "vérification en échec", disque=dev,
                echantillons_modifies="%d/%d" % (check["changed"], check["comparable"]),
                duree_s=result["duration_s"])
    except Exception as e:  # noqa: BLE001
        with JOB.lock:
            JOB.state, JOB.message = "erreur", str(e)
        if logger:
            logger.err("SANITIZE", "effacement interrompu", disque=dev, erreur=e)


def write_certificate(result, folder):
    """Certificat d'effacement (JSON + TXT + PDF) pour la traçabilité du matériel recyclé."""
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = os.path.join(folder, "certificat_effacement_%s_%s" % (re.sub(r"\W+", "_", result["serial"]), stamp))
    pdf_bytes = certificate_pdf(result)
    result["certificate_pdf"] = base + ".pdf" if pdf_bytes else None
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write("CERTIFICAT D'EFFACEMENT\n=======================\n")
        for label, value in certificate_rows(result):
            f.write("%-14s: %s\n" % (label, value))
    if pdf_bytes:
        with open(base + ".pdf", "wb") as f:
            f.write(pdf_bytes)
    return base + ".txt"


def verification_text(v):
    """Résultat de vérification en une phrase (échantillons, début/fin du disque, relecture intégrale)."""
    if not v:
        return "pas de vérification logicielle"
    txt = "%d/%d échantillons modifiés, %d à zéro après" % (v.get("changed", 0), v.get("comparable", 0),
                                                            v.get("zeros_after", 0))
    if "edges_zero" in v:
        txt += " ; premiers et derniers Mio %s" % ("à zéro" if v["edges_zero"] else "NON effacés")
    full = v.get("full_read")
    if full:
        txt += " ; relecture intégrale : %d octets, %d blocs non nuls, %d illisibles" % (
            full["read"], full["nonzero_blocks"], full["unreadable"])
    return txt + " — " + ("CONFORME" if v.get("ok") else "NON CONFORME")


def describe_state(st):
    if not st:
        return ""
    if st.get("erreur"):
        return "illisible (%s)" % st["erreur"]
    from turbo.sanitize_win_natif import state_text
    return state_text(st)


def certificate_rows(result):
    """Lignes du certificat (TXT et PDF) : identité, méthode prévue et réellement exécutée, étapes,
    vérification, état avant/après, remarques."""
    rows = [("Disque", result["device"]), ("Modèle", result["model"]), ("N° de série", result["serial"]),
            ("Capacité", "%d octets" % result["size"]),
            ("Méthode", "%s (garantie %s)" % (result["label"], result["guarantee"]))]
    if result.get("executed"):
        rows.append(("Exécuté", result["executed"]))
    rows += [("Début / fin", "%s / %s (%s s)" % (result["started"], result["finished"], result["duration_s"])),
             ("Vérification", verification_text(result["verification"]))]
    h = result.get("hidden_areas")
    if h:
        rows.append(("Zones cachées", "HPA : %s ; DCO : %s" % (h.get("hpa"), h.get("dco"))))
    if result.get("state_before"):
        rows.append(("État avant", describe_state(result["state_before"])))
    if result.get("state_after"):
        rows.append(("État après", describe_state(result["state_after"])))
    if result.get("platform"):
        rows.append(("Système", result["platform"]))
    rows += [("Étape", "%s : %s — %s" % (x["etape"], x["statut"], x["detail"])) for x in result.get("steps") or ()]
    rows += [("Opération", op) for op in result.get("operations") or ()]
    rows += [("Remarque", note) for note in result.get("notes") or ()]
    if result.get("smart_note"):
        rows.append(("S.M.A.R.T.", result["smart_note"]))
    return rows


def certificate_pdf(result):
    """PDF du certificat (générateur PDF de Mosaïk) ; None si indisponible."""
    try:
        from mosaik_outils import pdf
    except ImportError:
        return None
    doc = pdf.Doc()
    doc.title("Certificat d'effacement", 15)
    doc.text(verification_text(result["verification"]), 9)
    doc.table(certificate_rows(result))
    return doc.bytes()


def status():
    with JOB.lock:
        p = JOB.plan or {}
        return {"state": JOB.state, "message": JOB.message, "result": JOB.result,
                "device": p.get("device"), "method": p.get("method"),
                "elapsed": round(time.time() - JOB.started, 1) if JOB.started else 0,
                "progress": JOB.progress, "stoppable": JOB.state == "effacement" and
                str(p.get("method") or "").startswith("win-overwrite") and not JOB.stop_requested}


def request_stop():
    """Arrêt d'un écrasement en cours (le disque reste partiellement effacé). Les commandes
    intégrées au contrôleur (sanitize, Secure Erase) ne peuvent pas être interrompues."""
    with JOB.lock:
        p = JOB.plan or {}
        if JOB.state != "effacement" or not str(p.get("method") or "").startswith("win-overwrite"):
            return False
        JOB.stop_requested = True
        return True


def candidates():
    """Disques entiers proposés (les garde-fous sont réévalués à chaque plan)."""
    if _on_windows():
        return _win().candidates()
    rc, out, _ = _run(["lsblk", "-J", "-b", "-d", "-o", "NAME,PATH,SIZE,MODEL,SERIAL,TRAN,ROTA,TYPE"], 20)
    if rc != 0:
        return []
    try:
        devs = json.loads(out).get("blockdevices", [])
    except ValueError:
        return []
    res = []
    for d in devs:
        if d.get("type") != "disk" or str(d.get("name", "")).startswith(("loop", "zram", "ram", "sr")):
            continue
        res.append({"path": d.get("path") or "/dev/" + d["name"], "size": int(d.get("size") or 0),
                    "model": (d.get("model") or "").strip(), "serial": (d.get("serial") or "").strip(),
                    "tran": d.get("tran") or "", "ssd": str(d.get("rota")) in ("0", "False", "false"),
                    "problems": safety_problems(d.get("path") or "/dev/" + d["name"])})
    return res
