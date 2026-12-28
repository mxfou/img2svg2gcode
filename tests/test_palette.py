"""Nœud Palette (moteur/noeuds/palettes.py), ce qu'en font la séparation en
couleurs, la colorisation et le G-code, et « Mes palettes »."""

import io
import os

import pytest
from PIL import Image, ImageDraw

from moteur import execution, registre, toile
from moteur.donnees import Donnees, PaletteExistante
from moteur.noeuds.outils import executer_en_parallele
from moteur.noeuds.palettes import extraire_palette

ROUGE, BLEU, VERT = "#d8322a", "#1f4ea8", "#2e9d4a"


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


def _ajouter(donnees, image):
    tampon = io.BytesIO()
    image.save(tampon, "PNG")
    return donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "essai.png"})["id"]


def _trois_couleurs(fond="white"):
    """Rouge (la plus grande part), bleu, vert, sur du papier blanc (ou un
    fond transparent : une image détourée)."""
    image = Image.new("RGB" if fond == "white" else "RGBA", (120, 60), fond)
    dessin = ImageDraw.Draw(image)
    dessin.rectangle((5, 5, 54, 54), fill=ROUGE)      # 2500 pixels
    dessin.rectangle((60, 5, 89, 54), fill=BLEU)      # 1500
    dessin.rectangle((95, 5, 114, 54), fill=VERT)     # 1000
    return image


def _toile(noeuds):
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = noeuds
    return toile.valider(t)[0]


def _executer(donnees, noeuds):
    t = _toile(noeuds)
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    return execution.etats(t, donnees.dossier_toile(ident), donnees.env)


def _lien(noeud, port):
    return [{"noeud": noeud, "port": port}]


def _ecart(a, b):
    return max(abs(int(a[k:k + 2], 16) - int(b[k:k + 2], 16)) for k in (1, 3, 5))


def test_validation_des_couleurs_nommees():
    couleurs = registre.type_noeud("palette").reglage("couleurs")
    assert couleurs.valider([{"hex": "#D8322A", "stylo": "  feutre   rouge "}, {"hex": "#000000"}]) == [
        {"hex": "#d8322a", "stylo": "feutre rouge"}, {"hex": "#000000", "stylo": ""}]
    for mauvais in ([{"hex": ROUGE}, {"hex": ROUGE.upper()}],        # deux fois la même couleur
                    [{"hex": ROUGE, "stylo": "x" * 61}],              # nom trop long pour le traceur
                    [{"hex": ROUGE, "stylo": "deux\nlignes"}],
                    [{"hex": ROUGE, "autre": 1}], [ROUGE], [{"hex": "rouge"}],
                    [{"hex": f"#0000{k:02x}"} for k in range(13)]):
        with pytest.raises(ValueError):
            couleurs.valider(mauvais)


def test_les_sorties_de_la_separation_suivent_la_palette_recue():
    noeuds = {"image": {"type": "image", "reglages": {"image": ""}},
              "palette": {"type": "palette", "reglages": {"couleurs": [{"hex": ROUGE}, {"hex": BLEU}]}},
              "separation": {"type": "separation_couleurs", "reglages": {"nombre": 5},
                             "entrees": {"image": _lien("image", "image"), "palette": _lien("palette", "palette")}},
              "vectorisation": {"type": "autotrace", "entrees": {"images": _lien("separation", "couleur2")}}}
    t = _toile(noeuds)
    noms = [p.nom for p in toile.sorties_du_noeud(t["noeuds"], "separation")]
    assert noms == ["couleurs", "couleur1", "couleur2", "luminosite", "aplats"]
    # palette tirée de l'image : son nombre de couleurs
    auto = {**noeuds, "palette": {"type": "palette", "reglages": {"nombre": 3}}}
    assert len([p for p in toile.sorties_du_noeud(_toile(auto)["noeuds"], "separation") if p.detail]) == 3
    # une couleur de moins : la flèche de couleur2 n'a plus de sortie
    reduite = {**noeuds, "palette": {"type": "palette", "reglages": {"couleurs": [{"hex": ROUGE}]}}}
    with pytest.raises(ValueError, match="couleur2"):
        _toile(reduite)
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = reduite
    propre, avertissements = toile.valider(t, strict=False)
    assert "images" not in propre["noeuds"]["vectorisation"]["entrees"] and "flèche retirée" in avertissements[0]


