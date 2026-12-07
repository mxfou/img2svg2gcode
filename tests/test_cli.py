"""Tests de la CLI : priorité drapeau > fichier de config > valeurs par défaut."""

import json
import os

import numpy as np
from PIL import Image

import cli


def _config(argv, tmp_path, contenu=None):
    if contenu is not None:
        chemin = tmp_path / "config.json"
        chemin.write_text(json.dumps(contenu))
        argv = argv + ["-c", str(chemin)]
    args = cli.construire_parser().parse_args(argv)
    return cli.appliquer_overrides(cli.charger_config(args.config, cli.mode_de(args)), args)


def test_priorite_options_previsualisation(tmp_path):
    base = ["previsualiser", "-s", str(tmp_path)]
    assert _config(base, tmp_path)["previsualiser_dpi"] == 150
    assert _config(base, tmp_path, {"previsualiser_dpi": 50})["previsualiser_dpi"] == 50
    assert _config(base + ["--dpi", "100"], tmp_path, {"previsualiser_dpi": 50})["previsualiser_dpi"] == 100


def test_drapeau_booleen_absent_ne_masque_pas_la_config(tmp_path):
    config = _config(["tout", "-e", "x.png", "-s", str(tmp_path)], tmp_path,
                     {"gcode_inverser_y": True, "previsualiser_afficher_deplacements": True})
    assert config["gcode_inverser_y"] is True
    assert config["previsualiser_afficher_deplacements"] is True
    config = _config(["tout", "-e", "x.png", "-s", str(tmp_path), "--afficher-deplacements"], tmp_path)
    assert config["previsualiser_afficher_deplacements"] is True


def test_mode_couleurs_defauts_et_palette(tmp_path):
    base = ["separer", "-m", "couleurs", "-e", "x.png", "-s", str(tmp_path)]
    config = _config(base, tmp_path)
    assert config["couleurs_palette"] == [] and config["redimensionner_taille_nettoyage"] == 1.0
    config = _config(base + ["--couleurs-palette", "#1E1814, #0279c4"], tmp_path)
    assert config["couleurs_palette"] == ["#1e1814", "#0279c4"]
    # la liste par défaut n'est jamais partagée entre deux configurations
    config["couleurs_palette"].append("#ffffff")
    assert cli.DEFAUTS_COULEURS["couleurs_palette"] == []


def test_palette_invalide_et_etape_absente_du_mode(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        cli.construire_parser().parse_args(["separer", "-m", "couleurs", "-e", "x", "-s", "y",
                                            "--couleurs-palette", "#12345"])
    with pytest.raises(SystemExit):  # pas de tramage en mode CMJN
        cli.config_etape(cli.construire_parser().parse_args(["tramer", "-s", str(tmp_path)]), "tramer")
    assert cli.dossiers_etape("couleurs", "vectoriser") == ("4-dither", "5-vector")
    assert cli.dossiers_etape("couleurs", "normaliser") == ("1-couleurs", "2-normalize")
    assert cli.dossiers_etape("cmjn", "normaliser") == (None, "1-cmyk")


def test_normaliser_sans_entree_en_mode_couleurs(tmp_path):
    """La normalisation du mode couleurs lit les cartes de la séparation :
    pas d'image d'entrée ; en CMJN, elle reste obligatoire."""
    import pytest
    ip = cli.img_process
    img = np.full((40, 60, 3), 255, dtype=np.uint8)
    img[:, :30] = (200, 30, 30)
    Image.fromarray(img).save(tmp_path / "entree.png")
    ip.separer_couleurs(str(tmp_path / "entree.png"), str(tmp_path), 5, 0, ["#ff0000"])
    args = cli.construire_parser().parse_args(["normaliser", "-m", "couleurs", "-s", str(tmp_path)])
    args.func(args)
    assert os.listdir(tmp_path / "2-normalize") == ["couleur1_ff0000.png"]
    args = cli.construire_parser().parse_args(["normaliser", "-s", str(tmp_path)])
    with pytest.raises(SystemExit):
        args.func(args)
