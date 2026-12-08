"""Nœud Remplissage : des lignes, des hachures ou des courbes de niveau dans
les zones fermées d'un tracé (les contours de Potrace), plus ou moins serrées
selon la luminosité d'une image.

Tout se calcule dans les unités du SVG des zones (les pixels de l'image
vectorisée) ; l'entrée « taille du dessin » donne les millimètres par unité,
exactement comme le G-code, pour régler les espacements en mm.

- Les droites sont découpées par les bords des zones selon la règle
  pair-impair (un trou reste vide) : leurs extrémités tombent exactement sur
  les contours.
- La luminosité est lue dans l'image mise à la taille du SVG, point par point
  le long des droites (paliers) ou en moyenne par zone.
- Les courbes de niveau sont celles de la luminosité lissée, à l'intérieur
  des zones (contourpy).

Le G-code ignore tout segment plus court que son « nettoyage » (1 mm par
défaut) : les courbes de niveau et les contours sont donc écrits en morceaux
droits d'un peu plus de 1 mm.
"""

import math

import contourpy
import numpy as np
import svgpathtools
from PIL import Image
from scipy import ndimage

import img_process as ip
from moteur.execution import versions
from moteur.noeuds.outils import executer_en_parallele
from moteur.noeuds.trace import GCode
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer

LONGUEUR_MORCEAU_MM = 1.05   # morceaux des courbes et contours, au-dessus du nettoyage par défaut
PAS_APLATI_MM = 0.05         # précision des contours aplatis
CROISEMENTS_MAX = 20_000_000  # garde-fou : espacement bien trop petit pour la taille du dessin


def lire_zones(chemin, pas):
    """(largeur, hauteur, arêtes, polygones) des chemins fermés d'un SVG :
    courbes aplaties en polygones (points espacés de `pas` au plus), et
    toutes leurs arêtes dans un tableau (n, 4) x0, y0, x1, y1."""
    with open(chemin, encoding="utf-8") as f:
        debut = f.read(2000)
    largeur, hauteur = ip._MOTIF_LARGEUR_SVG.search(debut), ip._MOTIF_HAUTEUR_SVG.search(debut)
    if not largeur or not hauteur:
        raise ValueError("largeur ou hauteur du SVG introuvable")
    largeur, hauteur = float(largeur.group(1)), float(hauteur.group(1))
    chemins, _ = svgpathtools.svg2paths(chemin)
    polygones = []
    for chemin_svg in chemins:
        for sous in chemin_svg.continuous_subpaths():
            if not len(sous) or not sous.isclosed():
                continue
            points = np.concatenate([_aplatir(segment, pas) for segment in sous])
            if len(points) >= 3:
                polygones.append(points)
    if polygones:
        aretes = np.concatenate([np.hstack([p, np.roll(p, -1, axis=0)]) for p in polygones])
    else:
        aretes = np.empty((0, 4))
    return largeur, hauteur, aretes, polygones


