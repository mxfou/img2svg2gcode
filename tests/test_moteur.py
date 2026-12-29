"""Moteur de la toile : validation, cache, états, erreurs, catalogue G'MIC."""

import copy
import io
import json
import os

import numpy as np
import pytest
from PIL import Image

from moteur import execution, registre, toile, versions_noeuds
from moteur.donnees import ConflitRevision, Donnees
from moteur.noeuds import gmic as gmic_noeuds
from moteur.resultats import Resultats


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


def _image(donnees, largeur=60, hauteur=40):
    """Dégradé de rouge et de bleu sur fond blanc, ajouté à la bibliothèque."""
    img = np.full((hauteur, largeur, 3), 255, dtype=np.uint8)
    img[:, : largeur // 2] = (200, 30, 30)
    img[:, largeur // 2:, 2] = np.linspace(80, 220, largeur - largeur // 2, dtype=np.uint8)
    img[:, largeur // 2:, :2] = 40
    tampon = io.BytesIO()
    Image.fromarray(img).save(tampon, "PNG")
    return donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "essai.png"})["id"]


def _toile_couleurs(donnees, **reglages):
    t = toile.instancier_modele("couleurs", _image(donnees), "essai", {
        "gcode": {"taille_valeur": 60.0}, "separation": {"palette": ["#c81e1e", "#2828b4"]}, **reglages})
    return t, donnees.creer(t)


def _plan(donnees, t, ident, **kw):
    return execution.planifier(t, donnees.dossier_toile(ident), donnees.env, **kw)["noeuds"]


def test_cache_seul_l_aval_d_un_reglage_change_est_recalcule(donnees):
    t, ident = _toile_couleurs(donnees)
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env)
    assert _plan(donnees, t, ident) == []
    etats = execution.etats(t, dossier, donnees.env)
    assert {e["etat"] for e in etats.values()} == {"a_jour"}
    assert [c["nom"] for c in etats["gcode"]["resultat"]["sorties"]["gcode"]] == \
        ["couleur1_c81e1e", "couleur2_2828b4"]

    t["noeuds"]["gravure"]["reglages"]["density"] = 80.0
    assert _plan(donnees, t, ident) == ["gravure", "tramage", "vectorisation", "gcode", "rendu"]
    assert _plan(donnees, t, ident, cible="tramage") == ["gravure", "tramage"]
    etats = execution.etats(t, dossier, donnees.env)
    assert etats["gravure"]["etat"] == "perime" and etats["normalisation"]["etat"] == "a_jour"
    # forcer ne recalcule que la cible
    t["noeuds"]["gravure"]["reglages"]["density"] = 50.0
    assert _plan(donnees, t, ident, cible="gravure", forcer=True) == ["gravure"]


def test_un_echec_ne_laisse_pas_de_resultat_partiel(donnees, monkeypatch):
    t, ident = _toile_couleurs(donnees)
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env, cible="tramage")
    autotrace = registre.type_noeud("autotrace")

    def en_panne(ctx):
        (ctx.dossier / "moitie.svg").write_text("<svg")
        raise RuntimeError("panne")

    monkeypatch.setattr(autotrace, "executer", en_panne)
    with pytest.raises(RuntimeError):
        execution.executer(t, dossier, donnees.env)
    assert not (dossier / "resultats" / "vectorisation").exists() or \
        not any((dossier / "resultats" / "vectorisation").iterdir())
    assert execution.etats(t, dossier, donnees.env)["tramage"]["etat"] == "a_jour"


def test_dossier_temporaire_d_un_arret_brutal_efface(tmp_path):
    resultats = Resultats(tmp_path)
    temporaire = resultats.preparer("n1")
    (temporaire / "a.png").write_bytes(b"x")
    resultats.nettoyer({"n1"})
    assert not temporaire.exists()


def test_nouvelle_version_de_gmic_rend_les_noeuds_gmic_perimes(donnees, monkeypatch):
    t, ident = _toile_couleurs(donnees)
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env, cible="separation")
    monkeypatch.setitem(execution._VERSIONS, "gmic", "autre_version")
    etats = execution.etats(t, dossier, donnees.env)
    assert etats["image"]["etat"] == "a_jour" and etats["separation"]["etat"] == "perime"


def test_noeud_incomplet(donnees):
    t, ident = _toile_couleurs(donnees)
    t["noeuds"]["gcode"]["entrees"] = {}
    t = toile.valider(t)[0]
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    assert etats["gcode"]["etat"] == "incomplet" and "non branchée" in etats["gcode"]["erreur"]
    assert etats["rendu"]["etat"] == "incomplet"
    with pytest.raises(ValueError, match="ne peut pas s'exécuter"):
        _plan(donnees, t, ident, cible="rendu")
    plan = execution.planifier(t, donnees.dossier_toile(ident), donnees.env)
    assert plan["ignores"][0][0] == "rendu" and "vectorisation" in plan["noeuds"]


def test_validation_des_toiles(donnees):
    t, _ = _toile_couleurs(donnees)

    def invalide(modifier, message):
        copie = copy.deepcopy(t)
        modifier(copie)
        with pytest.raises(ValueError, match=message):
            toile.valider(copie)

    invalide(lambda c: c["noeuds"]["gravure"]["entrees"].update(
        images=[{"noeud": "separation", "port": "luminosite"}]), "attend des images")
    invalide(lambda c: c["noeuds"]["separation"]["entrees"].update(
        image=[{"noeud": "image", "port": "image"}, {"noeud": "rendu", "port": "apercu"}]), "qu'une flèche")
    invalide(lambda c: c["noeuds"]["gravure"]["entrees"]["images"].append(
        {"noeud": "normalisation", "port": "couleurs"}), "en double")
    invalide(lambda c: c["noeuds"]["gravure"]["entrees"].update(
        images=[{"noeud": "tramage", "port": "images"}]), "boucle")
    invalide(lambda c: c["noeuds"]["gravure"]["reglages"].update(density=500), "au plus 200")
    invalide(lambda c: c["noeuds"]["gravure"]["reglages"].update(inconnu=1), "réglages inconnus")
    invalide(lambda c: c["noeuds"]["gravure"].update(type="nexiste_pas"), "type de nœud inconnu")
    copie = copy.deepcopy(t)
    copie["noeuds"]["gravure"]["reglages"]["ancien"] = 1
    _, avertissements = toile.valider(copie, strict=False)
    assert "ancien" in avertissements[0]


def test_reglages_types():
    r = registre.Reglage("t", "texte", "texte", "")
    with pytest.raises(ValueError):
        r.valider('a"b')
    with pytest.raises(ValueError):
        r.valider("$HOME")
    assert registre.Reglage("e", "entier", "entier", 0, 0, 10).valider(3.0) == 3
    with pytest.raises(ValueError):
        registre.Reglage("e", "entier", "entier", 0, 0, 10).valider(True)
    assert registre.Reglage("p", "palette", "palette", []).valider(["#FF0000"]) == ["#ff0000"]


