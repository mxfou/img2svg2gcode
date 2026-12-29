"""Image d'un objet 3D (nœud « Image d'un objet 3D », moteur/noeuds/trois_d.py).

1. L'objet est vu par la même caméra et le même cadrage que dans « 3D en
   traits » : avec la même vue et la même largeur, l'image tombe exactement
   sous les traits (le pixel i couvre [i, i + 1) dans leurs coordonnées).
2. Le tampon de profondeur exact de 3D en traits (traits3d.tampon_profondeur)
   donne, en chaque point d'échantillonnage (`lissage` × `lissage` par
   pixel, pour adoucir les bords), le triangle vu.
3. Sa couleur : la texture du matériau, lue au point de l'image qui tombe là
   (coordonnées interpolées avec la perspective, lecture bilinéaire, texture
   réduite d'abord si elle est bien plus fine que l'image), sinon la couleur
   du matériau ; fois les couleurs des sommets s'il y en a. Éclairée ou non
   (Lambert, la normale tournée vers l'œil, plus une lumière ambiante).
4. Sorties : l'image (fond blanc, noir ou transparent), la profondeur (le
   plus proche en blanc) et le masque de l'objet (blanc : l'objet).
"""

import math
from pathlib import Path

import numpy as np
from PIL import Image

from moteur import maillage
from moteur.noeuds import traits3d

PAQUET = 1_000_000  # points d'échantillonnage colorés à la fois (mémoire bornée)
PIXELS_MAX = 40_000_000  # points d'échantillonnage au plus (largeur × hauteur × lissage²)