def test_palette_tiree_d_une_image(donnees):
    ident = _ajouter(donnees, _trois_couleurs())
    noeuds = {"image": {"type": "image", "reglages": {"image": ident}},
              "palette": {"type": "palette", "reglages": {"nombre": 4}, "entrees": {"image": _lien("image", "image")}}}
    resultat = _executer(donnees, noeuds)["palette"]["resultat"]
    trouvee = resultat["infos"]["palette"]
    assert trouvee["automatique"] and [c["part"] for c in trouvee["couleurs"]] == sorted(
        [c["part"] for c in trouvee["couleurs"]], reverse=True)
    couleurs = resultat["sorties"]["palette"][0]["meta"]["couleurs"]
    # le rouge d'abord (la plus grande part), puis le bleu et le vert ; ni blanc ni magenta
    assert len(couleurs) == 3 and all(c["stylo"] == "" for c in couleurs)
    for couleur, attendue in zip(couleurs, (ROUGE, BLEU, VERT)):
        assert _ecart(couleur["hex"], attendue) <= 3
    assert trouvee["papier"] == pytest.approx(2200 / 7200, abs=0.01)
    with open(os.path.join(resultat["dossier"], "palette.json"), encoding="utf-8") as f:
        assert f.read().count("#") == 3


def test_extraction_sans_le_transparent(tmp_path):
    # une image détourée (le nœud Image, lui, pose l'image sur du blanc)
    _trois_couleurs((255, 0, 255, 0)).save(tmp_path / "detouree.png")
    (trouvee,) = executer_en_parallele(extraire_palette, [(str(tmp_path / "detouree.png"), 4)])
    assert len(trouvee["couleurs"]) == 3 and trouvee["papier"] == 0  # ni magenta ni blanc
    assert [c["part"] for c in trouvee["couleurs"]] == pytest.approx([50 / 100, 30 / 100, 20 / 100], abs=0.01)


def test_palette_nommee_jusqu_au_g_code(donnees):
    ident = _ajouter(donnees, _trois_couleurs())
    palette = [{"hex": ROUGE, "stylo": "feutre rouge"}, {"hex": BLEU, "stylo": ""}, {"hex": VERT, "stylo": "Bic vert"}]
    noeuds = {"image": {"type": "image", "reglages": {"image": ident}},
              "palette": {"type": "palette", "reglages": {"couleurs": palette}},
              "separation": {"type": "separation_couleurs", "reglages": {"palette": ["#000000"], "lissage": 0},
                             "entrees": {"image": _lien("image", "image"), "palette": _lien("palette", "palette")}},
              "vectorisation": {"type": "autotrace", "entrees": {"images": _lien("separation", "couleurs")}},
              "gcode": {"type": "gcode", "entrees": {"traces": _lien("vectorisation", "traces")}}}
    etats = _executer(donnees, noeuds)
    separation = etats["separation"]["resultat"]
    encres = [c["meta"]["encre"] for c in separation["sorties"]["couleurs"]]
    assert encres == [{"nom": "couleur1_d8322a", "hex": ROUGE, "stylo": "feutre rouge"},
                      {"nom": "couleur2_1f4ea8", "hex": BLEU},
                      {"nom": "couleur3_2e9d4a", "hex": VERT, "stylo": "Bic vert"}]
    assert separation["sorties"]["couleur3"][0]["meta"]["encre"]["stylo"] == "Bic vert"
    gcode = etats["gcode"]["resultat"]
    entetes = {}
    for calque in gcode["sorties"]["gcode"]:
        with open(os.path.join(gcode["dossier"], calque["fichier"]), encoding="utf-8") as f:
            entetes[calque["meta"]["encre"]["hex"]] = [ligne for ligne in f.read().splitlines()[:4]
                                                       if ligne.startswith("; stylo:")]
    assert entetes == {ROUGE: ["; stylo: feutre rouge"], BLEU: [], VERT: ["; stylo: Bic vert"]}