def test_filtre_gmic_commande_et_plusieurs_sorties(donnees):
    """La commande suit l'ordre des arguments du filtre ; un filtre qui
    produit deux images par calque donne deux calques."""
    engrave = registre.type_noeud("gmic:fx_engrave")
    reglages, _ = engrave.valider_reglages({"radius": 0.48, "minimal_area": 5, "flat_regions_removal": 0.1})
    assert engrave.commande(reglages) == "fx_engrave 0.48,50.0,0.0,8.0,40.0,5,0.1,0,10.0,1,0.0,0.0,0.0,1"
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees), "cote_max": 0}},
        "gravure": {"type": "gmic:fx_engrave", "reglages": {"add_color_background": True},
                    "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    sortie = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["gravure"]["resultat"]
    noms = [c["nom"] for c in sortie["sorties"]["images"]]
    assert noms == ["image_1", "image_2"]


def _executer_commande(donnees, commande, chaque_calque=False):
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "niveaux": {"type": "niveaux", "reglages": {"nombre": 2},
                    "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "libre": {"type": "gmic_libre", "reglages": {"commande": commande, "chaque_calque": chaque_calque},
                  "entrees": {"images": [{"noeud": "niveaux", "port": "niveaux"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    return execution.etats(t, donnees.dossier_toile(ident), donnees.env)["libre"]["resultat"]


def test_commande_gmic_libre(donnees):
    """Sur la liste : les calques gardent leur nom (et leurs métadonnées),
    les nouvelles images en reçoivent un. Calque par calque : les métadonnées
    sont des variables G'MIC."""
    sortie = _executer_commande(donnees, "blur 1")
    assert [(c["nom"], c["meta"]["niveau"]) for c in sortie["sorties"]["images"]] == [("image_0", 0), ("image_50", 50)]
    sortie = _executer_commande(donnees, "rm[0] split c")
    # split garde le nom de l'image pour le premier canal : il reste le calque d'origine
    assert [(c["nom"], c["meta"].get("niveau")) for c in sortie["sorties"]["images"]] == [
        ("image_50", 50), ("image_50_c1", None), ("image_50_c2", None)]
    sortie = _executer_commande(donnees, "fill $niveau", chaque_calque=True)
    valeurs = [np.unique(np.array(Image.open(f"{sortie['dossier']}/{c['fichier']}"))).tolist()
               for c in sortie["sorties"]["images"]]
    assert valeurs == [[0], [50]]


def test_deux_fleches_apportant_le_meme_nom(donnees):
    t = toile.nouvelle_toile("essai")
    image = _image(donnees)
    t["noeuds"] = {
        "a": {"type": "image", "reglages": {"image": image}},
        "b": {"type": "image", "reglages": {"image": image, "cote_max": 30}},
        "niveaux": {"type": "niveaux", "reglages": {"nombre": 2},
                    "entrees": {"images": [{"noeud": "a", "port": "image"}, {"noeud": "b", "port": "image"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    sortie = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["niveaux"]["resultat"]
    assert [c["nom"] for c in sortie["sorties"]["niveaux"]] == ["image_0", "image_50", "image_2_0", "image_2_50"]


def test_revision_et_conflit(donnees):
    t, ident = _toile_couleurs(donnees)
    assert donnees.lire(ident)["revision"] == 1
    nouvelle = donnees.enregistrer(ident, donnees.lire(ident), revision_attendue=1)
    assert nouvelle["revision"] == 2 and "cree" in donnees.lire(ident)
    with pytest.raises(ConflitRevision):
        donnees.enregistrer(ident, t, revision_attendue=1)


def test_bibliotheque_formats_et_empreinte(donnees):
    tampon = io.BytesIO()
    Image.new("RGB", (8, 6), (10, 20, 30)).save(tampon, "BMP")
    fiche = donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "a.bmp"})
    assert fiche["ext"] == "png" and (fiche["largeur"], fiche["hauteur"]) == (8, 6)
    chemin, _ = donnees.bibliotheque.chemin_image(fiche["id"])
    import hashlib
    assert fiche["empreinte"] == hashlib.sha256(chemin.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="illisible"):
        donnees.bibliotheque.ajouter(b"pas une image")


def test_catalogue_gmic():
    catalogue = json.loads(open("moteur/noeuds/catalogue_gmic.json", encoding="utf-8").read())
    assert len(catalogue["filtres"]) > 300 and "fx_engrave" not in catalogue["exclus"]
    # décrit d'après la bibliothèque de la version de G'MIC qui exécute les filtres
    assert catalogue["gmic"] == gmic_noeuds.version_gmic()
    types = registre.types()
    assert "gmic:fx_engrave" in types and "gmic:fx_ditheredbw" in types
    # filtres de la communauté, rangés comme dans le greffon de GIMP
    assert types["gmic:cl_lineart"].categorie == "G'MIC · Black & White"
    assert types["gmic:samj_Contour_Epais"].categorie.startswith("G'MIC")
    assert any(t.categorie.startswith("G'MIC communauté · ") for t in types.values())
    # une couleur occupe 4 arguments, un point 2
    damier = types["gmic:fx_chessboard"]
    assert damier.commande(damier.valider_reglages({})[0]).count(",") == 13


def test_reglages_par_defaut_valides():
    """La valeur par défaut de chaque réglage de chaque type de nœud passe sa
    propre validation : sinon la toile qui contient ce nœud serait refusée à
    son premier enregistrement (« Zoom » de Drawn Montage : float(-10,0,10))."""
    mauvais = []
    for type_noeud in registre.types().values():
        for r in type_noeud.reglages:
            try:
                r.valider(r.defaut)
            except ValueError as e:
                mauvais.append(f"{type_noeud.id} : {e}")
    assert mauvais == []


def test_parametres_gmic_ramenes_dans_leurs_bornes():
    lire = gmic_noeuds._parametre
    assert lire({"type": "float", "name": "Zoom", "pos": "5", "default": "-10", "min": "0", "max": "10"}) == {
        "type": "float", "nom": "Zoom", "pos": 5, "defaut": 0.0, "min": 0.0, "max": 10.0}
    assert lire({"type": "int", "name": "n", "pos": "1", "default": "3", "min": "100", "max": "5"})["defaut"] == 5
    assert lire({"type": "int", "name": "n", "pos": "1", "default": "7", "min": "1", "max": "9"})["defaut"] == 7
    # choice("444","442","424") : G'MIC lit 444 comme le rang du choix par défaut
    choix = {"type": "choice", "name": "Encoding", "pos": "2", "default": "444",
             "choices": {"0": "442", "1": "424", "2": "422"}}
    assert lire(choix)["defaut"] == 0 and lire({**choix, "default": "2"})["defaut"] == 2


def test_filtres_gmic_a_plusieurs_images():
    """Un filtre qui ne marche qu'avec plusieurs images (`calques_min`, trouvé
    à l'essai du catalogue) reçoit toute la liste, comme ceux qui le déclarent."""
    seul = {"commande": "essai", "nom": "Essai", "categorie": "Layers", "parametres": []}
    assert not gmic_noeuds.FiltreGmic(seul).multi_calques
    assert gmic_noeuds.FiltreGmic({**seul, "mode_entree": "*"}).multi_calques
    deux = gmic_noeuds.FiltreGmic({**seul, "calques_min": 2})
    assert deux.multi_calques and "au moins 2 images" in deux.description
    types = registre.types()
    assert types["gmic:fx_stylize"].multi_calques and types["gmic:fx_stylize"].calques_min == 2
    assert types["gmic:rep_z_render"].calques_min == 3
    assert types["gmic:fx_blend"].multi_calques and types["gmic:fx_blend"].calques_min == 1


def test_versions_des_noeuds_a_jour():
    """Le code d'un type de nœud n'a pas changé sans que sa version soit
    montée (sinon d'anciens résultats seraient réutilisés en silence)."""
    assert versions_noeuds.problemes() == []


def test_une_sortie_par_couleur_et_par_encre(donnees):
    """La séparation en couleurs a une sortie par couleur de la palette (selon
    la palette ou le nombre de couleurs), la séparation CMJN une par encre :
    chacune porte le calque correspondant de la sortie complète."""
    couleurs = registre.type_noeud("separation_couleurs")
    noms = lambda reglages: [p.nom for p in couleurs.sorties_du_noeud(couleurs.valider_reglages(reglages)[0])]
    assert noms({"palette": ["#c81e1e", "#2828b4"]}) == ["couleurs", "couleur1", "couleur2", "luminosite", "aplats"]
    assert noms({"nombre": 4})[1:5] == ["couleur1", "couleur2", "couleur3", "couleur4"]
    cmjn = registre.type_noeud("cmjn")
    assert [p.nom for p in cmjn.sorties_du_noeud({})] == ["encres", "cyan", "magenta", "jaune", "noir"]

    t, ident = _toile_couleurs(donnees)
    t["noeuds"]["cmjn"] = {"type": "cmjn", "position": [0, 300], "reglages": {},
                           "entrees": {"image": [{"noeud": "image", "port": "image"}]}}
    t = toile.valider(t)[0]
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env, cible="separation")
    execution.executer(t, dossier, donnees.env, cible="cmjn")
    etats = execution.etats(t, dossier, donnees.env)
    sorties = etats["separation"]["resultat"]["sorties"]
    assert [c["nom"] for c in sorties["couleur2"]] == ["couleur2_2828b4"]
    assert sorties["couleur1"][0]["fichier"] == sorties["couleurs"][0]["fichier"]
    sorties = etats["cmjn"]["resultat"]["sorties"]
    assert [c["nom"] for c in sorties["jaune"]] == ["yellow"]
    assert sorties["jaune"][0]["meta"]["encre"]["hex"] == "#fff200"


def test_fleche_depuis_une_sortie_disparue(donnees):
    """Moins de couleurs : la flèche partie de « couleur 3 » est refusée à
    l'enregistrement, et retirée (avec un avertissement) à la relecture."""
    t, _ = _toile_couleurs(donnees)
    t["noeuds"]["normalisation"]["entrees"]["couleurs"] = [{"noeud": "separation", "port": "couleur3"}]
    with pytest.raises(ValueError, match="sortie inconnue 'couleur3'"):
        toile.valider(t)
    propre, avertissements = toile.valider(t, strict=False)
    assert "couleurs" not in propre["noeuds"]["normalisation"]["entrees"]
    assert any("flèche retirée" in a for a in avertissements)
    t["noeuds"]["separation"]["reglages"]["palette"] = ["#c81e1e", "#2828b4", "#000000"]
    assert toile.valider(t)[0]["noeuds"]["normalisation"]["entrees"]["couleurs"][0]["port"] == "couleur3"


def test_choisir_des_calques(donnees):
    t, ident = _toile_couleurs(donnees)
    t["noeuds"]["choix"] = {"type": "choisir_calques", "position": [0, 300], "reglages": {"rangs": "2, 1, 5"},
                            "entrees": {"images": [{"noeud": "separation", "port": "couleurs"}]}}
    t = toile.valider(t)[0]
    assert t["noeuds"]["choix"]["reglages"]["rangs"] == "2, 1, 5"
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env, cible="choix")
    resultat = execution.etats(t, dossier, donnees.env)["choix"]["resultat"]
    assert [c["nom"] for c in resultat["sorties"]["images"]] == ["couleur2_2828b4", "couleur1_c81e1e"]
    assert resultat["sorties"]["images"][0]["meta"]["encre"]["hex"] == "#2828b4"
    assert "pas de rang 5" in resultat["avertissements"][0]
    t["noeuds"]["choix"]["reglages"]["rangs"] = "7"
    with pytest.raises(ValueError, match="aucun calque"):
        execution.executer(t, dossier, donnees.env, cible="choix")
    with pytest.raises(ValueError, match="rangs attendus"):
        toile.valider({**t, "noeuds": {**t["noeuds"], "choix": {**t["noeuds"]["choix"], "reglages": {"rangs": "0"}}}})


def test_fusion_des_images(tmp_path):
    from moteur.noeuds.calques import fusionner_images
    a = np.array([[0, 100], [200, 255]], dtype=np.uint8)
    b = np.array([[50, 50], [255, 0]], dtype=np.uint8)
    Image.fromarray(a).save(tmp_path / "a.png")
    Image.fromarray(b).save(tmp_path / "b.png")
    chemins = [tmp_path / "a.png", tmp_path / "b.png"]
    attendu = {"min": [[0, 50], [200, 0]], "max": [[50, 100], [255, 255]],
               "moyenne": [[25, 75], [228, 128]], "produit": [[0, 20], [200, 0]]}
    for mode, valeurs in attendu.items():
        image, redimensionnees = fusionner_images(chemins, mode)
        assert image.mode == "L" and redimensionnees == 0
        assert np.asarray(image).tolist() == valeurs, mode
    # une image en couleur (et d'une autre taille) : tout passe en RGB, à la taille de la première
    Image.new("RGB", (4, 4), (255, 0, 0)).save(tmp_path / "c.png")
    image, redimensionnees = fusionner_images(chemins + [tmp_path / "c.png"], "min")
    assert image.mode == "RGB" and image.size == (2, 2) and redimensionnees == 1


def test_fusionner_des_couleurs_en_un_stylo(donnees):
    """Deux couleurs fusionnées avant la normalisation : un seul calque, à
    l'encre du premier du groupe, et un seul fichier G-code."""
    t, ident = _toile_couleurs(donnees)
    t["noeuds"]["fusion"] = {"type": "fusionner_calques", "position": [0, 300], "reglages": {"groupes": "2, 1"},
                             "entrees": {"images": [{"noeud": "separation", "port": "couleurs"}]}}
    t["noeuds"]["normalisation"]["entrees"]["couleurs"] = [{"noeud": "fusion", "port": "images"}]
    t = toile.valider(t)[0]
    dossier = donnees.dossier_toile(ident)
    execution.executer(t, dossier, donnees.env)
    etats = execution.etats(t, dossier, donnees.env)
    separees = etats["separation"]["resultat"]
    (fusion,) = etats["fusion"]["resultat"]["sorties"]["images"]
    assert fusion["nom"] == "couleur2_2828b4" and fusion["meta"]["encre"]["hex"] == "#2828b4"
    references = [c["meta"]["reference"] for c in separees["sorties"]["couleurs"]]
    assert fusion["meta"]["reference"] == min(references)
    cartes = [np.asarray(Image.open(os.path.join(separees["dossier"], c["fichier"])))
              for c in separees["sorties"]["couleurs"]]
    obtenue = np.asarray(Image.open(os.path.join(etats["fusion"]["resultat"]["dossier"], fusion["fichier"])))
    assert (obtenue == np.minimum(*cartes)).all()
    assert [c["nom"] for c in etats["gcode"]["resultat"]["sorties"]["gcode"]] == ["couleur2_2828b4"]

    # un seul groupe et un rang absent : l'autre calque passe tel quel, à sa place
    t["noeuds"]["fusion"]["reglages"]["groupes"] = "2, 5"
    execution.executer(t, dossier, donnees.env, cible="fusion")
    resultat = execution.etats(t, dossier, donnees.env)["fusion"]["resultat"]
    assert [c["nom"] for c in resultat["sorties"]["images"]] == ["couleur1_c81e1e", "couleur2_2828b4"]
    assert "pas de rang 5" in resultat["avertissements"][0]


def test_transparence_posee_sur_le_papier(donnees):
    """Une image transparente arrive dans le nœud suivant posée sur du blanc :
    ce qui reste sous la transparence (le fond d'un détourage) n'y est plus."""
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        # noir entièrement transparent, sauf une bande rouge opaque
        "detoure": {"type": "gmic_libre", "reglages": {
            "commande": "fill 0 to_rgba sh 3 fill. 0 rm. fill[0] \"x<10?[200,0,0,255]:I\"",
            "chaque_calque": True},
            "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "suite": {"type": "gmic_libre", "reglages": {"commande": "+ 0", "chaque_calque": True},
                  "entrees": {"images": [{"noeud": "detoure", "port": "images"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)

    def lire(noeud):
        resultat = etats[noeud]["resultat"]
        (calque,) = resultat["sorties"]["images"]
        return Image.open(os.path.join(resultat["dossier"], calque["fichier"]))

    assert lire("detoure").mode == "RGBA"
    suite = lire("suite")
    pixels = np.asarray(suite)
    assert suite.mode == "RGB" and (pixels[:, :10] == (200, 0, 0)).all() and (pixels[:, 10:] == 255).all()
    assert not os.path.exists(os.path.join(etats["suite"]["resultat"]["dossier"], execution.DOSSIER_PAPIER))


def test_poser_sur_papier_garde_le_gris(tmp_path):
    Image.fromarray(np.array([[[0, 0], [0, 255]]], dtype=np.uint8), "LA").save(tmp_path / "la.png")
    Image.new("L", (1, 2), 0).save(tmp_path / "opaque.png")
    type_noeud = registre.type_noeud("autotrace")
    entrees = {"images": [{"nom": "a", "chemin": str(tmp_path / "la.png")},
                          {"nom": "b", "chemin": str(tmp_path / "opaque.png")}]}
    (la, opaque) = execution.poser_sur_papier(entrees, type_noeud, tmp_path / "travail")["images"]
    assert opaque["chemin"] == str(tmp_path / "opaque.png")
    image = Image.open(la["chemin"])
    assert image.mode == "L" and np.asarray(image).tolist() == [[255, 0]]


def test_arriere_plan_d_un_detourage(tmp_path, donnees):
    from moteur.noeuds import calques
    # détourage : un disque opaque de rayon 20 centré en (50, 40), bord doux, le reste transparent
    yy, xx = np.mgrid[0:80, 0:100]
    distance = np.hypot(xx - 50, yy - 40)
    alpha = np.clip((21 - distance) * 255 / 2, 0, 255).astype(np.uint8)
    rgba = np.dstack([np.full((80, 100, 3), 30, np.uint8), alpha])
    Image.fromarray(rgba, "RGBA").save(tmp_path / "detoure.png")
    sujet, ecart = calques.masque_premier_plan(tmp_path / "detoure.png", (100, 80), 50, 0)
    assert ecart == 0 and sujet[40, 50] and sujet[40, 69] and not sujet[40, 70] and not sujet[0, 0]
    # la marge élargit en disque ; le masque suit la taille de l'image d'origine
    large, _ = calques.masque_premier_plan(tmp_path / "detoure.png", (100, 80), 50, 5)
    assert large[40, 74] and not large[40, 75] and large.sum() > sujet.sum()
    double, _ = calques.masque_premier_plan(tmp_path / "detoure.png", (200, 160), 50, 0)
    assert double.shape == (160, 200) and abs(double.mean() - sujet.mean()) < 0.01
    # pas transparent : pas de masque
    Image.new("RGB", (100, 80), "white").save(tmp_path / "opaque.png")
    assert calques.masque_premier_plan(tmp_path / "opaque.png", (100, 80), 50, 3) == (None, 0.0)
    # 16 bits : le blanc est 65535 et le mode est gardé
    Image.fromarray(np.full((80, 100), 1000, np.uint16)).save(tmp_path / "gris16.png")
    fond = calques.effacer_sujet(tmp_path / "gris16.png", sujet)
    pixels = np.asarray(fond)
    assert fond.mode.startswith("I") and pixels[40, 50] == 65535 and pixels[0, 0] == 1000

    # dans une toile : le détourage arrive transparent (pas posé sur le papier)
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        # « détourage » : opaque sur les 10 premières colonnes, transparent ailleurs
        "detoure": {"type": "gmic_libre", "reglages": {
            "commande": "to_rgba sh 3 fill. \"x<10?255:0\" rm.", "chaque_calque": True},
            "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "fond": {"type": "arriere_plan", "reglages": {"marge": 0},
                 "entrees": {"images": [{"noeud": "image", "port": "image"}],
                             "premier_plan": [{"noeud": "detoure", "port": "images"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    resultat = etats["fond"]["resultat"]
    assert not resultat["avertissements"]
    (fond,), (masque,) = resultat["sorties"]["images"], resultat["sorties"]["masque"]
    original = np.asarray(Image.open(os.path.join(etats["image"]["resultat"]["dossier"],
                                                  etats["image"]["resultat"]["sorties"]["image"][0]["fichier"])))
    fond = np.asarray(Image.open(os.path.join(resultat["dossier"], fond["fichier"])))
    masque = np.asarray(Image.open(os.path.join(resultat["dossier"], masque["fichier"])))
    assert (fond[:, :10] == 255).all() and (fond[:, 10:] == original[:, 10:]).all()
    assert (masque[:, :10] == 0).all() and (masque[:, 10:] == 255).all()
    # autant de détourages que d'images, ou un seul
    t["noeuds"]["fond"]["entrees"]["premier_plan"].append({"noeud": "image", "port": "image"})
    t = toile.valider(t)[0]
    with pytest.raises(Exception, match="1 images et 2 détourages"):
        execution.executer(t, donnees.dossier_toile(ident), donnees.env, cible="fond")


def test_seuil_noir_et_blanc(tmp_path, donnees):
    from moteur.noeuds.calques import seuiller
    Image.fromarray(np.array([[0, 127, 128, 255]], dtype=np.uint8), "L").save(tmp_path / "gris.png")
    image, noir = seuiller(tmp_path / "gris.png", 50, False)
    assert image.mode == "L" and np.asarray(image).tolist() == [[0, 0, 255, 255]] and noir == 0.5
    image, _ = seuiller(tmp_path / "gris.png", 50, True)
    assert np.asarray(image).tolist() == [[255, 255, 0, 0]]
    image, _ = seuiller(tmp_path / "gris.png", 0, False)
    assert np.asarray(image).tolist() == [[255, 255, 255, 255]]
    # 16 bits : lu sur toute sa plage
    Image.fromarray(np.array([[0, 30000, 40000, 65535]], dtype=np.uint16)).save(tmp_path / "16.png")
    assert np.asarray(seuiller(tmp_path / "16.png", 50, False)[0]).tolist() == [[0, 0, 255, 255]]

    # dans une toile : un calque par calque reçu, métadonnées gardées
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "niveaux": {"type": "niveaux", "reglages": {"nombre": 2},
                    "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "seuil": {"type": "seuil", "reglages": {"seuil": 60},
                  "entrees": {"images": [{"noeud": "niveaux", "port": "niveaux"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    sortie = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["seuil"]["resultat"]
    assert [(c["nom"], c["meta"]["niveau"]) for c in sortie["sorties"]["images"]] == [("image_0", 0), ("image_50", 50)]
    for c in sortie["sorties"]["images"]:
        assert set(np.unique(np.asarray(Image.open(os.path.join(sortie["dossier"], c["fichier"]))))) <= {0, 255}


def test_agrandir(tmp_path, donnees, monkeypatch):
    from moteur.noeuds import calques
    Image.fromarray(np.array([[0, 255], [255, 0]], dtype=np.uint8), "L").save(tmp_path / "damier.png")
    image, facteur = calques.agrandir_image(tmp_path / "damier.png", 3, "lanczos")
    valeurs = np.asarray(image)
    assert facteur == 3 and image.mode == "L" and image.size == (6, 6)
    assert len(np.unique(valeurs)) > 2  # bords adoucis, à seuiller ensuite
    image, _ = calques.agrandir_image(tmp_path / "damier.png", 2, "plus_proche")
    assert np.asarray(image).tolist() == [[0, 0, 255, 255]] * 2 + [[255, 255, 0, 0]] * 2
    # 1 bit : passe en niveaux de gris pour être adouci
    Image.fromarray(np.array([[True, False]])).convert("1").save(tmp_path / "bit.png")
    assert calques.agrandir_image(tmp_path / "bit.png", 2, "lanczos")[0].mode == "L"
    # plafond de pixels : facteur ramené
    monkeypatch.setattr(calques, "PIXELS_MAX", 36)
    image, facteur = calques.agrandir_image(tmp_path / "damier.png", 8, "lanczos")
    assert facteur == 3 and image.size == (6, 6)
    monkeypatch.setattr(calques, "PIXELS_MAX", 2)
    assert calques.agrandir_image(tmp_path / "damier.png", 8, "lanczos")[1] == 1.0
    monkeypatch.undo()

    # dans une toile : taille ×2, métadonnées gardées, agrandissement noté
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "agrandir": {"type": "agrandir", "reglages": {"facteur": 2},
                     "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    sortie = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["agrandir"]["resultat"]
    [calque] = sortie["sorties"]["images"]
    assert calque["meta"]["agrandissement"] == 2 and calque["meta"]["largeur_source_px"] == 60
    assert Image.open(os.path.join(sortie["dossier"], calque["fichier"])).size == (120, 80)


def test_reglages_autotrace(tmp_path):
    """Les réglages par défaut redonnent le tracé d'avant ; les autres le changent."""
    import img_process as ip
    from moteur.noeuds.trace import Vectorisation
    image = np.full((60, 80), 255, dtype=np.uint8)
    yy, xx = np.mgrid[:60, :80]
    image[np.abs(np.hypot(xx - 40, yy - 30) - 20) < 1.5] = 0  # un cercle
    image[10:12, 5:75] = 0  # une ligne
    Image.fromarray(image, "L").save(tmp_path / "dessin.png")
    defauts = {r.cle: r.defaut for r in Vectorisation.reglages}
    options = {"error_threshold": defauts["precision"], "filter_iterations": defauts["lissage"],
               "corner_threshold": defauts["angles"], "line_threshold": defauts["droites"]}
    ip._vectoriser_un_fichier((str(tmp_path / "dessin.png"), str(tmp_path / "avant.svg"), "x"))
    ip._vectoriser_un_fichier((str(tmp_path / "dessin.png"), str(tmp_path / "defauts.svg"), "x", options))
    avant = (tmp_path / "avant.svg").read_bytes()
    assert (tmp_path / "defauts.svg").read_bytes() == avant
    for cle, valeur in (("error_threshold", 0.3), ("filter_iterations", 0), ("corner_threshold", 170.0),
                        ("line_threshold", 0.0)):
        ip._vectoriser_un_fichier((str(tmp_path / "dessin.png"), str(tmp_path / "autre.svg"), "x",
                                   {**options, cle: valeur}))
        assert (tmp_path / "autre.svg").read_bytes() != avant, cle


def test_contours_potrace(tmp_path, donnees):
    from moteur.noeuds.trace import vectoriser_potrace
    import svgpathtools
    image = np.full((40, 60), 255, dtype=np.uint8)
    image[5:20, 10:30] = 0  # un rectangle noir…
    image[9:14, 15:22] = 255  # … troué
    image[30, 50] = 0  # une tache d'un pixel
    Image.fromarray(image, "L").save(tmp_path / "zone.png")
    options = {"taches": 2, "arrondi": 1.0, "simplification": 0.2}
    assert vectoriser_potrace((str(tmp_path / "zone.png"), str(tmp_path / "zone.svg"), "zone", options)) == 2
    chemins, _, attributs = svgpathtools.svg2paths2(str(tmp_path / "zone.svg"))
    assert (attributs["width"], attributs["height"]) == ("60", "40")
    [chemin] = chemins
    assert len(chemin.continuous_subpaths()) == 2  # le bord et le trou, fermés
    assert all(sous.isclosed() for sous in chemin.continuous_subpaths())
    xmin, xmax, ymin, ymax = chemin.bbox()
    assert (xmin, xmax, ymin, ymax) == (10, 30, 5, 20)  # en pixels, Y vers le bas
    # sans taches ignorées, le pixel isolé est tracé ; une image blanche ne donne rien
    assert vectoriser_potrace((str(tmp_path / "zone.png"), str(tmp_path / "z.svg"), "z", {**options, "taches": 0})) == 3
    Image.new("L", (10, 10), 255).save(tmp_path / "blanc.png")
    assert vectoriser_potrace((str(tmp_path / "blanc.png"), str(tmp_path / "blanc.svg"), "b", options)) == 0
    assert "<path" not in (tmp_path / "blanc.svg").read_text()

    # dans une toile, jusqu'au G-code
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "seuil": {"type": "seuil", "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "potrace": {"type": "potrace", "entrees": {"images": [{"noeud": "seuil", "port": "images"}]}},
        "gcode": {"type": "gcode", "entrees": {"traces": [{"noeud": "potrace", "port": "traces"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    assert etats["gcode"]["etat"] == "a_jour"
    [gcode] = etats["gcode"]["resultat"]["sorties"]["gcode"]
    assert "G1" in open(os.path.join(etats["gcode"]["resultat"]["dossier"], gcode["fichier"])).read()


def _svg_zones(chemin, largeur, hauteur, rectangles):
    """SVG de zones fermées (rectangles x0, y0, x1, y1), comme ceux de Potrace."""
    d = "".join(f"M{a} {b}L{c} {b}L{c} {e}L{a} {e}Z" for a, b, c, e in rectangles)
    chemin.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{largeur}" height="{hauteur}">'
                      f'<path style="fill:#000000; fill-rule:evenodd;" d="{d}"/></svg>')


def _segments_svg(chemin):
    import svgpathtools
    chemins, _ = svgpathtools.svg2paths(str(chemin))
    return [s for c in chemins for s in c]


def test_droites_et_masque_des_zones(tmp_path):
    from moteur.noeuds import remplissage as rp
    _svg_zones(tmp_path / "z.svg", 60, 40, [(10, 5, 30, 20), (15, 9, 22, 14)])  # un rectangle troué
    largeur, hauteur, aretes, polygones = rp.lire_zones(tmp_path / "z.svg", 0.5)
    assert (largeur, hauteur, len(polygones)) == (60, 40, 2)
    masque = rp.masque_zones(aretes, largeur, hauteur)
    assert masque.sum() == 20 * 15 - 7 * 5 and masque[5, 10] and not masque[4, 10] and not masque[10, 16]
    lignes = rp.droites(aretes, 0, 2.0)  # horizontales en y = 6, 8… : coupées par le trou de 10 à 12
    assert {tuple(l) for l in lignes if l[1] == 10} == {(10, 10, 15, 10), (22, 10, 30, 10)}
    assert {tuple(l) for l in lignes if l[1] == 18} == {(10, 18, 30, 18)}
    verticales = rp.droites(aretes, 90, 5.0)
    assert len(verticales) and np.allclose(np.abs(verticales[:, 0] - verticales[:, 2]), 0, atol=1e-9)
    # parties gardées : x < 20 seulement
    gauche = rp.garder_parties(lignes, lambda x, y: x < 20, 0.25)
    assert gauche[:, 2].max() <= 20 and np.isclose(gauche[:, 0].min(), 10)
    assert [rp.van_der_corput(k) for k in range(4)] == [0, 0.5, 0.25, 0.75]


def test_remplir_par_zone_paliers_courbes(tmp_path):
    from moteur.noeuds.remplissage import Remplissage, remplir
    reglages = {r.cle: r.defaut for r in Remplissage.reglages}
    r = {**reglages, "motif": "lignes", "densite": "zone", "orientation": 0.0, "espacement_noir": 2.0,
         "espacement_clair": 6.0, "clair": 90.0, "contour": False}
    _svg_zones(tmp_path / "deux.svg", 100, 40, [(0, 0, 40, 40), (60, 0, 100, 40)])
    lumiere = np.zeros((40, 100), dtype=np.uint8)
    lumiere[:, 50:] = 128  # zone de droite à 50 % : plus espacée
    Image.fromarray(lumiere, "L").save(tmp_path / "lumiere.png")
    # 1 mm par unité : espacements en mm = en unités du SVG
    resume = remplir((str(tmp_path / "deux.svg"), str(tmp_path / "lumiere.png"), str(tmp_path / "a.svg"), 1.0, r))
    assert resume["zones"] == 2 and not resume["avertissements"]
    segments = _segments_svg(tmp_path / "a.svg")
    gauche = [s for s in segments if s.start.real < 50]
    droite = [s for s in segments if s.start.real > 50]
    assert len(gauche) == 20 and len(droite) == 10  # pas de 2 mm et de 4,3 mm
    assert {(s.start.real, s.end.real) for s in gauche} == {(0, 40)}
    # trop clair : rien ; sans image : tout au pas du noir
    remplir((str(tmp_path / "deux.svg"), str(tmp_path / "lumiere.png"), str(tmp_path / "b.svg"), 1.0,
             {**r, "clair": 40.0}))
    assert all(s.start.real < 50 for s in _segments_svg(tmp_path / "b.svg"))
    remplir((str(tmp_path / "deux.svg"), None, str(tmp_path / "c.svg"), 1.0, r))
    assert len(_segments_svg(tmp_path / "c.svg")) == 40
    # hachures : deux directions ; contour : quatre côtés par zone, en morceaux d'au moins 1 mm
    remplir((str(tmp_path / "deux.svg"), None, str(tmp_path / "d.svg"), 1.0,
             {**r, "motif": "hachures", "contour": True}))
    segments = _segments_svg(tmp_path / "d.svg")
    assert len([s for s in segments if abs(s.start.imag - s.end.imag) < 1e-9]) >= 40
    assert len([s for s in segments if abs(s.start.real - s.end.real) < 1e-9]) >= 40
    assert min(s.length() for s in segments) >= 1.0

    # paliers sur un dégradé : la 2e série (seuil 50 %) s'arrête au milieu
    _svg_zones(tmp_path / "une.svg", 100, 40, [(0, 0, 100, 40)])
    degrade = np.tile(np.linspace(0, 255, 100).astype(np.uint8), (40, 1))
    Image.fromarray(degrade, "L").save(tmp_path / "degrade.png")
    remplir((str(tmp_path / "une.svg"), str(tmp_path / "degrade.png"), str(tmp_path / "p.svg"), 1.0,
             {**r, "densite": "paliers", "paliers": 2, "espacement_clair": 4.0, "clair": 100.0}))
    segments = _segments_svg(tmp_path / "p.svg")
    premiere = [s for s in segments if s.start.imag % 4 == 0]
    seconde = [s for s in segments if s.start.imag % 4 == 2]
    assert len(premiere) == 10 and len(seconde) == 10
    assert all(abs(max(s.start.real, s.end.real) - 50) <= 1.5 for s in seconde)

    # courbes de niveau tous les 25 % : trois verticales vers x = 25, 50 et 75
    resume = remplir((str(tmp_path / "une.svg"), str(tmp_path / "degrade.png"), str(tmp_path / "n.svg"), 1.0,
                      {**r, "motif": "courbes", "ecart": 25.0, "clair": 100.0, "lissage": 0.0}))
    xs = sorted({round(s.start.real) for s in _segments_svg(tmp_path / "n.svg")})
    assert len(xs) == 3 and all(abs(x - attendu) <= 1.5 for x, attendu in zip(xs, (25, 50, 75)))
    resume = remplir((str(tmp_path / "une.svg"), None, str(tmp_path / "v.svg"), 1.0, {**r, "motif": "courbes"}))
    assert resume["avertissements"] and "<path" not in (tmp_path / "v.svg").read_text()


def test_taille_du_dessin_et_remplissage_dans_une_toile(donnees):
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "seuil": {"type": "seuil", "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "potrace": {"type": "potrace", "entrees": {"images": [{"noeud": "seuil", "port": "images"}]}},
        "taille": {"type": "taille_dessin", "reglages": {"taille_valeur": 120}},
        "remplissage": {"type": "remplissage", "reglages": {"espacement_noir": 2},
                        "entrees": {"zones": [{"noeud": "potrace", "port": "traces"}],
                                    "luminosite": [{"noeud": "image", "port": "image"}],
                                    "taille": [{"noeud": "taille", "port": "taille"}]}},
        "gcode": {"type": "gcode", "reglages": {"taille_valeur": 50},
                  "entrees": {"traces": [{"noeud": "remplissage", "port": "traces"}],
                              "taille": [{"noeud": "taille", "port": "taille"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    assert all(e["etat"] == "a_jour" for e in etats.values()), etats
    assert etats["gcode"]["resultat"]["infos"]["facteur_mm"] == 120 / 60  # l'entrée remplace les 50 mm
    prevu = etats["remplissage"]["resultat"]["sorties"]["traces"][0]["meta"]["prepare_pour"]
    assert prevu == {"mm_par_unite": 2, "morceau_mm": 1.05} and not etats["gcode"]["resultat"]["avertissements"]
    # G-code sans la taille : 50 mm au lieu des 120 prévus, les morceaux passent sous le nettoyage
    autre = copy.deepcopy(t)
    del autre["noeuds"]["gcode"]["entrees"]["taille"]
    execution.executer(autre, donnees.dossier_toile(ident), donnees.env)
    gcode = execution.etats(autre, donnees.dossier_toile(ident), donnees.env)["gcode"]["resultat"]
    assert "préparé pour 120 mm de large, et le G-code le trace sur 50 mm" in gcode["avertissements"][0]
    # sans taille branchée, le Remplissage est incomplet et le G-code garde ses réglages
    del t["noeuds"]["remplissage"]["entrees"]["taille"]
    del t["noeuds"]["gcode"]["entrees"]["taille"]
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    assert etats["remplissage"]["etat"] == "incomplet"


def test_lignes_de_pente(tmp_path):
    from moteur.noeuds.remplissage import Remplissage, remplir
    r = {**{x.cle: x.defaut for x in Remplissage.reglages}, "motif": "pente", "espacement_noir": 2.0,
         "espacement_clair": 6.0, "clair": 90.0, "contour": False, "lissage": 0.0, "lissage_direction": 1.0}
    _svg_zones(tmp_path / "carre.svg", 100, 100, [(0, 0, 100, 100)])
    # sombre au centre : les courbes de niveau sont des cercles, les lignes de pente des rayons
    yy, xx = np.mgrid[:100, :100] + 0.5
    rayon = np.hypot(xx - 50, yy - 50)
    Image.fromarray((np.clip(rayon / 75, 0, 1) * 255).astype(np.uint8), "L").save(tmp_path / "creux.png")
    resume = remplir((str(tmp_path / "carre.svg"), str(tmp_path / "creux.png"), str(tmp_path / "p.svg"), 1.0, r))
    assert not resume["avertissements"]
    segments = [s for s in _segments_svg(tmp_path / "p.svg") if s.length() > 0]
    assert len(segments) > 50
    def cos_radial(s):
        milieu, direction = (s.start + s.end) / 2 - complex(50, 50), s.end - s.start
        return abs((milieu.conjugate() * direction).real) / (abs(milieu) * abs(direction) + 1e-9)
    loin = [s for s in segments if abs((s.start + s.end) / 2 - complex(50, 50)) > 8]
    assert np.mean([cos_radial(s) > 0.9 for s in loin]) > 0.9
    assert min(s.length() for s in segments) >= 1.0  # en morceaux d'au moins 1 mm
    # luminosité unie : l'orientation choisie (horizontales), à l'écart de cette luminosité
    Image.new("L", (100, 100), 77).save(tmp_path / "uni.png")  # 30 % : écart de 2 + 4 × 0,3 / 0,9 = 3,3 mm
    remplir((str(tmp_path / "carre.svg"), str(tmp_path / "uni.png"), str(tmp_path / "u.svg"), 1.0,
             {**r, "orientation": 0.0}))
    segments = _segments_svg(tmp_path / "u.svg")
    assert all(abs(s.end.imag - s.start.imag) < 0.05 * s.length() + 1e-9 for s in segments)
    hauteurs = sorted({round(s.start.imag, 1) for s in segments})
    assert 25 <= len(hauteurs) <= 35 and min(np.diff(hauteurs)) > 3.3 / 2
    # sans image : rien, avec un avertissement
    resume = remplir((str(tmp_path / "carre.svg"), None, str(tmp_path / "v.svg"), 1.0, r))
    assert resume["avertissements"] and "<path" not in (tmp_path / "v.svg").read_text()


def _scene(graine, largeur=400, hauteur=300):
    """Formes grises au hasard sur du blanc (une « photo » de test)."""
    from PIL import ImageDraw
    rng = np.random.default_rng(graine)
    image = Image.new("L", (largeur, hauteur), 255)
    dessin = ImageDraw.Draw(image)
    for _ in range(40):
        x, y = rng.integers(0, largeur), rng.integers(0, hauteur)
        l, h = rng.integers(10, 80), rng.integers(10, 80)
        forme = dessin.ellipse if rng.random() < 0.5 else dessin.rectangle
        forme([x, y, x + l, y + h], fill=int(rng.integers(0, 200)))
    return image


def test_recaler(tmp_path, donnees):
    from moteur.noeuds import calques
    reference = _scene(1)
    # « refaite par Venice » : agrandie ×1,25 et posée avec des bords blancs ajoutés (25 px à gauche, 40 en haut)
    agrandie = reference.resize((500, 375), Image.Resampling.LANCZOS)
    image = Image.new("L", (560, 480), 255)
    image.paste(agrandie, (25, 40))
    k, dx, dy, ressemblance = calques.estimer_recalage(image, reference, 0.3)
    assert abs(k - 0.8) < 0.008 and abs(dx + 20) <= 1.5 and abs(dy + 32) <= 1.5 and ressemblance > 0.8
    recalee, cadre = calques.recadrer(image, k, dx, dy, reference.size)
    assert abs(cadre[0] - 25) <= 2 and abs(cadre[1] - 40) <= 2 and abs(cadre[2] - 500) <= 5
    ecart = np.abs(np.asarray(recalee.resize(reference.size), float) - np.asarray(reference, float))
    assert ecart.mean() < 8
    # ce qui dépasse de l'image est blanc
    recalee, _ = calques.recadrer(image.convert("RGB"), 0.8, 30.0, 0.0, reference.size)
    assert recalee.mode == "RGB" and recalee.getpixel((0, 0)) == (255, 255, 255)
    # deux scènes sans rapport : ressemblance faible
    assert calques.estimer_recalage(_scene(2), reference, 0.3)[3] < calques.SEUIL_RESSEMBLANCE

    # dans une toile : la taille d'origine de la référence passe aux images recalées
    tampon = io.BytesIO()
    image.save(tampon, "PNG")
    a_recaler = donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "venice.png"})["id"]
    tampon = io.BytesIO()
    reference.save(tampon, "PNG")
    ref = donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "photo.png"})["id"]
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "photo": {"type": "image", "reglages": {"image": ref}},
        "venice": {"type": "image", "reglages": {"image": a_recaler}},
        "recaler": {"type": "recaler", "entrees": {"images": [{"noeud": "venice", "port": "image"}],
                                                   "reference": [{"noeud": "photo", "port": "image"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    sortie = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["recaler"]["resultat"]
    [calque] = sortie["sorties"]["images"]
    assert (calque["meta"]["largeur_source_px"], calque["meta"]["hauteur_source_px"]) == (400, 300)
    assert not sortie["avertissements"]
    assert abs(Image.open(os.path.join(sortie["dossier"], calque["fichier"])).width - 500) <= 5


def test_rendu_couleur_et_largeur_par_gcode(donnees):
    rendu = registre.type_noeud("rendu")
    styles = next(r for r in rendu.reglages if r.cle == "styles")
    assert styles.valider({"image": {"couleur": "#FF0000"}, "autre": {}}) == {"image": {"couleur": "#ff0000"}}
    for mauvais in ({"image": {"couleur": "rouge"}}, {"image": {"epaisseur": 9}}, {"image": {"gras": True}},
                    {"x/y": {"epaisseur": 1}}, []):
        with pytest.raises(ValueError):
            styles.valider(mauvais)
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "seuil": {"type": "seuil", "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "trace": {"type": "autotrace", "entrees": {"images": [{"noeud": "seuil", "port": "images"}]}},
        "gcode": {"type": "gcode", "entrees": {"traces": [{"noeud": "trace", "port": "traces"}]}},
        "defaut": {"type": "rendu", "entrees": {"gcode": [{"noeud": "gcode", "port": "gcode"}]}},
        "rouge": {"type": "rendu", "reglages": {"styles": {"image": {"couleur": "#ff0000", "epaisseur": 1.5}}},
                  "entrees": {"gcode": [{"noeud": "gcode", "port": "gcode"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    def pixels(noeud):
        r = etats[noeud]["resultat"]
        return r, np.asarray(Image.open(os.path.join(r["dossier"], "compose.png")).convert("RGB")).astype(int)
    _, defaut = pixels("defaut")
    resultat, rouge = pixels("rouge")
    encre_defaut = (defaut.sum(axis=2) < 600).sum()
    rouges = ((rouge[..., 0] > 200) & (rouge[..., 1] < 80) & (rouge[..., 2] < 80)).sum()
    assert encre_defaut and rouges > 2 * encre_defaut  # trait de 1,5 mm au lieu de 0,5
    assert not ((rouge.sum(axis=2) < 150)).any()  # plus de noir
    assert resultat["sorties"]["couches"][0]["meta"]["encre"]["hex"] == "#ff0000"


def test_rendu_dessin_svg(donnees):
    """Le Rendu écrit aussi le dessin en SVG : en mm, au cadrage du PNG, un
    calque Inkscape par G-code dans l'ordre, chacun d'un seul tracé."""
    import xml.etree.ElementTree as ET
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "seuil": {"type": "seuil", "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "trace": {"type": "autotrace", "entrees": {"images": [{"noeud": "seuil", "port": "images"}]}},
        "gcode": {"type": "gcode", "entrees": {"traces": [{"noeud": "trace", "port": "traces"}]}},
        "gcode_b": {"type": "gcode", "reglages": {"taille_valeur": 100.0},
                    "entrees": {"traces": [{"noeud": "trace", "port": "traces"}]}},
        "rendu": {"type": "rendu", "reglages": {"styles": {"image_2": {"couleur": "#ff0000", "epaisseur": 1.5}}},
                  "entrees": {"gcode": [{"noeud": "gcode", "port": "gcode"}, {"noeud": "gcode_b", "port": "gcode"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    resultat = execution.etats(t, donnees.dossier_toile(ident), donnees.env)["rendu"]["resultat"]
    (dessin,) = resultat["sorties"]["dessin"]
    racine = ET.parse(os.path.join(resultat["dossier"], dessin["fichier"])).getroot()
    svg, ink = "{http://www.w3.org/2000/svg}", "{http://www.inkscape.org/namespaces/inkscape}"
    largeur, hauteur = float(racine.get("width")[:-2]), float(racine.get("height")[:-2])
    assert racine.get("width").endswith("mm") and racine.get("viewBox") == f"0 0 {largeur:g} {hauteur:g}"
    compose = Image.open(os.path.join(resultat["dossier"], "compose.png"))
    assert compose.size == (int(largeur * 150 / 25.4), int(hauteur * 150 / 25.4))
    calques = racine.findall(f"{svg}g")
    assert [(g.get(f"{ink}groupmode"), g.get(f"{ink}label")) for g in calques] == [
        ("layer", "image"), ("layer", "image_2")]
    (noir,), (rouge,) = (g.findall(f"{svg}path") for g in calques)
    assert (noir.get("stroke"), noir.get("stroke-width"), noir.get("fill")) == ("#000000", "0.5", "none")
    assert (rouge.get("stroke"), rouge.get("stroke-width")) == ("#ff0000", "1.5")
    # coordonnées dans la page, marge comprise ; le 2e dessin (100 mm de large) est plus petit
    def points(chemin):
        valeurs = [v for v in chemin.get("d").split() if v not in ("M", "L")]
        return np.array(valeurs, dtype=float).reshape(-1, 2)
    p_noir, p_rouge = points(noir), points(rouge)
    assert p_noir[:, 0].min() >= 10 - 0.01 and p_noir[:, 0].max() <= largeur - 10 + 0.01
    assert p_noir[:, 1].min() >= 10 - 0.01 and p_noir[:, 1].max() <= hauteur - 10 + 0.01
    assert abs(np.ptp(p_rouge[:, 0]) - 100) < 2 and np.ptp(p_noir[:, 0]) > 150



def test_repartition_des_coeurs(monkeypatch):
    """Un cœur à chaque nœud prêt, puis le reste à ceux qui savent l'occuper ;
    un nœud respecte les cœurs reçus (processus par calque, fils OpenMP)."""
    import img_process as ip
    from moteur.noeuds.outils import fils_openmp
    from moteur.ordonnanceur import coeurs_utiles, placer, repartir
    assert repartir(4, [4]) == [4]
    assert repartir(4, [1, 1, 1]) == [1, 1, 1]
    assert repartir(4, [4, 1, 1]) == [2, 1, 1]
    assert repartir(4, [2, 4]) == [2, 2]
    assert repartir(2, [1, 1, 1]) == [1, 1, 0]
    assert repartir(0, [3]) == [0]
    # plusieurs machines : la plus rapide d'abord ; à vitesse égale, celle qui a les entrées
    places = placer({"pi": 3, "gros": 2}, {"gros": 2}, [("a", 1, "pi"), ("b", 4, None), ("c", 1, None)])
    assert places == {"a": ("gros", 1), "b": ("gros", 1), "c": ("pi", 1)}
    places = placer({"pi": 3, "pi2": 3}, {}, [("a", 4, "pi2"), ("b", 1, None)])
    assert places == {"a": ("pi2", 3), "b": ("pi", 1)}
    assert placer({"pi": 0}, {}, [("a", 1, None)]) == {}
    types = registre.types()
    assert coeurs_utiles(types["autotrace"], 3, 4) == 3 and coeurs_utiles(types["autotrace"], 9, 4) == 4
    assert coeurs_utiles(types["seuil"], 9, 4) == 1
    assert coeurs_utiles(types["gmic:fx_engrave"], 1, 4) == 4
    assert coeurs_utiles(types["venice_detourer"], 1, 4) == 0
    # sans allocation : tous les cœurs de la machine, G'MIC choisit ses fils
    monkeypatch.delenv(ip.ENV_COEURS, raising=False)
    assert ip._nb_workers(1000) == os.cpu_count() and fils_openmp(1) is None
    monkeypatch.setenv(ip.ENV_COEURS, "3")
    assert ip._nb_workers(10) == 3 and ip._nb_workers(2) == 2
    assert fils_openmp(3) == 1 and fils_openmp(1) == 3


def test_commandes_d_une_machine(monkeypatch):
    """ssh avec les options de la machine (clé dédiée…), `~` développé ici."""
    from moteur.machines import OPTIONS_SSH, Machine
    monkeypatch.setenv("HOME", "/maison")
    m = Machine("pc", ssh="moi@pc", poste="~/poste", options_ssh=["-i", "~/.ssh/cle", "-o", "IdentitiesOnly=yes"])
    assert m.commande("true") == ["ssh", *OPTIONS_SSH, "-i", "/maison/.ssh/cle", "-o", "IdentitiesOnly=yes",
                                  "moi@pc", "true"]
    assert Machine("essai", poste="/tmp/p").commande("true") == ["sh", "-c", "true"]


def test_version_du_code_sans_git(tmp_path):
    """Code déployé sans git (copie d'un commit) : même liste de fichiers et
    même version que depuis le dépôt."""
    import shutil
    import subprocess
    from moteur.machines import version_du_code
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=racine, capture_output=True,
                             check=True).stdout
    copie = tmp_path / "copie"
    copie.mkdir()
    subprocess.run(["tar", "-x", "-C", str(copie)], input=archive, check=True)
    (copie / "moteur" / "__pycache__").mkdir(exist_ok=True)
    (copie / "moteur" / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"cache")
    (copie / ".venv").mkdir()
    (copie / ".venv" / "pyvenv.cfg").write_text("")
    depot = tmp_path / "depot"
    shutil.copytree(copie, depot, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    subprocess.run(["git", "init", "-q"], cwd=depot, check=True)
    subprocess.run(["git", "add", "-A"], cwd=depot, check=True)
    assert version_du_code(copie) == version_du_code(depot)


def _retouche(effet, forme, calque="", taille=None, points=()):
    operation = {"effet": effet, "forme": forme, "calque": calque}
    if taille is not None:
        operation["taille"] = taille
    if forme != "tout":
        operation["points"] = [int(v) for v in points]
    return operation


def test_retouche_a_la_main(tmp_path, donnees):
    from moteur.noeuds.retouche import masque_retouche, retoucher
    reglage = registre.type_noeud("retouche").reglage("operations")
    # validation : formes, bornes, taille obligatoire pour un trait, limite de points
    assert reglage.valider([_retouche("effacer", "tout")]) == [{"effet": "effacer", "forme": "tout", "calque": ""}]
    for mauvais in ([{"effet": "effacer", "forme": "trait", "points": [1, 2]}],    # trait sans taille
                    [_retouche("effacer", "zone", points=[0, 0, 10, 10])],         # zone de 2 points
                    [_retouche("garder", "trait", taille=10, points=[0, 0, 1])],   # points impairs
                    [_retouche("effacer", "trait", taille=10, points=[0, 30000])],  # hors bornes
                    [_retouche("effacer", "trait", "bleu clair", 10, [0, 0])],      # nom de calque
                    [{**_retouche("effacer", "tout"), "couleur": "#000000"}],       # clé inconnue
                    [{**_retouche("effacer", "trait", taille=10), "points": [0.5, 0]}],  # pas un entier
                    [_retouche("effacer", "trait", taille=10, points=[0, 0] * (registre.RETOUCHE_POINTS_MAX + 1))]):
        with pytest.raises(ValueError, match="retouche"):
            reglage.valider(mauvais)

    # masque : un trait horizontal au milieu, épais de 10 % de la largeur ; « tout » puis « garder »
    trait = _retouche("effacer", "trait", taille=1000, points=[2000, 5000, 8000, 5000])
    masque = np.asarray(masque_retouche([trait], "", (100, 50)))
    assert masque[25, 50] == 0 and masque[25, 17] == 0 and masque[25, 10] == 255 and masque[10, 50] == 255
    ne_garder_que = [_retouche("effacer", "tout"), _retouche("garder", "zone", points=[0, 0, 5000, 0, 5000, 10000, 0, 10000])]
    masque = np.asarray(masque_retouche(ne_garder_que, "", (100, 50)))
    assert masque[25, 20] == 255 and masque[25, 80] == 0
    # une retouche d'un autre calque ne compte pas
    assert np.asarray(masque_retouche([{**trait, "calque": "bleu"}], "rouge", (100, 50))).min() == 255

    # effacé : blanc (gris, couleur, 16 bits) ou transparent (image transparente) ; bords adoucis
    Image.new("L", (100, 50), 40).save(tmp_path / "gris.png")
    image, efface = retoucher(tmp_path / "gris.png", [trait], "", 0)
    pixels = np.asarray(image)
    assert image.mode == "L" and pixels[25, 50] == 255 and pixels[10, 50] == 40 and 0.12 < efface < 0.16
    Image.new("RGB", (100, 50), (10, 20, 30)).save(tmp_path / "rgb.png")
    pixels = np.asarray(retoucher(tmp_path / "rgb.png", [trait], "", 0)[0])
    assert pixels[25, 50].tolist() == [255, 255, 255] and pixels[10, 50].tolist() == [10, 20, 30]
    Image.fromarray(np.full((50, 100), 1000, np.uint16)).save(tmp_path / "16.png")
    image = retoucher(tmp_path / "16.png", [trait], "", 0)[0]
    assert image.mode.startswith("I") and np.asarray(image)[25, 50] == 65535 and np.asarray(image)[10, 50] == 1000
    Image.new("RGBA", (100, 50), (10, 20, 30, 200)).save(tmp_path / "rgba.png")
    image = retoucher(tmp_path / "rgba.png", [trait], "", 0)[0]
    assert image.mode == "RGBA" and np.asarray(image)[25, 50, 3] == 0 and np.asarray(image)[10, 50, 3] == 200
    doux = np.asarray(retoucher(tmp_path / "gris.png", [trait], "", 3)[0])
    assert 40 < doux[25 - 6, 50] < 255  # un dégradé au bord du trait

    # dans une toile : toutes les couches, ou une seule ; sans retouche, le fichier reçu tel quel
    t = toile.nouvelle_toile("essai")
    t["noeuds"] = {
        "image": {"type": "image", "reglages": {"image": _image(donnees)}},
        "niveaux": {"type": "niveaux", "reglages": {"nombre": 2},
                    "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        "retouche": {"type": "retouche", "reglages": {"operations": [
            _retouche("effacer", "zone", points=[0, 0, 5000, 0, 5000, 10000, 0, 10000]),
            _retouche("effacer", "tout", "image_50"), _retouche("garder", "tout", "absent")]},
            "entrees": {"images": [{"noeud": "niveaux", "port": "niveaux"}]}},
    }
    t = toile.valider(t)[0]
    ident = donnees.creer(t)
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    sortie = etats["retouche"]["resultat"]
    assert [(c["nom"], c["meta"]["niveau"]) for c in sortie["sorties"]["images"]] == [("image_0", 0), ("image_50", 50)]
    assert any("absent" in a for a in sortie["avertissements"])
    zero, cinquante = (np.asarray(Image.open(os.path.join(sortie["dossier"], c["fichier"])).convert("L"))
                       for c in sortie["sorties"]["images"])
    assert (zero[:, :30] == 255).all() and zero[:, 30:].min() < 255 and (cinquante == 255).all()
    # sans retouche : lien vers le fichier reçu
    t["noeuds"]["retouche"]["reglages"]["operations"] = []
    execution.executer(t, donnees.dossier_toile(ident), donnees.env)
    etats = execution.etats(t, donnees.dossier_toile(ident), donnees.env)
    recu, rendu = etats["niveaux"]["resultat"], etats["retouche"]["resultat"]
    assert all(os.path.samefile(os.path.join(recu["dossier"], a["fichier"]), os.path.join(rendu["dossier"], b["fichier"]))
               for a, b in zip(recu["sorties"]["niveaux"], rendu["sorties"]["images"]))
