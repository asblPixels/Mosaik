from mosaik_outils import surveillance as sv

STAT = "cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3 4\n"
MEM = "MemTotal:       16000000 kB\nMemFree:         1000000 kB\nMemAvailable:    4000000 kB\n"


def test_proc_simule(tmp_path, monkeypatch):
    assert sv.parse_stat(STAT) == (800, 1000)
    assert sv.parse_meminfo(MEM) == 75.0
    assert sv.parse_stat("") is None and sv.parse_meminfo("bidon") is None
    (tmp_path / "stat").write_text(STAT)
    (tmp_path / "meminfo").write_text(MEM)
    monkeypatch.setattr(sv, "PROC", str(tmp_path))
    monkeypatch.setattr(sv, "WINDOWS", False)
    s = sv.Surveillance()
    s.releve()
    (tmp_path / "stat").write_text("cpu  250 0 250 750 150 0 0 0\n")  # +300 actif / +400 total
    r = s.releve()
    assert r["cpu"] == 75.0 and r["ram"] == 75.0


def test_hwmon_simule(tmp_path, monkeypatch):
    h = tmp_path / "hwmon" / "hwmon0"
    h.mkdir(parents=True)
    (h / "name").write_text("coretemp\n")
    (h / "temp1_input").write_text("61000\n")
    (h / "temp2_input").write_text("67500\n")
    monkeypatch.setattr(sv, "SYS", str(tmp_path))
    assert sv._temps_linux() == (67.5, "linux")
    z = tmp_path / "thermal" / "thermal_zone0"
    z.mkdir(parents=True)
    (z / "type").write_text("x86_pkg_temp\n")
    (z / "temp").write_text("50000\n")
    (h / "name").write_text("nvme\n")
    assert sv._temps_linux() == (50.0, "linux")


def test_sources_absentes(tmp_path, monkeypatch):
    monkeypatch.setattr(sv, "PROC", str(tmp_path / "rien"))
    monkeypatch.setattr(sv, "SYS", str(tmp_path / "rien"))
    monkeypatch.setattr(sv, "WINDOWS", False)
    r = sv.Surveillance(app=object()).tick()
    assert r["cpu"] is None and r["ram"] is None and r["temp_cpu"] is None
    assert r["niveau"] == "ok" and r["pause_auto"] is False
    assert sv.temp_disque("/dev/inexistant") == (None, None)
    assert sv.parse_lhm({"Children": [{"ImageURL": "images_icon/cpu.png",
                                       "Children": [{"Value": "71,5 °C"}, {"Value": "2 %"}]}]}) == 71.5
    assert sv.parse_lhm("pas un dict") is None


def test_seuils():
    assert sv.niveau(49, "hdd") == "ok"
    assert sv.niveau(50, "hdd") == "avertissement"
    assert sv.niveau(55, "hdd") == "critique"
    assert sv.niveau(74, "nvme") == "avertissement"
    assert sv.niveau(96, "cpu") == "critique"
    assert sv.niveau(None, "cpu") == "ok"


class App:
    def __init__(self):
        self.appels, self.vitesses = [], []

    def pause_job(self):
        self.appels.append("pause")

    def resume_job(self):
        self.appels.append("reprise")

    def set_speed(self, v):
        self.vitesses.append(v)


def test_vitesse_et_pause():
    app = App()
    s = sv.Surveillance(app=app, seuils=dict(sv.SEUILS))
    ev = lambda t: s.evaluer({"temp_cpu": None, "temp_disque": t, "type_disque": "hdd"})  # noqa: E731
    assert ev(40)["vitesse"] == 1.0 and app.vitesses[-1] == 1.0
    r = ev(51)
    assert r["niveau"] == "avertissement" and r["vitesse"] == 0.75 and r["niv_disque"] == "avertissement"
    assert ev(56)["vitesse"] == 0.4 and app.appels == []        # rouge : bridé, pas en pause
    r = ev(61)                                                    # seuil critique + 5 : pause
    assert r["en_pause"] and r["vitesse"] == 0 and app.appels == ["pause"]
    ev(62)
    assert app.appels == ["pause"]                                # pas de double pause
    r = ev(54)                                                    # sous le seuil critique : reprise, encore bridé
    assert app.appels == ["pause", "reprise"] and r["niveau"] == "critique"
    assert ev(52)["niveau"] == "critique"                         # hystérésis : 55 - 5 = 50
    assert ev(49.9)["niveau"] == "avertissement"
    assert ev(45)["niveau"] == "avertissement" and ev(44.9)["niveau"] == "ok"


def test_job_bridage():
    import time
    from mosaik_app.job import Job
    j = Job()
    j.speed = 0.5
    j.should_stop()
    t0 = time.monotonic(); time.sleep(0.1)      # 0,1 s de « travail »
    j.should_stop()
    assert time.monotonic() - t0 >= 0.15       # puis autant de repos à 50 % (horloge Windows à ~16 ms)


