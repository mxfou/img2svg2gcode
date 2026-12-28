"""Détourage par marques et colorisation par taches : les filtres interactifs
de G'MIC « Extract Foreground » et « Colorize », sans leur fenêtre.

Ces filtres ouvrent une fenêtre G'MIC où l'on clique des points, puis
propagent ces points dans l'image (`watershed`) : impossible ici, G'MIC
tourne sans écran sur les machines de calcul. Les marques sont donc peintes
dans la page (fenêtres « Détourer… » et « Colorier… », qui en montrent un
aperçu calculé dans le navigateur) et rangées dans un réglage du nœud
(types `marques` et `taches`, voir `moteur.registre`), aux coordonnées de
la retouche (dix-millièmes de la largeur et de la hauteur). Le nœud refait
ensuite le calcul de G'MIC à pleine résolution, avec des traits au lieu de
points :

- détourage (`x_segment`) : potentiel 1 / (1 + |∇ flou 0,2 %|²) de l'image,
  marques « garder » et « enlever » propagées ;
- colorisation (`x_colorize`) : potentiel tiré du dessin au trait (ou des
  contours de la photo), plus 1 / (1 + 0,02 × distance aux taches), chaque
  couleur propagée ; le dessin est ensuite posé sur ses couleurs (ou la
  photo garde sa luminosité).
"""

import os
import shutil

import numpy as np
from PIL import Image, ImageDraw

import img_process as ip
from moteur.execution import versions
from moteur.noeuds.outils import executer_en_parallele, meta_encre, palette_recue, q, versions_gmic
from moteur.noeuds.retouche import MODES_16_BITS
from moteur.registre import RETOUCHE_UNITE, Port, Reglage, TypeNoeud, enregistrer

# Étiquettes du détourage, comme x_segment : 1 fond, 2 premier plan
ENLEVER, GARDER = 1, 2


def dessiner_operations(operations, taille, valeur):
    """Image d'étiquettes (mode L, 0 : rien) où chaque opération est peinte
    dans l'ordre avec `valeur(operation)` ; sans anticrénelage, comme la
    retouche (trait : ligne aux jointures rondes et disque à chaque point)."""
    largeur, hauteur = taille
    image = Image.new("L", taille, 0)
    dessin = ImageDraw.Draw(image)
    for operation in operations:
        v = valeur(operation)
        coordonnees = operation["points"]
        points = [(coordonnees[k] * largeur / RETOUCHE_UNITE, coordonnees[k + 1] * hauteur / RETOUCHE_UNITE)
                  for k in range(0, len(coordonnees), 2)]
        if operation["forme"] == "zone":
            dessin.polygon(points, fill=v)
            continue
        epaisseur = max(1.0, operation["taille"] * largeur / RETOUCHE_UNITE)
        rayon = epaisseur / 2
        if len(points) > 1:
            dessin.line(points, fill=v, width=max(1, round(epaisseur)), joint="curve")
        for x, y in points:
            dessin.ellipse((x - rayon, y - rayon, x + rayon, y + rayon), fill=v)
    return image


def _taille(chemin):
    with Image.open(chemin) as image:
        return image.size


def _image_8_bits(image):
    """L ou RGB en 8 bits (une image 16 bits est ramenée sur 0-255)."""
    if image.mode in MODES_16_BITS:
        valeurs = np.asarray(image, dtype=np.float64) / 257
        return Image.fromarray(np.clip(np.rint(valeurs), 0, 255).astype(np.uint8))
    if image.mode not in ("L", "RGB"):
        return image.convert("L" if image.mode in ("1", "LA", "La") else "RGB")
    return image


