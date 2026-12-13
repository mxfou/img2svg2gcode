"""G-code « prêt » du traceur n°5 (moteur/traceur.py) : chaque règle du
cahier des charges `traceur5`, version 1."""

import json
import math
import re

import pytest

from moteur import traceur

COMMANDES_PERMISES = {"G0", "G1", "G2", "G3", "G4", "G17", "G21", "G54", "G90", "G94", "M2", "M30"}


def _gcode(segments, meme_point, **options):
    reglages = {"z_leve": 3.0, "z_pose": -3.0, "vitesse": 3500.0, "stylo": "cyan", "couleur": "#00AEEF", **options}
    return traceur.texte_gcode(segments, meme_point, reglages["z_leve"], reglages["z_pose"], reglages["vitesse"],
                               reglages["stylo"], reglages["couleur"])


def _commandes(texte):
    return [l for l in texte.splitlines() if l and not l.startswith(";")]


def test_forme_du_fichier():
    # deux traits : un carré de 10 mm en 4 segments continus, puis un trait seul
    carre = [(10, 10, 20, 10), (20, 10, 20, 20), (20, 20, 10, 20), (10, 20, 10, 10)]
    texte, bilan = _gcode(carre + [(50.12345, 60.0004, 70, 60)], [False, True, True, True, False])
    lignes = texte.splitlines()
    assert lignes[0] == "; traceur5: 1" and lignes[1] == "; stylo: cyan" and lignes[2] == "; couleur: #00aeef"
    assert lignes[3].startswith("; bilan: ") and json.loads(lignes[3][9:]) == bilan
    commandes = _commandes(texte)
    assert commandes[:2] == ["G21 G90 G94 G17 G54", "G0 Z3"]
    assert commandes[-3:] == ["G0 Z3", "G0 X2 Y470", "M2"]
    assert commandes[2:9] == ["G0 X10 Y10", "G1 Z-3 F2200", "G1 X20 Y10 F3500", "G1 X20 Y20", "G1 X10 Y20",
                              "G1 X10 Y10", "G0 Z3"]
    assert commandes[9:12] == ["G0 X50.123 Y60", "G1 Z-3 F2200", "G1 X70 Y60 F3500"]
    # règles des §§ 2 à 5 : commandes permises, deux Z, nombres, longueur des lignes
    for ligne in commandes:
        mots = ligne.split()
        assert all(m in COMMANDES_PERMISES for m in mots if m[0] in "GM"), ligne
        assert all(m[0] in "GMXYZIJFP" for m in mots), ligne
        assert len(ligne) <= 126
        for nombre in re.findall(r"[XYZF](-?[\d.]+)", ligne):
            assert "." not in nombre or (len(nombre.split(".")[1]) <= 3 and not nombre.endswith("0")), ligne
    assert set(re.findall(r"Z(-?[\d.]+)", texte)) == {"3", "-3"}
    assert all(not l.startswith("G0") or " F" not in l for l in commandes)


def test_bilan_comme_preparer():
    """Un carré de 10 mm à 3000 mm/min (50 mm/s) : durées comptées à la main."""
    carre = [(10, 10, 20, 10), (20, 10, 20, 20), (20, 20, 10, 20), (10, 20, 10, 10)]
    _, bilan = _gcode(carre, [False, True, True, True], vitesse=3000.0)
    assert bilan["lignes"] == 11 and bilan["levees"] == 1 and bilan["ecrit_mm"] == 40.0
    vide = math.hypot(10 - 2, 10 - 470) + math.hypot(10 - 2, 470 - 10)  # du parc au départ, puis retour au parc
    assert bilan["vide_mm"] == round(vide, 1)
    attendu = (2 * traceur._trapeze(math.hypot(8, 460), 200, 3000)     # G0 aller et retour (X/Y)
               + 2 * traceur._trapeze(6, 2200 / 60, 600)               # poser (G1, avance 2200) et lever (G0)
               + 40 / 50)                                              # écrire, sans accélération
    assert bilan["duree_s"] == round(attendu)
    assert bilan["cadre"] == {"xmin": 10, "ymin": 10, "xmax": 20, "ymax": 20} and bilan["vitesses"] == [3000.0]


def test_place_sur_la_feuille():
    """Y du SVG retourné, coin bas gauche du cadre du dessin à (marge, marge)."""
    # dessin de 100 × 50 mm : un trait de son coin haut gauche à son coin bas droit
    places = traceur.placer([(0, 0, 100, 50)], 50, "A4", "portrait", 10)
    assert places == [(10, 60, 110, 10)]
    # paysage : largeur et hauteur échangées ; trop grand pour l'A5 portrait
    traceur.placer([(0, 0, 290, 50)], 50, "A4", "paysage", 0)
    with pytest.raises(ValueError, match="dépasse la feuille A5 portrait"):
        traceur.placer([(0, 0, 150, 50)], 50, "A5", "portrait", 0)
    # A3 paysage (420 mm) plus large que la zone (418) : au-delà, refusé ; un arrondi est ramené au bord
    with pytest.raises(ValueError, match="hors de 0 … 418"):
        traceur.placer([(0, 0, 419.5, 10)], 10, "A3", "paysage", 0)
    assert traceur.placer([(0, 0, 418.3, 10)], 10.1, "A3", "paysage", 0)[0][2] == 418
    assert traceur.placer([(0, 10.2, 5, 0)], 10, "A4", "portrait", 0)[0][1] == 0  # Y-0.2 → 0


def test_reglages_refuses():
    with pytest.raises(ValueError, match="stylo levé"):
        _gcode([(0, 0, 1, 1)], [False], z_leve=7.0)
    with pytest.raises(ValueError, match="avance"):
        _gcode([(0, 0, 1, 1)], [False], vitesse=15000.0)


def test_export_et_nom():
    texte, _ = _gcode([(0, 0, 1, 1)], [False])
    exporte = traceur.exporter(texte, "  mon   dessin.png ")
    assert exporte.splitlines()[:3] == ["; traceur5: 1", "; source: mon dessin.png", "; stylo: cyan"]
    assert traceur.est_pret(exporte) and not traceur.est_pret("G21\n")
    assert traceur.exporter("G21\nG0 X0\n", "x") == "G21\nG0 X0\n"  # ancien G-code : tel quel
    assert traceur.nom_export("dessin(8).svg", "#E01B24", 3500.0) == "dessin(8)_e01b24_3500.gcode"
    assert traceur.nom_export("jules.png", None, 8000, "cyan") == "jules_cyan_8000.gcode"
    nom = traceur.nom_export("../a/b", "#000000", 3500.5)
    assert "/" not in nom and not nom.startswith(".") and nom.endswith("_000000_3500.5.gcode")
    assert traceur.nombre(-0.0004) == "0" and traceur.nombre(57.2370) == "57.237" and traceur.nombre(3.0) == "3"
