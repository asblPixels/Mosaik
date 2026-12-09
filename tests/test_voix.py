"""La sélection et les annonces livrées sont disponibles sans moteur vocal externe."""
from pathlib import Path

from mosaik_app.api import statique
from scripts.generer_voix import MODELES, annonces


def test_annonces_embarquees_disponibles():
    dossier = Path(__file__).resolve().parents[1] / "ui" / "voice"
    for langue in MODELES:
        assert {f.stem for f in (dossier / langue).glob("*.mp3")} == set(annonces(langue))
        for cle in annonces(langue):
            statut, audio, mime = statique.public(f"/ui/voice/{langue}/{cle}.mp3")
            assert (statut, mime) == (200, "audio/mpeg")
            assert audio.startswith(b"ID3")
    assert statique.public("/ui/voice/fr/../textes.json") is None
