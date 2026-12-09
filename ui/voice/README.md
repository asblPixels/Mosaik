# Annonces Mosaïk

Les MP3 de ce dossier sont des annonces synthétisées à l’avance. Chaque utilisateur entend le même enregistrement pour une langue et une annonce données. Les fichiers sont inclus dans le dossier `ui` de l’application et lus localement. Le bouton **Sons et annonces** coupe la voix et les bips.

| Dossier | Modèle Piper | Source et attribution |
|---|---|---|
| `fr` | `fr_FR-siwis-medium` | Corpus SIWIS, University of Edinburgh, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Corpus et auteurs](https://datashare.is.ed.ac.uk/handle/10283/2353) · [Fiche du modèle](https://huggingface.co/rhasspy/piper-voices/blob/main/fr/fr_FR/siwis/medium/MODEL_CARD). |
| `en` | `en_US-ljspeech-medium` | LJ Speech, corpus du domaine public publié par Keith Ito. [Corpus](https://keithito.com/LJ-Speech-Dataset/) · [Fiche du modèle](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/ljspeech/medium/MODEL_CARD). |
| `nl` | `nl_BE-nathalie-medium` | [OHF Voice Datasets](https://github.com/OHF-Voice/voice-datasets), corpus CC0. [Fiche du modèle](https://huggingface.co/rhasspy/piper-voices/blob/main/nl/nl_BE/nathalie/medium/MODEL_CARD). |

Les modèles français et néerlandais dérivent du modèle Hi-Fi TTS 92, selon leurs fiches. [Corpus Hi-Fi TTS](https://www.openslr.org/109/).

Annonces générées à partir des textes Mosaïk, encodées en MP3 mono à 48 kbit/s. Pour les régénérer, installez Piper TTS 1.9.0 et FFmpeg dans un environnement de développement, téléchargez les modèles et leurs fichiers `.onnx.json`, puis exécutez `python scripts/generer_voix.py /chemin/vers/les/modeles`. L’exécution de Mosaïk utilise les MP3 livrés.
