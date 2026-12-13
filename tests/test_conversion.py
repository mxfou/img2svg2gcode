"""Conversion des travaux de l'ancienne interface en toiles."""

import json
import os
import time

import numpy as np
from PIL import Image

from moteur import conversion, execution
from moteur.donnees import Donnees


def _travail(racine, ident, etat, dossiers=None):
    """Faux travail : entrée, état et fichiers d'étapes {dossier: [fichiers]}."""
    dossier = racine / ident
    dossier.mkdir(parents=True)
    img = np.full((30, 40, 3), 255, dtype=np.uint8)
    img[:, :20] = (200, 30, 30)
    img[0, 0] = (int(ident[-6:], 16) % 256, 0, 0)  # une image par travail (pas de doublon dans la bibliothèque)
    Image.fromarray(img).save(dossier / "entree.png")
    (dossier / "etat.json").write_text(json.dumps({"id": ident, "nom": f"{ident}.jpg", "cree": "2026-10-02T11:20:57",
                                                   **etat}))
    (dossier / "parametres.json").write_text(json.dumps(etat.get("parametres", {})))
    for k, (sous, fichiers) in enumerate((dossiers or {}).items()):
        (dossier / sous).mkdir()
        for nom in fichiers:
            (dossier / sous / nom).write_text(f"{sous}/{nom}")
            os.utime(dossier / sous / nom, (time.time() + k, time.time() + k))
    return dossier


def test_conversion_des_differents_formats(tmp_path):
    travaux = tmp_path / "travaux"
    # CMJN d'avant les modes (pas de clé "mode")
    _travail(travaux, "20261002-112057-697d19",
             {"parametres": {"decouper_nombre": 3, "graver_rayon": 0.6, "redimensionner_facteur_echelle": 0.25,
                             "gcode_inverser_y": True}},
             {"7-gcode": ["cyan.gcode", "black.gcode"], "8-preview": ["compose.png", "cyan.png"]})
    # couleurs d'avant la normalisation (ancienne numérotation des dossiers)
    _travail(travaux, "20261204-124846-1af2e1",
             {"mode": "couleurs", "parametres": {"couleurs_palette": ["#c81e1e"], "graver_densite": 80.0}},
             {"6-gcode": ["couleur1_c81e1e.gcode"], "7-preview": ["compose.png"]})
    # couleurs avec les deux numérotations : la plus récente gagne
    _travail(travaux, "20261205-102455-70a0de",
             {"mode": "couleurs", "parametres": {"norm_amplitude": 1.5, "couleurs_agrandissement": 2.0}},
             {"6-gcode": ["vieux.gcode"], "7-gcode": ["couleur1_aabbcc.gcode"]})
    # travail arrêté avant le G-code
    _travail(travaux, "20261207-201701-e056aa", {"mode": "couleurs", "parametres": {}}, {"1-couleurs": ["a.png"]})
    donnees = Donnees(tmp_path / "donnees")

    rapport = conversion.convertir(travaux, donnees, a_blanc=True, journal=lambda _: None)
    assert [e.get("erreur") for e in rapport] == [None] * 4 and donnees.lister() == []

    rapport = {e["travail"]: e for e in conversion.convertir(travaux, donnees, journal=lambda _: None)}
    assert len(donnees.lister()) == 4

    cmjn = donnees.lire(rapport["20261002-112057-697d19"]["toile"])
    assert cmjn["nom"] == "20261002-112057-697d19.jpg" and cmjn["cree"] == "2026-10-02T11:20:57"
    assert cmjn["noeuds"]["niveaux"]["reglages"]["nombre"] == 3
    assert cmjn["noeuds"]["gravure"]["reglages"]["radius"] == 0.6
    attendu = {"taille_mode": "mm_par_px", "taille_valeur": 0.25, "nettoyage": 5.0}
    assert "inverser_y" not in cmjn["noeuds"]["gcode"]["reglages"]  # sans objet : le Y est toujours retourné
    assert {cle: cmjn["noeuds"]["gcode"]["reglages"][cle] for cle in attendu} == attendu
    assert cmjn["noeuds"]["image"]["reglages"]["cote_max"] == 0
    ancien = donnees.dossier_toile(rapport["20261002-112057-697d19"]["toile"]) / "ancien"
    assert sorted(os.listdir(ancien)) == ["black.gcode", "compose.png", "cyan.gcode", "parametres.json"]

    couleurs = donnees.lire(rapport["20261204-124846-1af2e1"]["toile"])
    assert couleurs["noeuds"]["normalisation"]["reglages"]["amplitude"] == 0
    assert couleurs["noeuds"]["separation"]["reglages"]["palette"] == ["#c81e1e"]
    assert couleurs["noeuds"]["gravure"]["reglages"]["density"] == 80.0
    assert couleurs["noeuds"]["gcode"]["reglages"]["nettoyage"] == 1.0
    assert "amplitude 0" in rapport["20261204-124846-1af2e1"]["avertissements"][0]

    melange = rapport["20261205-102455-70a0de"]
    assert melange["ancien"] == ["couleur1_aabbcc.gcode"]
    assert donnees.lire(melange["toile"])["noeuds"]["separation"]["reglages"]["agrandissement"] == 2.0
    assert rapport["20261207-201701-e056aa"]["ancien"] == []

    # l'image du travail est dans la bibliothèque, la toile s'exécute
    t = donnees.lire(rapport["20261204-124846-1af2e1"]["toile"])
    execution.executer(t, donnees.dossier_toile(rapport["20261204-124846-1af2e1"]["toile"]), donnees.env,
                       cible="separation", journal=lambda _: None)

    # seconde conversion : rien de refait
    rapport = conversion.convertir(travaux, donnees, journal=lambda _: None)
    assert all(e.get("deja") for e in rapport) and len(donnees.lister()) == 4
