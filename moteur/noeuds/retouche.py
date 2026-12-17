"""Retouche à la main : une gomme, et son contraire, peintes dans la page.

Les retouches sont un réglage du nœud (type `retouche`, voir
`moteur.registre`) : une liste d'opérations appliquées dans l'ordre à un
masque, où tout est d'abord gardé. Les coordonnées sont en dix-millièmes de
la largeur et de la hauteur de l'image : la retouche suit l'image si sa
résolution change en amont (agrandissement…), pas si son cadrage change.
"""

import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from moteur.execution import versions
from moteur.noeuds.calques import _lier
from moteur.registre import RETOUCHE_UNITE, Port, Reglage, TypeNoeud, enregistrer

MODES_16_BITS = ("I;16", "I;16B", "I;16L", "I")


def masque_retouche(operations, calque, taille):
    """Masque (mode L, 255 : gardé, 0 : effacé) des opérations qui visent
    `calque` ou tous les calques (`calque` vide), pour une image de `taille`."""
    largeur, hauteur = taille
    masque = Image.new("L", taille, 255)
    dessin = ImageDraw.Draw(masque)
    for operation in operations:
        if operation["calque"] not in ("", calque):
            continue
        valeur = 0 if operation["effet"] == "effacer" else 255
        if operation["forme"] == "tout":
            dessin.rectangle((0, 0, largeur, hauteur), fill=valeur)
            continue
        coordonnees = operation["points"]
        points = [(coordonnees[k] * largeur / RETOUCHE_UNITE, coordonnees[k + 1] * hauteur / RETOUCHE_UNITE)
                  for k in range(0, len(coordonnees), 2)]
        if operation["forme"] == "zone":
            dessin.polygon(points, fill=valeur)
            continue
        # trait : une ligne aux jointures rondes, et un disque à chaque point
        # (bouts ronds, et un simple appui fait une tache)
        epaisseur = max(1.0, operation["taille"] * largeur / RETOUCHE_UNITE)
        rayon = epaisseur / 2
        if len(points) > 1:
            dessin.line(points, fill=valeur, width=max(1, round(epaisseur)), joint="curve")
        for x, y in points:
            dessin.ellipse((x - rayon, y - rayon, x + rayon, y + rayon), fill=valeur)
    return masque


def retoucher(chemin, operations, calque, adoucir):
    """Image retouchée et part effacée (de 0 à 1). Ce qui est effacé devient
    blanc, le papier ; transparent si l'image l'est déjà. `adoucir` : rayon
    du flou des bords du masque, en pixels de l'image."""
    with Image.open(chemin) as image:
        image.load()
    masque = masque_retouche(operations, calque, image.size)
    if adoucir > 0:
        masque = masque.filter(ImageFilter.GaussianBlur(adoucir))
    efface = 1 - np.asarray(masque, dtype=np.float64).mean() / 255
    mode = image.mode
    if mode in ("RGBA", "LA", "PA", "RGBa", "La") or (mode == "P" and "transparency" in image.info):
        image = image.convert("LA" if mode in ("LA", "La") else "RGBA")
        alpha = np.asarray(image.getchannel("A"), dtype=np.float64) * np.asarray(masque, dtype=np.float64) / 255
        image.putalpha(Image.fromarray(np.rint(alpha).astype(np.uint8)))
        return image, efface
    if mode in MODES_16_BITS:
        valeurs = np.asarray(image, dtype=np.float64)
        garde = np.asarray(masque, dtype=np.float64) / 255
        resultat = np.rint(valeurs * garde + 65535 * (1 - garde))
        return Image.fromarray(np.clip(resultat, 0, 65535).astype(np.uint16)), efface
    if mode not in ("L", "RGB"):
        image = image.convert("L" if mode == "1" else "RGB")
    blanc = Image.new(image.mode, image.size, 255 if image.mode == "L" else (255, 255, 255))
    return Image.composite(image, blanc, masque), efface


class Retouche(TypeNoeud):
    id = "retouche"
    titre = "Retouche à la main"
    categorie = "Calques"
    description = ("Une gomme à passer à la main sur l'image reçue : ce qui est effacé devient blanc, le papier "
                   "(transparent si l'image l'est). Après une séparation, on gomme toutes les couches à la fois "
                   "ou une seule ; « ne garder que » efface tout sauf les zones entourées. Les nœuds d'avant "
                   "doivent être calculés pour voir l'image à retoucher.")
    entrees = (Port("images", "images", "images à retoucher", transparence=True),)
    sorties = (Port("images", "images", "images retouchées"),)
    reglages = (
        Reglage("operations", "retouches", "retouche", [],
                aide="peintes dans la fenêtre « Retoucher… » ; Annuler / Rétablir y défont un coup de gomme"),
        Reglage("adoucir", "adoucir les bords (px)", "reel", 0.0, 0, 50, 0.5,
                aide="0 : bords nets, le trait s'arrête net ; en pixels de l'image reçue"),
    )
    fonctions = (masque_retouche, retoucher)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "pillow")

    def executer(self, ctx):
        r = ctx.reglages
        calques = ctx.entrees["images"]
        if not calques:
            ctx.avertir("aucune image reçue")
            return
        noms = {c["nom"] for c in calques}
        absents = sorted({op["calque"] for op in r["operations"] if op["calque"] and op["calque"] not in noms})
        if absents:
            ctx.avertir(f"retouches ignorées : calques {', '.join(absents)} absents de l'entrée "
                        "(les couleurs de la séparation ont changé ?)")
        for calque in calques:
            visees = [op for op in r["operations"] if op["calque"] in ("", calque["nom"])]
            if not visees:  # rien à retoucher : le fichier reçu, sans copie
                fichier = calque["nom"] + os.path.splitext(calque["chemin"])[1]
                _lier(calque["chemin"], ctx.chemin(fichier))
                ctx.ajouter("images", fichier, calque["nom"], calque["meta"])
                continue
            image, efface = retoucher(calque["chemin"], visees, calque["nom"], r["adoucir"])
            image.save(ctx.chemin(f"{calque['nom']}.png"))
            ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], calque["meta"])
            ctx.journal(f"   {calque['nom']} : {len(visees)} retouche{'s' if len(visees) > 1 else ''}, "
                        f"{efface:.1%} de l'image effacée")


enregistrer(Retouche())
