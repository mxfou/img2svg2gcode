"""Une toile par image : branches tirées des modèles, modèles faits d'une
sélection, anciens modèles, doublons de la bibliothèque."""

import io
import json

import numpy as np
import pytest
from PIL import Image

from moteur import toile as mt
from moteur.donnees import Donnees


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


def _png(variante=0):
    img = np.full((40, 60, 3), 255, dtype=np.uint8)
    img[:, :30] = (200, 30, 30)
    img[0, 0] = (variante, 0, 0)
    tampon = io.BytesIO()
    Image.fromarray(img).save(tampon, "PNG")
    return tampon.getvalue()


def _image(donnees, variante=0, nom="pont.png"):
    return donnees.bibliotheque.ajouter(_png(variante), {"nom": nom})["id"]


def test_toile_d_une_image(donnees):
    image = _image(donnees)
    assert donnees.toile_de_l_image(image) == image
    assert donnees.toile_de_l_image(image) == image  # une seule toile par image
    t = donnees.lire(image)
    assert t["nom"] == "pont.png" and list(t["noeuds"]) == ["image"]
    assert t["noeuds"]["image"]["reglages"]["image"] == image
    with pytest.raises(KeyError):
        donnees.toile_de_l_image("20990101-000000-abcdef")

    # l'image de départ ne peut être ni retirée ni changée
    autre = _image(donnees, 1)
    sans = {**t, "noeuds": {}}
    with pytest.raises(ValueError, match="image de départ"):
        donnees.enregistrer(image, sans)
    change = json.loads(json.dumps(t))
    change["noeuds"]["image"]["reglages"]["image"] = autre
    with pytest.raises(ValueError, match="image de départ"):
        donnees.enregistrer(image, change)

    # renommer la toile renomme l'image ; un nom vide garde celui de l'image
    t["nom"] = "le pont"
    assert donnees.enregistrer(image, t)["nom"] == "le pont"
    assert donnees.bibliotheque.fiche(image)["nom"] == "le pont"
    t["nom"] = ""
    assert donnees.enregistrer(image, t)["nom"] == "le pont"


def test_doublons_de_la_bibliotheque(donnees):
    premiere = donnees.bibliotheque.ajouter(_png(), {"nom": "a.png"})
    seconde = donnees.bibliotheque.ajouter(_png(), {"nom": "b.png"})
    assert seconde["id"] == premiere["id"] and seconde["deja"] and seconde["nom"] == "a.png"
    assert "deja" not in donnees.bibliotheque.fiche(premiere["id"])
    assert donnees.bibliotheque.ajouter(_png(1))["id"] != premiere["id"]


def test_branches_des_modeles(donnees):
    image = _image(donnees)
    t = donnees.lire(donnees.toile_de_l_image(image))
    _, cmjn = mt.branche_integree("cmjn")
    _, couleurs = mt.branche_integree("couleurs")

    t, corr, cadre = mt.ajouter_branche(t, cmjn, "image", "CMJN")
    # première branche : les identifiants et positions du modèle, sur la ligne de l'image
    assert corr["cmjn"] == "cmjn" and t["noeuds"]["cmjn"]["position"] == [260, 0]
    assert t["noeuds"]["cmjn"]["entrees"] == {"image": [{"noeud": "image", "port": "image"}]}
    assert t["cadres"][cadre]["titre"] == "CMJN"

    t, corr2, cadre2 = mt.ajouter_branche(t, couleurs, "image", "Couleurs")
    t, corr3, cadre3 = mt.ajouter_branche(t, cmjn, "image", "CMJN")
    assert corr3["cmjn"] == "cmjn_2" and corr3["gcode"] == "gcode_3" and corr2["gcode"] == "gcode_2"
    assert t["cadres"][cadre3]["titre"] == "CMJN 2"
    # chaque branche sous la précédente, sans chevauchement
    hauts = sorted((c["position"][1], c["position"][1] + c["taille"][1]) for c in t["cadres"].values())
    assert all(bas < haut_suivant for (_, bas), (haut_suivant, _) in zip(hauts, hauts[1:]))
    assert t["noeuds"]["rendu_3"]["entrees"] == {"gcode": [{"noeud": "gcode_3", "port": "gcode"}]}
    donnees.enregistrer(image, t)

    # le modèle intégré n'a plus de nœud Image, et la toile créée garde les identifiants des cas de référence
    assert "image" not in cmjn["noeuds"] and cmjn["entree"] == [{"noeud": "cmjn", "port": "image"}]
    ref = mt.instancier_modele("couleurs", image, "x", {"image": {"cote_max": 0}, "gcode": {"taille_valeur": 0.5}})
    assert ref["noeuds"]["image"]["reglages"]["cote_max"] == 0 and ref["noeuds"]["gcode"]["reglages"]["taille_valeur"] == 0.5
    with pytest.raises(ValueError, match="nœud inconnu"):
        mt.instancier_modele("cmjn", image, "x", {"nexiste": {"a": 1}})
    with pytest.raises(ValueError, match="modèle inconnu"):
        mt.branche_integree("../toiles")