# ---------------------------------------------------------------------------
# Détourage
# ---------------------------------------------------------------------------
def masque_detourage(args):
    """Worker (G'MIC) : masque du détourage (255 : gardé) écrit dans
    `sortie` ; retourne la part gardée (de 0 à 1)."""
    import gmic
    chemin, etiquettes, sortie, dilatation, adoucir = args
    commande = (f"input {q(chemin)} to_rgb input {q(etiquettes)} "
                f'+b[0] 0.2% gradient_norm. f. "1/(1+i^2)" watershed[1] [2] keep[1] -. 1 *. 255')
    if dilatation > 0:
        commande += f" dilate. {1 + 2 * dilatation}"
    elif dilatation < 0:
        commande += f" erode. {1 - 2 * dilatation}"
    if adoucir > 0:
        commande += f" b. {adoucir:g}"
    gmic.Gmic().run(f"{commande} c. 0,255 output. {q(sortie)},uchar")
    with Image.open(sortie) as masque:
        return float(np.asarray(masque.convert("L"), dtype=np.float64).mean() / 255)


def poser_masque(chemin, masque, fond):
    """L'image reçue avec `masque` : transparente là où il est noir, ou
    blanche (le papier)."""
    with Image.open(chemin) as image:
        image.load()
    if fond == "transparent":
        image = _image_8_bits(image)
        image = image.convert("LA" if image.mode == "L" else "RGBA")
        image.putalpha(masque)
        return image
    if image.mode in MODES_16_BITS:
        valeurs = np.asarray(image, dtype=np.float64)
        garde = np.asarray(masque, dtype=np.float64) / 255
        return Image.fromarray(np.clip(np.rint(valeurs * garde + 65535 * (1 - garde)), 0, 65535).astype(np.uint16))
    image = _image_8_bits(image)
    blanc = Image.new(image.mode, image.size, 255 if image.mode == "L" else (255, 255, 255))
    return Image.composite(image, blanc, masque)


class Detourage(TypeNoeud):
    id = "detourage"
    parallelisme = "openmp"
    titre = "Détourage par marques"
    categorie = "Calques"
    description = ("Le filtre « Extract Foreground » de G'MIC, sans sa fenêtre : quelques traits grossiers "
                   "sur ce qui est à garder et sur ce qui est à enlever, et le bord exact est trouvé tout seul, "
                   "en suivant les contours de l'image. Ce qui est enlevé devient transparent (ou blanc). "
                   "Les marques se peignent dans la fenêtre « Détourer… », qui en montre l'aperçu ; les nœuds "
                   "d'avant doivent être calculés.")
    entrees = (Port("image", "images", "image à détourer", multiple=False),)
    sorties = (Port("image", "images", "image détourée"), Port("masque", "images", "masque (blanc : gardé)"))
    reglages = (
        Reglage("marques", "marques", "marques", [],
                aide="peintes dans la fenêtre « Détourer… » ; Annuler / Rétablir y défont une marque"),
        Reglage("fond", "ce qui est enlevé devient", "option", "transparent",
                choix=(("transparent", "transparent"), ("blanc", "blanc (le papier)"))),
        Reglage("dilatation", "élargir (+) ou rétrécir (−) la zone gardée (px)", "entier", 0, -32, 32, 1),
        Reglage("adoucir", "adoucir les bords (px)", "reel", 0.0, 0, 50, 0.5,
                aide="0 : bords nets ; en pixels de l'image reçue"),
    )
    fonctions = (dessiner_operations, _image_8_bits, masque_detourage, poser_masque)

    def empreinte_extra(self, reglages, env):
        return {**versions_gmic(), **versions("numpy", "pillow")}

    def executer(self, ctx):
        r = ctx.reglages
        images = ctx.entrees["image"]
        if len(images) != 1:
            raise ValueError(f"{self.titre} : une seule image attendue, {len(images)} reçues")
        image = images[0]
        taille = _taille(image["chemin"])
        etiquettes = dessiner_operations(r["marques"], taille,
                                         lambda op: {"garder": GARDER, "enlever": ENLEVER}.get(op["effet"], 0))
        presentes = set(np.unique(np.asarray(etiquettes)).tolist())
        if GARDER not in presentes:
            if ENLEVER in presentes:
                ctx.avertir("aucune marque « garder » : toute l'image est enlevée")
            else:
                ctx.avertir("aucune marque : l'image est gardée entière")
            masque = Image.new("L", taille, 0 if ENLEVER in presentes else 255)
            masque.save(ctx.chemin("masque.png"))
            garde = 0.0 if ENLEVER in presentes else 1.0
        else:
            dossier = ctx.dossier / ".detourage"
            dossier.mkdir()
            etiquettes.save(dossier / "etiquettes.png")
            (garde,) = executer_en_parallele(masque_detourage, [(
                image["chemin"], str(dossier / "etiquettes.png"), ctx.chemin("masque.png"), r["dilatation"],
                r["adoucir"])])
            shutil.rmtree(dossier, ignore_errors=True)
            if ENLEVER not in presentes:
                ctx.avertir("aucune marque « enlever » : toute l'image est gardée")
        with Image.open(ctx.chemin("masque.png")) as masque:
            resultat = poser_masque(image["chemin"], masque.convert("L"), r["fond"])
        resultat.save(ctx.chemin(f"{image['nom']}.png"))
        ctx.ajouter("image", f"{image['nom']}.png", image["nom"], image["meta"])
        ctx.ajouter("masque", "masque.png", "masque", image["meta"])
        ctx.infos["garde"] = round(garde, 4)
        ctx.journal(f"   {len(r['marques'])} marques, {garde:.1%} de l'image gardée")


