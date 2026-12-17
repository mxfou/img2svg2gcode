"""Empreintes de référence du moteur de la toile (non-régression).

Sept cas couvrent les deux modèles et leurs options, sur un recadrage de
240 × 120 px de l'exemple du pont. Pour chacun, on note le sha256 de chaque
fichier produit par chaque nœud (`nœud/fichier`). Les empreintes de
`empreintes.json` sont le contrat de non-régression du moteur : à l'origine
celles de l'ancien pipeline à 8 étapes (étiquette git `ancien-pipeline`),
que le moteur reproduisait octet pour octet, elles ont été régénérées au
passage à la bibliothèque G'MIC 3.6.3 intégrée à gmic-py.

Elles dépendent des versions installées (G'MIC, AutoTrace, Pillow, zlib…) :
après une mise à jour volontaire de ces bibliothèques, les régénérer avec
`uv run python -m tests.reference.cas`.
"""

import hashlib
import json
from pathlib import Path

from PIL import Image

RACINE = Path(__file__).resolve().parents[2]
FICHIER_EMPREINTES = Path(__file__).with_name("empreintes.json")

# Modèle et réglages de chaque cas ; en commun : image à sa taille d'origine,
# 0,5 mm par pixel (dessin de 120 × 60 mm), sans jonction des traits proches
# (le parcours de l'ancien pipeline ; la jonction a ses propres tests)
CAS = {
    "cmjn_defaut": ("cmjn", {}),
    "cmjn_3_niveaux": ("cmjn", {"niveaux": {"nombre": 3}}),
    "cmjn_a4_paysage_marge": ("cmjn", {"gcode": {"feuille": "A4", "orientation": "paysage", "marge": 15,
                                                 "vitesse": 5000}}),
    "couleurs_auto": ("couleurs", {}),
    "couleurs_palette": ("couleurs", {"separation": {"palette": ["#1e1814", "#0279c4", "#d8322a", "#e8c547"]}}),
    "couleurs_x2": ("couleurs", {"separation": {"agrandissement": 2.0}}),
    "couleurs_sans_normalisation": ("couleurs", {"normalisation": {"amplitude": 0}}),
}
COMMUN = {"image": {"cote_max": 0}, "gcode": {"taille_mode": "mm_par_px", "taille_valeur": 0.5, "jonction": 0}}


def image_test(chemin):
    """La moitié gauche (photo d'origine) de l'exemple du pont, en 240 × 120."""
    with Image.open(RACINE / "exemples" / "pont.png") as img:
        img.crop((12, 22, 1004, 516)).convert("RGB").resize((240, 120)).save(chemin)


def executer_cas(nom, dossier):
    """Exécute le cas `nom` dans `dossier` et renvoie {"nœud/fichier":
    sha256} de tous les fichiers produits par les nœuds."""
    from moteur import execution, toile
    from moteur.bibliotheque import Bibliotheque
    from moteur.resultats import FICHIER_SORTIE

    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    image_test(dossier / "entree.png")
    bibliotheque = Bibliotheque(dossier / "bibliotheque")
    fiche = bibliotheque.ajouter_fichier(dossier / "entree.png")
    modele, reglages = CAS[nom]
    reglages = {n: {**COMMUN.get(n, {}), **reglages.get(n, {})} for n in {*COMMUN, *reglages}}
    t = toile.instancier_modele(modele, fiche["id"], nom, reglages)
    env = execution.Environnement(bibliotheque)
    execution.executer(t, dossier / "toile", env, journal=lambda message: None)
    empreintes = {}
    for noeud, etat in execution.etats(t, dossier / "toile", env).items():
        resultat = Path(etat["resultat"]["dossier"])
        for f in sorted(resultat.iterdir()):
            if f.is_file() and f.name != FICHIER_SORTIE:
                empreintes[f"{noeud}/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()
    return empreintes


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