def _aplatir(segment, pas):
    """Points d'un segment de chemin, sans son point final (le début du suivant)."""
    if isinstance(segment, svgpathtools.Line):
        return np.array([[segment.start.real, segment.start.imag]])
    if isinstance(segment, svgpathtools.CubicBezier):
        p = np.array([[c.real, c.imag] for c in segment.bpoints()])
        n = max(2, math.ceil(np.linalg.norm(np.diff(p, axis=0), axis=1).sum() / pas))
        t = np.linspace(0, 1, n, endpoint=False)[:, None]
        return (1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t ** 2 * p[2] + t ** 3 * p[3]
    n = max(2, math.ceil(segment.length() / pas))
    points = [segment.point(t) for t in np.linspace(0, 1, n, endpoint=False)]
    return np.array([[z.real, z.imag] for z in points])


def droites(aretes, angle, pas, decalage=0.0):
    """Segments (n, 4) des droites d'orientation `angle` (degrés, 0 :
    horizontales), espacées de `pas` et décalées de `decalage`, à
    l'intérieur des zones (règle pair-impair)."""
    if not len(aretes):
        return np.empty((0, 4))
    t = math.radians(angle)
    dx, dy, nx, ny = math.cos(t), math.sin(t), -math.sin(t), math.cos(t)
    x0, y0, x1, y1 = aretes.T
    v0, v1 = x0 * nx + y0 * ny, x1 * nx + y1 * ny  # position à travers les droites
    u0, u1 = x0 * dx + y0 * dy, x1 * dx + y1 * dy  # position le long des droites
    # droite k (v = decalage + k·pas) croisée si min(v0, v1) <= v < max(v0, v1)
    k0 = np.ceil((np.minimum(v0, v1) - decalage) / pas).astype(np.int64)
    k1 = np.ceil((np.maximum(v0, v1) - decalage) / pas).astype(np.int64)
    nombre = k1 - k0
    choisies = np.nonzero(nombre > 0)[0]
    nombre = nombre[choisies]
    total = int(nombre.sum())
    if total == 0:
        return np.empty((0, 4))
    if total > CROISEMENTS_MAX:
        raise ValueError("espacement trop petit pour la taille du dessin")
    arete = np.repeat(choisies, nombre)
    k = k0[arete] + np.arange(total) - np.repeat(np.cumsum(nombre) - nombre, nombre)
    v = decalage + k * pas
    u = u0[arete] + (v - v0[arete]) / (v1[arete] - v0[arete]) * (u1[arete] - u0[arete])
    ordre = np.lexsort((u, k))
    k, u, v = k[ordre], u[ordre], v[ordre]
    # sur chaque droite, les croisements se suivent par paires : entrée, sortie
    debut_droite = np.r_[True, k[1:] != k[:-1]]
    rang = np.arange(total) - np.maximum.accumulate(np.where(debut_droite, np.arange(total), 0))
    a = np.nonzero(rang % 2 == 0)[0]
    a = a[a + 1 < total]
    a = a[(k[a + 1] == k[a]) & (u[a + 1] - u[a] > 1e-9)]
    ua, ub, va = u[a], u[a + 1], v[a]
    return np.column_stack([ua * dx + va * nx, ua * dy + va * ny, ub * dx + va * nx, ub * dy + va * ny])


def garder_parties(segments, garder, pas=0.5):
    """Parties des segments où `garder(x, y)` (tableaux) est vrai, lues
    tous les `pas` au plus : les coupures tombent à `pas` près."""
    if not len(segments):
        return segments
    longueurs = np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1])
    n = np.maximum(2, np.ceil(longueurs / pas).astype(np.int64) + 1)
    seg = np.repeat(np.arange(len(segments)), n)
    j = np.arange(len(seg)) - np.repeat(np.cumsum(n) - n, n)
    t = j / (n[seg] - 1)
    x = segments[seg, 0] + t * (segments[seg, 2] - segments[seg, 0])
    y = segments[seg, 1] + t * (segments[seg, 3] - segments[seg, 1])
    ok = garder(x, y)
    premier, dernier = j == 0, j == n[seg] - 1
    precedent = np.r_[False, ok[:-1]] & ~premier
    suivant = np.r_[ok[1:], False] & ~dernier
    debuts, fins = np.nonzero(ok & ~precedent)[0], np.nonzero(ok & ~suivant)[0]
    parties = np.column_stack([x[debuts], y[debuts], x[fins], y[fins]])
    return parties[fins > debuts]


def masque_zones(aretes, largeur, hauteur):
    """Pixels dont le centre est dans une zone (même règle que les droites)."""
    l, h = math.ceil(largeur), math.ceil(hauteur)
    cumul = np.zeros((h, l + 1), dtype=np.int32)
    lignes = droites(aretes, 0, 1.0, 0.5)  # une droite par rangée, au centre des pixels
    if len(lignes):
        rangee = np.clip(np.floor(lignes[:, 1]).astype(np.int64), 0, h - 1)
        debut = np.clip(np.ceil(lignes[:, 0] - 0.5).astype(np.int64), 0, l)
        fin = np.clip(np.ceil(lignes[:, 2] - 0.5).astype(np.int64), 0, l)
        np.add.at(cumul, (rangee, debut), 1)
        np.add.at(cumul, (rangee, fin), -1)
    return np.cumsum(cumul, axis=1)[:, :l] > 0