enregistrer(Detourage())


# ---------------------------------------------------------------------------
# Colorisation
# ---------------------------------------------------------------------------
def couleurs_des_taches(operations):
    """Couleurs des taches, dans l'ordre de leur première apparition."""
    couleurs = []
    for operation in operations:
        if operation["effet"] == "couleur" and operation["couleur"] not in couleurs:
            couleurs.append(operation["couleur"])
    return couleurs


def propager_couleurs(args):
    """Worker (G'MIC) : chaque tache propagée dans l'image ; écrit le gris
    de l'image (`gris`) et les étiquettes propagées (`sortie`, 1 à N)."""
    import gmic
    chemin, etiquettes, gris, sortie, entree = args
    if entree == "photo":
        potentiel = ("+gradient_norm[0] n. 0,255 normalize_local. 3,3 *. -1 n. 0,255 b. 0.05% n. 0,1 sqr. "
                     "+b. 0.5% n[-2,-1] 0,1 min[-2,-1]")
    else:  # dessin au trait : le papier d'abord, les traits épaissis en dernier
        potentiel = "+n[0] 0,1 ^. 5 repeat 4 { +b. 0.5% min[-2,-1] }"
    gmic.Gmic().run(
        f"input {q(chemin)} to_rgb luminance. n. 0,255 input {q(etiquettes)} {potentiel} "
        # près d'une tache, la propagation passe d'abord
        '+!=[1] 0 distance. 1 *. 0.02 +. 1 ^. -1 +[-2,-1] '
        f"watershed[1] [2] rm[2] output[0] {q(gris)},uchar output[1] {q(sortie)},uchar")


def coloriser(gris, etiquettes, couleurs, entree):
    """(image colorisée, aplats) : `etiquettes` (1 à N) prennent leurs
    `couleurs` ; le dessin au trait est posé sur ses couleurs (multiplié),
    la photo garde sa luminosité."""
    palette = np.array([[255, 255, 255]] + [[int(c[k:k + 2], 16) for k in (1, 3, 5)] for c in couleurs],
                       dtype=np.uint8)
    aplats = Image.fromarray(palette[np.asarray(etiquettes)])
    if entree == "photo":
        _, cb, cr = aplats.convert("YCbCr").split()
        image = Image.merge("YCbCr", (gris, cb, cr)).convert("RGB")
    else:
        valeurs = np.asarray(aplats, dtype=np.float64) * (np.asarray(gris, dtype=np.float64)[..., None] / 255)
        image = Image.fromarray(np.clip(np.rint(valeurs), 0, 255).astype(np.uint8))
    return image, aplats


