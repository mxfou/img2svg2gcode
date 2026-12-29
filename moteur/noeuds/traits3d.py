"""Dessin au trait d'un objet 3D (nœud « 3D en traits », moteur/noeuds/trois_d.py).

1. Le maillage (normalisé dans une sphère de rayon 1) est vu par la caméra
   de moteur/maillage.py, et mis en pixels.
2. Les lignes à tracer sont choisies : arêtes vives et contours, fil de fer
   (toutes les arêtes), contour seul, ou tranches (intersections avec des
   plans parallèles, autant que la densité choisie).
3. Lignes cachées : un tampon de profondeur donne, en chaque pixel, le
   triangle le plus proche de l'œil (`tampon_profondeur`, en numpy : le
   `object3d` de G'MIC, essayé d'abord, se trompe sur les grands triangles
   en lame des fichiers de CAO). Le long de chaque trait, tous les 0,5 px, un point est
   visible si le triangle vu autour de lui (3 × 3 pixels) est l'un des
   siens, ou s'il est au moins aussi près de l'œil que ce triangle (à un
   pixel près). Les morceaux cachés vont sur une sortie à part.
4. Ombres en hachures : le ton d'un pixel est l'éclairage (Lambert, les deux
   faces) du triangle vu ; chaque palier ajoute des droites croisées là où
   le ton est plus sombre que son seuil.
5. Les segments bout à bout sont réunis en polylignes, écrites en morceaux
   d'au moins 1,05 mm : le G-code retire les segments plus courts que son
   nettoyage (1 mm par défaut).

"""

import math
import shutil
from pathlib import Path

import numpy as np
from scipy import ndimage

from moteur import maillage
from moteur.noeuds.remplissage import LONGUEUR_MORCEAU_MM, _chemin_svg, _nombre, droites, garder_parties, morceaux

PAS = 0.5                 # px : lecture de la visibilité et des tons le long des traits
PIXELS_PAR_PAQUET = 4_000_000  # tampon de profondeur : pixels traités à la fois (mémoire bornée)
SEGMENTS_MAX = 400_000    # garde-fou : un dessin plus chargé serait trop long à tracer et à préparer
LARGEUR_DEFAUT_MM = 200.0  # largeur du dessin supposée sans entrée « taille » (celle du G-code par défaut)
ANGLES_HACHURES = (45.0, -45.0, 0.0, 90.0)


# ---------------------------------------------------------------------------
# Lignes
# ---------------------------------------------------------------------------
def tranches(points, triangles, axe, nombre):
    """Intersections du maillage avec `nombre` plans perpendiculaires à
    l'axe `axe` (0 : X, 1 : Y, 2 : Z), régulièrement espacés : segments
    (k, 2, 3) et triangle de chacun (k,). Le point coupé sur une arête est
    calculé de la même façon pour ses deux triangles : les segments voisins
    se rejoignent exactement."""
    valeurs = points[:, axe]
    bas, haut = float(valeurs.min()), float(valeurs.max())
    vide = np.empty((0, 2, 3)), np.empty(0, np.int64)
    if haut - bas <= 0 or not len(triangles):
        return vide
    pas = (haut - bas) / nombre
    c0 = bas + pas / 2
    tv = valeurs[triangles]
    # niveau c coupé par un triangle si un sommet est dessous (v < c) et un autre pas
    k0 = np.maximum(np.floor((tv.min(1) - c0) / pas).astype(np.int64) + 1, 0)
    k1 = np.minimum(np.ceil((tv.max(1) - c0) / pas).astype(np.int64) - 1, nombre - 1)
    n = np.maximum(k1 - k0 + 1, 0)
    total = int(n.sum())
    if total > 4 * SEGMENTS_MAX:
        raise ValueError(f"trop de tranches pour ce maillage ({total} segments) : en demander moins")
    if not total:
        return vide
    t = np.repeat(np.arange(len(triangles)), n)
    k = k0[t] + np.arange(total) - np.repeat(np.cumsum(n) - n, n)
    c = c0 + k * pas
    sommets = triangles[t]
    dessous = valeurs[sommets] < c[:, None]
    bouts = ((0, 1), (1, 2), (2, 0))
    coupees = np.stack([dessous[:, a] != dessous[:, b] for a, b in bouts], 1)
    garder = coupees.sum(1) == 2
    sommets, coupees, c, t = sommets[garder], coupees[garder], c[garder], t[garder]
    premiere = np.argmax(coupees, 1)
    seconde = 2 - np.argmax(coupees[:, ::-1], 1)

    def point(arete):
        a = np.array([bouts[e][0] for e in range(3)])[arete]
        b = np.array([bouts[e][1] for e in range(3)])[arete]
        i = sommets[np.arange(len(sommets)), a]
        j = sommets[np.arange(len(sommets)), b]
        i, j = np.minimum(i, j), np.maximum(i, j)  # le même calcul pour les deux triangles de l'arête
        s = (c - valeurs[i]) / (valeurs[j] - valeurs[i])
        return points[i] + s[:, None] * (points[j] - points[i])

    return np.stack([point(premiere), point(seconde)], 1), t


