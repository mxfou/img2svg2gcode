"""Maillages 3D : lecture des fichiers STL (binaires ou ASCII) et OBJ,
soudure des sommets, arêtes, caméra et aperçus.

Un maillage est un couple (sommets (n, 3) float64, triangles (m, 3) int32),
axe Z vers le haut. Tout est fait avec numpy : aucune dépendance de plus.

Caméra (la même formule dans la page, web/js/orienter.js) : le maillage est
centré et ramené dans une sphère de rayon 1, puis tourné de l'azimut autour
de Z, incliné de l'élévation autour de X, et tourné du roulis autour de
l'axe de la vue (Y) : R = Ry(roulis) · Rx(élévation) · Rz(azimut). Après
rotation, X va vers la droite, Y s'éloigne de l'œil et Z monte ; à l'écran,
x = X et y = −Z (vers le bas). Avec une perspective (angle de champ φ),
l'œil est à la distance d = 1 / sin(φ / 2) du centre et x, y sont
multipliés par d / (d + Y).
"""

import math
import re
import struct

import numpy as np

TRIANGLES_MAX = 2_000_000
SOUDURE = 1e-7            # sommets confondus à moins de SOUDURE × diagonale de la boîte
SEGMENTS_APERCU = 40_000  # au plus, dans apercu3d.bin (fenêtre « Orienter… »)
SEGMENTS_VIGNETTE = 8_000  # au plus, dans l'aperçu SVG d'un objet (accueil, choix d'un objet)
MAGIQUE_APERCU = b"A3D1"
AXES_HAUT = ("z", "y", "x")


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def lire(donnees, nom=""):
    """(sommets, triangles, format) d'un fichier STL ou OBJ, sommets soudés.
    `ValueError` (message clair) s'il est illisible, vide ou trop gros."""
    extension = nom.rsplit(".", 1)[-1].lower() if "." in nom else ""
    if extension == "obj" or (extension != "stl" and _ressemble_a_obj(donnees)):
        points, triangles = _lire_obj(donnees)
        format_ = "obj"
    else:
        faces = _lire_stl(donnees)
        points, triangles = faces.reshape(-1, 3), np.arange(len(faces) * 3, dtype=np.int64).reshape(-1, 3)
        format_ = "stl"
    if not len(triangles):
        raise ValueError("fichier sans triangle")
    if len(triangles) > TRIANGLES_MAX:
        raise ValueError(f"{len(triangles)} triangles : {TRIANGLES_MAX:,} au plus".replace(",", " "))
    if not np.isfinite(points).all():
        raise ValueError("coordonnées invalides (infinies ou non numériques)")
    sommets, triangles = souder(points, triangles)
    if not len(triangles):
        raise ValueError("aucun triangle d'aire non nulle")
    return sommets, triangles, format_


def _ressemble_a_obj(donnees):
    tete = donnees[:4096]
    return not tete.lstrip().startswith(b"solid") and re.search(rb"(?m)^\s*v\s", tete) is not None


def _lire_stl(donnees):
    """Faces (m, 3, 3) d'un STL. Binaire si la taille vaut 84 + 50 m (même
    si l'en-tête commence par « solid », ce que font des logiciels), sinon
    ASCII."""
    if len(donnees) >= 84:
        compte = struct.unpack_from("<I", donnees, 80)[0]
        if 84 + 50 * compte == len(donnees):
            if compte > TRIANGLES_MAX:
                raise ValueError(f"{compte} triangles : {TRIANGLES_MAX:,} au plus".replace(",", " "))
            enregistrement = np.dtype([("normale", "<f4", 3), ("sommets", "<f4", (3, 3)), ("attribut", "<u2")])
            return np.frombuffer(donnees, dtype=enregistrement, count=compte, offset=84)["sommets"].astype(np.float64)
    texte = donnees.decode("latin-1")
    if not texte.lstrip().startswith("solid"):
        raise ValueError("ce n'est ni un STL (binaire ou ASCII) ni un OBJ")
    nombres = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", texte)
    if not nombres or len(nombres) % 3:
        raise ValueError("STL ASCII illisible : il faut trois sommets par facette")
    try:
        points = np.array(nombres, dtype=np.float64)
    except ValueError:
        raise ValueError("STL ASCII illisible : coordonnée non numérique") from None
    return points.reshape(-1, 3, 3)


