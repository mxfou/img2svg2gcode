#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ligne de commande d'img2svg2gcode : créer et exécuter des toiles sans la
page web, convertir les travaux de l'ancienne interface, et quelques
commandes de maintenance.

    uv run cli.py creer -m couleurs -e photo.jpg -r separation.nombre=4
    uv run cli.py executer <toile>                 # tous les nœuds
    uv run cli.py executer <toile> --noeud gcode   # un nœud et ce dont il dépend
    uv run cli.py convertir --travaux travaux/ --a-blanc
    uv run cli.py fusionner --a-blanc              # une toile par image

Les toiles et la bibliothèque d'images sont dans le dossier des données
(`--donnees`, par défaut `~/.local/share/img2svg2gcode`), partagé avec
l'interface web. Les nœuds payants (Venice) ne s'exécutent que depuis la
page, qui fait confirmer leur coût.
"""

import argparse
import json
import sys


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
        ident = donnees.toile_de_l_image(fiche["id"])
        titre, branche = toile.branche_integree(args.modele)
        image = reglages.pop(toile.NOEUD_IMAGE, {})
        nouvelle = donnees.lire(ident)
        nouvelle["noeuds"][toile.NOEUD_IMAGE]["reglages"].update(image)
        if args.nom:
            nouvelle["nom"] = args.nom
        nouvelle = toile.ajouter_branche(nouvelle, branche, toile.NOEUD_IMAGE, titre, reglages)[0]
        donnees.enregistrer(ident, nouvelle)
    except ValueError as e:
        sys.exit(f"⚠️  {e}")
    print(ident)


def commande_fusionner(args):
    """Une toile par image : les toiles d'une même image deviennent une seule
    toile (une branche chacune), résultats gardés (voir moteur/fusion.py)."""
    from moteur import fusion
    rapport = fusion.fusionner(_donnees(args), a_blanc=args.a_blanc)
    if rapport["ecarts"]:
        sys.exit(1)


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


class _Prefixe:
    """Flux de texte qui met `prefixe` devant chaque ligne : plusieurs nœuds
    écrivent dans le même journal, chaque ligne dit de quel nœud elle vient.
    Les processus de calcul du nœud (copies) en héritent."""

    def __init__(self, flux, prefixe):
        self.flux, self.prefixe, self.debut_de_ligne = flux, prefixe, True

    def write(self, texte):
        morceaux = []
        for ligne in texte.splitlines(keepends=True):
            if self.debut_de_ligne:
                morceaux.append(self.prefixe)
            morceaux.append(ligne)
            self.debut_de_ligne = ligne.endswith("\n")
        self.flux.write("".join(morceaux))
        return len(texte)

    def __getattr__(self, nom):
        return getattr(self.flux, nom)


def commande_noeud(args):
    """Exécute un seul nœud d'après le plan figé par le serveur (cliché de
    la toile et empreintes) ; ses entrées doivent être calculées."""
    import traceback
    from moteur import execution
    if args.prefixe:
        sys.stdout, sys.stderr = _Prefixe(sys.stdout, args.prefixe), _Prefixe(sys.stderr, args.prefixe)
    donnees = _donnees(args)
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    try:
        sortie = execution.executer_noeud(plan["toile"], donnees.dossier_toile(args.toile), donnees.env,
                                          args.noeud, plan["empreintes"], lectures=plan.get("lectures"))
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
    p = sub.add_parser("creer", help="ajoute une branche d'un modèle (cmjn, couleurs…) à la toile d'une image")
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
    p.add_argument("--plan", required=True, help="plan écrit par le serveur")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.add_argument("--prefixe", default="", help="texte mis devant chaque ligne écrite (journal partagé)")
    p.set_defaults(func=commande_noeud)

    p = sub.add_parser("convertir", help="convertit les travaux de l'ancienne interface en toiles")
    p.add_argument("--travaux", required=True, help="dossier des anciens travaux")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.add_argument("--a-blanc", action="store_true", help="n'écrit rien, affiche seulement le rapport")
    p.add_argument("--refaire", action="store_true", help="reconvertit aussi les travaux déjà convertis")
    p.set_defaults(func=commande_convertir)

    p = sub.add_parser("fusionner", help="une toile par image : fusionne les toiles d'une même image")
    p.add_argument("--a-blanc", action="store_true", help="prépare et vérifie seulement, sans rien changer")
    p.add_argument("--donnees", help="dossier des données (toiles et bibliothèque)")
    p.set_defaults(func=commande_fusionner)

    p = sub.add_parser("catalogue-gmic", help="régénère le catalogue des filtres G'MIC")
    p.add_argument("--stdlib", help="fichier de la bibliothèque standard à décrire "
                                    "(par défaut : celle intégrée à gmic-py)")
    p.set_defaults(func=commande_catalogue_gmic)

    p = sub.add_parser("versions-noeuds", help="enregistre les versions des types de nœuds")
    p.set_defaults(func=commande_versions_noeuds)


def construire_parser():
    parser = argparse.ArgumentParser(description="img2svg2gcode : toiles à nœuds en ligne de commande")
    sub = parser.add_subparsers(dest="commande", required=True)
    ajouter_commandes_toile(sub)
    return parser


def main():
    # Sortie vidée à chaque ligne, même redirigée vers un fichier (journal de
    # l'interface web) : chaque ligne part en une seule écriture, y compris
    # depuis les processus des nœuds, sans se mélanger avec les autres.
    sys.stdout.reconfigure(line_buffering=True)
    args = construire_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
