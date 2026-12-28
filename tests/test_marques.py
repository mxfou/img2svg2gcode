"""Détourage par marques et colorisation par taches (moteur/noeuds/marques.py)."""

import io
import os

import numpy as np
import pytest
from PIL import Image, ImageDraw

from moteur import execution, registre, toile
from moteur.donnees import Donnees
from moteur.noeuds.marques import coloriser, couleurs_des_taches, dessiner_operations, poser_masque


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


def _ajouter(donnees, image):
    tampon = io.BytesIO()
    image.save(tampon, "PNG")
    return donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "essai.png"})["id"]


def _trait(effet, points, taille=400, **autres):
    return {"effet": effet, "forme": "trait", "taille": taille, "points": points, **autres}


def _executer(donnees, noeuds):
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = noeuds
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    return execution.etats(t, donnees.dossier_toile(ident), donnees.env)


def _lire(resultat, port, rang=0):
    calque = resultat["sorties"][port][rang]
    with Image.open(os.path.join(resultat["dossier"], calque["fichier"])) as image:
        image.load()
    return image, calque


def test_validation_des_marques_et_des_taches():
    marques = registre.type_noeud("detourage").reglage("marques")
    zone = {"effet": "enlever", "forme": "zone", "points": [0, 0, 100, 0, 100, 100]}
    assert marques.valider([_trait("garder", [1, 2]), zone]) == [_trait("garder", [1, 2]), zone]
    for mauvais in ([_trait("effacer", [1, 2])],                       # effet de la retouche
                    [{"effet": "garder", "forme": "tout"}],             # pas de « tout »
                    [_trait("garder", [1, 2], calque="")],              # pas de calque
                    [_trait("garder", [1, 2], couleur="#ff0000")],      # pas de couleur
                    [_trait("garder", [1, 2], taille=0)]):
        with pytest.raises(ValueError, match="marque"):
            marques.valider(mauvais)
    taches = registre.type_noeud("colorisation").reglage("taches")
    rouge = _trait("couleur", [1, 2], couleur="#d8322a")
    assert taches.valider([rouge, _trait("gommer", [1, 2])]) == [rouge, _trait("gommer", [1, 2])]
    for mauvais in ([_trait("couleur", [1, 2])],                       # couleur manquante
                    [_trait("couleur", [1, 2], couleur="rouge")],
                    [_trait("gommer", [1, 2], couleur="#d8322a")],      # gomme sans couleur
                    [_trait("couleur", [1, 2], couleur=f"#0000{k:02x}") for k in range(registre.TACHES_COULEURS_MAX + 1)]):
        with pytest.raises(ValueError, match="tache|couleurs"):
            taches.valider(mauvais)


def test_dessin_des_operations():
    # dans l'ordre : une tache, puis la gomme sur sa moitié droite
    ops = [_trait("garder", [2000, 5000, 8000, 5000], taille=1000),
           {"effet": "gommer", "forme": "zone", "points": [5000, 0, 10000, 0, 10000, 10000, 5000, 10000]}]
    etiquettes = np.asarray(dessiner_operations(ops, (100, 50), lambda op: 2 if op["effet"] == "garder" else 0))
    assert etiquettes[25, 30] == 2 and etiquettes[25, 70] == 0 and etiquettes[5, 30] == 0
    assert set(np.unique(etiquettes)) == {0, 2}  # sans anticrénelage : aucune valeur intermédiaire
    assert couleurs_des_taches([_trait("couleur", [1, 2], couleur="#0000ff"), _trait("gommer", [1, 2]),
                                _trait("couleur", [1, 2], couleur="#ff0000"),
                                _trait("couleur", [1, 2], couleur="#0000ff")]) == ["#0000ff", "#ff0000"]


def test_poser_masque_et_coloriser(tmp_path):
    masque = Image.new("L", (10, 4), 0)
    masque.paste(255, (0, 0, 5, 4))
    Image.new("RGB", (10, 4), (10, 20, 30)).save(tmp_path / "rgb.png")
    transparent = np.asarray(poser_masque(tmp_path / "rgb.png", masque, "transparent"))
    assert transparent.shape == (4, 10, 4) and transparent[0, 0].tolist() == [10, 20, 30, 255] and transparent[0, 9, 3] == 0
    blanc = np.asarray(poser_masque(tmp_path / "rgb.png", masque, "blanc"))
    assert blanc[0, 0].tolist() == [10, 20, 30] and blanc[0, 9].tolist() == [255, 255, 255]
    Image.fromarray(np.full((4, 10), 1000, np.uint16)).save(tmp_path / "16.png")
    seize = poser_masque(tmp_path / "16.png", masque, "blanc")
    assert seize.mode.startswith("I") and np.asarray(seize)[0, 0] == 1000 and np.asarray(seize)[0, 9] == 65535
    assert poser_masque(tmp_path / "16.png", masque, "transparent").mode == "LA"

    gris = Image.new("L", (10, 4), 255)
    gris.paste(0, (4, 0, 6, 4))                      # un trait noir au milieu
    etiquettes = Image.new("L", (10, 4), 1)
    etiquettes.paste(2, (5, 0, 10, 4))
    image, aplats = coloriser(gris, etiquettes, ["#ff0000", "#0000ff"], "trait")
    assert np.asarray(aplats)[0, 0].tolist() == [255, 0, 0] and np.asarray(aplats)[0, 9].tolist() == [0, 0, 255]
    assert np.asarray(image)[0, 0].tolist() == [255, 0, 0] and np.asarray(image)[0, 4].tolist() == [0, 0, 0]
    photo, _ = coloriser(Image.new("L", (10, 4), 128), etiquettes, ["#ff0000", "#0000ff"], "photo")
    r, g, b = np.asarray(photo)[0, 0].tolist()
    assert r > g + 40 and r > b + 40                  # rouge, à la luminosité du gris


