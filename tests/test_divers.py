"""Tests transverses : chemins G'MIC, prévisualisation, import de la GUI."""

import json
import os
import runpy

import numpy as np
import pytest
from PIL import Image

import img_process as ip

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_gmic_chemins_speciaux(tmp_path):
    """Étape 2 dans un dossier dont le nom contient espace, virgule, $ et accolades."""
    dossier = tmp_path / "sortie avec espace, virgule $HOME {1} é"
    (dossier / "1-cmyk").mkdir(parents=True)
    Image.fromarray(np.full((8, 8), 100, dtype=np.uint8)).save(dossier / "1-cmyk" / "image_000000.png")
    ip.decouper(str(dossier), 2)
    assert sorted(os.listdir(dossier / "2-cut")) == ["image_cyan_0.png", "image_cyan_50.png"]


def _gcode(chemin, lignes):
    chemin.write_text("\n".join(["G92 X0 Y0 Z0", "G21", "G90"] + lignes + ["G0 Z5", "G0 X0 Y0"]) + "\n")


def test_previsualisation_y_inverse(tmp_path):
    """Un G-code en Y inversé donne exactement le même aperçu que l'original."""
    def trace(ys):  # même dessin, seules les ordonnées changent
        return ["G0 Z3", f"G0 X0 Y{ys[0]}", "G0 Z-2", f"G1 X40 Y{ys[1]}", f"G1 X40 Y{ys[2]}",
                "G0 Z3", f"G0 X5 Y{ys[3]}", "G0 Z-2", f"G1 X10 Y{ys[4]}"]
    normal = trace([0, 0, 20, 5, 30])
    inverse = trace([30 - y for y in [0, 0, 20, 5, 30]])  # hauteur 30 mm
    for nom, lignes, entete in [("normal", normal, []), ("inverse", inverse, [ip.MARQUEUR_Y_INVERSE])]:
        (tmp_path / nom / "7-gcode").mkdir(parents=True)
        _gcode(tmp_path / nom / "7-gcode" / "black.gcode", entete + lignes)
        ip.previsualiser_gcode(str(tmp_path / nom), dpi=50)
    for fichier in ["black.png", "compose.png"]:
        a = np.array(Image.open(tmp_path / "normal" / "8-preview" / fichier))
        b = np.array(Image.open(tmp_path / "inverse" / "8-preview" / fichier))
        assert a.shape == b.shape and (a == b).all()
        assert (a < 255).any()  # quelque chose a bien été dessiné