def _lire_obj(donnees):
    """(points, triangles) d'un OBJ : lignes `v` et `f` (formes `a`, `a/b`,
    `a//c`, `a/b/c`, indices négatifs comptés depuis la fin), faces à n côtés
    découpées en éventail ; le reste (textures, normales, matériaux) est ignoré."""
    points, faces = [], []
    for ligne in donnees.decode("utf-8", errors="replace").splitlines():
        champs = ligne.split()
        if not champs:
            continue
        if champs[0] == "v":
            if len(champs) < 4:
                raise ValueError(f"OBJ : sommet incomplet ({ligne[:40]!r})")
            points.append(champs[1:4])
        elif champs[0] == "f":
            indices = []
            for champ in champs[1:]:
                try:
                    i = int(champ.split("/")[0])
                except ValueError:
                    raise ValueError(f"OBJ : face illisible ({ligne[:40]!r})") from None
                i = i - 1 if i > 0 else len(points) + i
                if not 0 <= i < len(points):
                    raise ValueError(f"OBJ : face vers un sommet inconnu ({ligne[:40]!r})")
                indices.append(i)
            faces += [(indices[0], indices[k], indices[k + 1]) for k in range(1, len(indices) - 1)]
            if len(faces) > TRIANGLES_MAX:
                raise ValueError(f"plus de {TRIANGLES_MAX:,} triangles".replace(",", " "))
    if not points:
        raise ValueError("OBJ sans sommet")
    try:
        sommets = np.array(points, dtype=np.float64)
    except ValueError:
        raise ValueError("OBJ : coordonnée non numérique") from None
    return sommets, np.array(faces, dtype=np.int64).reshape(-1, 3)


def souder(points, triangles):
    """Sommets confondus (à SOUDURE × diagonale près) réunis ; triangles
    dégénérés (deux sommets confondus, aire nulle) et doublons retirés.
    Retourne (sommets float64, triangles int32)."""
    utilises = np.unique(triangles)
    if not len(utilises):
        return np.empty((0, 3)), np.empty((0, 3), np.int32)
    boite = points[utilises]
    diagonale = float(np.linalg.norm(boite.max(0) - boite.min(0))) or 1.0
    cles = np.round(points / (diagonale * SOUDURE)).astype(np.int64)
    _, premiers, inverse = np.unique(cles, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.reshape(-1)
    sommets = points[premiers]
    triangles = inverse[triangles]
    a, b, c = triangles.T
    triangles = triangles[(a != b) & (b != c) & (a != c)]
    aire = np.linalg.norm(np.cross(sommets[triangles[:, 1]] - sommets[triangles[:, 0]],
                                   sommets[triangles[:, 2]] - sommets[triangles[:, 0]]), axis=1)
    triangles = triangles[aire > (diagonale * 1e-9) ** 2]
    _, uniques = np.unique(np.sort(triangles, axis=1), axis=0, return_index=True)
    triangles = triangles[np.sort(uniques)]
    # seuls les sommets utilisés restent, dans l'ordre
    gardes, triangles = np.unique(triangles, return_inverse=True)
    return sommets[gardes], triangles.reshape(-1, 3).astype(np.int32)


def vers_z_haut(sommets, haut):
    """Sommets tournés pour que l'axe `haut` (« z », « y » ou « x ») monte."""
    x, y, z = sommets.T
    if haut == "y":                       # beaucoup d'OBJ : Y vers le haut
        return np.column_stack([x, -z, y])
    if haut == "x":
        return np.column_stack([y, z, x])
    return sommets


def ecrire(chemin, sommets, triangles):
    np.savez_compressed(chemin, sommets=sommets.astype(np.float64), triangles=triangles.astype(np.int32))


def charger(chemin):
    with np.load(chemin) as donnees:
        return donnees["sommets"], donnees["triangles"]


# ---------------------------------------------------------------------------
# Géométrie
# ---------------------------------------------------------------------------
def normales(sommets, triangles):
    """Normales unitaires des triangles (selon l'ordre de leurs sommets)."""
    n = np.cross(sommets[triangles[:, 1]] - sommets[triangles[:, 0]], sommets[triangles[:, 2]] - sommets[triangles[:, 0]])
    longueur = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.where(longueur > 0, longueur, 1)


def aretes(triangles):
    """Arêtes uniques du maillage : `sommets` (k, 2), et pour chacune ses deux
    premiers triangles `faces` (k, 2) et leurs sommets opposés `opposes`
    (k, 2) (-1 pour une arête de bord), et le nombre de triangles `nombre`."""
    m = len(triangles)
    paires = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    opposes = np.concatenate([triangles[:, 2], triangles[:, 0], triangles[:, 1]])
    faces = np.tile(np.arange(m), 3)
    paires = np.sort(paires, axis=1)
    uniques, inverse, nombre = np.unique(paires, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    ordre = np.argsort(inverse, kind="stable")
    debut = np.r_[0, np.cumsum(nombre)[:-1]]
    premier = ordre[debut]
    second = np.where(nombre > 1, ordre[np.minimum(debut + 1, len(ordre) - 1)], -1)
    return {"sommets": uniques.astype(np.int64),
            "faces": np.column_stack([faces[premier], np.where(second >= 0, faces[second], -1)]),
            "opposes": np.column_stack([opposes[premier], np.where(second >= 0, opposes[second], -1)]),
            "nombre": nombre}


def aretes_vives(sommets, triangles, angle, table=None):
    """Masque des arêtes vives (angle entre les normales de leurs triangles
    au-dessus de `angle` degrés, faces orientées ou non) et des bords."""
    table = table or aretes(triangles)
    n = normales(sommets, triangles)
    fa, fb = table["faces"].T
    bord = fb < 0
    cosinus = np.abs(np.einsum("ij,ij->i", n[fa], n[np.where(bord, fa, fb)]))  # orientation des faces ignorée
    return bord | (table["nombre"] > 2) | (cosinus < math.cos(math.radians(angle)))


def normaliser(sommets):
    """Sommets centrés sur leur boîte et ramenés dans une sphère de rayon 1."""
    centre = (sommets.max(0) + sommets.min(0)) / 2
    rayon = float(np.linalg.norm(sommets - centre, axis=1).max()) or 1.0
    return (sommets - centre) / rayon


def camera(azimut, elevation, roulis=0.0):
    """Matrice de rotation de la vue (voir le début du module)."""
    a, e, r = (math.radians(v) for v in (azimut, elevation, roulis))
    rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(e), -math.sin(e)], [0, math.sin(e), math.cos(e)]])
    ry = np.array([[math.cos(r), 0, math.sin(r)], [0, 1, 0], [-math.sin(r), 0, math.cos(r)]])
    return ry @ rx @ rz