def test_sans_hook_alerte_sans_pause():
    s = sv.Surveillance(app=None)
    r = s.evaluer({"temp_cpu": 99, "temp_disque": None, "type_disque": None})
    assert r["niveau"] == "critique" and not r["en_pause"] and "Arrêtez" in r["message"]


def test_parse_ps_temp():
    from mosaik_outils.surveillance import parse_ps_temp
    out = '{"cpu":[48.85,-273.15],"disques":[{"t":38,"m":"HDD","b":"SATA"},{"t":45,"m":"SSD","b":"NVMe"}]}'
    assert parse_ps_temp(out) == ((48.9, "Windows"), (45.0, "nvme"))
    assert parse_ps_temp('{"cpu":[],"disques":[]}') == ((None, None), (None, None))


def test_parse_lhm_ps_package_prioritaire():
    out = '{"lhm":[{"n":"CPU Core #1","v":70},{"n":"CPU Package","v":55.26},{"n":"CPU Core #2","v":80}]}'
    assert sv.parse_lhm_ps(out) == 55.3


def test_parse_lhm_ps_max_des_coeurs_et_validation():
    out = '{"lhm":[{"n":"CPU Core #1","v":61},{"n":"CPU Core #2","v":64.5},{"n":"Core Max","v":99},{"n":"CPU Core #3","v":0}]}'
    assert sv.parse_lhm_ps(out) == 64.5
    assert sv.parse_lhm_ps('{"lhm":{"n":"CPU Package","v":48}}') == 48.0   # un seul capteur : objet seul
    assert sv.parse_lhm_ps('{"lhm":[{"n":"CPU Package","v":200},{"n":"x","v":"a"},3,null]}') is None


def test_parse_lhm_ps_entrees_invalides():
    for t in ("", "{}", "pas du json", "[]", '{"lhm":null}', '{"lhm":[]}', None):
        assert sv.parse_lhm_ps(t) is None


def test_ordre_des_sources_cpu():
    assert sv.choisir_temp_cpu(50.0, 60.0, (70.0, "Windows")) == (50.0, sv.SRC_LHM_INTEGREE)
    assert sv.choisir_temp_cpu(None, 60.0, (70.0, "Windows")) == (60.0, "LibreHardwareMonitor")
    assert sv.choisir_temp_cpu(None, None, (70.0, "Windows")) == (70.0, "Windows")
    assert sv.choisir_temp_cpu(None, None, (None, None)) == (None, None)
    assert sv.choisir_temp_cpu(None, None, None) == (None, None)


def test_lhm_integre_absent_ne_leve_pas(monkeypatch, tmp_path):
    monkeypatch.setattr(sv, "LHM_DIR", str(tmp_path / "inexistant"))
    assert sv._lhm_integre() is None


def test_lhm_refresh_sans_powershell(monkeypatch, tmp_path):
    import subprocess
    def boom(*a, **k):
        raise OSError("pas de powershell")
    monkeypatch.setattr(subprocess, "run", boom)
    sv._LHM.update(cpu=None, echecs=0, busy=True)
    sv._lhm_refresh(str(tmp_path))
    assert sv._LHM["cpu"] is None and sv._LHM["echecs"] == 1 and not sv._LHM["busy"]


def test_lhm_refresh_valeur(monkeypatch, tmp_path):
    import subprocess
    class R:
        stdout = '{"lhm":[{"n":"CPU Package","v":51}]}\r\n'
    seen = {}
    def fake(cmd, **k):
        seen.update(k)
        return R()
    monkeypatch.setattr(subprocess, "run", fake)
    sv._lhm_refresh(str(tmp_path))
    assert sv._LHM["cpu"] == 51.0 and seen["env"]["MOSAIK_LHM_DIR"] == str(tmp_path)


def test_temperature_disque_depuis_sysfs(tmp_path, monkeypatch):
    monkeypatch.setattr(sv, "WINDOWS", False)
    monkeypatch.setattr(sv, "SYS", str(tmp_path))
    zone = tmp_path / "block" / "sdb" / "device" / "hwmon" / "hwmon0"
    zone.mkdir(parents=True)
    (zone / "temp1_input").write_text("38500")
    (zone / "temp2_input").write_text("-273000")
    appareils = tmp_path / "dev"
    appareils.mkdir()
    monkeypatch.setattr(sv, "DEV", str(appareils))
    assert sv.temp_disque(str(appareils / "sdb")) == (38.5, "hdd")
    assert sv.temp_disque(str(tmp_path / "sdb")) == (None, None)


def test_temperature_stockage_descripteur():
    import struct

    buf = bytearray(56)
    struct.pack_into("<IIhhH", buf, 0, 24, len(buf), 90, 70, 2)
    struct.pack_into("<h", buf, 26, 38)
    struct.pack_into("<h", buf, 42, 43)
    assert sv._temperature_stockage(buf) == 43
    assert sv._temperature_stockage(buf[:-1]) is None
