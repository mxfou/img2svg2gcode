"""Nœuds de calques : en choisir, en fusionner, les agrandir, les recaler, les
passer en noir et blanc."""

import math
import os
import shutil

import numpy as np
from PIL import Image
from scipy import ndimage, signal

from moteur.execution import versions
from moteur.noeuds.sources import PIXELS_MAX
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer, lire_groupes, lire_rangs

SEUIL_RESSEMBLANCE = 0.2  # ressemblance des bords sous laquelle le recalage est douteux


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


def _bords(image, largeur, sigma):
    """Bords d'une image en niveaux de gris réduite à `largeur` : norme du
    gradient, lissée, centrée et réduite (pour les comparer d'une image à
    l'autre, photo ou dessin au trait)."""
    hauteur = max(1, round(image.height * largeur / image.width))
    a = np.asarray(image.resize((largeur, hauteur), Image.Resampling.BOX), dtype=np.float64) / 255.0
    b = ndimage.gaussian_filter(np.hypot(ndimage.sobel(a, 0), ndimage.sobel(a, 1)), sigma)
    return (b - b.mean()) / (b.std() + 1e-9)


def _chercher(reference, image, taille_image, largeur, echelles, sigma):
    """Meilleure correspondance (score, k, dx, dy) parmi les échelles `k`
    (pixels de la référence par pixel de l'image, pour l'image de taille
    `taille_image`) : le décalage, en pixels de la référence, est celui du
    pic de la corrélation des bords."""
    bords_ref = _bords(reference, largeur, sigma)
    f = largeur / reference.width
    meilleur = None
    for k in echelles:
        w = max(8, round(taille_image[0] * k * f))
        bords = _bords(image, w, sigma)
        c = signal.fftconvolve(bords_ref, bords[::-1, ::-1], mode="full") / math.sqrt(bords.size)
        i = np.unravel_index(np.argmax(c), c.shape)
        resultat = (float(c[i]), float(k), (i[1] - (bords.shape[1] - 1)) / f, (i[0] - (bords.shape[0] - 1)) / f)
        if meilleur is None or resultat[0] > meilleur[0]:
            meilleur = resultat
    return meilleur


def _ressemblance(reference, image, taille_image, k, dx, dy, largeur, sigma):
    """Corrélation des bords des deux images calées, sur leur partie
    commune, multipliée par la part de la référence que couvre l'image :
    près de 1 pour la même image, 0,4 pour une photo et un dessin au trait
    de la même scène, moins de 0,1 sans rapport."""
    a = _bords(reference, largeur, sigma)
    surface = a.size
    f = largeur / reference.width
    b = _bords(image, max(8, round(taille_image[0] * k * f)), sigma)
    x, y = round(dx * f), round(dy * f)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(a.shape[1], x + b.shape[1]), min(a.shape[0], y + b.shape[0])
    if x1 - x0 < 2 or y1 - y0 < 2:
        return 0.0
    a, b = a[y0:y1, x0:x1], b[y0 - y:y1 - y, x0 - x:x1 - x]
    a, b = a - a.mean(), b - b.mean()
    correlation = float((a * b).sum() / (math.sqrt(float((a * a).sum() * (b * b).sum())) + 1e-9))
    return correlation * (x1 - x0) * (y1 - y0) / surface


def estimer_recalage(image, reference, marge):
    """(k, dx, dy, ressemblance) pour caler `image` sur `reference` (images
    PIL) : un pixel de l'image vaut k pixels de la référence, et son coin
    haut-gauche tombe en (dx, dy) dans la référence. Échelles cherchées :
    de celle qui fait coïncider les largeurs ou les hauteurs, à `marge` près
    (fraction), d'abord en gros (référence réduite à 300 px de large), puis
    finement (600 px). La ressemblance est celle de `_ressemblance`."""
    reference, image_l = reference.convert("L"), image.convert("L")
    taille = image_l.size
    if image_l.width > 1200:  # une seule réduction de l'image, plus rapide
        image_l = image_l.resize((1200, max(1, round(image_l.height * 1200 / image_l.width))), Image.Resampling.BOX)
    k0 = (reference.width / taille[0], reference.height / taille[1])
    gros = min(300, reference.width)
    _, k, _, _ = _chercher(reference, image_l, taille, gros,
                           np.geomspace(min(k0) * (1 - marge), max(k0) * (1 + marge), 30), 1.0)
    fin = min(600, reference.width)
    _, k, dx, dy = _chercher(reference, image_l, taille, fin, np.linspace(k * 0.96, k * 1.04, 17), 1.5)
    return k, dx, dy, _ressemblance(reference, image_l, taille, k, dx, dy, fin, 1.5)