def projeter(points, rotation, champ):
    """Points normalisés vus par la caméra : (x, y) à l'écran (unités de la
    sphère, y vers le bas) et `proche` (plus grand = plus près de l'œil ; −Y
    en vue parallèle, 1 / (d + Y) en perspective, qui varie linéairement à
    l'écran sur un triangle)."""
    vus = points @ rotation.T
    if champ > 0:
        d = 1.0 / math.sin(math.radians(champ) / 2)
        k = d / (d + vus[:, 1])
        return np.column_stack([vus[:, 0] * k, -vus[:, 2] * k, 1.0 / (d + vus[:, 1])])
    return np.column_stack([vus[:, 0], -vus[:, 2], -vus[:, 1]])


def cadrage(projetes, largeur, marge=0.02):
    """Cadrage des projetés : la boîte des points tient dans `largeur` px (et
    la hauteur qui va avec), à `marge` près. Retourne (echelle, decalage x,
    decalage y, hauteur) : pixel = projeté × echelle + decalage."""
    bas, haut = projetes[:, :2].min(0), projetes[:, :2].max(0)
    etendue = float(max(haut - bas)) or 1.0
    utile = largeur * (1 - 2 * marge)
    echelle = utile / etendue
    bord = largeur * marge
    dx = bord + (utile - (haut[0] - bas[0]) * echelle) / 2 - bas[0] * echelle
    dy = bord - bas[1] * echelle
    hauteur = max(1, int(math.ceil((haut[1] - bas[1]) * echelle + 2 * bord)))
    return echelle, dx, dy, hauteur


def en_pixels(projetes, cadre):
    """Projetés (x, y, proche) mis en pixels selon `cadre` (voir `cadrage`)."""
    echelle, dx, dy, _ = cadre
    pixels = np.array(projetes, dtype=np.float64, copy=True)
    pixels[:, 0] = projetes[:, 0] * echelle + dx
    pixels[:, 1] = projetes[:, 1] * echelle + dy
    return pixels


def cadrer(projetes, largeur, marge=0.02):
    """Projetés mis en pixels (voir `cadrage`) : (points, hauteur, pixels par unité)."""
    cadre = cadrage(projetes, largeur, marge)
    return en_pixels(projetes, cadre), cadre[3], cadre[0]