def lire_luminosite(chemin, largeur, hauteur):
    """Luminosité (0 noir, 1 blanc) d'une image mise à la taille du SVG, et
    vrai si ses proportions diffèrent de plus de 2 %."""
    with Image.open(chemin) as image:
        image.load()
    if image.mode in ("I;16", "I;16B", "I;16L", "I"):
        valeurs = np.asarray(image, dtype=np.float32) / 65535.0
    else:
        valeurs = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
    deformee = abs(image.width / image.height - largeur / hauteur) > 0.02 * largeur / hauteur
    taille = (math.ceil(largeur), math.ceil(hauteur))
    valeurs = np.asarray(Image.fromarray(valeurs, "F").resize(taille, Image.Resampling.BILINEAR))
    return np.clip(valeurs, 0.0, 1.0), deformee


def lisser(lumiere, masque, sigma):
    """Luminosité lissée à l'intérieur des zones seulement : le fond (hors
    zones) ne déteint pas sur leurs bords."""
    if sigma <= 0:
        return lumiere
    poids = ndimage.gaussian_filter(masque.astype(np.float32), sigma)
    somme = ndimage.gaussian_filter(np.where(masque, lumiere, 0).astype(np.float32), sigma)
    return np.where(poids > 1e-6, somme / np.maximum(poids, 1e-6), lumiere)


def van_der_corput(rang):
    """0, 1/2, 1/4, 3/4, 1/8… : chaque nouvelle série de droites tombe entre les précédentes."""
    resultat, base = 0.0, 0.5
    while rang:
        resultat += base * (rang & 1)
        rang >>= 1
        base /= 2
    return resultat