class Colorisation(TypeNoeud):
    id = "colorisation"
    parallelisme = "openmp"
    titre = "Colorisation par taches"
    categorie = "Séparation"
    description = ("Le filtre « Colorize » de G'MIC, sans sa fenêtre : quelques taches de couleur posées sur un "
                   "dessin au trait (ou une photo en noir et blanc) s'étendent jusqu'aux traits. Donne l'image "
                   "colorisée, ses aplats, et une zone par couleur, prête pour le remplissage et le G-code de "
                   "son stylo. Les taches se peignent dans la fenêtre « Colorier… », qui en montre l'aperçu ; "
                   "les nœuds d'avant doivent être calculés. Un nœud Palette branché y propose ses couleurs, et "
                   "le nom de leur stylo suit leurs zones jusqu'au G-code.")
    entrees = (Port("image", "images", "dessin au trait ou photo", multiple=False),
               Port("palette", "palette", "palette proposée", multiple=False, optionnel=True))
    sorties = (Port("image", "images", "image colorisée"), Port("aplats", "images", "aplats de couleur"),
               Port("zones", "images", "une zone par couleur"))
    reglages = (
        Reglage("taches", "taches de couleur", "taches", [],
                aide="peintes dans la fenêtre « Colorier… » ; Annuler / Rétablir y défont une tache"),
        Reglage("entree", "l'image reçue est", "option", "trait",
                choix=(("trait", "un dessin au trait (les couleurs s'arrêtent aux traits)"),
                       ("photo", "une photo en noir et blanc (elle garde sa luminosité)"))),
    )
    fonctions = (dessiner_operations, couleurs_des_taches, propager_couleurs, coloriser, palette_recue, meta_encre)

    def empreinte_extra(self, reglages, env):
        return {**versions_gmic(), **versions("numpy", "pillow")}

    def executer(self, ctx):
        r = ctx.reglages
        images = ctx.entrees["image"]
        if len(images) != 1:
            raise ValueError(f"{self.titre} : une seule image attendue, {len(images)} reçues")
        image = images[0]
        couleurs = couleurs_des_taches(r["taches"])
        stylos = {c["hex"]: c["stylo"] for c in palette_recue(ctx) or [] if c["stylo"]}
        rang = {c: k for k, c in enumerate(couleurs, 1)}
        taille = _taille(image["chemin"])
        etiquettes = dessiner_operations(r["taches"], taille, lambda op: rang.get(op.get("couleur"), 0))
        dossier = ctx.dossier / ".colorisation"
        dossier.mkdir()
        if not couleurs or not np.asarray(etiquettes).any():
            ctx.avertir("aucune tache de couleur : l'image reste sur du blanc")
            couleurs = []
            with Image.open(image["chemin"]) as source:
                gris = _image_8_bits(source).convert("L")
            propagees = Image.new("L", taille, 0)
        else:
            etiquettes.save(dossier / "etiquettes.png")
            executer_en_parallele(propager_couleurs, [(
                image["chemin"], str(dossier / "etiquettes.png"), str(dossier / "gris.png"),
                str(dossier / "propagees.png"), r["entree"])])
            with Image.open(dossier / "gris.png") as g, Image.open(dossier / "propagees.png") as p:
                gris, propagees = g.convert("L"), p.convert("L")
        shutil.rmtree(dossier, ignore_errors=True)
        resultat, aplats = coloriser(gris, propagees, couleurs, r["entree"])
        resultat.save(ctx.chemin(f"{image['nom']}.png"))
        aplats.save(ctx.chemin("aplats.png"))
        ctx.ajouter("image", f"{image['nom']}.png", image["nom"], image["meta"])
        ctx.ajouter("aplats", "aplats.png", "aplats", image["meta"])
        valeurs = np.asarray(propagees)
        parts = []
        for k, hexa in enumerate(couleurs, 1):
            zone = valeurs == k
            if not zone.any():
                continue
            rgb = tuple(int(hexa[j:j + 2], 16) for j in (1, 3, 5))
            nom = ip.nom_couleur(k, rgb)
            # comme une carte de densité : noir où la couleur est posée, blanc ailleurs
            Image.fromarray(np.where(zone, 0, 255).astype(np.uint8)).save(ctx.chemin(f"{nom}.png"))
            ctx.ajouter("zones", f"{nom}.png", nom, {**image["meta"], "encre": meta_encre(nom, hexa, stylos)})
            parts.append({"hex": hexa, "part": round(float(zone.mean()), 4)})
        ctx.infos["couleurs"] = parts
        ctx.journal(f"   {len(r['taches'])} taches, {len(parts)} couleurs")


enregistrer(Colorisation())