def test_epaisseur_trait_mm(tmp_path):
    (tmp_path / "7-gcode").mkdir()
    _gcode(tmp_path / "7-gcode" / "black.gcode", ["G0 Z3", "G0 X0 Y10", "G0 Z-2", "G1 X50 Y10"])
    largeurs = {}
    for mm in (0.5, 2.0):
        ip.previsualiser_gcode(str(tmp_path), dpi=254, epaisseur_trait_mm=mm)  # 10 px/mm
        img = np.array(Image.open(tmp_path / "8-preview" / "black.png").convert("L"))
        largeurs[mm] = int((img[:, img.shape[1] // 2] < 128).sum())
    assert largeurs == {0.5: 5, 2.0: 20}


def test_import_gui_sans_fenetre():
    """Réimporter main.py (ce que font les processus en spawn/forkserver)
    ne doit pas construire l'interface."""
    ns = runpy.run_path(os.path.join(RACINE, "main.py"), run_name="__mp_main__")
    assert ns["app"] is None


def test_relancer_une_etape_ne_laisse_pas_d_anciens_fichiers(tmp_path):
    """Découper en 5 puis en 3 couches : seules les 3 nouvelles restent."""
    (tmp_path / "1-cmyk").mkdir()
    Image.fromarray(np.full((8, 8), 100, dtype=np.uint8)).save(tmp_path / "1-cmyk" / "image_000000.png")
    ip.decouper(str(tmp_path), 5)
    assert len(os.listdir(tmp_path / "2-cut")) == 5
    ip.decouper(str(tmp_path), 3)
    assert sorted(os.listdir(tmp_path / "2-cut")) == ["image_cyan_0.png", "image_cyan_34.png", "image_cyan_68.png"]


def test_separation_palette_imposee(tmp_path):
    """Deux aplats rouge et bleu sur fond blanc, palette imposée : un fichier
    par couleur, nommé d'après elle, et le papier n'est pas tracé."""
    img = np.full((40, 60, 3), 255, dtype=np.uint8)
    img[:, :20] = (200, 30, 30)
    img[:, 20:40] = (30, 30, 200)
    Image.fromarray(img).save(tmp_path / "entree.png")
    ip.separer_couleurs(str(tmp_path / "entree.png"), str(tmp_path), 5, 0, ["#ff0000", "#0000ff", "#00ff00"])
    dossier = tmp_path / "1-couleurs"
    # le vert n'a aucun pixel : pas de fichier
    assert sorted(os.listdir(dossier)) == ["aplats.png", "couleur1_ff0000.png", "couleur2_0000ff.png",
                                           "luminosite.png", "palette.json"]
    rouge = np.array(Image.open(dossier / "couleur1_ff0000.png"))
    assert (rouge[:, :20] < 255).all() and (rouge[:, 20:] == 255).all()
    palette = json.load(open(dossier / "palette.json"))
    assert [round(c["part"], 2) for c in palette["couleurs"]] == [0.33, 0.33, 0.0]
    assert round(palette["papier"], 2) == 0.33 and palette["automatique"] is False
    assert ip.rgb_de_nom("couleur2_0000ff.gcode") == (0, 0, 255) and ip.rgb_de_nom("black.gcode") is None


def test_previsualisation_couleurs_lues_dans_le_nom(tmp_path):
    (tmp_path / "7-gcode").mkdir()
    _gcode(tmp_path / "7-gcode" / "couleur1_ff0000.gcode", ["G0 Z3", "G0 X0 Y10", "G0 Z-2", "G1 X50 Y10"])
    ip.previsualiser_gcode(str(tmp_path), dpi=50, dossier_entree="7-gcode", dossier_sortie="8-preview")
    img = np.array(Image.open(tmp_path / "8-preview" / "compose.png").convert("RGB"))
    assert ((img == (255, 0, 0)).all(axis=2)).any()


def test_agrandissement_avant_separation(tmp_path, monkeypatch):
    """×2 : cartes de densité deux fois plus grandes, agrandissement et
    largeur d'origine notés dans palette.json ; plafonné en pixels."""
    img = np.full((40, 60, 3), 255, dtype=np.uint8)
    img[:, :30] = (200, 30, 30)
    Image.fromarray(img).save(tmp_path / "entree.png")
    ip.separer_couleurs(str(tmp_path / "entree.png"), str(tmp_path), 5, 1, ["#ff0000"], agrandissement=2)
    dossier = tmp_path / "1-couleurs"
    assert Image.open(dossier / "couleur1_ff0000.png").size == (120, 80)
    palette = json.load(open(dossier / "palette.json"))
    assert (palette["agrandissement"], palette["largeur_origine"], palette["hauteur_origine"]) == (2, 60, 40)
    # 60×40 = 2400 px : au plus 9600 px, l'agrandissement ×3 est ramené à ×2
    monkeypatch.setattr(ip, "PIXELS_MAX_AGRANDISSEMENT", 9600)
    ip.separer_couleurs(str(tmp_path / "entree.png"), str(tmp_path), 5, 0, ["#ff0000"], agrandissement=3)
    assert Image.open(dossier / "couleur1_ff0000.png").size == (120, 80)
    assert json.load(open(dossier / "palette.json"))["agrandissement"] == 2


def test_redimensionner_compense_l_agrandissement(tmp_path):
    """Tracé d'une image agrandie ×2 : le facteur (mm par pixel d'origine) est
    divisé par 2, le dessin garde sa taille."""
    (tmp_path / "5-vector").mkdir()
    (tmp_path / "5-vector" / "couleur1_ff0000.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
        '<path style="stroke:#000000; fill:none;" d="M0 10L100 10"/></svg>')
    for reference, fin in [(100, 50.0), (None, 100.0)]:
        ip.redimensionner(str(tmp_path), 1.0, 0, 0.5, "5-vector", "6-resize",
                          un_svg_par_couleur=True, largeur_reference=reference)
        segments, _ = ip._lire_segments_svg(str(tmp_path / "6-resize" / "couleur1_ff0000.svg"))
        assert max(max(x0, x1) for x0, _, x1, _ in segments) == fin


def test_normalisation_des_cartes_de_couleur(tmp_path, capsys):
    """Dégradé de rouge sur fond blanc : la normalisation locale change la
    carte dans la zone de la couleur, laisse le papier blanc, et ne fait rien
    avec une amplitude de 0. Le rayon suit l'agrandissement. Sans la
    luminosité (séparation d'une version précédente) : erreur explicite."""
    img = np.full((60, 90, 3), 255, dtype=np.uint8)
    img[:, :60, 0] = 200
    img[:, :60, 1] = img[:, :60, 2] = np.linspace(0, 60, 60, dtype=np.uint8)
    Image.fromarray(img).save(tmp_path / "entree.png")
    ip.separer_couleurs(str(tmp_path / "entree.png"), str(tmp_path), 5, 0, ["#c80000"])
    carte = np.array(Image.open(tmp_path / "1-couleurs" / "couleur1_c80000.png"), dtype=float)
    hors_zone = carte == 255
    assert hors_zone[:, 70:].all() and not hors_zone[:, :50].any()

    ip.normaliser_couleurs(str(tmp_path), 0, 11, 8.68)
    assert os.listdir(tmp_path / "2-normalize") == ["couleur1_c80000.png"]
    assert (np.array(Image.open(tmp_path / "2-normalize" / "couleur1_c80000.png")) == carte).all()

    ip.normaliser_couleurs(str(tmp_path), 10, 11, 8.68, agrandissement=2)
    normalisee = np.array(Image.open(tmp_path / "2-normalize" / "couleur1_c80000.png"), dtype=float)
    assert np.abs(normalisee - carte)[~hors_zone].mean() > 5
    assert (normalisee[hors_zone] == 255).all()  # le papier reste blanc
    assert "rayon 11 → 22 px" in capsys.readouterr().out
    palette = json.load(open(tmp_path / "1-couleurs" / "palette.json"))
    assert 40 < palette["couleurs"][0]["reference"] < 50  # L du rouge #c80000 : 42

    os.remove(tmp_path / "1-couleurs" / "luminosite.png")
    with pytest.raises(FileNotFoundError):
        ip.normaliser_couleurs(str(tmp_path), 4.32, 11, 8.68)


def test_normalisation_locale_sur_la_luminance():
    """Le numéro de canaux de `fx_normalize_local` désigne la luminance dans la
    bibliothèque de la version installée de G'MIC (la numérotation change
    d'une version à l'autre : avec le mauvais numéro, la normalisation ne
    touche que la chrominance d'une image grise, c'est-à-dire presque rien)."""
    import gmic
    images = gmic.ImageList()
    gmic.Gmic().run(f'input 4,4,1,1,100 ac "add 50",{ip.NORMALISATION_CANAUX}', images, gmic.StringList())
    assert images[0].to_numpy().mean() > 140