def recadrer(image, k, dx, dy, taille_reference):
    """`image` recadrée au cadre de la référence, à sa propre résolution
    (sans rééchantillonnage) ; ce qui dépasse de l'image est blanc. Retourne
    aussi le cadre (x0, y0, largeur, hauteur) en pixels de l'image."""
    if image.mode == "1":
        image = image.convert("L")
    elif image.mode not in ("L", "RGB", "I;16", "I;16B", "I;16L"):
        image = image.convert("RGB")
    x0, y0 = round(-dx / k), round(-dy / k)
    largeur, hauteur = round(taille_reference[0] / k), round(taille_reference[1] / k)
    blanc = 65535 if image.mode.startswith("I;16") else (255 if image.mode == "L" else (255, 255, 255))
    resultat = Image.new(image.mode, (largeur, hauteur), blanc)
    resultat.paste(image, (-x0, -y0))
    return resultat, (x0, y0, largeur, hauteur)


class Recaler(TypeNoeud):
    id = "recaler"
    titre = "Recaler sur une image"
    categorie = "Calques"
    description = ("Cale des images sur une image de référence qui montre la même scène avec un autre cadrage "
                   "(un dessin refait par Venice dans un autre format, une image agrandie…) : l'échelle et le "
                   "décalage sont trouvés en comparant leurs bords, puis chaque image est recadrée au cadre "
                   "exact de la référence, à sa propre résolution (ce qui manque est blanc). Mis à la même "
                   "largeur par le G-code, leurs tracés se superposent.")
    entrees = (Port("images", "images", "images à recaler"),
               Port("reference", "images", "référence", multiple=False))
    sorties = (Port("images", "images", "images recalées"),)
    reglages = (
        Reglage("marge", "écart d'échelle cherché (%)", "reel", 30.0, 5, 80, 5,
                aide="autour de l'échelle qui fait coïncider les largeurs ou les hauteurs ; plus large : "
                     "plus long"),
    )
    fonctions = (_bords, _chercher, _ressemblance, estimer_recalage, recadrer)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "scipy", "pillow")

    def executer(self, ctx):
        references = ctx.entrees["reference"]
        if len(references) > 1:
            ctx.avertir(f"{len(references)} images de référence reçues : la première sert de référence")
        with Image.open(references[0]["chemin"]) as reference:
            reference.load()
        meta_ref = references[0]["meta"]
        for calque in ctx.entrees["images"]:
            with Image.open(calque["chemin"]) as image:
                image.load()
            k, dx, dy, ressemblance = estimer_recalage(image, reference, ctx.reglages["marge"] / 100)
            recalee, (x0, y0, largeur, hauteur) = recadrer(image, k, dx, dy, reference.size)
            recalee.save(ctx.chemin(f"{calque['nom']}.png"))
            meta = dict(calque["meta"])
            meta["largeur_source_px"] = meta_ref.get("largeur_source_px", reference.width)
            meta["hauteur_source_px"] = meta_ref.get("hauteur_source_px", reference.height)
            ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], meta)
            ctx.journal(f"   {calque['nom']} : 1 px = {k:.3f} px de la référence ; cadre de la référence : "
                        f"{largeur} × {hauteur} px à partir de ({x0}, {y0}) ; ressemblance {ressemblance:.2f}")
            if ressemblance < SEUIL_RESSEMBLANCE:
                ctx.avertir(f"{calque['nom']} : recalage incertain, les deux images se ressemblent peu "
                            f"({ressemblance:.2f}) : vérifier le résultat")


def masque_premier_plan(chemin, taille, seuil, marge):
    """Zone du sujet d'un détourage à la taille `taille` de l'image
    d'origine (tableau booléen, vrai : sujet), et l'écart de proportions
    entre les deux images ; (None, 0) si le détourage n'est pas transparent.
    Un pixel est du sujet s'il est opaque à `seuil` % au moins ; la zone est
    élargie de `marge` pixels (de l'image d'origine), pour emporter le bord
    doux du détourage."""
    with Image.open(chemin) as image:
        image.load()
        if not (image.mode in ("RGBA", "LA", "PA", "RGBa", "La")
                or (image.mode == "P" and "transparency" in image.info)):
            return None, 0.0
        alpha = image.convert("RGBA").getchannel("A")
    ecart = abs(alpha.width / alpha.height / (taille[0] / taille[1]) - 1)
    if alpha.size != tuple(taille):
        alpha = alpha.resize(tuple(taille), Image.Resampling.BILINEAR)
    sujet = np.asarray(alpha) >= seuil / 100 * 255
    if marge > 0 and sujet.any():
        # l'élargissement ne touche que le rectangle du sujet, agrandi de la marge
        lignes, colonnes = np.flatnonzero(sujet.any(axis=1)), np.flatnonzero(sujet.any(axis=0))
        m = math.ceil(marge)
        y0, y1 = max(0, lignes[0] - m), min(sujet.shape[0], lignes[-1] + m + 1)
        x0, x1 = max(0, colonnes[0] - m), min(sujet.shape[1], colonnes[-1] + m + 1)
        sujet = sujet.copy()
        sujet[y0:y1, x0:x1] = ndimage.distance_transform_edt(~sujet[y0:y1, x0:x1]) <= marge
    return sujet, ecart