def test_palette_vide_et_separation(donnees):
    ident = _ajouter(donnees, _trois_couleurs())
    noeuds = {"image": {"type": "image", "reglages": {"image": ident}},
              "palette": {"type": "palette"},
              "separation": {"type": "separation_couleurs",
                             "entrees": {"image": _lien("image", "image"), "palette": _lien("palette", "palette")}}}
    t = _toile(noeuds)
    ident_toile = donnees.creer(t)
    with pytest.raises(Exception):
        execution.executer(t, donnees.dossier_toile(ident_toile), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident_toile), donnees.env)
    assert "palette vide" in etats["palette"]["resultat"]["avertissements"][0]
    assert etats["separation"]["etat"] != "a_jour"


def test_colorisation_avec_une_palette(donnees):
    trait = Image.new("RGB", (80, 40), "white")
    dessin = ImageDraw.Draw(trait)
    dessin.ellipse((4, 4, 36, 36), outline="black", width=2)
    dessin.ellipse((44, 4, 76, 36), outline="black", width=2)
    ident = _ajouter(donnees, trait)
    tache = lambda x, couleur: {"effet": "couleur", "forme": "trait", "taille": 500, "points": [x, 5000],
                                "couleur": couleur}
    noeuds = {"image": {"type": "image", "reglages": {"image": ident}},
              "palette": {"type": "palette", "reglages": {"couleurs": [{"hex": ROUGE, "stylo": "feutre rouge"}]}},
              "colorisation": {"type": "colorisation",
                               "reglages": {"taches": [tache(2500, ROUGE), tache(7500, BLEU)]},
                               "entrees": {"image": _lien("image", "image"), "palette": _lien("palette", "palette")}}}
    zones = _executer(donnees, noeuds)["colorisation"]["resultat"]["sorties"]["zones"]
    assert [z["meta"]["encre"] for z in zones] == [
        {"nom": "couleur1_d8322a", "hex": ROUGE, "stylo": "feutre rouge"},   # une couleur de la palette
        {"nom": "couleur2_1f4ea8", "hex": BLEU}]                              # une autre : sans nom


def test_mes_palettes(donnees):
    couleurs = [{"hex": ROUGE, "stylo": "feutre rouge"}, {"hex": BLEU}]
    ident = donnees.enregistrer_palette(couleurs, "  Mes   feutres ")
    assert donnees.lister_palettes() == [{
        "id": ident, "titre": "Mes feutres", "couleurs": [{"hex": ROUGE, "stylo": "feutre rouge"},
                                                          {"hex": BLEU, "stylo": ""}],
        "cree": donnees.lire_palette(ident)["cree"], "modifie": donnees.lire_palette(ident)["modifie"]}]
    with pytest.raises(PaletteExistante) as erreur:
        donnees.enregistrer_palette(couleurs[:1], "mes feutres")
    assert erreur.value.ident == ident
    assert donnees.enregistrer_palette(couleurs[:1], "mes feutres", remplacer=True) == ident
    assert len(donnees.lire_palette(ident)["couleurs"]) == 1
    autre = donnees.enregistrer_palette(couleurs, "Bic")
    with pytest.raises(PaletteExistante):
        donnees.renommer_palette(autre, "MES FEUTRES")
    donnees.renommer_palette(autre, "Bic 4 couleurs")
    assert [p["titre"] for p in donnees.lister_palettes()] == ["Bic 4 couleurs", "mes feutres"]  # remplacée
    for mauvais in ([], [{"hex": "rouge"}]):
        with pytest.raises(ValueError):
            donnees.enregistrer_palette(mauvais, "vide")
    with pytest.raises(ValueError):
        donnees.enregistrer_palette(couleurs, " ")
    donnees.supprimer_palette(ident)
    with pytest.raises(KeyError):
        donnees.lire_palette(ident)
    with pytest.raises(KeyError):
        donnees.supprimer_palette("../toiles")
