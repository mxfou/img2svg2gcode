"""Empreintes de référence des pipelines (étape P0 de la refonte en toile).

Sept cas couvrent les deux modes et leurs options. Chacun lance `cli.py tout`
sur un recadrage de 240 × 120 px de l'exemple du pont, puis on note le sha256
de chaque fichier produit, étape par étape. Les empreintes enregistrées dans
`empreintes.json` sont le contrat de non-régression : le futur moteur de la
toile devra reproduire ces fichiers octet pour octet.

Les empreintes dépendent des versions installées (G'MIC, AutoTrace, Pillow,
zlib…) : après une mise à jour volontaire de ces bibliothèques, les
régénérer avec `uv run python -m tests.reference.cas`.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image

RACINE = Path(__file__).resolve().parents[2]
FICHIER_EMPREINTES = Path(__file__).with_name("empreintes.json")

# Réglages communs : 0,5 mm par pixel, soit un dessin de 120 × 60 mm
COMMUN = {"redimensionner_facteur_echelle": 0.5}
CAS = {
    "cmjn_defaut": ("cmjn", {}),
    "cmjn_3_niveaux": ("cmjn", {"decouper_nombre": 3}),
    "cmjn_y_inverse": ("cmjn", {"gcode_inverser_y": True}),
    "couleurs_auto": ("couleurs", {}),
    "couleurs_palette": ("couleurs", {"couleurs_palette": ["#1e1814", "#0279c4", "#d8322a", "#e8c547"]}),
    "couleurs_x2": ("couleurs", {"couleurs_agrandissement": 2.0}),
    "couleurs_sans_normalisation": ("couleurs", {"norm_amplitude": 0}),
}


def image_test(chemin):
    """La moitié gauche (photo d'origine) de l'exemple du pont, en 240 × 120."""
    with Image.open(RACINE / "exemples" / "pont.png") as img:
        img.crop((12, 22, 1004, 516)).convert("RGB").resize((240, 120)).save(chemin)


def executer_cas(nom, dossier):
    """Lance le pipeline complet du cas `nom` dans `dossier` et renvoie
    {chemin relatif : sha256} de tous les fichiers produits."""
    mode, reglages = CAS[nom]
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    entree = dossier / "entree.png"
    image_test(entree)
    config = dossier / "config.json"
    config.write_text(json.dumps({**COMMUN, **reglages}))
    sortie = dossier / "sortie"
    resultat = subprocess.run(
        [sys.executable, str(RACINE / "cli.py"), "tout", "--mode", mode,
         "-e", str(entree), "-s", str(sortie), "-c", str(config)],
        cwd=RACINE, capture_output=True, text=True)
    if resultat.returncode != 0:
        raise RuntimeError(f"cas {nom} : échec du pipeline\n{resultat.stdout}\n{resultat.stderr}")
    return {str(f.relative_to(sortie)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(sortie.rglob("*")) if f.is_file()}


def lire_empreintes():
    return json.loads(FICHIER_EMPREINTES.read_text())


if __name__ == "__main__":
    import tempfile

    empreintes = {}
    with tempfile.TemporaryDirectory() as temporaire:
        for nom in CAS:
            empreintes[nom] = executer_cas(nom, Path(temporaire) / nom)
            print(f"{nom} : {len(empreintes[nom])} fichiers")
    FICHIER_EMPREINTES.write_text(json.dumps(empreintes, indent=1, sort_keys=True) + "\n")
    print(f"écrit : {FICHIER_EMPREINTES}")
