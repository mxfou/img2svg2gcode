"""Nœuds de calques : en choisir, en fusionner, les agrandir, les passer en
noir et blanc."""

import math
import os
import shutil

import numpy as np
from PIL import Image

from moteur.execution import versions
from moteur.noeuds.sources import PIXELS_MAX
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer, lire_groupes, lire_rangs


def _lier(source, destination):
    """Lien physique (pas de copie) si possible, sinon copie."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


class ChoisirCalques(TypeNoeud):
    id = "choisir_calques"
    titre = "Choisir des calques"
    categorie = "Calques"
    description = ("Garde certains des calques reçus, par leur rang (1 : le premier), pour leur appliquer "
                   "un traitement à part. « 2, 4-5 » garde le 2e, le 4e et le 5e, dans cet ordre.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques choisis"),)
    reglages = (Reglage("rangs", "rangs des calques à garder", "rangs", "1",
                        aide="« 1 », « 2, 4-5 »… dans l'ordre de l'entrée"),)

    def executer(self, ctx):
        calques = ctx.entrees["images"]
        rangs = lire_rangs(ctx.reglages["rangs"])
        absents = [str(r) for r in rangs if r > len(calques)]
        if absents:
            ctx.avertir(f"{len(calques)} calques reçus : pas de rang {', '.join(absents)}")
        for rang in rangs:
            if rang > len(calques):
                continue
            calque = calques[rang - 1]
            fichier = calque["nom"] + os.path.splitext(calque["chemin"])[1]
            _lier(calque["chemin"], ctx.chemin(fichier))
            ctx.ajouter("images", fichier, calque["nom"], calque["meta"])
        if not ctx.sorties["images"]:
            raise ValueError(f"{self.titre} : aucun calque à garder parmi les {len(calques)} reçus")


def fusionner_images(chemins, mode):
    """Images réunies pixel par pixel : (image PIL, nombre d'images
    redimensionnées). En niveaux de gris si toutes le sont, sinon en RGB ;
    la transparence est posée sur du blanc (le papier) ; toutes prennent la
    taille de la première. `mode` : min (le plus foncé), max (le plus clair),
    moyenne ou produit (comme des encres superposées)."""
    images = []
    for chemin in chemins:
        with Image.open(chemin) as image:
            image.load()
            if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
                image = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", image.size, (255, 255, 255, 255)), image)
            images.append(image)
    couleur = any(image.mode not in ("L", "1") for image in images)
    taille = images[0].size
    tableaux, redimensionnees = [], 0
    for image in images:
        image = image.convert("RGB" if couleur else "L")
        if image.size != taille:
            image = image.resize(taille, Image.Resampling.LANCZOS)
            redimensionnees += 1
        tableaux.append(np.asarray(image, dtype=np.float64))
    pile = np.stack(tableaux)
    if mode == "min":
        fusion = pile.min(axis=0)
    elif mode == "max":
        fusion = pile.max(axis=0)
    elif mode == "moyenne":
        fusion = pile.mean(axis=0)
    else:  # produit
        fusion = np.prod(pile / 255.0, axis=0) * 255.0
    octets = np.clip(np.rint(fusion), 0, 255).astype(np.uint8)
    return Image.fromarray(octets, "RGB" if couleur else "L"), redimensionnees


class FusionnerCalques(TypeNoeud):
    id = "fusionner_calques"
    titre = "Fusionner des calques"
    categorie = "Calques"
    description = ("Réunit des calques en un seul, pixel par pixel : par exemple 10 couleurs séparées "
                   "regroupées en 4 stylos. Chaque groupe de rangs (« 1, 3, 7 ; 2, 4-5 ») donne un calque, "
                   "à l'encre du premier calque du groupe ; sans groupe, tous les calques reçus sont réunis. "
                   "Les calques d'aucun groupe passent tels quels.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)
    reglages = (
        Reglage("groupes", "groupes de calques", "groupes", "",
                aide="rangs séparés par « ; » : « 1, 3, 7 ; 2, 4-5 » ; vide : tous en un seul"),
        Reglage("mode", "fusion des pixels", "option", "min", choix=(
            ("min", "le plus foncé (cartes de densité : encre sur papier)"), ("max", "le plus clair"),
            ("moyenne", "moyenne"), ("produit", "produit (encres superposées)"))),
    )
    fonctions = (fusionner_images,)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "pillow")

    def executer(self, ctx):
        calques = ctx.entrees["images"]
        groupes = lire_groupes(ctx.reglages["groupes"]) or [list(range(1, len(calques) + 1))]
        absents = sorted({r for g in groupes for r in g if r > len(calques)})
        if absents:
            ctx.avertir(f"{len(calques)} calques reçus : pas de rang {', '.join(map(str, absents))}")
        groupes = [[r for r in g if r <= len(calques)] for g in groupes]
        groupe_de = {r: k for k, g in enumerate(groupes) for r in g}
        faits = set()
        # un calque fusionné prend la place du premier de ses calques dans la liste
        for rang, calque in enumerate(calques, 1):
            k = groupe_de.get(rang)
            if k is not None and k in faits:
                continue
            membres = [calques[r - 1] for r in groupes[k]] if k is not None else [calque]
            if k is not None:
                faits.add(k)
            premier = membres[0]
            if len(membres) == 1:
                fichier = premier["nom"] + os.path.splitext(premier["chemin"])[1]
                _lier(premier["chemin"], ctx.chemin(fichier))
                ctx.ajouter("images", fichier, premier["nom"], premier["meta"])
                continue
            image, redimensionnees = fusionner_images([c["chemin"] for c in membres], ctx.reglages["mode"])
            if redimensionnees:
                ctx.avertir(f"{premier['nom']} : {redimensionnees} images mises à la taille de la première")
            image.save(ctx.chemin(f"{premier['nom']}.png"))
            meta = dict(premier["meta"])
            references = [c["meta"]["reference"] for c in membres if isinstance(c["meta"].get("reference"), (int, float))]
            if references:  # normalisation par couleur : la plus foncée du groupe
                meta["reference"] = min(references)
            ctx.ajouter("images", f"{premier['nom']}.png", premier["nom"], meta)
            ctx.journal(f"   {premier['nom']} : {len(membres)} calques fusionnés ({', '.join(c['nom'] for c in membres)})")


INTERPOLATIONS = {
    "lanczos": Image.Resampling.LANCZOS,
    "bicubique": Image.Resampling.BICUBIC,
    "plus_proche": Image.Resampling.NEAREST,
}


def agrandir_image(chemin, facteur, interpolation):
    """Image agrandie `facteur` fois (arrondi au pixel), et le facteur
    appliqué : ramené au plus grand qui reste sous `PIXELS_MAX`. Les images
    d'un bit passent en niveaux de gris et les autres modes (palette, CMJN…)
    en RGB, pour que l'agrandissement adoucisse leurs bords."""
    with Image.open(chemin) as image:
        image.load()
    if image.mode == "1":
        image = image.convert("L")
    elif image.mode not in ("L", "LA", "RGB", "RGBA", "I;16", "I;16B", "I;16L", "I"):
        image = image.convert("RGBA" if image.mode == "P" and "transparency" in image.info else "RGB")
    largeur, hauteur = image.size
    facteur = min(float(facteur), math.sqrt(PIXELS_MAX / (largeur * hauteur)))
    if facteur <= 1:
        return image, 1.0
    taille = (round(largeur * facteur), round(hauteur * facteur))
    return image.resize(taille, INTERPOLATIONS[interpolation]), facteur


