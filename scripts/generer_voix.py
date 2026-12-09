"""Génère les annonces livrées avec Mosaïk à partir des modèles Piper documentés."""
import argparse
import io
import json
from pathlib import Path
import re
import subprocess
import wave

ROOT = Path(__file__).resolve().parents[1]
MODELES = {"fr": "fr_FR-siwis-medium", "en": "en_US-ljspeech-medium", "nl": "nl_BE-nathalie-medium"}
RACCOURCIS = ("nav.navTurbo", "nav.navSanit", "nav.navReport", "nav.navHisto",
              "expert.hParts", "expert.hRaid", "expert.hUnlock", "expert.hHex")


def annonces(langue):
    dictionnaire = json.loads((ROOT / "ui" / "lang" / (langue + ".json")).read_text(encoding="utf-8"))
    textes = json.loads((ROOT / "ui" / "voice" / "textes.json").read_text(encoding="utf-8"))[langue]
    accueil = (ROOT / "ui" / "js" / "accueil.js").read_text(encoding="utf-8")
    outils = sorted(set(re.findall(r'name:"(js\.(?:tool|x)\.[a-z]+\.name)"', accueil)))
    retour = {cle: texte for cle, texte in textes.items() if "{" not in texte}
    for cle in (*outils, *RACCOURCIS):
        retour[cle] = textes["js.feedback.tool"].replace("{name}", dictionnaire[cle])
    for palier in range(10, 101, 10):
        retour[f"js.feedback.percent.{palier}"] = textes["js.feedback.percent"].replace("{n}", str(palier))
    return retour


def main():
    from piper_tts import PiperVoice, SynthesisConfig

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modeles", type=Path, help="Dossier contenant les modèles .onnx et .onnx.json")
    args = parser.parse_args()
    for langue, modele in MODELES.items():
        voix = PiperVoice.load(args.modeles / (modele + ".onnx"))
        destination = ROOT / "ui" / "voice" / langue
        destination.mkdir(parents=True, exist_ok=True)
        for cle, texte in annonces(langue).items():
            wav = io.BytesIO()
            with wave.open(wav, "wb") as sortie:
                voix.synthesize_wav(texte, sortie, syn_config=SynthesisConfig(length_scale=1.05))
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "wav", "-i", "pipe:0",
                            "-c:a", "libmp3lame", "-b:a", "48k", str(destination / (cle + ".mp3"))],
                           input=wav.getvalue(), check=True)


if __name__ == "__main__":
    main()