def test_branche_faite_d_une_selection(donnees):
    image = _image(donnees)
    t = mt.instancier_modele("cmjn", image, "x", {"gravure": {"radius": 0.7}})

    # l'image (même sélectionnée) n'en fait pas partie : ses flèches deviennent l'entrée
    branche = mt.branche_depuis_selection(t, ["image", "cmjn", "niveaux", "gravure"], image=image)
    assert sorted(branche["noeuds"]) == ["cmjn", "gravure", "niveaux"]
    assert branche["entree"] == [{"noeud": "cmjn", "port": "image"}]
    assert branche["noeuds"]["gravure"]["reglages"]["radius"] == 0.7  # réglages gardés

    # branche partielle : son entrée est un tracé, à brancher sur un nœud qui en produit
    partielle = mt.branche_depuis_selection(t, ["gcode", "rendu"], image=image)
    assert partielle["entree"] == [{"noeud": "gcode", "port": "traces"}]
    with pytest.raises(ValueError, match="tracés"):
        mt.ajouter_branche(t, partielle, "image", "partielle")
    t2, corr, _ = mt.ajouter_branche(t, partielle, "vectorisation", "partielle")
    assert t2["noeuds"][corr["gcode"]]["entrees"]["traces"] == [{"noeud": "vectorisation", "port": "traces"}]
    with pytest.raises(ValueError, match="choisis le nœud"):
        mt.ajouter_branche(t, partielle, "nexiste", "partielle")

    # deux sorties extérieures : refusé
    _, couleurs = mt.branche_integree("couleurs")
    t3 = mt.ajouter_branche(t, couleurs, "image", "Couleurs")[0]
    with pytest.raises(ValueError, match="plusieurs sorties extérieures"):
        mt.branche_depuis_selection(t3, ["normalisation"], image=image)
    with pytest.raises(ValueError, match="au moins un nœud"):
        mt.branche_depuis_selection(t, ["image"], image=image)

    # enregistrée comme modèle, puis ajoutée à une autre toile
    ident = donnees.enregistrer_modele(branche, "début CMJN")
    assert donnees.lister_modeles()[0]["noeuds"] == 3
    titre, relue = donnees.branche_du_modele(ident)
    autre = _image(donnees, 1)
    t4 = donnees.lire(donnees.toile_de_l_image(autre))
    t4, corr, _ = mt.ajouter_branche(t4, relue, "image", titre)
    assert t4["noeuds"][corr["gravure"]]["reglages"]["radius"] == 0.7
    donnees.enregistrer(autre, t4)


def test_ancien_modele_enregistre(donnees):
    """Un modèle enregistré avant les branches (une toile entière) se lit comme une branche."""
    image = _image(donnees)
    ancien = mt.instancier_modele("couleurs", "", "")
    ancien["noeuds"]["detour"] = {"type": "rendu", "position": [0, 400],
                                  "entrees": {"gcode": [{"noeud": "gcode", "port": "gcode"}]}}
    (donnees.modeles / "20261210-102539-db6365.json").write_text(json.dumps(
        {"titre": "ancien", "cree": "2026-12-10T10:25:39", "modifie": "2026-12-10T10:25:39", "toile": ancien}))
    [resume] = donnees.lister_modeles()
    assert resume["titre"] == "ancien" and resume["noeuds"] == 9
    titre, branche = donnees.branche_du_modele("20261210-102539-db6365")
    assert "image" not in branche["noeuds"] and branche["entree"] == [{"noeud": "separation", "port": "image"}]
    t = donnees.lire(donnees.toile_de_l_image(image))
    t = mt.ajouter_branche(t, branche, "image", titre)[0]
    assert t["noeuds"]["separation"]["entrees"]["image"] == [{"noeud": "image", "port": "image"}]


def test_noms_des_gcode_par_branche(donnees):
    """Deux branches CMJN : leurs fichiers ne portent pas le même nom."""
    from moteur import traceur
    image = _image(donnees)
    t = mt.instancier_modele("cmjn", image, "jules.png")
    _, cmjn = mt.branche_integree("cmjn")
    t, corr, _ = mt.ajouter_branche(t, cmjn, "image", "CMJN")
    assert mt.branche_du_gcode(t, "gcode") == "CMJN" and mt.branche_du_gcode(t, corr["gcode"]) == "CMJN 2"
    assert traceur.nom_export("jules.png", "#00aeef", 3500, branche="CMJN 2") == "jules_CMJN 2_00aeef_3500.gcode"
    assert traceur.nom_export("jules.png", "#00aeef", 3500) == "jules_00aeef_3500.gcode"
    # sans cadre : rien, ou l'identifiant du nœud s'ils sont plusieurs
    t["cadres"] = {}
    assert mt.branche_du_gcode(t, "gcode") == "gcode" and mt.branche_du_gcode(t, corr["gcode"]) == corr["gcode"]
    seul = mt.instancier_modele("cmjn", image, "x")
    seul["cadres"] = {}
    assert mt.branche_du_gcode(seul, "gcode") == ""
    # deux nœuds G-code dans le même cadre : l'identifiant s'ajoute au titre
    deux = mt.instancier_modele("cmjn", image, "x")
    deux["noeuds"]["gcode_b"] = {**deux["noeuds"]["gcode"], "position": [1560, 0]}
    assert mt.branche_du_gcode(deux, "gcode_b") == "CMJN_gcode_b"