def effacer_sujet(chemin, sujet):
    """L'image d'origine avec la zone `sujet` en blanc, le papier ; les
    niveaux de gris et les 16 bits sont gardés."""
    with Image.open(chemin) as image:
        image.load()
    if image.mode == "1":
        image = image.convert("L")
    elif image.mode not in ("L", "RGB", "I;16", "I;16B", "I;16L", "I"):
        image = image.convert("RGB")
    blanc = 65535 if image.mode.startswith("I") else 255 if image.mode == "L" else (255, 255, 255)
    image.paste(blanc, mask=Image.fromarray(sujet.astype(np.uint8) * 255, "L"))
    return image


class ArrierePlan(TypeNoeud):
    id = "arriere_plan"
    titre = "Arrière-plan d'un détourage"
    categorie = "Calques"
    description = ("Efface le sujet d'une image grâce à son détourage : il reste l'arrière-plan, avec du "
                   "blanc (le papier) à la place du sujet. La sortie masque donne la zone effacée, en noir "
                   "sur blanc. Le détourage doit arriver transparent, directement de Venice (Détourer, ou "
                   "Générer et Modifier avec fond transparent) ; avec plusieurs images, elles vont avec les "
                   "détourages dans l'ordre, ou toutes avec un seul.")
    entrees = (Port("images", "images", "images d'origine"),
               Port("premier_plan", "images", "détourages (transparents)", transparence=True))
    sorties = (Port("images", "images", "arrière-plans"),
               Port("masque", "images", "masques du sujet"))
    reglages = (
        Reglage("marge", "marge autour du sujet (px)", "entier", 3, 0, 100, 1,
                aide="élargit la zone effacée, pour que le bord doux du détourage ne reste pas en liseré "
                     "dans l'arrière-plan ; en pixels de l'image d'origine"),
        Reglage("seuil", "opacité du sujet (%)", "entier", 50, 1, 100, 1,
                aide="un pixel du détourage au moins aussi opaque est du sujet ; plus bas, les cheveux "
                     "et les bords flous en font partie"),
    )
    fonctions = (masque_premier_plan, effacer_sujet)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "scipy", "pillow")

    def executer(self, ctx):
        r = ctx.reglages
        images, detourages = ctx.entrees["images"], ctx.entrees["premier_plan"]
        if len(detourages) not in (1, len(images)):
            raise ValueError(f"{len(images)} images et {len(detourages)} détourages : il en faut autant, "
                             "ou un seul pour toutes les images")
        for k, calque in enumerate(images):
            detourage = detourages[k if len(detourages) > 1 else 0]
            with Image.open(calque["chemin"]) as image:
                taille = image.size
            sujet, ecart = masque_premier_plan(detourage["chemin"], taille, r["seuil"], r["marge"])
            if sujet is None:
                raise ValueError(f"{detourage['nom']} n'est pas transparent : branche le détourage de Venice "
                                 "directement, sans autre nœud entre les deux")
            if ecart > 0.01:
                ctx.avertir(f"{calque['nom']} et {detourage['nom']} n'ont pas les mêmes proportions : le "
                            "détourage ne vient sans doute pas de cette image")
            if not sujet.any():
                ctx.avertir(f"{detourage['nom']} : aucun pixel assez opaque, rien n'est effacé")
            elif sujet.all():
                ctx.avertir(f"{detourage['nom']} : aucun pixel transparent, toute l'image est effacée")
            effacer_sujet(calque["chemin"], sujet).save(ctx.chemin(f"fond_{calque['nom']}.png"))
            ctx.ajouter("images", f"fond_{calque['nom']}.png", calque["nom"], calque["meta"])
            Image.fromarray(np.where(sujet, 0, 255).astype(np.uint8), "L").save(
                ctx.chemin(f"masque_{calque['nom']}.png"))
            ctx.ajouter("masque", f"masque_{calque['nom']}.png", calque["nom"], calque["meta"])
            ctx.journal(f"   {calque['nom']} : sujet effacé sur {sujet.mean():.0%} de l'image")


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
enregistrer(Recaler())
enregistrer(ArrierePlan())
enregistrer(Seuil())