def morceaux(points, longueur):
    """Polyligne redécoupée en morceaux droits d'au moins `longueur` (sauf si
    elle est plus courte), aux points espacés régulièrement le long d'elle."""
    distances = np.r_[0, np.cumsum(np.hypot(*np.diff(points, axis=0).T))]
    total = distances[-1]
    if total <= 1e-9:
        return None
    n = max(1, int(total // longueur))
    cibles = np.linspace(0, total, n + 1)
    return np.column_stack([np.interp(cibles, distances, points[:, 0]), np.interp(cibles, distances, points[:, 1])])


def _nombre(x):
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _chemin_svg(segments, polylignes):
    morceaux_d = [f"M{_nombre(a)} {_nombre(b)}L{_nombre(c)} {_nombre(d)}" for a, b, c, d in segments]
    morceaux_d += ["M" + "L".join(f"{_nombre(x)} {_nombre(y)}" for x, y in p) for p in polylignes]
    return "".join(morceaux_d)


def remplir(args):
    """Worker : remplit les zones d'un SVG et écrit le tracé. Retourne un
    résumé : nombre de zones, longueur tracée (unités du SVG), avertissements."""
    chemin_zones, chemin_lumiere, chemin_sortie, facteur, r = args
    avertissements = []
    largeur, hauteur, aretes, polygones = lire_zones(chemin_zones, min(0.5, PAS_APLATI_MM / facteur))
    lumiere = None
    if chemin_lumiere:
        lumiere, deformee = lire_luminosite(chemin_lumiere, largeur, hauteur)
        if deformee:
            avertissements.append("l'image de luminosité n'a pas les proportions des zones : elle est déformée")
    masque = masque_zones(aretes, largeur, hauteur)
    zones, nombre_zones = ndimage.label(masque)
    l, h = masque.shape[1], masque.shape[0]

    def pixel(x, y):
        return np.clip(np.floor(y).astype(np.int64), 0, h - 1), np.clip(np.floor(x).astype(np.int64), 0, l - 1)

    mm = 1.0 / facteur  # unités du SVG par mm
    if lumiere is not None and r["lissage"] > 0 and (r["motif"] == "courbes" or r["densite"] == "paliers"):
        lumiere = lisser(lumiere, masque, r["lissage"] * mm)
    clair = r["clair"] / 100.0
    segments, polylignes = [], []
    if r["motif"] == "courbes":
        if lumiere is None:
            avertissements.append("courbes de niveau : brancher une image sur l'entrée luminosité")
        elif nombre_zones:
            generateur = contourpy.contour_generator(z=np.ma.array(lumiere, mask=~masque))
            for niveau in np.arange(r["ecart"], r["clair"], r["ecart"]) / 100.0:
                for ligne in generateur.lines(niveau):
                    polylignes.append(ligne + 0.5)  # centres des pixels
    else:
        directions = (r["orientation"], r["orientation"] + r["angle"]) if r["motif"] == "hachures" \
            else (r["orientation"],)
        if r["densite"] == "zone" or lumiere is None:
            moyennes = (np.asarray(ndimage.mean(lumiere, zones, np.arange(1, nombre_zones + 1)))
                        if lumiere is not None and nombre_zones else np.zeros(nombre_zones))
            # espacement de chaque zone, arrondi à 1/40 de l'écart pour grouper les zones
            part = np.clip(moyennes / clair, 0, 1)
            rang = np.round(part * 40).astype(np.int64)
            for valeur in np.unique(rang[moyennes < clair]):
                pas = (r["espacement_noir"] + (r["espacement_clair"] - r["espacement_noir"]) * valeur / 40) * mm
                choisies = np.zeros(nombre_zones + 1, dtype=bool)
                choisies[1:] = (rang == valeur) & (moyennes < clair)
                for angle in directions:
                    lignes = droites(aretes, angle, pas)
                    if len(lignes):
                        milieu = pixel((lignes[:, 0] + lignes[:, 2]) / 2, (lignes[:, 1] + lignes[:, 3]) / 2)
                        segments.append(lignes[choisies[zones[milieu]]])
        else:  # paliers : chaque palier plus sombre ajoute une série de droites
            pas = r["espacement_clair"] * mm
            n = r["paliers"]
            for palier in range(n):
                seuil = clair * (n - palier) / n
                angle = directions[palier % len(directions)]
                decalage = van_der_corput(palier // len(directions)) * pas
                lignes = droites(aretes, angle, pas, decalage)
                segments.append(garder_parties(lignes, lambda x, y, s=seuil: lumiere[pixel(x, y)] < s))
    segments = np.concatenate(segments) if segments else np.empty((0, 4))
    if r["contour"]:
        polylignes += [np.vstack([p, p[:1]]) for p in polygones]
    longueur_morceau = LONGUEUR_MORCEAU_MM * mm
    polylignes = [m for p in polylignes if (m := morceaux(p, longueur_morceau)) is not None]
    longueur = float(np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1]).sum())
    longueur += sum(float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in polylignes)
    with open(chemin_sortie, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" standalone="yes"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{_nombre(largeur)}" height="{_nombre(hauteur)}">\n')
        if len(segments) or polylignes:
            f.write(f'<path style="stroke:#000000; fill:none;" d="{_chemin_svg(segments, polylignes)}"/>\n')
        f.write("</svg>\n")
    return {"zones": int(nombre_zones), "longueur": longueur, "avertissements": avertissements}


class Remplissage(TypeNoeud):
    id = "remplissage"
    titre = "Remplissage"
    categorie = "Tracé"
    description = ("Remplit les zones fermées d'un tracé (la sortie de « Contours (Potrace) ») de lignes, de "
                   "hachures ou de courbes de niveau. Avec une image sur l'entrée luminosité (la photo "
                   "d'origine, la carte d'une couleur…), le remplissage est plus serré là où elle est sombre : "
                   "par zone (un espacement par zone, d'après sa luminosité moyenne) ou par paliers (chaque "
                   "palier plus sombre ajoute des lignes entre les précédentes, ou une direction de hachures). "
                   "Sans image, tout est rempli à l'espacement du noir. La taille du dessin, la même que celle "
                   "du G-code, donne les espacements en mm. Les courbes et contours sont faits de morceaux "
                   "d'un peu plus de 1 mm : garder le nettoyage du G-code à 1 mm ou moins.")
    entrees = (Port("zones", "traces", "zones (contours)"),
               Port("luminosite", "images", "luminosité", optionnel=True),
               Port("taille", "taille", "taille du dessin", multiple=False))
    sorties = (Port("traces", "traces", "tracés"),)
    reglages = (
        Reglage("motif", "remplissage", "option", "lignes", choix=(
            ("lignes", "lignes parallèles"), ("hachures", "hachures (deux directions)"),
            ("courbes", "courbes de niveau de la luminosité"))),
        Reglage("densite", "densité des lignes et hachures", "option", "zone", choix=(
            ("zone", "par zone : d'après la luminosité moyenne de la zone"),
            ("paliers", "par paliers : d'après la luminosité de chaque point"))),
        Reglage("orientation", "orientation (°)", "reel", 45.0, 0, 180, 5, aide="0 : horizontales ; 90 : verticales"),
        Reglage("angle", "angle entre les deux directions des hachures (°)", "reel", 90.0, 10, 90, 5),
        Reglage("espacement_noir", "espacement pour le noir (mm)", "reel", 0.6, 0.1, 20, 0.05,
                aide="par zone : le plus serré ; sans image de luminosité, celui de toutes les zones"),
        Reglage("espacement_clair", "espacement pour le clair (mm)", "reel", 3.0, 0.1, 50, 0.1,
                aide="par zone : le plus large ; par paliers : celui des lignes de chaque palier"),
        Reglage("paliers", "nombre de paliers", "entier", 4, 1, 8, 1,
                aide="par paliers : avec des lignes, 4 paliers donnent un espacement 4 fois plus serré dans "
                     "le plus sombre ; avec des hachures, les paliers ajoutent l'autre direction puis resserrent"),
        Reglage("clair", "rien au-dessus de cette luminosité (%)", "reel", 90.0, 1, 100, 1,
                aide="les zones ou parties plus claires restent vides"),
        Reglage("ecart", "écart de luminosité entre deux courbes de niveau (%)", "reel", 10.0, 1, 50, 1),
        Reglage("lissage", "lissage de la luminosité (mm)", "reel", 1.0, 0, 20, 0.1,
                aide="courbes de niveau et paliers : adoucit les courbes et les bords des paliers, sans "
                     "garder le grain de l'image"),
        Reglage("contour", "tracer aussi le contour des zones", "booleen", True),
    )
    fonctions = (lire_zones, _aplatir, droites, garder_parties, masque_zones, lire_luminosite, lisser,
                 van_der_corput, morceaux, _nombre, _chemin_svg, remplir)

    def empreinte_extra(self, reglages, env):
        return versions("contourpy", "svgpathtools", "scipy", "numpy", "pillow")

    @staticmethod
    def associer(zones, lumieres):
        """Image de luminosité de chaque calque de zones : la même pour tous
        s'il n'y en a qu'une, sinon celle du même nom, sinon du même rang."""
        if not lumieres:
            return [None] * len(zones)
        if len(lumieres) == 1:
            return [lumieres[0]] * len(zones)
        par_nom = {c["nom"]: c for c in lumieres}
        if all(z["nom"] in par_nom for z in zones):
            return [par_nom[z["nom"]] for z in zones]
        if len(lumieres) == len(zones):
            return list(lumieres)
        raise ValueError(f"{len(zones)} calques de zones et {len(lumieres)} images de luminosité : "
                         "une seule image, ou une par calque (même nom ou même rang)")

    def executer(self, ctx):
        r = ctx.reglages
        zones = ctx.entrees["zones"]
        lumieres = self.associer(zones, ctx.entrees["luminosite"])
        taille = ctx.entrees["taille"][0]["meta"]
        taches = []
        for zone, lumiere in zip(zones, lumieres):
            facteur = GCode.facteur(taille, zone)
            taches.append((zone["chemin"], lumiere["chemin"] if lumiere else None,
                           ctx.chemin(f"{zone['nom']}.svg"), facteur, dict(r)))
        for zone, tache, resume in zip(zones, taches, executer_en_parallele(remplir, taches)):
            for message in resume["avertissements"]:
                ctx.avertir(f"{zone['nom']} : {message}")
            metres = resume["longueur"] * tache[3] / 1000
            ctx.journal(f"   {zone['nom']} : {resume['zones']} zones, {metres:.1f} m à tracer")
            ctx.ajouter("traces", f"{zone['nom']}.svg", zone["nom"], zone["meta"])


enregistrer(Remplissage())