def aretes_a_tracer(points, triangles, table, pixels, style, angle, contours):
    """Masque des arêtes à tracer selon le style."""
    tout = np.ones(len(table["sommets"]), bool)
    contour = maillage.silhouettes(pixels, table)
    if style == "fil":
        return tout
    if style == "aretes":
        return maillage.aretes_vives(points, triangles, angle, table) | contour
    if style == "contour" or contours:
        return contour
    return ~tout


# ---------------------------------------------------------------------------
# Tampon d'identifiants et visibilité
# ---------------------------------------------------------------------------
def tampon_profondeur(pixels, triangles, largeur, hauteur, plan, morceau=PIXELS_PAR_PAQUET):
    """Numéro du triangle le plus proche de l'œil au centre de chaque pixel
    ([y, x], -1 : rien). Chaque triangle est découpé en rangées de pixels,
    chaque rangée en pixels, par paquets d'environ `morceau` pixels (tout
    vectorisé) ; la profondeur est lue sur le plan du triangle (`plans`), et
    le plus proche l'emporte. Exact, quelle que soit la forme des triangles
    (les longues lames des fichiers de CAO comprises)."""
    pa, pb, pc, _ = plan
    proche = np.full(largeur * hauteur, -np.inf)
    ident = np.full(largeur * hauteur, -1, np.int64)
    xs, ys = pixels[triangles, 0], pixels[triangles, 1]
    y0 = np.maximum(np.ceil(ys.min(1)), 0).astype(np.int64)
    y1 = np.minimum(np.floor(ys.max(1)), hauteur - 1).astype(np.int64)
    rangs = np.maximum(y1 - y0 + 1, 0)
    aire = np.abs((xs[:, 1] - xs[:, 0]) * (ys[:, 2] - ys[:, 0]) - (ys[:, 1] - ys[:, 0]) * (xs[:, 2] - xs[:, 0])) / 2
    estimation = np.cumsum(aire + np.ptp(xs, 1) + rangs + 1)
    debut = 0
    while debut < len(triangles):
        deja = estimation[debut - 1] if debut else 0.0
        fin = min(max(int(np.searchsorted(estimation, deja + morceau, "right")), debut + 1), len(triangles))
        t = np.arange(debut, fin)
        debut = fin
        n = rangs[t]
        if not n.sum():
            continue
        tr = np.repeat(t, n)
        y = (y0[tr] + np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)).astype(np.float64)
        gauche, droite = np.full(len(tr), np.inf), np.full(len(tr), -np.inf)
        for a, b in ((0, 1), (1, 2), (2, 0)):
            xa, ya, xb, yb = xs[tr, a], ys[tr, a], xs[tr, b], ys[tr, b]
            croise = ((ya <= y) & (y <= yb)) | ((yb <= y) & (y <= ya))
            plat = yb == ya
            x = np.where(plat, np.minimum(xa, xb), xa + (y - ya) / np.where(plat, 1.0, yb - ya) * (xb - xa))
            x_droite = np.where(plat, np.maximum(xa, xb), x)
            gauche = np.where(croise, np.minimum(gauche, x), gauche)
            droite = np.where(croise, np.maximum(droite, x_droite), droite)
        x0 = np.maximum(np.ceil(gauche - 1e-9), 0).astype(np.int64)
        x1 = np.minimum(np.floor(droite + 1e-9), largeur - 1).astype(np.int64)
        k = np.maximum(x1 - x0 + 1, 0)
        if not k.sum():
            continue
        rang = np.repeat(np.arange(len(tr)), k)
        x = x0[rang] + np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k)
        yy = y[rang].astype(np.int64)
        tri = tr[rang]
        z = pa[tri] * x + pb[tri] * yy + pc[tri]
        pixel = yy * largeur + x
        np.maximum.at(proche, pixel, z)
        gagne = z >= proche[pixel]
        ident[pixel[gagne]] = tri[gagne]
    return ident.reshape(hauteur, largeur)