class Agrandir(TypeNoeud):
    id = "agrandir"
    titre = "Agrandir (sans IA)"
    categorie = "Calques"
    description = ("Agrandit chaque calque en adoucissant ses bords, sans rien inventer : gratuit et rapide. "
                   "Placé avant un Seuil, il donne des traits nets et lisses à la vectorisation d'une petite "
                   "image, au lieu de bords en escalier. La taille du dessin ne change pas : le G-code la "
                   "règle en mm. Pour ajouter des détails, voir « Agrandir (Venice) ».")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)
    reglages = (
        Reglage("facteur", "agrandissement (×)", "reel", 3.0, 1, 8, 0.5,
                aide=f"ramené si l'image dépasserait {PIXELS_MAX // 1_000_000} Mpx ; "
                     "la vectorisation est plus longue sur une grande image"),
        Reglage("interpolation", "interpolation", "option", "lanczos", choix=(
            ("lanczos", "Lanczos (net, conseillé)"), ("bicubique", "bicubique (plus doux)"),
            ("plus_proche", "plus proche voisin (pixels visibles)"))),
    )
    fonctions = (agrandir_image,)

    def empreinte_extra(self, reglages, env):
        return versions("pillow")

    def executer(self, ctx):
        r = ctx.reglages
        for calque in ctx.entrees["images"]:
            image, facteur = agrandir_image(calque["chemin"], r["facteur"], r["interpolation"])
            if facteur < r["facteur"]:
                ctx.avertir(f"{calque['nom']} : agrandissement ramené à ×{facteur:.2f} "
                            f"(au-delà de {PIXELS_MAX // 1_000_000} Mpx)")
            image.save(ctx.chemin(f"{calque['nom']}.png"))
            meta = dict(calque["meta"])
            meta["agrandissement"] = round(meta.get("agrandissement", 1) * facteur, 4)
            ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], meta)
            ctx.journal(f"   {calque['nom']} : ×{facteur:g}, {image.width}×{image.height} px")


