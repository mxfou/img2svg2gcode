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


# Les mêmes cas avec le moteur de la toile : modèle et réglages qui
# reproduisent la configuration de l'ancien pipeline.
CAS_TOILE = {
    "cmjn_defaut": ("cmjn", {}),
    "cmjn_3_niveaux": ("cmjn", {"niveaux": {"nombre": 3}}),
    "cmjn_y_inverse": ("cmjn", {"gcode": {"inverser_y": True}}),
    "couleurs_auto": ("couleurs", {}),
    "couleurs_palette": ("couleurs", {"separation": {"palette": CAS["couleurs_palette"][1]["couleurs_palette"]}}),
    "couleurs_x2": ("couleurs", {"separation": {"agrandissement": 2.0}}),
    "couleurs_sans_normalisation": ("couleurs", {"normalisation": {"amplitude": 0}}),
}
COMMUN_TOILE = {"image": {"cote_max": 0}, "gcode": {"taille_mode": "mm_par_px", "taille_valeur": 0.5}}
# Dossier de l'ancien pipeline → nœud de la toile qui produit les mêmes fichiers
DOSSIERS_NOEUDS = {"1-cmyk": "cmjn", "1-couleurs": "separation", "2-cut": "niveaux",
                   "2-normalize": "normalisation", "3-engrave": "gravure", "4-deform": "deformation",
                   "4-dither": "tramage", "5-vector": "vectorisation", "6-resize": "gcode",
                   "7-gcode": "gcode", "8-preview": "rendu"}
# Fichiers annexes de l'ancienne étape 6, que le nœud G-code garde en mémoire
EXTENSIONS_INTERNES = (".sens", ".meme", ".meme2")


def fichier_de_la_toile(chemin_ancien):
    """(nœud, nom du fichier dans son résultat) d'un fichier de l'ancien pipeline."""
    dossier, fichier = chemin_ancien.split("/")
    if dossier == "1-cmyk":  # image_000000.png … image_000003.png : C, M, J, N
        fichier = ["cyan", "magenta", "yellow", "black"][int(fichier[6:12])] + ".png"
    return DOSSIERS_NOEUDS[dossier], fichier.removeprefix("image_")


def executer_cas_toile(nom, dossier):
    """Exécute le cas `nom` avec le moteur de la toile dans `dossier` et
    renvoie {chemin de l'ancien pipeline : sha256 du fichier correspondant,
    ou None s'il manque}, pour les fichiers de la référence."""
    from moteur import execution, toile
    from moteur.bibliotheque import Bibliotheque

    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    image_test(dossier / "entree.png")
    bibliotheque = Bibliotheque(dossier / "bibliotheque")
    fiche = bibliotheque.ajouter_fichier(dossier / "entree.png")
    modele, reglages = CAS_TOILE[nom]
    reglages = {n: {**COMMUN_TOILE.get(n, {}), **reglages.get(n, {})} for n in {*COMMUN_TOILE, *reglages}}
    t = toile.instancier_modele(modele, fiche["id"], nom, reglages)
    env = execution.Environnement(bibliotheque)
    execution.executer(t, dossier / "toile", env)
    etats = execution.etats(t, dossier / "toile", env)
    empreintes = {}
    for chemin in lire_empreintes()[nom]:
        if chemin.endswith(EXTENSIONS_INTERNES):
            continue
        noeud, fichier = fichier_de_la_toile(chemin)
        f = Path(etats[noeud]["resultat"]["dossier"]) / fichier
        empreintes[chemin] = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None
    return empreintes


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
