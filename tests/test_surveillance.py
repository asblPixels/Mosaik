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
        self.appels = []

    def pause_job(self):
        self.appels.append("pause")

    def resume_job(self):
        self.appels.append("reprise")


def test_pause_reprise_hysteresis():
    app = App()
    s = sv.Surveillance(app=app, seuils=dict(sv.SEUILS))
    ev = lambda t: s.evaluer({"temp_cpu": None, "temp_disque": t, "type_disque": "hdd"})  # noqa: E731
    assert ev(56)["niveau"] == "critique" and s.en_pause and app.appels == ["pause"]
    ev(57)                      # pas de double pause
    ev(52)                      # avertissement : toujours en pause
    ev(45)                      # 45 = 50 - 5 : pas encore
    assert app.appels == ["pause"] and s.en_pause
    r = ev(44.9)
    assert app.appels == ["pause", "reprise"] and not r["en_pause"]


def test_sans_hook_alerte_sans_pause():
    s = sv.Surveillance(app=None)
    r = s.evaluer({"temp_cpu": 99, "temp_disque": None, "type_disque": None})
    assert r["niveau"] == "critique" and not r["en_pause"] and "Arrêtez" in r["message"]


def test_parse_ps_temp():
    from mosaik_outils.surveillance import parse_ps_temp
    out = '{"cpu":[48.85,-273.15],"disques":[{"t":38,"m":"HDD","b":"SATA"},{"t":45,"m":"SSD","b":"NVMe"}]}'
    assert parse_ps_temp(out) == ((48.9, "Windows"), (45.0, "nvme"))
    assert parse_ps_temp('{"cpu":[],"disques":[]}') == ((None, None), (None, None))