def seuiller(chemin, seuil, inverser):
    """Image en noir et blanc pur (mode L, 0 ou 255) et part de noir : un
    pixel dont la luminosité (de 0 à 100 %) est sous `seuil` devient noir,
    les autres blancs ; `inverser` fait l'inverse. Les images 16 bits sont
    lues sur toute leur plage."""
    with Image.open(chemin) as image:
        image.load()
        if image.mode in ("I;16", "I;16B", "I;16L", "I"):
            valeurs = np.asarray(image, dtype=np.float64) / 65535.0
        else:
            valeurs = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    noir = valeurs < seuil / 100.0
    if inverser:
        noir = ~noir
    return Image.fromarray(np.where(noir, 0, 255).astype(np.uint8), "L"), float(noir.mean())


class Seuil(TypeNoeud):
    id = "seuil"
    titre = "Seuil (noir et blanc)"
    categorie = "Calques"
    description = ("Passe chaque calque en noir et blanc pur : un pixel plus foncé que le seuil devient noir, "
                   "les autres blancs. À placer avant la vectorisation d'un dessin au trait (lineart…), dont "
                   "les bords adoucis donneraient sinon des pointillés ; pour rendre les ombres d'une photo, "
                   "un tramage convient mieux.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)
    reglages = (
        Reglage("seuil", "seuil (%)", "reel", 50.0, 0, 100, 1,
                aide="luminosité sous laquelle un pixel devient noir"),
        Reglage("inverser", "inverser (le clair devient noir)", "booleen", False),
    )
    fonctions = (seuiller,)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "pillow")

    def executer(self, ctx):
        r = ctx.reglages
        for calque in ctx.entrees["images"]:
            image, noir = seuiller(calque["chemin"], r["seuil"], r["inverser"])
            image.save(ctx.chemin(f"{calque['nom']}.png"))
            ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], calque["meta"])
            ctx.journal(f"   {calque['nom']} : {noir * 100:.1f} % de noir")


enregistrer(ChoisirCalques())
enregistrer(FusionnerCalques())
enregistrer(Agrandir())
enregistrer(Seuil())
