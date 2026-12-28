"""Nœud Palette : une liste de couleurs, chacune avec le nom du stylo qui la
trace, donnée à la main ou tirée d'une image.

Elle sort sur une flèche « palette » (un fichier `palette.json`, ses
couleurs aussi dans les métadonnées du calque) :

- la Séparation en couleurs la prend à la place de son réglage « palette »
  (une sortie par couleur) ;
- la Colorisation en propose les couleurs dans sa fenêtre « Colorier… ».

Le nom du stylo suit les calques (`meta["encre"]["stylo"]`) jusqu'au G-code,
qui l'écrit dans son en-tête (`; stylo:`) : la page du traceur cumule la
longueur écrite par stylo.
"""

import json
import math

import numpy as np
from PIL import Image

from moteur.execution import versions
from moteur.noeuds.marques import _image_8_bits
from moteur.noeuds.outils import executer_en_parallele, versions_gmic
from moteur.registre import COULEURS_MAX, Port, Reglage, TypeNoeud, enregistrer

# L'image est réduite à ce nombre de pixels avant le k-means : la palette
# n'en dépend presque pas, et le calcul reste court sur une photo de 12 Mpx
PIXELS_EXTRACTION = 1_000_000
# Une couleur trouvée à moins de cet écart du blanc (ΔE dans l'espace Lab)
# est le papier : aucun stylo ne la trace
ECART_PAPIER = 8.0


def extraire_palette(args):
    """Worker (G'MIC) : couleurs principales d'une image, comme la séparation
    en couleurs automatique (k-means dans l'espace Lab, illuminant D65, puis
    le blanc du papier ajouté : les pixels plus proches de lui ne comptent
    pour aucune couleur ; une couleur presque blanche compte aussi comme du
    papier). Les pixels transparents sont ignorés (une image détourée).
    Retourne {"couleurs": [{hex, part}] de la plus grande part à
    la plus petite, "papier": part}."""
    import gmic
    chemin, nombre = args
    with Image.open(chemin) as image:
        image.load()
    alpha = None
    if image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        alpha = image.getchannel("A")
        image = image.convert("RGB")
    image = _image_8_bits(image).convert("RGB")
    facteur = max(1, math.ceil(math.sqrt(image.width * image.height / PIXELS_EXTRACTION)))
    if facteur > 1:
        image = image.reduce(facteur)
        alpha = alpha.reduce(facteur) if alpha is not None else None
    pixels = np.asarray(image, dtype=np.float32).reshape(-1, 3)
    if alpha is not None:
        pixels = pixels[np.asarray(alpha).reshape(-1) >= 128]
    if not len(pixels):
        return {"couleurs": [], "papier": 0.0}
    # Pile G'MIC : [0] pixels en Lab, [1] palette Lab + papier, [2] index, [3] palette RGB
    g = gmic.Gmic()
    images = g.run("0")
    images[0] = gmic.Image.from_yxc(pixels[None, :, :])
    g.run(f"rgb2lab 1 +colormap. {int(nombre)},1,1 (100^0^0) a[-2,-1] x "
          "+index[0] [1],0,0 +lab2rgb[1] 1", images)
    index = images[2].to_numpy().reshape(-1).astype(np.intp)
    lab = images[1].to_numpy()[:, 0, 0, :].astype(np.float64)
    rgb = np.clip(np.rint(images[3].to_numpy()[:, 0, 0, :]), 0, 255).astype(np.uint8)
    papier = rgb.shape[0] - 1
    comptes = np.bincount(index, minlength=rgb.shape[0])
    parts, blanc = {}, int(comptes[papier])
    for k in range(papier):
        if not comptes[k]:
            continue
        if np.linalg.norm(lab[k] - lab[papier]) < ECART_PAPIER:
            blanc += int(comptes[k])
            continue
        hexa = "#" + "".join(f"{int(v):02x}" for v in rgb[k])
        parts[hexa] = parts.get(hexa, 0) + int(comptes[k])  # deux centres arrondis à la même couleur
    total = len(index)
    couleurs = [{"hex": h, "part": round(n / total, 4)} for h, n in sorted(parts.items(), key=lambda e: -e[1])]
    return {"couleurs": couleurs, "papier": round(blanc / total, 4)}


class Palette(TypeNoeud):
    id = "palette"
    parallelisme = "openmp"
    titre = "Palette"
    categorie = "Séparation"
    description = ("Une liste de couleurs, chacune avec le nom du stylo qui la trace. Branchée sur la Séparation "
                   "en couleurs, elle remplace sa palette ; sur la Colorisation, ses couleurs sont proposées "
                   "dans la fenêtre « Colorier… ». Vide, avec une image branchée, elle est tirée de l'image "
                   "comme le fait la séparation (k-means, le papier blanc et le transparent mis à part) : on "
                   "peut ensuite la figer pour la retoucher. Le nom du stylo suit les calques jusqu'au G-code, "
                   "et la page du traceur compte la longueur écrite par stylo. « Mes palettes » garde des "
                   "palettes pour toutes les toiles.")
    entrees = (Port("image", "images", "image (pour en tirer les couleurs)", multiple=False, optionnel=True,
                    transparence=True),)
    sorties = (Port("palette", "palette", "palette"),)
    reglages = (
        Reglage("couleurs", "couleurs (vide : tirées de l'image)", "stylos", [],
                aide="le nom du stylo est facultatif ; il va dans l'en-tête du G-code de cette couleur"),
        Reglage("nombre", "nombre de couleurs à tirer de l'image", "entier", 5, 2, COULEURS_MAX, 1),
    )
    fonctions = (extraire_palette,)

    def nombre_de_couleurs(self, reglages):
        return len(reglages.get("couleurs") or []) or int(reglages.get("nombre") or 0)

    def empreinte_extra(self, reglages, env):
        return {**versions_gmic(), **versions("numpy", "pillow")}

    def executer(self, ctx):
        r = ctx.reglages
        images = ctx.entrees.get("image") or []
        couleurs = [dict(c) for c in r["couleurs"]]
        if not couleurs and images:
            (trouvee,) = executer_en_parallele(extraire_palette, [(images[0]["chemin"], r["nombre"])])
            couleurs = [{"hex": c["hex"], "stylo": ""} for c in trouvee["couleurs"]]
            ctx.infos["palette"] = {"automatique": True, **trouvee}
            ctx.journal(f"   {len(couleurs)} couleurs tirées de l'image, papier {100 * trouvee['papier']:.0f} %")
            if not couleurs:
                ctx.avertir("aucune couleur trouvée : l'image est vide ou transparente")
        elif not couleurs:
            ctx.avertir("palette vide : ajoute des couleurs, ou branche une image pour les en tirer")
        with open(ctx.chemin("palette.json"), "w", encoding="utf-8") as f:
            json.dump({"couleurs": couleurs}, f, ensure_ascii=False, indent=1)
        ctx.ajouter("palette", "palette.json", "palette", {"couleurs": couleurs})


enregistrer(Palette())