def silhouettes(pixels, table):
    """Masque des arêtes de contour pour la vue : les deux sommets opposés
    tombent du même côté de l'arête à l'écran (une face vue de face, l'autre
    de dos), quelle que soit l'orientation des faces ; plus les bords."""
    a, b = table["sommets"].T
    oa, ob = table["opposes"].T
    bord = ob < 0
    ob = np.where(bord, oa, ob)
    ab = pixels[b, :2] - pixels[a, :2]
    cote = lambda o: ab[:, 0] * (pixels[o, 1] - pixels[a, 1]) - ab[:, 1] * (pixels[o, 0] - pixels[a, 0])
    return bord | (cote(oa) * cote(ob) > 0)


# ---------------------------------------------------------------------------
# Aperçus
# ---------------------------------------------------------------------------
def segments_apercu(sommets, triangles, maximum=SEGMENTS_APERCU, grille=None):
    """Segments (k, 2, 3) d'un aperçu fil de fer, en coordonnées normalisées :
    les arêtes vives (30°), complétées par un fil de fer clairsemé si l'objet
    est lisse (sphère, scan) ; pour un relief, `grille` = (lignes, colonnes)
    du maillage, dont une ligne sur k est gardée."""
    points = normaliser(sommets)
    if grille is not None:
        lignes, colonnes = grille
        pas = max(1, int(math.ceil(max(lignes, colonnes) / 60)))
        index = np.arange(lignes * colonnes).reshape(lignes, colonnes)
        segments = []
        for ligne in index[::pas]:
            segments.append(np.column_stack([ligne[:-1], ligne[1:]]))
        for colonne in index.T[::pas]:
            segments.append(np.column_stack([colonne[:-1], colonne[1:]]))
        paires = np.concatenate(segments)
    else:
        table = aretes(triangles)
        vives = aretes_vives(sommets, triangles, 30, table)
        paires = table["sommets"][vives]
        if len(paires) < 200 and len(paires) < len(vives) // 20:  # objet lisse : des arêtes de plus, réparties
            reste = table["sommets"][~vives]
            pas = max(1, len(reste) // max(1, maximum // 4))
            paires = np.concatenate([paires, reste[::pas]])
    if len(paires) > maximum:
        paires = paires[np.linspace(0, len(paires) - 1, maximum).astype(np.int64)]
    return points[paires]


def apercu_binaire(segments):
    """`apercu3d.bin` : « A3D1 », nombre de segments (uint32), puis les
    segments en float32 petit-boutiste (x0, y0, z0, x1, y1, z1)."""
    return MAGIQUE_APERCU + struct.pack("<I", len(segments)) + segments.astype("<f4").tobytes()


def apercu_svg(sommets, triangles, largeur=480, azimut=30.0, elevation=25.0):
    """Aperçu SVG d'un maillage (sans lignes cachées : numpy seul, rapide,
    sûr dans le serveur) : arêtes vives et contours vus de trois quarts,
    d'autant plus clairs qu'ils sont loin."""
    points = normaliser(sommets)
    table = aretes(triangles)
    projetes = projeter(points, camera(azimut, elevation), 0)
    pixels, hauteur, _ = cadrer(projetes, largeur, 0.04)
    garder = aretes_vives(sommets, triangles, 30, table) | silhouettes(pixels, table)
    paires = table["sommets"][garder]
    if len(paires) > SEGMENTS_VIGNETTE:
        paires = paires[np.linspace(0, len(paires) - 1, SEGMENTS_VIGNETTE).astype(np.int64)]
    proche = projetes[paires, 2].mean(1)
    seuils = np.quantile(proche, [1 / 3, 2 / 3]) if len(proche) else (0, 0)
    groupes = []
    for opacite, masque in ((0.35, proche < seuils[0]), (0.65, (proche >= seuils[0]) & (proche < seuils[1])),
                            (1.0, proche >= seuils[1])):
        d = "".join(f"M{x0:.1f} {y0:.1f}L{x1:.1f} {y1:.1f}" for (x0, y0), (x1, y1) in pixels[paires[masque], :2])
        if d:
            groupes.append(f'<path stroke-opacity="{opacite}" d="{d}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{largeur}" height="{hauteur}" '
            f'viewBox="0 0 {largeur} {hauteur}"><rect width="100%" height="100%" fill="#fff"/>'
            f'<g fill="none" stroke="#222" stroke-width="1" stroke-linecap="round">{"".join(groupes)}</g></svg>')