def test_detourage_dans_une_toile(donnees):
    # moitié gauche rouge, moitié droite bleue (voir _image de test_moteur)
    img = np.full((40, 60, 3), 40, np.uint8)
    img[:, :30] = (200, 30, 30)
    img[:, 30:, 2] = np.linspace(80, 220, 30, dtype=np.uint8)
    image = _ajouter(donnees, Image.fromarray(img))
    marques = [_trait("garder", [1000, 2000, 1000, 8000]), _trait("enlever", [9000, 2000, 9000, 8000])]
    noeuds = {"image": {"type": "image", "reglages": {"image": image}},
              "detourage": {"type": "detourage", "reglages": {"marques": marques},
                            "entrees": {"image": [{"noeud": "image", "port": "image"}]}},
              "blanc": {"type": "detourage", "reglages": {"marques": marques, "fond": "blanc", "dilatation": 3},
                        "entrees": {"image": [{"noeud": "image", "port": "image"}]}},
              "sans": {"type": "detourage", "entrees": {"image": [{"noeud": "image", "port": "image"}]}}}
    etats = _executer(donnees, noeuds)
    resultat = etats["detourage"]["resultat"]
    detouree, calque = _lire(resultat, "image")
    alpha = np.asarray(detouree)[..., 3]
    assert detouree.mode == "RGBA" and (alpha[:, :28] == 255).all() and (alpha[:, 32:] == 0).all()
    assert np.asarray(detouree)[20, 5, :3].tolist() == [200, 30, 30]
    masque, _ = _lire(resultat, "masque")
    assert masque.mode == "L" and (np.asarray(masque) == alpha).all()
    assert 0.45 < resultat["infos"]["garde"] < 0.55 and not resultat["avertissements"]
    # fond blanc, zone gardée élargie de 3 px
    blanc = np.asarray(_lire(etats["blanc"]["resultat"], "image")[0])
    assert blanc[20, 31].tolist() == [40, 40, int(img[20, 31, 2])] and (blanc[:, 36:] == 255).all()
    # sans marque : l'image entière, avec un avertissement
    sans = etats["sans"]["resultat"]
    assert (np.asarray(_lire(sans, "masque")[0]) == 255).all() and any("aucune marque" in a for a in sans["avertissements"])


def test_colorisation_dans_une_toile(donnees):
    trait = Image.new("RGB", (80, 40), "white")
    dessin = ImageDraw.Draw(trait)
    dessin.ellipse((4, 4, 36, 36), outline="black", width=2)
    dessin.ellipse((44, 4, 76, 36), outline="black", width=2)
    image = _ajouter(donnees, trait)
    taches = [_trait("couleur", [2500, 5000], taille=500, couleur="#d8322a"),
              _trait("couleur", [7500, 5000], taille=500, couleur="#0279c4"),
              _trait("couleur", [5000, 500], taille=500, couleur="#e8c547"),
              _trait("couleur", [100, 9500], taille=300, couleur="#00ff00"),
              _trait("gommer", [100, 9500], taille=600)]   # la tache verte, gommée
    noeuds = {"image": {"type": "image", "reglages": {"image": image}},
              "colorisation": {"type": "colorisation", "reglages": {"taches": taches},
                               "entrees": {"image": [{"noeud": "image", "port": "image"}]}}}
    resultat = _executer(donnees, noeuds)["colorisation"]["resultat"]
    colorisee = np.asarray(_lire(resultat, "image")[0])
    assert colorisee[20, 20].tolist() == [0xd8, 0x32, 0x2a] and colorisee[20, 60].tolist() == [0x02, 0x79, 0xc4]
    assert colorisee[2, 40].tolist() == [0xe8, 0xc5, 0x47] and colorisee[20, 4].tolist() == [0, 0, 0]  # le trait reste noir
    aplats = np.asarray(_lire(resultat, "aplats")[0])
    assert aplats[20, 4].tolist() in ([0xd8, 0x32, 0x2a], [0xe8, 0xc5, 0x47])  # sous le trait : une couleur aussi
    zones = resultat["sorties"]["zones"]
    assert [(z["nom"], z["meta"]["encre"]["hex"]) for z in zones] == [
        ("couleur1_d8322a", "#d8322a"), ("couleur2_0279c4", "#0279c4"), ("couleur3_e8c547", "#e8c547")]
    rouge = np.asarray(_lire(resultat, "zones", 0)[0])
    assert rouge[20, 20] == 0 and rouge[20, 60] == 255 and rouge[2, 40] == 255
    assert sum(c["part"] for c in resultat["infos"]["couleurs"]) == pytest.approx(1, abs=1e-3)