def plans(pixels, triangles):
    """Pour chaque triangle, son plan à l'écran : proche = A x + B y + C, et la
    tolérance d'un pixel et demi (pente du plan)."""
    a, b, c = pixels[triangles[:, 0]], pixels[triangles[:, 1]], pixels[triangles[:, 2]]
    n = np.cross(b - a, c - a)
    etendue = float(np.ptp(pixels[:, 2])) or 1.0
    plat = np.abs(n[:, 2]) < 1e-12 * max(1.0, float(np.abs(n[:, :2]).max(initial=0)))
    nz = np.where(plat, 1.0, n[:, 2])
    pa, pb = np.where(plat, 0.0, -n[:, 0] / nz), np.where(plat, 0.0, -n[:, 1] / nz)
    pc = np.where(plat, np.maximum(np.maximum(a[:, 2], b[:, 2]), c[:, 2]), a[:, 2] - pa * a[:, 0] - pb * a[:, 1])
    tolerance = 1.5 * np.hypot(pa, pb) + 1e-6 * etendue
    return pa, pb, pc, tolerance


def visibilite(tampon, plan):
    """Fonction (x, y, proche, faces) → visible : le triangle vu dans le
    voisinage 3 × 3 est l'un des `faces` du trait, ou le point est au moins
    aussi près que lui (à la tolérance près), ou rien n'est vu."""
    pa, pb, pc, tolerance = plan
    hauteur, largeur = tampon.shape

    def visible(x, y, proche, faces):
        ok = np.zeros(len(x), bool)
        xi, yi = np.rint(x).astype(np.int64), np.rint(y).astype(np.int64)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                t = tampon[np.clip(yi + dy, 0, hauteur - 1), np.clip(xi + dx, 0, largeur - 1)]
                vu = t >= 0
                tt = np.where(vu, t, 0)
                surface = pa[tt] * x + pb[tt] * y + pc[tt]
                ok |= ~vu | (t == faces[:, 0]) | (t == faces[:, 1]) | (proche >= surface - tolerance[tt])
        return ok
    return visible


def _echantillons(debuts, fins, pas):
    longueurs = np.hypot(fins[:, 0] - debuts[:, 0], fins[:, 1] - debuts[:, 1])
    n = np.maximum(2, np.ceil(longueurs / pas).astype(np.int64) + 1)
    seg = np.repeat(np.arange(len(debuts)), n)
    j = np.arange(len(seg)) - np.repeat(np.cumsum(n) - n, n)
    t = j / (n[seg] - 1)
    points = debuts[seg] + t[:, None] * (fins[seg] - debuts[seg])
    return points, seg, j, n


def _parties(points, ok, seg, j, n):
    """Parties (k, 4) des segments échantillonnés où `ok`, coupées aux échantillons."""
    premier, dernier = j == 0, j == n[seg] - 1
    precedent = np.r_[False, ok[:-1]] & ~premier
    suivant = np.r_[ok[1:], False] & ~dernier
    debuts, fins = np.nonzero(ok & ~precedent)[0], np.nonzero(ok & ~suivant)[0]
    parties = np.column_stack([points[debuts, 0], points[debuts, 1], points[fins, 0], points[fins, 1]])
    return parties[fins > debuts]


def decouper(debuts, fins, faces, visible=None):
    """(parties visibles, parties cachées), (k, 4) chacune, des segments à
    l'écran `debuts`, `fins` ((n, 3) : x, y, proche) ; sans `visible`, tout
    est visible."""
    if visible is None or not len(debuts):
        return np.column_stack([debuts[:, :2], fins[:, :2]]), np.empty((0, 4))
    points, seg, j, n = _echantillons(debuts, fins, PAS)
    ok = visible(points[:, 0], points[:, 1], points[:, 2], faces[seg])
    return _parties(points, ok, seg, j, n), _parties(points, ~ok, seg, j, n)


# ---------------------------------------------------------------------------
# Ombres en hachures
# ---------------------------------------------------------------------------
def direction_lumiere(azimut, hauteur):
    """Direction vers la lumière, dans le repère de la vue (X à droite, Y vers
    le loin, Z en haut) : azimut 0 = de face, négatif = depuis la gauche."""
    a, h = math.radians(azimut), math.radians(hauteur)
    return np.array([math.sin(a) * math.cos(h), -math.cos(a) * math.cos(h), math.sin(h)])


