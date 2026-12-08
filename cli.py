#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interface en ligne de commande pour le pipeline bitmap2vector2gcode.

Exemples d'utilisation :

    # Pipeline complet avec valeurs par défaut
    ./cli.py tout --entree photo.jpg --sortie ./resultat

    # Pipeline complet avec dimension finale imposée
    ./cli.py tout --entree photo.jpg --sortie ./resultat --largeur-mm 200

    # Réexécuter uniquement une étape (utile pour itérer)
    ./cli.py graver --sortie ./resultat --rayon 0.6

    # Charger les paramètres depuis un fichier de config
    ./cli.py tout --entree photo.jpg --sortie ./resultat --config params.json

    # Générer un fichier de configuration par défaut
    ./cli.py config-defaut --sortie params.json

    # Mode couleurs : séparation en une palette de stylos au lieu de CMJN
    ./cli.py tout --mode couleurs --entree photo.jpg --sortie ./resultat --largeur-mm 200
    ./cli.py separer --mode couleurs -e photo.jpg -s ./resultat --couleurs-palette "#1e1814,#0279c4"
"""

import argparse
import json
import os
import re
import sys

try:
    from . import img_process  # contexte package (pdoc)
except ImportError:
    import img_process         # exécution directe (uv run)


# -----------------------------------------------------------------------------
# Valeurs par défaut (alignées avec main.py)
# -----------------------------------------------------------------------------
DEFAUTS = {
    "norm_amplitude": 4.32,
    "norm_rayon": 11,
    "norm_lissage": 8.68,
    "decouper_nombre": 5,
    "graver_rayon": 0.48,
    "redimensionner_facteur_echelle": 1.0,
    "redimensionner_taille_nettoyage": 5.0,
    "redimensionner_taille_approximation": 0.5,
    "gcode_hauteur_deplacement": 2.0,
    "gcode_hauteur_ecriture": -2.0,
    "gcode_inverser_y": False,
    "previsualiser_dpi": 150,
    "previsualiser_marge_mm": 10.0,
    "previsualiser_epaisseur_trait_mm": 0.5,
    "previsualiser_afficher_deplacements": False,
}

# Mode couleurs : séparation en aplats d'une palette de stylos, puis
# normalisation locale, gravure, tramage et vectorisation de chaque couleur,
# sans découpage.
DEFAUTS_COULEURS = {
    "couleurs_nombre": 5,
    "couleurs_lissage": 2.0,
    "couleurs_palette": [],          # vide : palette trouvée par k-means
    "couleurs_agrandissement": 1.0,  # agrandissement (Lanczos) avant séparation
    # mêmes réglages que la normalisation du mode CMJN ; amplitude 0 : sans effet
    "norm_amplitude": 4.32,
    "norm_rayon": 11,
    "norm_lissage": 8.68,
    "graver_rayon": 0.48,
    "graver_densite": 50.0,
    "graver_coherence": 18.0,
    "graver_seuil": 40.0,
    "graver_aire_min": 5,
    "tramer_luminosite": -7.8,
    "tramer_contraste": 100.0,
    "tramer_gamma": -9.4,
    "redimensionner_facteur_echelle": 1.0,
    # 1 mm et non 5 : AutoTrace découpe ses traits en morceaux d'environ
    # 2 mm et le nettoyage porte sur chaque morceau ; à 5 mm, ~90 % du
    # dessin disparaissait.
    "redimensionner_taille_nettoyage": 1.0,
    "redimensionner_taille_approximation": 0.5,
    "gcode_hauteur_deplacement": 2.0,
    "gcode_hauteur_ecriture": -2.0,
    "gcode_inverser_y": False,
    "previsualiser_dpi": 150,
    "previsualiser_marge_mm": 10.0,
    "previsualiser_epaisseur_trait_mm": 0.5,
    "previsualiser_afficher_deplacements": False,
}

MODES = {
    "cmjn": "CMJN (4 encres)",
    "couleurs": "couleurs (palette de stylos)",
}
DEFAUTS_PAR_MODE = {"cmjn": DEFAUTS, "couleurs": DEFAUTS_COULEURS}

# Étapes de chaque mode, dans l'ordre : (sous-commande, dossier produit, libellé).
# Chaque étape lit le dossier de l'étape précédente.
PIPELINES = {
    "cmjn": [
        ("normaliser", "1-cmyk", "séparation CMJN + normalisation"),
        ("decouper", "2-cut", "découpage par intensité"),
        ("graver", "3-engrave", "gravure"),
        ("deformer", "4-deform", "déformation + tramage"),
        ("vectoriser", "5-vector", "vectorisation"),
        ("redimensionner", "6-resize", "redimensionnement + optimisation"),
        ("gcode", "7-gcode", "génération du G-code"),
        ("previsualiser", "8-preview", "prévisualisation"),
    ],
    "couleurs": [
        ("separer", "1-couleurs", "séparation en couleurs"),
        ("normaliser", "2-normalize", "normalisation locale"),
        ("graver", "3-engrave", "gravure"),
        ("tramer", "4-dither", "tramage"),
        ("vectoriser", "5-vector", "vectorisation"),
        ("redimensionner", "6-resize", "redimensionnement + optimisation"),
        ("gcode", "7-gcode", "génération du G-code"),
        ("previsualiser", "8-preview", "prévisualisation"),
    ],
}


def dossiers_etape(mode, commande):
    """(dossier lu, dossier écrit) par une étape d'un mode ; le dossier lu
    est None pour la première étape, qui lit l'image d'entrée."""
    etapes = PIPELINES[mode]
    for i, (nom, dossier, _) in enumerate(etapes):
        if nom == commande:
            return (etapes[i - 1][1] if i else None), dossier
    print(f"⚠️  l'étape « {commande} » n'existe pas en mode {mode} "
          f"(étapes : {', '.join(e[0] for e in etapes)})", file=sys.stderr)
    sys.exit(1)


# -----------------------------------------------------------------------------
# Utilitaires
# -----------------------------------------------------------------------------
def charger_config(chemin, mode="cmjn"):
    """
    Charge un fichier JSON de configuration et fusionne avec les défauts.

    Crée d'abord un dictionnaire de configuration à partir des valeurs
    par défaut du mode (`DEFAUTS` ou `DEFAUTS_COULEURS`), puis le complète/écrase avec celles trouvées
    dans le fichier JSON pointé par `chemin`. Cela permet à l'utilisateur
    de ne fournir qu'un sous-ensemble de paramètres dans son fichier de
    configuration : tous les autres conserveront leur valeur par défaut.

    Si `chemin` vaut `None`, retourne simplement une copie des défauts du mode.
    Si `chemin` désigne un fichier inexistant, affiche une erreur sur
    stderr et termine le programme avec le code 1.

    Paramètres
    ----------
    chemin : str ou None
        Chemin vers le fichier JSON de configuration, ou `None` pour
        utiliser uniquement les valeurs par défaut.
    mode : str
        "cmjn" ou "couleurs" : choisit les valeurs par défaut.

    Retour
    ------
    dict
        Dictionnaire de configuration complet, prêt à être passé aux
        étapes du pipeline.
    """
    config = {cle: list(v) if isinstance(v, list) else v
              for cle, v in DEFAUTS_PAR_MODE[mode].items()}
    if chemin:
        if not os.path.isfile(chemin):
            print(f"⚠️  fichier de config introuvable : {chemin}", file=sys.stderr)
            sys.exit(1)
        with open(chemin, "r", encoding="utf-8") as f:
            user_config = json.load(f)
        config.update(user_config)
    return config


def appliquer_overrides(config, args):
    """
    Remplace les valeurs de `config` par celles passées en ligne de commande.

    Implémente la priorité décroissante des sources de configuration :
    arguments CLI > fichier JSON > valeurs par défaut. Pour chaque argument
    présent dans le mapping interne et défini dans `args` (différent de
    `None`), la clé correspondante de `config` est mise à jour.

    Le mapping fait correspondre le nom *court* de l'argument CLI
    (par exemple `facteur_echelle`) au nom *long* utilisé dans la config
    (par exemple `redimensionner_facteur_echelle`).

    Paramètres
    ----------
    config : dict
        Configuration de départ (typiquement issue de `charger_config()`).
    args : argparse.Namespace
        Objet retourné par `argparse.ArgumentParser.parse_args()`.

    Retour
    ------
    dict
        Configuration mise à jour avec les valeurs CLI surchargeantes.
    """
    mapping = {
        "norm_amplitude": "norm_amplitude",
        "norm_rayon": "norm_rayon",
        "norm_lissage": "norm_lissage",
        "decouper_nombre": "decouper_nombre",
        "graver_rayon": "graver_rayon",
        "couleurs_nombre": "couleurs_nombre",
        "couleurs_lissage": "couleurs_lissage",
        "couleurs_palette": "couleurs_palette",
        "couleurs_agrandissement": "couleurs_agrandissement",
        "graver_densite": "graver_densite",
        "graver_coherence": "graver_coherence",
        "graver_seuil": "graver_seuil",
        "graver_aire_min": "graver_aire_min",
        "tramer_luminosite": "tramer_luminosite",
        "tramer_contraste": "tramer_contraste",
        "tramer_gamma": "tramer_gamma",
        "facteur_echelle": "redimensionner_facteur_echelle",
        "taille_nettoyage": "redimensionner_taille_nettoyage",
        "taille_approximation": "redimensionner_taille_approximation",
        "hauteur_deplacement": "gcode_hauteur_deplacement",
        "hauteur_ecriture": "gcode_hauteur_ecriture",
        "inverser_y": "gcode_inverser_y",
        "dpi": "previsualiser_dpi",
        "marge_mm": "previsualiser_marge_mm",
        "epaisseur_trait_mm": "previsualiser_epaisseur_trait_mm",
        "afficher_deplacements": "previsualiser_afficher_deplacements",
    }
    for arg_name, config_key in mapping.items():
        valeur = getattr(args, arg_name, None)
        if valeur is not None:
            config[config_key] = valeur
    return config


def calculer_facteur_echelle(args, config, fichier_entree):
    """
    Détermine le facteur d'échelle à utiliser pour l'étape de redimensionnement.

    Trois sources possibles, par ordre de priorité :
    1. Si `--largeur-mm` est fourni : facteur = largeur_mm / largeur_pixel
       de l'image source.
    2. Sinon, si `--hauteur-mm` est fourni : facteur = hauteur_mm /
       hauteur_pixel de l'image source.
    3. Sinon : valeur stockée dans `config["redimensionner_facteur_echelle"]`.

    Lorsque `--largeur-mm` ou `--hauteur-mm` est utilisé, un fichier d'entrée
    valide doit être fourni pour pouvoir lire les dimensions en pixels de
    l'image source ; sinon le programme s'arrête avec une erreur.

    Paramètres
    ----------
    args : argparse.Namespace
        Arguments de la ligne de commande.
    config : dict
        Configuration courante (utilisée si aucune dimension explicite).
    fichier_entree : str ou None
        Chemin vers l'image source, requis seulement si `--largeur-mm` ou
        `--hauteur-mm` est utilisé.

    Retour
    ------
    float
        Le facteur d'échelle à appliquer.
    """
    largeur_mm = getattr(args, "largeur_mm", None)
    hauteur_mm = getattr(args, "hauteur_mm", None)

    if largeur_mm is None and hauteur_mm is None:
        return config["redimensionner_facteur_echelle"]

    if not fichier_entree or not os.path.isfile(fichier_entree):
        print("⚠️  pour utiliser --largeur-mm ou --hauteur-mm, il faut "
              "fournir un --entree existant", file=sys.stderr)
        sys.exit(1)

    largeur_pix, hauteur_pix = img_process.retourne_taille_image(fichier_entree)
    if largeur_mm is not None:
        return largeur_mm / largeur_pix
    return hauteur_mm / hauteur_pix


def verifier_dossier_sortie(dossier, creer=True):
    """
    Vérifie que le dossier de sortie existe et le crée si demandé.

    Si le dossier n'existe pas :
    - avec `creer=True` (par défaut) : il est créé récursivement et un
      message d'information est affiché ;
    - avec `creer=False` : le programme s'arrête avec une erreur.

    Paramètres
    ----------
    dossier : str
        Chemin du dossier à vérifier.
    creer : bool
        Si True, crée le dossier manquant ; sinon échoue.
    """
    if not os.path.isdir(dossier):
        if creer:
            os.makedirs(dossier, exist_ok=True)
            print(f"📁 dossier de sortie créé : {dossier}")
        else:
            print(f"⚠️  dossier de sortie introuvable : {dossier}", file=sys.stderr)
            sys.exit(1)


def mode_de(args):
    """Mode demandé en ligne de commande ("cmjn" par défaut)."""
    return getattr(args, "mode", None) or "cmjn"


def config_etape(args, commande):
    """Configuration d'une sous-commande d'étape : vérifie que l'étape existe
    dans le mode demandé, puis charge config + surcharges CLI."""
    mode = mode_de(args)
    dossiers_etape(mode, commande)
    return appliquer_overrides(charger_config(args.config, mode), args)


# -----------------------------------------------------------------------------
# Étapes individuelles
# -----------------------------------------------------------------------------
def etape_normaliser(args, config):
    """
    Lance l'étape de normalisation locale.

    En mode CMJN (étape 1) : séparation CMJN + négatif + normalisation de
    l'image d'entrée, par `img_process.cmyk_negatif_normalisation()`.
    En mode couleurs (étape 2) : normalisation des cartes de densité de la
    séparation, par `img_process.normaliser_couleurs()`, avec l'agrandissement
    lu dans `palette.json`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie` (dossier) ; en mode CMJN aussi
        `args.entree` (image source).
    config : dict
        Configuration contenant les clés `norm_amplitude`, `norm_rayon`,
        `norm_lissage`.
    """
    mode = mode_de(args)
    if mode == "couleurs":
        entree, sortie = dossiers_etape(mode, "normaliser")
        try:
            img_process.normaliser_couleurs(
                args.sortie, config["norm_amplitude"], config["norm_rayon"], config["norm_lissage"],
                agrandissement=infos_separation(args.sortie).get("agrandissement", 1),
                dossier_entree=entree, dossier_sortie=sortie)
        except FileNotFoundError as erreur:
            print(f"⚠️  {erreur}", file=sys.stderr)
            sys.exit(1)
        return
    verifier_dossier_sortie(args.sortie)
    img_process.cmyk_negatif_normalisation(
        args.entree, args.sortie,
        config["norm_amplitude"],
        config["norm_rayon"],
        config["norm_lissage"],
    )


def etape_separer(args, config):
    """
    Lance l'étape 1 du mode couleurs : séparation en aplats d'une palette.

    Appelle `img_process.separer_couleurs()` avec la palette imposée de
    `config["couleurs_palette"]`, ou une palette de `couleurs_nombre`
    couleurs trouvée par k-means si elle est vide.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.entree` (image source) et `args.sortie` (dossier).
    config : dict
        Doit contenir `couleurs_nombre`, `couleurs_lissage`, `couleurs_palette`
        et `couleurs_agrandissement`.
    """
    verifier_dossier_sortie(args.sortie)
    img_process.separer_couleurs(
        args.entree, args.sortie,
        config["couleurs_nombre"], config["couleurs_lissage"], config["couleurs_palette"],
        dossier_sortie=dossiers_etape("couleurs", "separer")[1],
        agrandissement=config["couleurs_agrandissement"],
    )


def etape_decouper(args, config):
    """
    Lance l'étape 2 du pipeline : découpage par intensité.

    Wrapper minimal autour de `img_process.decouper()`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Doit contenir la clé `decouper_nombre`.
    """
    img_process.decouper(args.sortie, config["decouper_nombre"])


def etape_graver(args, config):
    """
    Lance l'étape 3 du pipeline : filtre "gravure".

    Wrapper minimal autour de `img_process.graver()`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Doit contenir la clé `graver_rayon` ; en mode couleurs aussi
        `graver_densite`, `graver_coherence`, `graver_seuil`, `graver_aire_min`.
    """
    mode = mode_de(args)
    if mode == "couleurs":
        entree, sortie = dossiers_etape(mode, "graver")
        img_process.graver(
            args.sortie, config["graver_rayon"], config["graver_densite"],
            config["graver_coherence"], config["graver_seuil"], config["graver_aire_min"],
            dossier_entree=entree, dossier_sortie=sortie, motif=img_process.MOTIF_NOM_COULEUR)
    else:
        img_process.graver(args.sortie, config["graver_rayon"])


def etape_deformer(args, config):
    """
    Lance l'étape 4 du pipeline : déformation + dithering.

    Wrapper minimal autour de `img_process.deformer()`. Cette étape
    n'expose aucun paramètre configurable.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Non utilisé (présent pour homogénéité de signature).
    """
    img_process.deformer(args.sortie)


def etape_tramer(args, config):
    """
    Lance l'étape 3 du mode couleurs : tramage noir et blanc (`fx_ditheredbw`).

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Doit contenir `tramer_luminosite`, `tramer_contraste`, `tramer_gamma`.
    """
    entree, sortie = dossiers_etape("couleurs", "tramer")
    img_process.tramer(args.sortie, config["tramer_luminosite"], config["tramer_contraste"],
                       config["tramer_gamma"], dossier_entree=entree, dossier_sortie=sortie)


def etape_vectoriser(args, config):
    """
    Lance l'étape 5 du pipeline : vectorisation par autotrace.

    Wrapper minimal autour de `img_process.vectoriser()`. Cette étape
    n'expose aucun paramètre configurable.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Non utilisé (présent pour homogénéité de signature).
    """
    img_process.vectoriser(args.sortie, *dossiers_etape(mode_de(args), "vectoriser"))


def etape_redimensionner(args, config, fichier_entree=None):
    """
    Lance l'étape 6 du pipeline : redimensionnement, nettoyage, optimisation.

    Calcule d'abord le facteur d'échelle effectif via
    `calculer_facteur_echelle()`, puis appelle `img_process.redimensionner()`
    avec les paramètres correspondants.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie` ; éventuellement `args.largeur_mm`
        ou `args.hauteur_mm` s'ils sont utilisés.
    config : dict
        Doit contenir les clés `redimensionner_facteur_echelle`,
        `redimensionner_taille_nettoyage`,
        `redimensionner_taille_approximation`.
    fichier_entree : str ou None
        Image source, requise uniquement si l'utilisateur a fourni
        `--largeur-mm` ou `--hauteur-mm`.
    """
    facteur = calculer_facteur_echelle(args, config, fichier_entree)
    print(f"facteur d'échelle utilisé : {facteur}")
    mode = mode_de(args)
    entree, sortie = dossiers_etape(mode, "redimensionner")
    img_process.redimensionner(
        args.sortie, facteur,
        config["redimensionner_taille_nettoyage"],
        config["redimensionner_taille_approximation"],
        dossier_entree=entree, dossier_sortie=sortie,
        un_svg_par_couleur=(mode == "couleurs"),
        largeur_reference=infos_separation(args.sortie).get("largeur_origine") if mode == "couleurs" else None,
    )


def infos_separation(dossier):
    """Mode couleurs : contenu de `palette.json` écrit par la séparation
    (agrandissement appliqué, largeur de l'image d'origine…), ou {} s'il
    manque. Le facteur d'échelle (mm par pixel) se rapporte à la largeur
    d'origine, avant agrandissement."""
    chemin = os.path.join(dossier, dossiers_etape("couleurs", "separer")[1], "palette.json")
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def etape_gcode(args, config):
    """
    Lance l'étape 7 du pipeline : génération du G-code.

    Wrapper minimal autour de `img_process.generer_gcode()`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Doit contenir les clés `gcode_hauteur_deplacement`,
        `gcode_hauteur_ecriture` et `gcode_inverser_y`.
    """
    entree, sortie = dossiers_etape(mode_de(args), "gcode")
    img_process.generer_gcode(
        args.sortie,
        config["gcode_hauteur_deplacement"],
        config["gcode_hauteur_ecriture"],
        inverser_y=config["gcode_inverser_y"],
        dossier_entree=entree, dossier_sortie=sortie,
    )


def etape_previsualiser(args, config):
    """
    Lance l'étape 8 du pipeline : prévisualisation PNG du G-code.

    Wrapper minimal autour de `img_process.previsualiser_gcode()`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`.
    config : dict
        Doit contenir les clés `previsualiser_dpi`, `previsualiser_marge_mm`,
        `previsualiser_epaisseur_trait_mm` et `previsualiser_afficher_deplacements`.
    """
    entree, sortie = dossiers_etape(mode_de(args), "previsualiser")
    img_process.previsualiser_gcode(
        args.sortie,
        dpi=config["previsualiser_dpi"],
        marge_mm=config["previsualiser_marge_mm"],
        epaisseur_trait_mm=config["previsualiser_epaisseur_trait_mm"],
        afficher_deplacements=config["previsualiser_afficher_deplacements"],
        dossier_entree=entree, dossier_sortie=sortie,
    )


# -----------------------------------------------------------------------------
# Pipeline complet
# -----------------------------------------------------------------------------
def commande_tout(args):
    """
    Exécute la totalité du pipeline (étapes 1 à 8) en une seule commande.

    Cette commande est l'équivalent CLI du bouton "exécute tout" de
    l'interface graphique. Elle :
    1. Vérifie l'existence du fichier d'entrée.
    2. Charge la configuration (fichier JSON + surcharges CLI).
    3. Crée le dossier de sortie au besoin.
    4. Affiche un récapitulatif des paramètres.
    5. Enchaîne les étapes du mode (`PIPELINES`) : en CMJN, normalisation →
       découpage → gravure → déformation → vectorisation → redimensionnement
       → génération G-code → prévisualisation ; en mode couleurs, séparation
       → normalisation → gravure → tramage → vectorisation → les trois mêmes
       dernières étapes.

    Paramètres
    ----------
    args : argparse.Namespace
        Arguments parsés de la sous-commande `tout`. Doit notamment
        contenir `args.entree` et `args.sortie`.
    """
    if not args.entree or not os.path.isfile(args.entree):
        print(f"⚠️  fichier d'entrée introuvable : {args.entree}", file=sys.stderr)
        sys.exit(1)

    mode = mode_de(args)
    config = charger_config(args.config, mode)
    config = appliquer_overrides(config, args)
    verifier_dossier_sortie(args.sortie)

    print("=" * 60)
    print("PIPELINE COMPLET bitmap2vector2gcode")
    print("=" * 60)
    print(f"mode : {MODES[mode]}")
    print(f"entrée : {args.entree}")
    print(f"sortie : {args.sortie}")
    print(f"paramètres : {json.dumps(config, indent=2, ensure_ascii=False)}")
    print("=" * 60)

    # Une ligne "[n/total] libellé" par étape : l'interface web y lit la progression.
    etapes = PIPELINES[mode]
    for numero, (commande, _, libelle) in enumerate(etapes, 1):
        print(f"\n[{numero}/{len(etapes)}] {libelle}")
        if commande == "redimensionner":
            etape_redimensionner(args, config, fichier_entree=args.entree)
        else:
            FONCTIONS_ETAPES[commande](args, config)

    print("\n✅ pipeline terminé avec succès")
    print(f"   fichiers G-code disponibles dans : {os.path.join(args.sortie, dossiers_etape(mode, 'gcode')[1])}")


# -----------------------------------------------------------------------------
# Commandes individuelles (wrappers)
# -----------------------------------------------------------------------------
def commande_normaliser(args):
    """
    Sous-commande CLI `normaliser` : exécute uniquement l'étape de
    normalisation (1 en mode CMJN, 2 en mode couleurs).

    En mode CMJN, vérifie d'abord la présence du fichier d'entrée (le mode
    couleurs lit les cartes de la séparation), charge la configuration (avec
    surcharges CLI), puis appelle `etape_normaliser()`.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie`, en mode CMJN `args.entree`, et
        éventuellement `args.config` ainsi que les surcharges spécifiques à
        la normalisation.
    """
    if mode_de(args) == "cmjn" and (not args.entree or not os.path.isfile(args.entree)):
        print(f"⚠️  fichier d'entrée introuvable : {args.entree}", file=sys.stderr)
        sys.exit(1)
    config = config_etape(args, "normaliser")
    etape_normaliser(args, config)


def commande_separer(args):
    """
    Sous-commande CLI `separer` : exécute uniquement l'étape 1 du mode couleurs.

    Vérifie la présence du fichier d'entrée, charge la configuration (avec
    surcharges CLI), puis appelle `etape_separer()`.
    """
    if not args.entree or not os.path.isfile(args.entree):
        print(f"⚠️  fichier d'entrée introuvable : {args.entree}", file=sys.stderr)
        sys.exit(1)
    config = config_etape(args, "separer")
    etape_separer(args, config)


def commande_decouper(args):
    """
    Sous-commande CLI `decouper` : exécute uniquement l'étape 2.

    Charge la configuration (avec surcharges CLI) puis appelle
    `etape_decouper()`.
    """
    config = config_etape(args, "decouper")
    etape_decouper(args, config)


def commande_graver(args):
    """
    Sous-commande CLI `graver` : exécute uniquement l'étape 3.

    Charge la configuration (avec surcharges CLI) puis appelle
    `etape_graver()`.
    """
    config = config_etape(args, "graver")
    etape_graver(args, config)


def commande_deformer(args):
    """
    Sous-commande CLI `deformer` : exécute uniquement l'étape 4.

    Charge la configuration (par cohérence, même si l'étape n'a pas
    de paramètre) puis appelle `etape_deformer()`.
    """
    config = config_etape(args, "deformer")
    etape_deformer(args, config)


def commande_tramer(args):
    """
    Sous-commande CLI `tramer` : exécute uniquement l'étape 3 du mode couleurs.

    Charge la configuration (avec surcharges CLI) puis appelle `etape_tramer()`.
    """
    config = config_etape(args, "tramer")
    etape_tramer(args, config)


def commande_vectoriser(args):
    """
    Sous-commande CLI `vectoriser` : exécute uniquement l'étape 5.

    Charge la configuration (par cohérence, même si l'étape n'a pas
    de paramètre) puis appelle `etape_vectoriser()`.
    """
    config = config_etape(args, "vectoriser")
    etape_vectoriser(args, config)


def commande_redimensionner(args):
    """
    Sous-commande CLI `redimensionner` : exécute uniquement l'étape 6.

    Charge la configuration (avec surcharges CLI) puis appelle
    `etape_redimensionner()` en lui passant `args.entree` afin de pouvoir
    interpréter `--largeur-mm` ou `--hauteur-mm` si l'utilisateur les
    a fournis.
    """
    config = config_etape(args, "redimensionner")
    etape_redimensionner(args, config, fichier_entree=args.entree)


def commande_gcode(args):
    """
    Sous-commande CLI `gcode` : exécute uniquement l'étape 7.

    Charge la configuration (avec surcharges CLI) puis appelle
    `etape_gcode()`.
    """
    config = config_etape(args, "gcode")
    etape_gcode(args, config)


def commande_config_defaut(args):
    """
    Sous-commande CLI `config-defaut` : génère un fichier JSON contenant
    les valeurs par défaut.

    Permet à l'utilisateur de créer un gabarit de configuration qu'il
    pourra ensuite éditer à la main, plutôt que de partir d'une page
    blanche.

    Paramètres
    ----------
    args : argparse.Namespace
        Doit contenir `args.sortie` (chemin du fichier JSON à créer).
    """
    chemin = args.sortie
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(DEFAUTS_PAR_MODE[mode_de(args)], f, indent=2, ensure_ascii=False)
    print(f"✅ configuration par défaut écrite dans : {chemin}")

def commande_previsualiser(args):
    """
    Sous-commande CLI `previsualiser` : exécute uniquement l'étape 8.

    Génère une image PNG par couleur ainsi qu'une composition CMJN finale
    à partir des fichiers G-code présents dans le sous-dossier `7-gcode`.
    Cette commande est particulièrement utile lorsque l'utilisateur a
    modifié manuellement un fichier G-code et souhaite vérifier le rendu
    sans relancer tout le pipeline.

    Charge la configuration (avec surcharges CLI) puis appelle
    `etape_previsualiser()`.
    """
    config = config_etape(args, "previsualiser")
    etape_previsualiser(args, config)


# Fonction de chaque étape, par sous-commande (utilisé par `commande_tout`)
FONCTIONS_ETAPES = {
    "normaliser": etape_normaliser,
    "separer": etape_separer,
    "decouper": etape_decouper,
    "graver": etape_graver,
    "deformer": etape_deformer,
    "tramer": etape_tramer,
    "vectoriser": etape_vectoriser,
    "redimensionner": etape_redimensionner,
    "gcode": etape_gcode,
    "previsualiser": etape_previsualiser,
}

# -----------------------------------------------------------------------------
# Construction du parser
# -----------------------------------------------------------------------------
def ajouter_args_communs(parser, avec_entree=False, entree_requise=True):
    """
    Ajoute au parser les arguments communs à toutes les sous-commandes.

    Tous les sous-parseurs reçoivent au minimum `--sortie` (obligatoire) et
    `--config` (optionnel). Si `avec_entree` est True, ils reçoivent aussi
    `--entree` (obligatoire). Ce dernier est utilisé pour les commandes qui
    ont besoin de l'image source : `tout`, `normaliser`, et — en option —
    `redimensionner` (pour `--largeur-mm`/`--hauteur-mm`).

    Paramètres
    ----------
    parser : argparse.ArgumentParser
        Sous-parseur à enrichir.
    avec_entree : bool
        Si True, ajoute également l'argument `--entree`.
    entree_requise : bool
        Si False, `--entree` est facultatif (la commande le vérifie selon le
        mode, comme `normaliser`, qui n'en a besoin qu'en mode CMJN).
    """
    parser.add_argument("--sortie", "-s", required=True,
                        help="dossier de destination du pipeline")
    parser.add_argument("--config", "-c", default=None,
                        help="fichier JSON de configuration optionnel")
    parser.add_argument("--mode", "-m", choices=sorted(MODES), default="cmjn",
                        help="cmjn (4 encres, défaut) ou couleurs (palette de stylos)")
    if avec_entree:
        parser.add_argument("--entree", "-e", required=entree_requise,
                            help="fichier image d'entrée (jpg/png/bmp)")


def ajouter_args_norm(parser):
    """
    Ajoute les arguments propres à l'étape de normalisation (les deux modes).

    Trois paramètres : `--norm-amplitude`, `--norm-rayon`, `--norm-lissage`.
    Tous facultatifs (défaut `None`) ; lorsqu'ils ne sont pas fournis, les
    valeurs viennent de `config` (fichier JSON ou défauts).
    """
    parser.add_argument("--norm-amplitude", type=float, default=None)
    parser.add_argument("--norm-rayon", type=int, default=None)
    parser.add_argument("--norm-lissage", type=float, default=None)


def ajouter_args_separer(parser):
    """
    Ajoute les arguments propres à la séparation en couleurs (mode couleurs).

    `--couleurs-palette` prend des couleurs hexadécimales séparées par des
    virgules ("#1e1814,#0279c4") ; une chaîne vide redonne la palette
    automatique.
    """
    parser.add_argument("--couleurs-nombre", type=int, default=None,
                        help="nombre de couleurs cherchées (palette automatique)")
    parser.add_argument("--couleurs-lissage", type=float, default=None,
                        help="lissage bilatéral avant séparation (px, 0 = aucun)")
    parser.add_argument("--couleurs-palette", type=lire_palette, default=None,
                        help="couleurs imposées, ex. \"#1e1814,#0279c4\"")
    parser.add_argument("--couleurs-agrandissement", type=float, default=None,
                        help="agrandit l'image avant séparation (1 = taille d'origine) : "
                             "hachures plus fines et plus nombreuses, calcul plus long")


def lire_palette(texte):
    """Analyse "#1e1814,#0279c4" en liste de couleurs "#rrggbb"."""
    couleurs = [c.strip().lower() for c in texte.split(",") if c.strip()]
    for c in couleurs:
        if not re.fullmatch(r"#[0-9a-f]{6}", c):
            raise argparse.ArgumentTypeError(f"couleur invalide : {c} (attendu : #rrggbb)")
    return couleurs


def ajouter_args_tramer(parser):
    """Ajoute les arguments propres au tramage (mode couleurs)."""
    parser.add_argument("--tramer-luminosite", type=float, default=None)
    parser.add_argument("--tramer-contraste", type=float, default=None)
    parser.add_argument("--tramer-gamma", type=float, default=None)


def ajouter_args_decouper(parser):
    """
    Ajoute les arguments propres à l'étape de découpage par intensité.

    Un seul paramètre : `--decouper-nombre` (nombre de tranches d'intensité
    par couleur).
    """
    parser.add_argument("--decouper-nombre", type=int, default=None,
                        help="nombre d'images par couleur")


def ajouter_args_graver(parser):
    """
    Ajoute les arguments propres à l'étape de gravure.

    Un seul paramètre : `--graver-rayon` (épaisseur des traits de gravure).
    """
    parser.add_argument("--graver-rayon", type=float, default=None,
                        dest="graver_rayon",
                        help="épaisseur des traits de gravure")
    # réglages supplémentaires, utilisés en mode couleurs
    parser.add_argument("--graver-densite", type=float, default=None)
    parser.add_argument("--graver-coherence", type=float, default=None)
    parser.add_argument("--graver-seuil", type=float, default=None)
    parser.add_argument("--graver-aire-min", type=int, default=None)


def ajouter_args_redimensionner(parser):
    """
    Ajoute les arguments propres à l'étape de redimensionnement / optimisation.

    Cinq paramètres :
    - `--facteur-echelle` : multiplicateur direct des coordonnées ;
    - `--largeur-mm` : largeur cible (prioritaire sur le facteur d'échelle) ;
    - `--hauteur-mm` : hauteur cible (prioritaire sur le facteur d'échelle) ;
    - `--taille-nettoyage` : longueur min des traits conservés ;
    - `--taille-approximation` : longueur des segments d'approximation
      des courbes de Bézier.
    """
    parser.add_argument("--facteur-echelle", type=float, default=None,
                        help="facteur d'échelle (1.0 = taille pixel d'origine)")
    parser.add_argument("--largeur-mm", type=float, default=None,
                        help="largeur finale du dessin en mm "
                             "(prioritaire sur --facteur-echelle)")
    parser.add_argument("--hauteur-mm", type=float, default=None,
                        help="hauteur finale du dessin en mm "
                             "(prioritaire sur --facteur-echelle)")
    parser.add_argument("--taille-nettoyage", type=float, default=None,
                        help="longueur min des traits conservés (mm)")
    parser.add_argument("--taille-approximation", type=float, default=None,
                        help="longueur des segments d'approximation des splines (mm)")


def ajouter_args_gcode(parser):
    """
    Ajoute les arguments propres à l'étape de génération du G-code.

    Trois paramètres :
    - `--hauteur-deplacement` : Z (mm) lorsque l'outil se déplace à vide ;
    - `--hauteur-ecriture` : Z (mm) lorsque l'outil trace ;
    - `--inverser-y` : Y vers le haut (origine en bas à gauche), pour les
      machines en convention CNC. `default=None` (et non False) pour que
      l'absence du drapeau n'écrase pas la valeur du fichier de config.
    """
    parser.add_argument("--hauteur-deplacement", type=float, default=None,
                        help="Z lors des déplacements à vide (mm)")
    parser.add_argument("--hauteur-ecriture", type=float, default=None,
                        help="Z lors de l'écriture (mm)")
    parser.add_argument("--inverser-y", action="store_true", default=None,
                        help="Y vers le haut, origine en bas à gauche "
                             "(convention CNC ; par défaut : convention SVG)")


def ajouter_args_previsualiser(parser):
    """
    Ajoute les arguments propres à l'étape de prévisualisation.

    Valeurs par défaut à None : l'absence d'un argument laisse la valeur du
    fichier de config (ou de `DEFAUTS`).
    """
    parser.add_argument("--dpi", type=int, default=None,
                        help="résolution de l'aperçu (défaut: 150)")
    parser.add_argument("--marge-mm", type=float, default=None,
                        help="marge en mm autour du dessin (défaut: 10)")
    parser.add_argument("--epaisseur-trait-mm", type=float, default=None,
                        help="largeur du trait du stylo en mm (défaut: 0.5)")
    parser.add_argument("--afficher-deplacements", action="store_true", default=None,
                        help="dessine les déplacements à vide en pointillés")


def construire_parser():
    """
    Construit et retourne l'`ArgumentParser` complet de l'application CLI.

    Le parseur expose les sous-commandes :
    - `tout` : pipeline complet du mode (`--mode cmjn` ou `--mode couleurs`) ;
    - `normaliser`, `decouper`, `graver`, `deformer`, `vectoriser`,
      `redimensionner`, `gcode`, `previsualiser` : étapes individuelles du
      mode CMJN ;
    - `separer`, `graver`, `tramer`, `vectoriser`, `redimensionner`, `gcode`,
      `previsualiser` : étapes individuelles du mode couleurs ;
    - `config-defaut` : génération d'un fichier JSON de configuration par défaut.

    Chaque sous-commande est associée à une fonction `commande_*` via
    `set_defaults(func=...)`. Le point d'entrée `main()` se contente
    d'appeler `args.func(args)` à la fin.

    Retour
    ------
    argparse.ArgumentParser
        Parseur prêt à recevoir `parse_args()`.
    """
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Pipeline bitmap2vector2gcode en ligne de commande",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="commande", required=True,
                                metavar="COMMANDE")

    # ----- Pipeline complet -----
    p_tout = sub.add_parser("tout", help="exécute le pipeline complet du mode")
    ajouter_args_communs(p_tout, avec_entree=True)
    ajouter_args_norm(p_tout)
    ajouter_args_separer(p_tout)
    ajouter_args_tramer(p_tout)
    ajouter_args_decouper(p_tout)
    ajouter_args_graver(p_tout)
    ajouter_args_redimensionner(p_tout)
    ajouter_args_gcode(p_tout)
    ajouter_args_previsualiser(p_tout)
    p_tout.set_defaults(func=commande_tout)

    # ----- Étapes individuelles -----
    p_norm = sub.add_parser("normaliser", help="étape 1 : séparation CMJN + normalisation "
                                              "(mode couleurs, étape 2 : normalisation des cartes)")
    ajouter_args_communs(p_norm, avec_entree=True, entree_requise=False)
    ajouter_args_norm(p_norm)
    p_norm.set_defaults(func=commande_normaliser)

    p_sep = sub.add_parser("separer", help="mode couleurs, étape 1 : séparation en couleurs")
    ajouter_args_communs(p_sep, avec_entree=True)
    ajouter_args_separer(p_sep)
    p_sep.set_defaults(func=commande_separer)

    p_dec = sub.add_parser("decouper", help="étape 2 : découpage par intensité")
    ajouter_args_communs(p_dec)
    ajouter_args_decouper(p_dec)
    p_dec.set_defaults(func=commande_decouper)

    p_grav = sub.add_parser("graver", help="étape 3 : filtre gravure")
    ajouter_args_communs(p_grav)
    ajouter_args_graver(p_grav)
    p_grav.set_defaults(func=commande_graver)

    p_def = sub.add_parser("deformer", help="étape 4 : déformation + dithering")
    ajouter_args_communs(p_def)
    p_def.set_defaults(func=commande_deformer)

    p_tra = sub.add_parser("tramer", help="mode couleurs, étape 3 : tramage noir et blanc")
    ajouter_args_communs(p_tra)
    ajouter_args_tramer(p_tra)
    p_tra.set_defaults(func=commande_tramer)

    p_vec = sub.add_parser("vectoriser", help="étape 5 : vectorisation autotrace")
    ajouter_args_communs(p_vec)
    p_vec.set_defaults(func=commande_vectoriser)

    p_red = sub.add_parser("redimensionner",
                           help="étape 6 : redim + nettoyage + optimisation")
    ajouter_args_communs(p_red)
    # entrée optionnelle pour pouvoir utiliser --largeur-mm / --hauteur-mm
    p_red.add_argument("--entree", "-e", default=None,
                       help="fichier image d'origine "
                            "(requis si --largeur-mm ou --hauteur-mm)")
    ajouter_args_redimensionner(p_red)
    p_red.set_defaults(func=commande_redimensionner)

    p_gc = sub.add_parser("gcode", help="étape 7 : génération G-code")
    ajouter_args_communs(p_gc)
    ajouter_args_gcode(p_gc)
    p_gc.set_defaults(func=commande_gcode)

    p_prev = sub.add_parser("previsualiser",
                            help="étape 8 : génère une image PNG du résultat")
    ajouter_args_communs(p_prev)
    ajouter_args_previsualiser(p_prev)
    p_prev.set_defaults(func=commande_previsualiser)

    # ----- Génération de config par défaut -----
    p_cfg = sub.add_parser("config-defaut",
                           help="génère un fichier de configuration JSON par défaut")
    p_cfg.add_argument("--sortie", "-s", required=True,
                       help="chemin du fichier JSON à créer")
    p_cfg.add_argument("--mode", "-m", choices=sorted(MODES), default="cmjn",
                       help="valeurs par défaut de quel mode")
    p_cfg.set_defaults(func=commande_config_defaut)

    ajouter_commandes_toile(sub)
    return parser


# -----------------------------------------------------------------------------
# Toile à nœuds
# -----------------------------------------------------------------------------
def _donnees(args):
    from moteur.donnees import Donnees
    return Donnees(args.donnees)


def _valeur_reglage(texte):
    """Valeur d'un --reglage : JSON si possible (nombres, true, listes…), sinon texte."""
    try:
        return json.loads(texte)
    except ValueError:
        return texte


def commande_creer(args):
    """Crée une toile à partir d'un modèle et d'une image ajoutée à la bibliothèque."""
    from moteur import toile
    donnees = _donnees(args)
    fiche = donnees.bibliotheque.ajouter_fichier(args.entree)
    reglages = {}
    for texte in args.reglage or []:
        cle, _, valeur = texte.partition("=")
        noeud, _, nom = cle.partition(".")
        if not nom or not _:
            sys.exit(f"⚠️  réglage à donner sous la forme noeud.cle=valeur : {texte}")
        reglages.setdefault(noeud, {})[nom] = _valeur_reglage(valeur)
    try:
        nouvelle = toile.instancier_modele(args.modele, fiche["id"], args.nom or fiche.get("nom", ""), reglages)
    except ValueError as e:
        sys.exit(f"⚠️  {e}")
    print(donnees.creer(nouvelle))


def commande_executer(args):
    """Exécute une toile : tous ses nœuds terminaux, ou un seul nœud."""
    from moteur import execution
    donnees = _donnees(args)
    try:
        t = donnees.lire(args.toile)
    except KeyError:
        sys.exit(f"⚠️  toile introuvable : {args.toile}")
    try:
        execution.executer(t, donnees.dossier_toile(args.toile), donnees.env, args.noeud, args.forcer)
    except ValueError as e:
        sys.exit(f"⚠️  {e}")
    print("✅ terminé")


def commande_noeud(args):
    """Exécute un seul nœud d'après le plan figé par le serveur (plan.json :
    cliché de la toile et empreintes) ; ses entrées doivent être calculées."""
    import traceback
    from moteur import execution
    donnees = _donnees(args)
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    try:
        sortie = execution.executer_noeud(plan["toile"], donnees.dossier_toile(args.toile), donnees.env,
                                          args.noeud, plan["empreintes"])
    except ValueError as e:
        print(f"⚠️  {e}", file=sys.stderr)
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    for message in sortie["avertissements"]:
        print(f"⚠️  {message}")
    print(f"   terminé en {sortie['duree']:g} s")


def commande_convertir(args):
    """Convertit les travaux de l'ancienne interface en toiles."""
    from moteur import conversion
    rapport = conversion.convertir(args.travaux, _donnees(args), a_blanc=args.a_blanc, refaire=args.refaire)
    erreurs = [e for e in rapport if e.get("erreur")]
    print(f"{len(rapport)} travaux, {len(erreurs)} en erreur" + (" (à blanc : rien n'a été écrit)" if args.a_blanc else ""))
    if erreurs:
        sys.exit(1)


def commande_catalogue_gmic(args):
    """Régénère le catalogue des filtres G'MIC (après une mise à jour de gmic-py)."""
    from moteur.noeuds import gmic
    catalogue = gmic.generer_catalogue(args.stdlib)
    print(f"{len(catalogue['filtres'])} filtres, {len(catalogue['exclus'])} exclus → {gmic.FICHIER_CATALOGUE}")


def commande_versions_noeuds(args):
    """Enregistre la version et l'empreinte du code de chaque type de nœud."""
    from moteur import versions_noeuds
    versions_noeuds.ecrire()
    print(f"écrit : {versions_noeuds.FICHIER}")


def ajouter_commandes_toile(sub):
    p = sub.add_parser("creer", help="crée une toile à partir d'un modèle (cmjn, couleurs…) et d'une image")
    p.add_argument("--modele", "-m", required=True, help="modèle de toile (dossier modeles/)")
    p.add_argument("--entree", "-e", required=True, help="image ajoutée à la bibliothèque")
    p.add_argument("--nom", help="nom de la toile (par défaut : celui de l'image)")
    p.add_argument("--reglage", "-r", action="append", metavar="NOEUD.CLE=VALEUR",
                   help="change un réglage du modèle (valeur JSON : 0.5, true, [\"#ff0000\"]…)")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.set_defaults(func=commande_creer)

    p = sub.add_parser("executer", help="exécute une toile (tous les nœuds, ou un seul avec --noeud)")
    p.add_argument("toile", help="identifiant de la toile")
    p.add_argument("--noeud", "-n", help="n'exécute que ce nœud (et ce dont il dépend)")
    p.add_argument("--forcer", action="store_true", help="recalcule le nœud même s'il est à jour")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.set_defaults(func=commande_executer)

    p = sub.add_parser("noeud", help="exécute un nœud d'après un plan (utilisé par l'interface web)")
    p.add_argument("toile", help="identifiant de la toile")
    p.add_argument("noeud", help="identifiant du nœud")
    p.add_argument("--plan", required=True, help="plan.json écrit par le serveur")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.set_defaults(func=commande_noeud)

    p = sub.add_parser("convertir", help="convertit les travaux de l'ancienne interface en toiles")
    p.add_argument("--travaux", required=True, help="dossier des anciens travaux")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.add_argument("--a-blanc", action="store_true", help="n'écrit rien, affiche seulement le rapport")
    p.add_argument("--refaire", action="store_true", help="reconvertit aussi les travaux déjà convertis")
    p.set_defaults(func=commande_convertir)

    p = sub.add_parser("catalogue-gmic", help="régénère le catalogue des filtres G'MIC")
    p.add_argument("--stdlib", help="source de la bibliothèque standard de la version installée de G'MIC "
                                    "(par défaut : téléchargé depuis le dépôt de G'MIC)")
    p.set_defaults(func=commande_catalogue_gmic)

    p = sub.add_parser("versions-noeuds", help="enregistre les versions des types de nœuds")
    p.set_defaults(func=commande_versions_noeuds)


# -----------------------------------------------------------------------------
# Point d'entrée
# -----------------------------------------------------------------------------
def main():
    """
    Point d'entrée du programme en ligne de commande.

    Construit le parseur via `construire_parser()`, parse `sys.argv`, puis
    délègue l'exécution à la fonction associée à la sous-commande choisie
    (renseignée via `set_defaults(func=...)` lors de la construction).
    """
    # Sortie vidée à chaque ligne, même redirigée vers un fichier (journal de
    # l'interface web) : chaque ligne part en une seule écriture, y compris
    # depuis les workers du pipeline, sans se mélanger avec les autres.
    sys.stdout.reconfigure(line_buffering=True)
    parser = construire_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