def ponderations(pixels, triangles, t, x, y, perspective):
    """Poids (k, 3) des sommets du triangle `t` au point (x, y) de l'écran,
    corrigés de la perspective (la profondeur `proche` = 1 / (d + Y) varie
    linéairement à l'écran) : de quoi interpoler un attribut des sommets."""
    a, b, c = (pixels[triangles[t, i]] for i in range(3))
    d = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    plat = np.abs(d) < 1e-12
    d = np.where(plat, 1.0, d)
    l1 = ((x - a[:, 0]) * (c[:, 1] - a[:, 1]) - (y - a[:, 1]) * (c[:, 0] - a[:, 0])) / d
    l2 = ((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (b[:, 1] - a[:, 1]) * (x - a[:, 0])) / d
    poids = np.clip(np.column_stack([1 - l1 - l2, l1, l2]), 0, None)
    poids[plat] = 1 / 3
    if perspective > 0:
        poids = poids * np.column_stack([a[:, 2], b[:, 2], c[:, 2]])
    somme = poids.sum(1, keepdims=True)
    return poids / np.where(somme > 0, somme, 1)


def reduction_texture(uv, triangles_uv, pixels, triangles, vus, taille):
    """Facteur (entier ≥ 1) dont réduire une texture de `taille` (largeur,
    hauteur) : autant de texels que de points d'échantillonnage sur les
    triangles `vus`, à peu près (une texture bien plus fine que l'image
    scintillerait)."""
    coins = triangles_uv[vus]
    vus = vus[(coins >= 0).all(1)]
    if not len(vus):
        return 1
    aire_uv = _aires(uv[triangles_uv[vus]]) * taille[0] * taille[1]
    aire_ecran = _aires(pixels[triangles[vus]][:, :, :2])
    rapport = math.sqrt(aire_uv / aire_ecran) if aire_ecran > 0 else 1.0
    return max(1, int(rapport / 1.25))


def _aires(coins):
    """Somme des aires des triangles (k, 3, 2)."""
    u, v = coins[:, 1] - coins[:, 0], coins[:, 2] - coins[:, 0]
    return float(np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum() / 2)


def charger_texture(chemin, reduction):
    """Texture (h, w, 3) uint8, réduite de `reduction` (un JPEG est décodé
    directement plus petit)."""
    with Image.open(chemin) as image:
        if reduction > 1 and image.format == "JPEG":
            image.draft("RGB", (max(1, image.width // reduction), max(1, image.height // reduction)))
        cible = (max(1, image.width // reduction), max(1, image.height // reduction)) if reduction > 1 else None
        image = image.convert("RGB")
    if cible and image.size != cible:
        facteur = max(1, round(image.width / cible[0]))
        image = image.reduce(facteur) if facteur > 1 else image
    return np.asarray(image)


def echantillonner(texture, s, t):
    """Couleurs (k, 3) en 0 à 1, lecture bilinéaire, la texture répétée."""
    h, w = texture.shape[:2]
    x, y = s * w - 0.5, t * h - 0.5
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    x0, y0 = x0.astype(np.int64) % w, y0.astype(np.int64) % h
    x1, y1 = (x0 + 1) % w, (y0 + 1) % h
    haut = texture[y0, x0] * (1 - fx) + texture[y0, x1] * fx
    bas = texture[y1, x0] * (1 - fx) + texture[y1, x1] * fx
    return (haut * (1 - fy) + bas * fy) / 255


def rendre(chemin_objet, textures, dossier, r):
    """Image de l'objet `chemin_objet` (objet.npz), ses textures `textures`
    (chemin de celle de chaque matériau, ou None), écrite dans `dossier`
    (image.png, profondeur.png, masque.png). Retourne un résumé."""
    dossier = Path(dossier)
    sommets, triangles = maillage.charger(chemin_objet)
    habillage = maillage.charger_habillage(chemin_objet)
    points = maillage.normaliser(sommets)
    rotation = maillage.camera(r["azimut"], r["elevation"], r["roulis"])
    projetes = maillage.projeter(points, rotation, r["perspective"])
    cadre = maillage.cadrage(projetes, r["largeur"])
    largeur, hauteur = int(r["largeur"]), cadre[3]
    s = int(r["lissage"])
    if largeur * hauteur * s * s > PIXELS_MAX:
        raise ValueError(f"image trop grande ({largeur} × {hauteur} px, lissage {s}) : moins large, ou moins de lissage")
    # points d'échantillonnage : le pixel i couvre [i, i + 1) ; son point k est en i + (k + 0,5) / s
    pixels = maillage.en_pixels(projetes, cadre)
    pixels[:, :2] = pixels[:, :2] * s - 0.5
    l, h = largeur * s, hauteur * s
    plan = traits3d.plans(pixels, triangles)
    tampon = traits3d.tampon_profondeur(pixels, triangles, l, h, plan).ravel()
    couverts = np.flatnonzero(tampon >= 0)
    vus = np.unique(tampon[couverts])

    mode = r["rendu"]
    materiau = habillage.get("materiau")
    uv, triangles_uv = habillage.get("uv"), habillage.get("triangles_uv")
    couleurs_materiaux = habillage.get("couleurs_materiaux")
    teintes = habillage.get("teintes_materiaux")
    couleurs_sommets = habillage.get("couleurs") if mode != "gris" else None
    defaut = np.array([1.0, 1.0, 1.0] if couleurs_sommets is not None else maillage.GRIS, np.float32)
    # couleur de base de chaque matériau (NaN : celle par défaut), textures à lire
    a_lire = {}
    if mode != "gris" and materiau is not None:
        base = np.where(np.isnan(couleurs_materiaux), defaut, couleurs_materiaux).astype(np.float32)
        if uv is not None:
            for k, chemin in enumerate(textures):
                if chemin:
                    a_lire.setdefault(chemin, []).append(k)
    else:
        base = defaut[None, :]
        materiau = None
    if mode == "couleurs":
        ton = None
    else:
        lumiere = traits3d.direction_lumiere(r["lumiere_azimut"], r["lumiere_hauteur"])
        ambiance = r["ambiance"] / 100
        ton = (ambiance + (1 - ambiance) * traits3d.eclairage(points, triangles, rotation, lumiere)).astype(np.float32)

    # textures, réduites si elles sont bien plus fines que l'image
    liste, texture_de = [], np.full(len(base), -1, np.int64)  # textures lues ; celle de chaque matériau
    for chemin, materiaux_texture in a_lire.items():
        sous = vus[np.isin(materiau[vus], materiaux_texture)]
        if len(sous):
            with Image.open(chemin) as image:
                taille = image.size
            texture_de[materiaux_texture] = len(liste)
            liste.append(charger_texture(chemin, reduction_texture(uv, triangles_uv, pixels, triangles, sous, taille)))

    # en chaque point : profondeur, et couleur (texture, ou couleur du matériau ; fois celle des sommets)
    couleur = np.zeros((l * h, 3), np.float32)
    proche = np.zeros(l * h, np.float32)
    for debut in range(0, len(couverts), PAQUET):
        ici = couverts[debut:debut + PAQUET]
        t = tampon[ici]
        y, x = np.divmod(ici, l)
        proche[ici] = plan[0][t] * x + plan[1][t] * y + plan[2][t]
        c = base[materiau[t]] if materiau is not None else np.repeat(base[:1], len(t), 0)
        if couleurs_sommets is not None or liste:
            poids = ponderations(pixels, triangles, t, x.astype(np.float64), y.astype(np.float64), r["perspective"])
        if liste:
            quelle = texture_de[materiau[t]]
            quelle = np.where((triangles_uv[t] >= 0).all(1), quelle, -1)
            for i, texture in enumerate(liste):
                garder = quelle == i
                if garder.any():
                    coords = np.einsum("kj,kjc->kc", poids[garder], uv[triangles_uv[t[garder]]].astype(np.float64))
                    lu = echantillonner(texture, coords[:, 0], coords[:, 1]).astype(np.float32)
                    c[garder] = lu * teintes[materiau[t[garder]]] if teintes is not None else lu
        if couleurs_sommets is not None:
            c = c * np.einsum("kj,kjc->kc", poids, couleurs_sommets[triangles[t]])
        couleur[ici] = c
    textures_vues = len(liste)
    del liste
    if ton is not None:
        couleur[couverts] *= ton[tampon[couverts]][:, None]

    # un pixel = la moyenne de ses s × s points
    couvert = (tampon >= 0).reshape(hauteur, s, largeur, s).sum((1, 3)).astype(np.float32)
    alpha = couvert / (s * s)
    somme = couleur.reshape(hauteur, s, largeur, s, 3).sum((1, 3))
    moyenne = somme / np.maximum(couvert, 1)[:, :, None]
    if len(couverts):
        bas, haut = (float(v) for v in np.quantile(proche[couverts], [0.01, 0.99]))
        profondeur = np.where(tampon >= 0, np.clip((proche - bas) / ((haut - bas) or 1.0), 0, 1), 0).astype(np.float32)
    else:
        profondeur = np.zeros(l * h, np.float32)
    profondeur = profondeur.reshape(hauteur, s, largeur, s).sum((1, 3)) / (s * s)
    del couleur, proche, tampon

    fond = r["fond"]
    if fond == "transparent":
        rgb = np.where(couvert[:, :, None] > 0, moyenne, 1.0)
        image = np.dstack([rgb, alpha[:, :, None]])
    else:
        teinte = 1.0 if fond == "blanc" else 0.0
        image = moyenne * alpha[:, :, None] + teinte * (1 - alpha[:, :, None])
    octets = lambda v: np.clip(np.rint(v * 255), 0, 255).astype(np.uint8)
    Image.fromarray(octets(image), "RGBA" if fond == "transparent" else "RGB").save(dossier / "image.png")
    Image.fromarray(octets(profondeur), "L").save(dossier / "profondeur.png")
    Image.fromarray(octets(alpha), "L").save(dossier / "masque.png")
    return {"largeur": largeur, "hauteur": hauteur, "triangles": int(len(triangles)), "vus": int(len(vus)),
            "textures": textures_vues, "couverture": float(alpha.mean())}