def eclairage(points, triangles, rotation, lumiere):
    """Ton de chaque triangle (0 noir, 1 blanc) : éclairage de Lambert de sa
    face vue, la normale tournée vers l'œil (l'orientation des faces d'un
    fichier n'est pas toujours cohérente)."""
    n = maillage.normales(points, triangles) @ rotation.T
    n = np.where(n[:, 1:2] > 0, -n, n)  # Y s'éloigne de l'œil
    return np.clip(n @ lumiere, 0, 1)


def hachures(tampon, tons, paliers, espacement):
    """Segments (k, 4) des hachures : le palier p (de 1 à `paliers`) trace des
    droites à ANGLES_HACHURES[p - 1], espacées de `espacement` px, là où le
    ton (0 noir, 1 blanc) est sous p / (paliers + 1) en partant du plus
    clair."""
    hauteur, largeur = tampon.shape
    objet = tampon >= 0
    ton = np.where(objet, tons[np.maximum(tampon, 0)], 0.0)
    # lissé à l'intérieur de l'objet : des zones nettes au lieu de l'escalier des triangles
    sigma = max(0.5, espacement / 3)
    poids = ndimage.gaussian_filter(objet.astype(np.float64), sigma)
    ton = np.where(objet, ndimage.gaussian_filter(ton, sigma) / np.maximum(poids, 1e-9), 1.0)
    cadre = np.array([[0, 0, largeur, 0], [largeur, 0, largeur, hauteur], [largeur, hauteur, 0, hauteur],
                      [0, hauteur, 0, 0]], float)
    resultat = []
    for p in range(1, paliers + 1):
        seuil = 1 - p / (paliers + 1)
        lignes = droites(cadre, ANGLES_HACHURES[(p - 1) % len(ANGLES_HACHURES)], espacement, espacement / 2)

        def sombre(x, y, seuil=seuil):
            xi = np.clip(np.floor(x).astype(np.int64), 0, largeur - 1)
            yi = np.clip(np.floor(y).astype(np.int64), 0, hauteur - 1)
            return ton[yi, xi] < seuil
        resultat.append(garder_parties(lignes, sombre, PAS))
    return np.concatenate(resultat) if resultat else np.empty((0, 4))


# ---------------------------------------------------------------------------
# Polylignes et SVG
# ---------------------------------------------------------------------------
def enchainer(segments, precision=1e-3):
    """Polylignes ((k, 2) chacune) : les segments dont les bouts se touchent
    (à `precision` px près) sont mis bout à bout, sauf aux carrefours."""
    if not len(segments):
        return []
    points = segments.reshape(-1, 2)
    cles = np.round(points / precision).astype(np.int64)
    _, premiers, noeuds = np.unique(cles, axis=0, return_index=True, return_inverse=True)
    noeuds = noeuds.reshape(-1, 2)
    coordonnees = points[premiers]
    voisins = [[] for _ in range(len(premiers))]
    for s, (a, b) in enumerate(noeuds.tolist()):
        voisins[a].append(s)
        if b != a:
            voisins[b].append(s)
    vu = bytearray(len(segments))
    polylignes = []
    for depart in range(len(segments)):
        if vu[depart]:
            continue
        vu[depart] = 1
        chaine = [int(noeuds[depart, 0]), int(noeuds[depart, 1])]
        for _ in range(2):  # prolongée d'un côté, puis de l'autre
            while True:
                bout = chaine[-1]
                if len(voisins[bout]) != 2:
                    break
                suivant = next((s for s in voisins[bout] if not vu[s]), None)
                if suivant is None:
                    break
                vu[suivant] = 1
                a, b = noeuds[suivant]
                chaine.append(int(b if a == bout else a))
            chaine.reverse()
        polylignes.append(coordonnees[chaine])
    return polylignes


def ecrire_svg(chemin, largeur, hauteur, segments, polylignes):
    """SVG lisible par le nœud G-code : largeur et hauteur sans unité sur la
    balise <svg>, un seul chemin noir."""
    with open(chemin, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" standalone="yes"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{_nombre(largeur)}" height="{_nombre(hauteur)}">\n')
        if len(segments) or polylignes:
            f.write(f'<path style="stroke:#000000; fill:none;" d="{_chemin_svg(segments, polylignes)}"/>\n')
        f.write("</svg>\n")


def _polylignes(segments, longueur):
    return [m for p in enchainer(segments) if (m := morceaux(p, longueur)) is not None]


def _longueur(segments, polylignes):
    total = float(np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1]).sum()) if len(segments) else 0.0
    return total + sum(float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in polylignes)


# ---------------------------------------------------------------------------
# Le calcul complet
# ---------------------------------------------------------------------------
def mm_par_pixel(taille, largeur, hauteur):
    """Millimètres par pixel du tracé, comme les comptera le G-code (voir
    GCode.facteur) ; sans taille, la largeur par défaut du G-code."""
    if not taille:
        return LARGEUR_DEFAUT_MM / largeur
    mode, valeur = taille.get("taille_mode"), float(taille.get("taille_valeur") or 0)
    if mode == "hauteur_mm":
        return valeur / hauteur
    if mode == "mm_par_px":
        return valeur
    return valeur / largeur


def dessiner(chemin_objet, dossier, r, taille=None):
    """Dessin au trait de l'objet `chemin_objet` (objet.npz), écrit dans
    `dossier` (traits.svg, ombres.svg si à part, caches.svg). Retourne un
    résumé : taille, nombres de segments et longueurs (px) par fichier."""
    dossier = Path(dossier)
    sommets, triangles = maillage.charger(chemin_objet)
    points = maillage.normaliser(sommets)
    rotation = maillage.camera(r["azimut"], r["elevation"], r["roulis"])
    projetes = maillage.projeter(points, rotation, r["perspective"])
    cadre = maillage.cadrage(projetes, r["largeur"])
    largeur, hauteur = int(r["largeur"]), cadre[3]
    pixels = maillage.en_pixels(projetes, cadre)

    # lignes : arêtes choisies, et tranches
    table = maillage.aretes(triangles)
    choisies = aretes_a_tracer(points, triangles, table, pixels, r["style"], r["angle"], r["contours"])
    paires = table["sommets"][choisies]
    debuts, fins, faces = pixels[paires[:, 0]], pixels[paires[:, 1]], table["faces"][choisies]
    if r["style"] == "tranches":
        axes = {"x": (1,), "y": (0,), "xy": (1, 0), "z": (2,), "xyz": (1, 0, 2)}[r["direction"]]
        for axe in axes:
            segments, t = tranches(points, triangles, axe, int(r["tranches"]))
            if len(segments):
                bouts = [maillage.en_pixels(maillage.projeter(segments[:, k], rotation, r["perspective"]), cadre)
                         for k in (0, 1)]
                debuts, fins = np.concatenate([debuts, bouts[0]]), np.concatenate([fins, bouts[1]])
                faces = np.concatenate([faces, np.column_stack([t, np.full(len(t), -1)])])
    if len(debuts) > SEGMENTS_MAX:
        raise ValueError(f"{len(debuts)} segments à tracer, {SEGMENTS_MAX} au plus : moins de tranches, "
                         "un angle d'arêtes vives plus grand, ou un autre style")

    # lignes cachées et ombres : le tampon de profondeur
    tampon, plan = None, plans(pixels, triangles)
    if r["caches"] or r["ombres"]:
        tampon = tampon_profondeur(pixels, triangles, largeur, hauteur, plan)
    visible = visibilite(tampon, plan) if r["caches"] else None
    vus, caches = decouper(debuts, fins, faces, visible)
    ombres = np.empty((0, 4))
    if r["ombres"]:
        tons = eclairage(points, triangles, rotation, direction_lumiere(r["lumiere_azimut"], r["lumiere_hauteur"]))
        ombres = hachures(tampon, tons, int(r["paliers"]), float(r["espacement"]))
    del tampon

    mm_px = mm_par_pixel(taille, largeur, hauteur)
    longueur = LONGUEUR_MORCEAU_MM / mm_px
    sorties = {}
    traits = _polylignes(vus, longueur)
    a_part = r["ombres"] and r["ombres_stylo"]
    ecrire_svg(dossier / "traits.svg", largeur, hauteur, np.empty((0, 4)) if a_part else ombres, traits)
    sorties["traits"] = {"segments": int(len(vus) + (0 if a_part else len(ombres))),
                         "longueur": _longueur(np.empty((0, 4)) if a_part else ombres, traits)}
    if a_part:
        ecrire_svg(dossier / "ombres.svg", largeur, hauteur, ombres, [])
        sorties["ombres"] = {"segments": int(len(ombres)), "longueur": _longueur(ombres, [])}
    if len(caches):
        polylignes = _polylignes(caches, longueur)
        ecrire_svg(dossier / "caches.svg", largeur, hauteur, np.empty((0, 4)), polylignes)
        sorties["caches"] = {"segments": int(len(caches)), "longueur": _longueur(np.empty((0, 4)), polylignes)}
    shutil.rmtree(dossier / ".trois_d", ignore_errors=True)
    return {"largeur": largeur, "hauteur": hauteur, "mm_par_px": mm_px, "triangles": int(len(triangles)),
            "sorties": sorties}
