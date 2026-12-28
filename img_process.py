#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
# bitmap2vector2gcode

Pipeline Python qui transforme une image bitmap en G-code multicouches CMJN.

```{include} ../README.md
```
"""

from scipy.spatial import cKDTree
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import gmic, os, math
from PIL import Image, ImageChops, ImageColor, ImageDraw
from autotrace import Bitmap

import svgpathtools, json, re, shutil, hashlib
from xml.sax.saxutils import escape


# ---------------------------------------------------------------------------
# Helpers pour la parallélisation par process
# ---------------------------------------------------------------------------
# Chaque ProcessPoolExecutor relance ses workers comme des processus Python
# indépendants. Pour les étapes G'MIC, on crée une seule instance G'MIC par
# worker, réutilisée pour toutes ses tâches. G'MIC utilise sa bibliothèque
# standard intégrée (celle de gmic-py) : filtres et moteur ont ainsi toujours
# la même version.

_gmic_worker = None


def _gmic_chemin(chemin):
    """Entoure un chemin de guillemets pour G'MIC : sans eux, un espace, une
    virgule, un `$` ou une accolade dans le chemin cassent la commande."""
    return f'"{chemin}"'


def _init_gmic_worker():
    """Initialiseur de ProcessPoolExecutor pour les étapes G'MIC."""
    global _gmic_worker
    _gmic_worker = gmic.Gmic()


def _gmic_run_task(args):
    """Exécute une commande G'MIC dans le worker courant."""
    cmd, label = args
    _gmic_worker.run(cmd)
    if label:
        print(label)


def _preparer_dossier_sortie(chemin):
    """
    Crée le dossier de sortie d'une étape, ou le vide s'il existe déjà.

    Sans cela, relancer une étape avec d'autres paramètres (par exemple 3
    couches au lieu de 5 au découpage) laissait les fichiers de l'exécution
    précédente à côté des nouveaux, et les étapes suivantes traitaient les
    deux.
    """
    if os.path.isdir(chemin):
        for nom in os.listdir(chemin):
            fichier = os.path.join(chemin, nom)
            if os.path.isfile(fichier) or os.path.islink(fichier):
                os.remove(fichier)
    else:
        os.mkdir(chemin)


# Cœurs que les calculs de ce processus peuvent occuper : ceux que
# l'ordonnanceur du serveur donne à un nœud, ou le total donné aux calculs du
# serveur ; à défaut, tous ceux de la machine
ENV_COEURS = "IMG2SVG2GCODE_COEURS"


def coeurs_alloues():
    """Cœurs que les calculs de ce processus peuvent occuper (voir ENV_COEURS)."""
    try:
        coeurs = int(os.environ.get(ENV_COEURS) or 0)
    except ValueError:
        coeurs = 0
    return coeurs if coeurs > 0 else (os.cpu_count() or 1)


def _nb_workers(n_taches):
    """Nombre de workers : limité au nombre de tâches et aux cœurs alloués."""
    return max(1, min(coeurs_alloues(), n_taches))


# ---------------------------------------------------------------------------
# Mode « couleurs » : nommage des fichiers
# ---------------------------------------------------------------------------
# De la séparation jusqu'au G-code, chaque couleur a un fichier par étape,
# nommé `couleur<n>_<rrggbb>` : numéro du stylo (à partir de 1) et sa couleur
# en hexadécimal. Chaque fichier porte ainsi sa couleur, sans dépendre d'un
# fichier d'une autre étape (prévisualisation, téléchargement du G-code).
MOTIF_NOM_COULEUR = re.compile(r"^couleur(\d+)_([0-9a-f]{6})\.")

# Taille maximale de l'image agrandie avant la séparation en couleurs (même
# limite que l'image de travail de l'interface web : au-delà, des heures de calcul).
PIXELS_MAX_AGRANDISSEMENT = 25_000_000

# Lissage du voisinage (px) de `fx_normalize_local`, non exposé dans les
# réglages : valeur trouvée expérimentalement pour le mode CMJN.
NORMALISATION_LISSAGE_VOISINAGE = 27.12
# Canaux traités par `fx_normalize_local` (dernier argument, numéro de la
# liste de `apply_channels`) : la luminance Y de YCbCr. Cette numérotation
# change d'une version de G'MIC à l'autre (12 dans les bibliothèques de 2026,
# où 11 désigne YCbCr entier) : à vérifier à chaque mise à jour de gmic-py.
NORMALISATION_CANAUX = 11

# Luminosité L (0 à 100) de l'image séparée, enregistrée en PNG 16 bits.
FICHIER_LUMINOSITE = "luminosite.png"
ECHELLE_LUMINOSITE = 655.35


def graine_calque(graine, nom):
    """Graine du générateur aléatoire de G'MIC (`srand`) pour un calque :
    dérivée de la graine choisie et du nom du calque (`cyan_34`), pour que
    les résultats soient reproductibles tout en gardant une déformation
    différente d'un calque à l'autre."""
    empreinte = hashlib.sha256(f"{graine}:{nom}".encode()).digest()
    return int.from_bytes(empreinte[:4], "big") & 0x7FFFFFFF


def nom_couleur(numero, rgb):
    """Nom de fichier (sans extension) d'une couleur : `couleur2_49395d`."""
    return f"couleur{numero}_{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def rgb_de_nom(nom_fichier):
    """Couleur RGB d'un fichier nommé par `nom_couleur()`, ou None."""
    correspondance = MOTIF_NOM_COULEUR.match(nom_fichier)
    if not correspondance:
        return None
    hexa = correspondance.group(2)
    return tuple(int(hexa[i:i + 2], 16) for i in (0, 2, 4))


def _vectoriser_un_fichier(args):
    """Worker étape 5 : vectorise une image PNG en SVG via AutoTrace (lignes
    médianes). Un 4e élément facultatif donne des options d'AutoTrace
    (`error_threshold`, `filter_iterations`…) ; sans lui, ses défauts."""
    fichier_entree, fichier_sortie, etiquette, *options = args
    image = Image.open(fichier_entree).convert("RGB")
    donnees_bitmap = np.array(image)
    bitmap = Bitmap(donnees_bitmap)
    vecteur = bitmap.trace(centerline=True, **(options[0] if options else {}))
    vecteur.save(fichier_sortie)
    print(f"vectorisé : {etiquette}")


def _analyser_gcode_etape8(chemin_fichier):
    """Worker étape 8 (1re passe) : lit un G-code et retourne
    (traces, deplacements, bbox) en coordonnées "Y vers le bas" ; bbox vaut
    (xmin, ymin, xmax, ymax) des traces, ou None s'il n'y en a aucune."""
    traces, deplacements, y_inverse = _parser_gcode(chemin_fichier)
    if y_inverse:
        # G-code en convention CNC (Y vers le haut) : on repasse en Y vers
        # le bas pour que l'image soit à l'endroit.
        traces = [(x0, -y0, x1, -y1) for x0, y0, x1, y1 in traces]
        deplacements = [(x0, -y0, x1, -y1) for x0, y0, x1, y1 in deplacements]
    bbox = None
    if traces:
        xs = [v for (x0, _, x1, _) in traces for v in (x0, x1)]
        ys = [v for (_, y0, _, y1) in traces for v in (y0, y1)]
        bbox = (min(xs), min(ys), max(xs), max(ys))
    print(f"  {os.path.basename(chemin_fichier)} : {len(traces)} traits, "
          f"{len(deplacements)} déplacements à vide")
    return traces, deplacements, bbox


def _rendre_couleur_etape8(args):
    """Worker étape 8 (2e passe) : dessine une couleur, sauvegarde son PNG sur
    le fond demandé et retourne (couleur, facteur) où `facteur` est la couche
    posée sur du blanc, prête pour la composition en mode "produit"."""
    (couleur, rgb, traces, deplacements,
     largeur_px, hauteur_px, xmin, ymin, marge_mm, px_par_mm,
     epaisseur_px, fond, afficher_deplacements, chemin_out) = args

    def mm_vers_px(x, y):
        return ((x - xmin + marge_mm) * px_par_mm,
                (y - ymin + marge_mm) * px_par_mm)

    img = Image.new("RGBA", (largeur_px, hauteur_px), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rgba = rgb + (255,)

    if afficher_deplacements:
        for (x0, y0, x1, y1) in deplacements:
            _ligne_pointillee(draw, mm_vers_px(x0, y0), mm_vers_px(x1, y1),
                              (180, 180, 180, 128))

    # Les traces qui se suivent sans lever l'outil sont regroupées en une
    # seule polyligne : un appel à draw.line au lieu d'un par segment, pour
    # un rendu identique au pixel près.
    polyligne = []
    for (x0, y0, x1, y1) in traces:
        if polyligne and polyligne[-1] == (x0, y0):
            polyligne.append((x1, y1))
            continue
        if polyligne:
            draw.line([mm_vers_px(x, y) for x, y in polyligne], fill=rgba, width=epaisseur_px)
        polyligne = [(x0, y0), (x1, y1)]
    if polyligne:
        draw.line([mm_vers_px(x, y) for x, y in polyligne], fill=rgba, width=epaisseur_px)

    img_finale = Image.new("RGB", (largeur_px, hauteur_px), fond)
    img_finale.paste(img, (0, 0), img)
    # compress_level=3 : ~40 % plus rapide que le défaut (6) pour des PNG un
    # peu plus gros, sans importance pour un aperçu.
    img_finale.save(chemin_out, compress_level=3)
    print(f"  écrit : {chemin_out}")

    if ImageColor.getrgb(fond)[:3] == (255, 255, 255):
        facteur = img_finale  # sur fond blanc, c'est déjà la couche sur blanc
    else:
        facteur = Image.new("RGB", (largeur_px, hauteur_px), (255, 255, 255))
        facteur.paste(img, (0, 0), img)
    return couleur, facteur


# Un segment tel qu'écrit par _ecrire_svg_segments() : <path d="M x0,y0 L x1,y1" ...
_MOTIF_SEGMENT_SVG = re.compile(r'<path d="M ([^,"]+),([^ "]+) L ([^,"]+),([^ "]+)"')
_MOTIF_HAUTEUR_SVG = re.compile(r'<svg\b[^>]*?\sheight="([0-9.eE+-]+)')
_MOTIF_LARGEUR_SVG = re.compile(r'<svg\b[^>]*?\swidth="([0-9.eE+-]+)')

# Commentaire ajouté en tête du G-code quand l'axe Y est inversé ; la
# prévisualisation s'en sert pour remettre le dessin à l'endroit. ASCII
# uniquement : certains contrôleurs refusent les accents.
MARQUEUR_Y_INVERSE = "; axe Y inverse : origine en bas a gauche (convention CNC)"


def _lire_segments_svg(fichier):
    """
    Lit les segments droits d'un SVG produit par l'étape 6.

    Retourne `(segments, hauteur)` : la liste des tuples (x0, y0, x1, y1)
    dans l'ordre du fichier, et la hauteur du dessin (attribut `height` de
    la balise `<svg>`, en mm).

    Le format étant connu (un `<path d="M x0,y0 L x1,y1">` par segment), une
    expression régulière suffit et évite le parseur DOM de svgpathtools, qui
    prenait la moitié du temps de l'étape 7. Si le fichier ne suit pas ce
    format, on retombe sur svgpathtools (début et fin de chaque segment).
    """
    with open(fichier, "r", encoding="utf-8") as f:
        texte = f.read()
    hauteur = _MOTIF_HAUTEUR_SVG.search(texte)
    hauteur = float(hauteur.group(1)) if hauteur else None
    segments = [tuple(map(float, m)) for m in _MOTIF_SEGMENT_SVG.findall(texte)]
    if len(segments) == texte.count("<path"):
        return segments, hauteur
    chemins, _, _ = svgpathtools.svg2paths2(fichier)
    segments = [(seg.start.real, seg.start.imag, seg.end.real, seg.end.imag)
                for chemin in chemins for seg in chemin]
    return segments, hauteur


def _nombre_gcode(x):
    """
    Formate une coordonnée G-code : 5 décimales au plus, zéros finaux et
    point retirés ("3", "-2", "16.00061").

    Reproduit exactement le formatage de gscrib, utilisé auparavant (y compris
    "-0" pour un négatif qui s'arrondit à zéro).
    """
    if x == 0:
        return "0"
    return f"{x:.5f}".rstrip("0").rstrip(".")


def _generer_gcode_un_fichier(args):
    """Worker étape 7 : génère un .gcode à partir d'un .svg + son .meme2."""
    (fichier_entree, fichier_sortie, etiquette,
     hauteur_deplacement, hauteur_ecriture, inverser_y) = args
    with open(fichier_entree.replace(".svg", ".meme2"), 'r') as f:
        meme_point = json.load(f)
    print(f"gcode : {etiquette} → début")
    segments, hauteur = _lire_segments_svg(fichier_entree)
    if len(segments) != len(meme_point):
        raise ValueError(f"{fichier_entree} : {len(segments)} segments mais "
                         f"{len(meme_point)} entrées dans le .meme2")
    if inverser_y and hauteur is None:
        raise ValueError(f"{fichier_entree} : hauteur du SVG introuvable, "
                         "impossible d'inverser l'axe Y")
    lignes = lignes_gcode(segments, meme_point, hauteur, hauteur_deplacement,
                          hauteur_ecriture, inverser_y)
    with open(fichier_sortie, "w", encoding="utf-8") as f:
        f.writelines(lignes)
    print(f"gcode : {etiquette} → terminé")
    return etiquette


def lignes_gcode(segments, meme_point, hauteur, hauteur_deplacement, hauteur_ecriture,
                 inverser_y=False):
    """
    Lignes du G-code d'une couleur.

    `segments` : tuples (x0, y0, x1, y1) en mm dans l'ordre du tracé ;
    `meme_point[k]` : True si le segment k part du point où finit le
    précédent (l'outil reste baissé) ; `hauteur` : hauteur du dessin en mm,
    nécessaire pour inverser l'axe Y.
    """
    if inverser_y:
        segments = [(x0, hauteur - y0, x1, hauteur - y1) for x0, y0, x1, y1 in segments]
    n = _nombre_gcode
    lever = f"G0 Z{n(hauteur_deplacement)}\n"
    baisser = f"G0 Z{n(hauteur_ecriture)}\n"
    lignes = ["G92 X0 Y0 Z0 ; Set axis position\n",
              "G21 ; Set length units, millimeters\n",
              "G90 ; Set distance mode, absolute\n"]
    if inverser_y:
        lignes.append(MARQUEUR_Y_INVERSE + "\n")
    for continu, (x0, y0, x1, y1) in zip(meme_point, segments):
        if not continu:
            lignes.append(lever)
            lignes.append(f"G0 X{n(x0)} Y{n(y0)}\n")
            lignes.append(baisser)
        lignes.append(f"G1 X{n(x1)} Y{n(y1)}\n")
    lignes.append("G0 Z5\n")
    lignes.append("G0 X0 Y0\n")
    return lignes


def _traiter_couleur_etape6(args):
    """Worker étape 6 : traite intégralement une couleur (lecture, nettoyage,
    optimisation k-d tree, linéarisation, écriture SVG + .sens/.meme/.meme2)."""
    (couleur, fichiers_couleur, chemin_entree, chemin_sortie,
     facteur_echelle, taille_nettoyage, taille_approximation) = args
    fichier_sortie = os.path.join(chemin_sortie, couleur + ".svg")
    resultat = optimiser_traces([os.path.join(chemin_entree, f) for f in fichiers_couleur],
                                facteur_echelle, taille_nettoyage, taille_approximation, couleur)
    if resultat is None:
        return couleur
    with open(fichier_sortie.replace(".svg", ".sens"), 'w') as f:
        json.dump(resultat["sens"], f)
    with open(fichier_sortie.replace(".svg", ".meme"), 'w') as f:
        json.dump(resultat["meme_point"], f)
    print(f"[{couleur}] écriture de {fichier_sortie} ({len(resultat['segments'])} segments après linéarisation)")
    with open(fichier_sortie.replace(".svg", ".meme2"), 'w') as f:
        json.dump(resultat["meme_point_final"], f)
    _ecrire_svg_segments(fichier_sortie, resultat["segments"], resultat["attributs_svg"])
    return couleur


def optimiser_traces(fichiers, facteur_echelle, taille_nettoyage, taille_approximation, couleur,
                     taille_jonction=0.0):
    """
    Prépare le tracé d'une couleur : lecture de ses SVG (dans l'ordre donné),
    mise à l'échelle, nettoyage des segments trop courts, ordre des segments
    par plus proche voisin (k-d tree), linéarisation des courbes de Bézier et
    jonction des traits proches : quand le trait suivant commence à au plus
    `taille_jonction` mm de la fin du précédent, un pont droit les relie et le
    stylo reste posé (0 : aucune jonction).

    Retourne None s'il ne reste aucun segment, sinon un dictionnaire :
    `segments` (svgpathtools.Line en mm, dans l'ordre du tracé),
    `meme_point_final` (True si un segment part du point où finit le
    précédent), `attributs_svg` (largeur et hauteur en mm, celles du dernier
    SVG lu), et `sens` / `meme_point` (par segment d'origine).
    """
    print(f"--- couleur {couleur} : début ---")
    chemins_propres = []
    attributs_svg = None

    # --- Lecture et nettoyage ---
    for fichier_entree in fichiers:
        fich = os.path.basename(fichier_entree)
        chemins, attributs, attributs_svg = svgpathtools.svg2paths2(fichier_entree)
        # un SVG peut n'avoir aucun chemin (AutoTrace ne trace rien d'un bloc
        # plein collé à trois bords de l'image) : la couleur est alors ignorée
        print(f"[{couleur}] {len(chemins)} chemins ({sum(len(c) for c in chemins)} segments) dans {fich}")
        attributs_svg["width"]  = str(float(attributs_svg["width"])  * facteur_echelle)
        attributs_svg["height"] = str(float(attributs_svg["height"]) * facteur_echelle)
        for chemin in chemins:
            for seg in chemin:
                longueur_seg = seg.length() * facteur_echelle
                if longueur_seg >= taille_nettoyage:
                    chemins_propres.append(seg)

    n = len(chemins_propres)
    print(f"[{couleur}] {n} chemins après nettoyage")
    if n == 0:
        print(f"[{couleur}] aucun chemin, ignoré")
        return None

    # --- Initialisation du k-d tree ---
    disponible = np.ones(n, dtype=bool)
    arbre, table_correspondance = _construire_arbre(chemins_propres, disponible)

    # Reconstruction dès que la moitié des segments encore disponibles a été
    # consommée : l'arbre ne contient jamais plus de 50 % de points déjà
    # utilisés, ce qui borne la recherche du premier voisin disponible.
    seuil_reconstruction = max(10, n // 2)
    nb_supprimes_depuis_reconstruction = 0

    sens = []
    meme_point = []
    total_chemin_inutile = 0.
    total_chemin_utile = 0.
    dernier = complex(0, 0)
    chemins_optimises = []

    for k in range(n):
        point_requete = np.array([dernier.real, dernier.imag])
        k_actuel = min(8, len(table_correspondance))

        id_segment = -1
        sens_normal = True
        distance = 0.

        while id_segment == -1:
            k_q = min(k_actuel, len(table_correspondance))
            if k_q == 0:
                break
            distances, indices = arbre.query(point_requete, k=k_q)
            if np.isscalar(indices):
                indices = [int(indices)]
                distances = [float(distances)]

            for d, idx in zip(distances, indices):
                if not np.isfinite(d):
                    continue
                id_seg, est_debut = table_correspondance[idx]
                if disponible[id_seg]:
                    id_segment = id_seg
                    sens_normal = est_debut
                    distance = d
                    break

            if id_segment == -1:
                if k_actuel >= len(table_correspondance):
                    break
                k_actuel = min(k_actuel * 2, len(table_correspondance))

        segment_choisi = chemins_propres[id_segment]
        if sens_normal:
            dernier = segment_choisi.end
        else:
            dernier = segment_choisi.start

        sens.append(bool(sens_normal))
        meme_point.append(bool(distance == 0.))
        total_chemin_utile += segment_choisi.length()
        chemins_optimises.append(segment_choisi)
        total_chemin_inutile += distance

        disponible[id_segment] = False
        nb_supprimes_depuis_reconstruction += 1

        if nb_supprimes_depuis_reconstruction >= seuil_reconstruction:
            arbre, table_correspondance = _construire_arbre(chemins_propres, disponible)
            nb_supprimes_depuis_reconstruction = 0
            seuil_reconstruction = max(10, (n - k - 1) // 2)

    total_chemin_inutile += svgpathtools.Line(dernier, complex(0, 0)).length()
    print(f"[{couleur}] travail : {total_chemin_utile:.0f} / déplacement : {total_chemin_inutile:.0f}")

    # --- Mise à l'échelle et linéarisation des Bézier ---
    chemin_final = []
    meme_point_final = []
    for k in range(len(chemins_optimises)):
        seg = chemins_optimises[k]
        longueur_seg = seg.length() * facteur_echelle
        sens_normal = sens[k]
        meme1 = meme_point[k]

        if type(seg) == svgpathtools.path.Line:
            if sens_normal:
                seg2 = svgpathtools.path.Line(seg.start * facteur_echelle, seg.end * facteur_echelle)
            else:
                seg2 = svgpathtools.path.Line(seg.end * facteur_echelle, seg.start * facteur_echelle)
            chemin_final.append(seg2)
            meme_point_final.append(meme1)

        if type(seg) == svgpathtools.path.CubicBezier:
            nb_points = max(2, int(longueur_seg // taille_approximation))
            offset = 1 / nb_points
            tab = [0.]
            for j in range(1, nb_points):
                tab.append(j * offset)
            tab.append(1.)
            points = []
            for t in tab:
                points.append(seg.point(t) * facteur_echelle)
            if not sens_normal:
                points.reverse()
            for p in range(len(points) - 1):
                seg2 = svgpathtools.path.Line(points[p], points[p + 1])
                chemin_final.append(seg2)
                if p == 0:
                    meme_point_final.append(bool(meme1))
                else:
                    meme_point_final.append(True)

    # --- Jonction des traits proches ---
    if taille_jonction > 0 and chemin_final:
        joints, meme_joints, jonctions = [chemin_final[0]], [meme_point_final[0]], 0
        for seg, meme in zip(chemin_final[1:], meme_point_final[1:]):
            if not meme:
                ecart = abs(seg.start - joints[-1].end)
                if ecart <= taille_jonction:
                    if ecart > 0:
                        joints.append(svgpathtools.Line(joints[-1].end, seg.start))
                        meme_joints.append(True)
                    meme = True
                    jonctions += 1
            joints.append(seg)
            meme_joints.append(meme)
        chemin_final, meme_point_final = joints, meme_joints
        print(f"[{couleur}] {jonctions} traits joints au précédent (écart ≤ {taille_jonction:g} mm)")

    return {"segments": chemin_final, "meme_point_final": meme_point_final,
            "attributs_svg": attributs_svg, "sens": sens, "meme_point": meme_point}


def _ecrire_svg_segments(fichier, segments, attributs_svg):
    """
    Écrit une liste de segments droits (`svgpathtools.Line`) dans un SVG, à
    raison d'un `<path>` par segment.

    Produit octet pour octet le même fichier que
    `svgpathtools.wsvg(segments, svg_attributes=attributs_svg)` (même en-tête,
    trait de 1/1000 de la plus grande dimension de la boîte englobante,
    indentation par tabulations), sans passer par svgwrite puis minidom qui
    représentaient plus de 90 % du temps de l'étape 6.
    """
    epaisseur = "1"
    if segments:
        xs = [c for seg in segments for c in (seg.start.real, seg.end.real)]
        ys = [c for seg in segments for c in (seg.start.imag, seg.end.imag)]
        dx = max(xs) - min(xs)
        dy = max(ys) - min(ys)
        epaisseur = str(max(dx or 1, dy or 1) * 1e-3)
    lignes = ['<?xml version="1.0" ?>\n',
              '<svg xmlns="http://www.w3.org/2000/svg" '
              'xmlns:ev="http://www.w3.org/2001/xml-events" '
              'xmlns:xlink="http://www.w3.org/1999/xlink" baseProfile="full" '
              f'height="{attributs_svg["height"]}" version="1.1" '
              f'width="{attributs_svg["width"]}">\n',
              '\t<defs/>\n']
    for seg in segments:
        lignes.append(f'\t<path d="M {seg.start.real},{seg.start.imag} '
                      f'L {seg.end.real},{seg.end.imag}" fill="none" '
                      f'stroke="#000000" stroke-width="{epaisseur}"/>\n')
    lignes.append('</svg>\n')
    with open(fichier, "w", encoding="utf-8") as f:
        f.writelines(lignes)


def retourne_taille_image(fichier):
    """
    Retourne les dimensions en pixels d'un fichier image.

    Paramètres
    ----------
    fichier : str
        Chemin vers le fichier image (JPG, PNG, BMP, etc.).

    Retour
    ------
    (largeur, hauteur) : tuple d'entiers
        Largeur et hauteur de l'image en pixels.
    """
    with Image.open(fichier) as img:
        largeur, hauteur = img.size
    return largeur, hauteur


def commande_cmjn(amplitude, rayon, lissage_moyen):
    """Commande G'MIC de l'étape 1 CMJN : 4 canaux C, M, J, N en négatif,
    normalisés localement."""
    return (f"rgb2cmyk split c negate fx_normalize_local "
            f"{amplitude},{rayon},{NORMALISATION_LISSAGE_VOISINAGE},{lissage_moyen},1,{NORMALISATION_CANAUX}")


def cmyk_negatif_normalisation(fichier_entree, dossier_sortie_global, amplitude, rayon, lissage_moyen):
    """
    Étape 1 du pipeline : séparation CMJN, négatif et normalisation locale.

    Convertit l'image source de RGB en CMJN (Cyan, Magenta, Yellow, blacK),
    sépare les 4 canaux, applique un négatif sur chacun (afin de transformer
    les zones sombres en zones claires pour les étapes ultérieures de gravure),
    puis applique le filtre G'MIC `fx_normalize_local` qui équilibre les
    contrastes localement.

    Le résultat est écrit dans le sous-dossier `1-cmyk` du dossier de sortie,
    sous forme de 4 images PNG nommées `image_000000.png` à `image_000003.png`
    (correspondant respectivement à C, M, Y, K).

    Paramètres
    ----------
    fichier_entree : str
        Chemin vers l'image source à traiter.
    dossier_sortie_global : str
        Dossier racine où sera créé le sous-dossier `1-cmyk`.
    amplitude : float
        Amplitude de la normalisation locale (typiquement 0 à 60).
    rayon : int
        Rayon en pixels de la zone de normalisation (typiquement 1 à 64).
    lissage_moyen : float
        Lissage de la composante moyenne (typiquement 0 à 60).
    """
    g = gmic.Gmic()
    dossier_sortie = "1-cmyk"
    dossier_sortie_complet = os.path.join(dossier_sortie_global, dossier_sortie)
    _preparer_dossier_sortie(dossier_sortie_complet)
    commande = commande_cmjn(amplitude, rayon, lissage_moyen)
    fichier_sortie = os.path.join(dossier_sortie_complet, "image.png")
    cmd = f"input {_gmic_chemin(fichier_entree)} {commande} output {_gmic_chemin(fichier_sortie)}"
    print("séparation des couleurs, négatif, normalisation")
    g.run(cmd)
    del g


def _tableau(image):
    """Image gmic-py en tableau numpy float32 (hauteur, largeur, canaux).
    Pas `image.yxc`, qui convertit en uint8 : valeurs tronquées, et a/b
    négatifs du Lab ramenés à 0."""
    return image.to_numpy()[:, :, 0, :].transpose(1, 0, 2)


def separer_couleurs(fichier_entree, dossier_sortie_global, nombre, lissage, palette=None,
                     dossier_sortie="1-couleurs", agrandissement=1):
    """
    Étape 1 du mode couleurs : séparation de l'image en aplats de couleurs.

    1. G'MIC : lissage bilatéral (optionnel), agrandissement (optionnel,
       interpolation de Lanczos), passage en Lab, puis palette de
       `nombre` couleurs trouvée par k-means (`colormap`), ou palette imposée
       (les couleurs des stylos). Une entrée « papier » blanche est ajoutée à
       la palette : les pixels qui en sont le plus proches ne sont pas tracés.
       Chaque pixel est attribué à la couleur la plus proche (`index`).
    2. Densité de chaque couleur dans sa zone : (100 - L) / (100 - L_ref),
       bornée à [0, 1], où L_ref est la luminosité des 2 % de pixels les plus
       foncés de la zone. Prendre la luminosité moyenne de la couleur ferait
       saturer la moitié de la zone, que la gravure laisse ensuite vide.

    Écrit dans `1-couleurs` :
    - une carte de densité par couleur, `couleur<n>_<rrggbb>.png`, au format
      de l'étape 1 du mode CMJN (sombre = encre) ; une couleur à laquelle
      aucun pixel n'est attribué n'a pas de fichier ;
    - `aplats.png` : l'image en aplats de la palette (papier en blanc) ;
    - `luminosite.png` : la luminosité L (Lab) de l'image, en 16 bits
      (L × `ECHELLE_LUMINOSITE`), que la normalisation utilise ;
    - `palette.json` : les couleurs, leur part de l'image, leur luminosité
      de référence L_ref, la part du papier, l'agrandissement appliqué et la
      largeur de l'image d'origine (l'étape de redimensionnement s'en sert
      pour garder la taille du dessin).

    Agrandir l'image donne des hachures plus fines et plus nombreuses : la
    gravure les espace d'un nombre fixe de pixels. Les étapes 2 à 5 prennent
    alors le temps d'une image de cette taille (×2 : environ 4 fois plus).

    Paramètres
    ----------
    fichier_entree : str
        Image source.
    dossier_sortie_global : str
        Dossier racine où sera créé le sous-dossier de sortie.
    nombre : int
        Nombre de couleurs cherchées par k-means (ignoré si `palette`).
    lissage : float
        Écart type spatial (px) du lissage bilatéral ; 0 = pas de lissage.
    palette : list[str] ou None
        Couleurs imposées ("#rrggbb"). Vide ou None : palette automatique.
    dossier_sortie : str
        Sous-dossier écrit.
    agrandissement : float
        Facteur d'agrandissement de l'image (1 = taille d'origine), ramené
        si besoin pour que l'image agrandie ne dépasse pas
        `PIXELS_MAX_AGRANDISSEMENT`.
    """
    chemin_sortie = os.path.join(dossier_sortie_global, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    return separer_couleurs_dans(fichier_entree, chemin_sortie, nombre, lissage, palette, agrandissement)


def separer_couleurs_dans(fichier_entree, chemin_sortie, nombre, lissage, palette=None, agrandissement=1):
    """Séparation en couleurs (voir `separer_couleurs`) écrite directement
    dans `chemin_sortie`, qui doit exister. Retourne le contenu de
    `palette.json`."""
    imposee = [ImageColor.getrgb(c)[:3] for c in (palette or [])]
    if imposee:
        canaux = "^".join(",".join(str(c[i]) for c in imposee) for i in range(3))
        commande_palette = f"({canaux}) rgb2lab. 1"
        print(f"palette imposée de {len(imposee)} couleurs")
    else:
        commande_palette = f"+colormap. {int(nombre)},1,1"
        print(f"recherche d'une palette de {int(nombre)} couleurs (k-means)")
    g = gmic.Gmic()
    images = g.run(f"input {_gmic_chemin(fichier_entree)} to_rgb")
    largeur, hauteur = images[0].width, images[0].height

    # Lissage sur l'image d'origine (rayon en pixels d'origine), puis
    # agrandissement de Lanczos (interpolation 6), borné à [0, 255] car
    # Lanczos dépasse légèrement autour des contours.
    lissage = float(lissage)
    if lissage > 0:
        g.run(f"bilateral {lissage},12", images)
    agrandissement = max(1.0, float(agrandissement))
    plafond = math.sqrt(PIXELS_MAX_AGRANDISSEMENT / (largeur * hauteur))
    if agrandissement > plafond:
        print(f"⚠️  agrandissement ×{agrandissement:g} ramené à ×{max(1.0, plafond):.2f} : "
              f"l'image agrandie dépasserait {PIXELS_MAX_AGRANDISSEMENT // 1_000_000} Mpx")
        agrandissement = max(1.0, plafond)
    if agrandissement > 1:
        nouvelle = (round(largeur * agrandissement), round(hauteur * agrandissement))
        g.run(f"resize {nouvelle[0]},{nouvelle[1]},1,3,6 c 0,255", images)
        print(f"agrandissement ×{agrandissement:g} (Lanczos) : {largeur}×{hauteur} → "
              f"{nouvelle[0]}×{nouvelle[1]} px")

    # Pile G'MIC : [0] RGB, [1] Lab, [2] palette Lab + papier, [3] index, [4] palette RGB.
    # Lab avec l'illuminant D65 (argument 1) : le défaut de G'MIC (illuminant E)
    # donne des valeurs extrêmes aux couleurs saturées (bleu pur : L=9.6,
    # a=182, b=-155 au lieu de 32, 79, -108), et un bleu foncé y était plus
    # proche du papier blanc que d'un stylo bleu.
    g.run(f"+rgb2lab 1 {commande_palette} (100^0^0) a[-2,-1] x +index.. [-1],0,0 +lab2rgb[-2] 1", images)
    luminosite = _tableau(images[1])[..., 0].copy()
    index = _tableau(images[3])[..., 0].astype(np.intp)
    palette_rgb = np.clip(np.rint(_tableau(images[4])[0]), 0, 255).astype(np.uint8)
    del images, g
    n = palette_rgb.shape[0] - 1  # la dernière entrée est le papier
    if imposee:
        palette_rgb[:n] = np.array(imposee, dtype=np.uint8)
    palette_rgb[n] = (255, 255, 255)

    Image.fromarray(palette_rgb[index]).save(os.path.join(chemin_sortie, "aplats.png"))
    Image.fromarray(np.rint(np.clip(luminosite, 0, 100) * ECHELLE_LUMINOSITE).astype(np.uint16)).save(
        os.path.join(chemin_sortie, FICHIER_LUMINOSITE))
    total = index.size
    infos = []
    for k in range(n):
        masque = index == k
        rgb = tuple(int(v) for v in palette_rgb[k])
        nom = nom_couleur(k + 1, rgb)
        part = float(masque.sum()) / total
        infos.append({"nom": nom, "hex": "#" + nom.split("_")[1], "part": round(part, 4)})
        if not masque.any():
            print(f"{nom} : aucun pixel, couleur ignorée")
            continue
        reference = float(np.percentile(luminosite[masque], 2))
        infos[-1]["reference"] = round(reference, 3)
        couverture = np.clip((100 - luminosite) / max(100 - reference, 1e-3), 0, 1) * masque
        Image.fromarray((255 * (1 - couverture)).astype(np.uint8)).save(
            os.path.join(chemin_sortie, f"{nom}.png"))
        print(f"{nom} : {100 * part:.1f} % de l'image")
    papier = float((index == n).sum()) / total
    print(f"papier : {100 * papier:.1f} % de l'image")
    resume = {"automatique": not imposee, "couleurs": infos, "papier": round(papier, 4),
              "agrandissement": round(agrandissement, 4),
              "largeur_origine": largeur, "hauteur_origine": hauteur}
    with open(os.path.join(chemin_sortie, "palette.json"), "w", encoding="utf-8") as f:
        json.dump(resume, f, indent=2, ensure_ascii=False)
    return resume


def normaliser_couleurs(dossier, amplitude, rayon, lissage_moyen, agrandissement=1,
                        dossier_entree="1-couleurs", dossier_sortie="2-normalize"):
    """
    Étape 2 du mode couleurs : normalisation locale des cartes de densité.

    Applique le filtre G'MIC `fx_normalize_local` de l'étape 1 du mode CMJN,
    avec les mêmes réglages : il étire le contraste de chaque voisinage, ce
    qui fait ressortir les détails là où la densité varie peu. Une amplitude
    de 0 laisse les cartes inchangées.

    Le filtre ne travaille pas sur la carte de la séparation, mais sur la
    densité de la couleur calculée sur toute l'image, (100 - L) / (100 - L_ref)
    à partir de `luminosite.png`, comme en CMJN où chaque canal couvre toute
    l'image. Le masque de la couleur (sa zone dans la carte de la séparation)
    est appliqué ensuite. Sur la carte masquée, le filtre voyait le papier
    blanc au bord de chaque zone et étirait tout le voisinage jusqu'au noir :
    un tiers à la moitié des zones saturées, que la gravure laisse vides.

    Les distances (rayon, lissages) sont en pixels de l'image d'origine :
    elles sont multipliées par l'agrandissement appliqué à la séparation,
    pour que la normalisation garde le même effet sur le dessin.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà le dossier d'entrée).
    amplitude : float
        Amplitude de la normalisation locale (typiquement 0 à 60).
    rayon : int
        Rayon en pixels de la zone de normalisation (typiquement 1 à 64).
    lissage_moyen : float
        Lissage de la composante moyenne (typiquement 0 à 60).
    agrandissement : float
        Agrandissement appliqué par la séparation (`palette.json`).
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    """
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    luminosite = os.path.join(chemin_entree, FICHIER_LUMINOSITE)
    liste_fichiers = sorted(f for f in os.listdir(chemin_entree) if MOTIF_NOM_COULEUR.match(f))
    if float(amplitude) == 0:
        _preparer_dossier_sortie(chemin_sortie)
        for fich in liste_fichiers:
            shutil.copyfile(os.path.join(chemin_entree, fich), os.path.join(chemin_sortie, fich))
        print(f"amplitude 0 : {len(liste_fichiers)} cartes de la séparation reprises telles quelles")
        return
    with open(os.path.join(chemin_entree, "palette.json"), encoding="utf-8") as f:
        references = {c["nom"]: c.get("reference") for c in json.load(f)["couleurs"]}
    if not os.path.isfile(luminosite) or any(references.get(f.split(".")[0]) is None for f in liste_fichiers):
        raise FileNotFoundError("séparation faite par une version précédente (luminosité absente) : "
                                "relancer l'étape de séparation")
    _preparer_dossier_sortie(chemin_sortie)

    distances = distances_normalisation(rayon, lissage_moyen, agrandissement)
    taches = []
    for fich in liste_fichiers:
        cmd = commande_normalisation_couleur(
            luminosite, os.path.join(chemin_entree, fich), os.path.join(chemin_sortie, fich),
            references[fich.split(".")[0]], amplitude, distances)
        taches.append((cmd, f"normalisé : {fich}"))

    print(f"normalisation locale de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches)),
                             initializer=_init_gmic_worker) as pool:
        for _ in pool.map(_gmic_run_task, taches):
            pass


def decalages_niveaux(nb_images):
    """Décalages (%) des niveaux du découpage : 0, 20, 40, 60, 80 pour 5."""
    return list(range(0, 100, math.ceil(100 / nb_images)))


def commande_niveau(decalage):
    """Commande G'MIC d'un niveau : éclaircit de `decalage` %, puis borne."""
    return f"add {decalage}% cut 0,255"


def distances_normalisation(rayon, lissage_moyen, agrandissement):
    """Rayon, lissage du voisinage et lissage moyen (px) de la normalisation
    d'une image agrandie : les réglages sont en pixels de l'image d'origine."""
    agrandissement = max(1.0, float(agrandissement))
    rayon_px = max(1, round(float(rayon) * agrandissement))
    voisinage = NORMALISATION_LISSAGE_VOISINAGE * agrandissement
    lissage_px = float(lissage_moyen) * agrandissement
    if agrandissement > 1:
        print(f"image agrandie ×{agrandissement:g} : rayon {rayon} → {rayon_px} px, "
              f"lissage moyen {lissage_moyen:g} → {lissage_px:g} px")
    return rayon_px, voisinage, lissage_px


def commande_normalisation_couleur(luminosite, fichier_entree, fichier_sortie, reference,
                                   amplitude, distances):
    """Commande G'MIC complète (lecture et écriture comprises) de la
    normalisation d'une carte de couleur : [0] densité de la couleur sur
    toute l'image (sombre = encre), normalisée ; [1] masque, 255 hors de la
    zone de la couleur (blanc de la carte)."""
    rayon_px, voisinage, lissage_px = distances
    etendue = max(100 - reference, 1e-3)
    return (f"input {_gmic_chemin(luminosite)} "
            f"f \"255*(1-min(1,max(0,(100-i/{ECHELLE_LUMINOSITE})/{etendue:.6g})))\" "
            f"fx_normalize_local {amplitude},{rayon_px},{voisinage:g},{lissage_px:g},1,{NORMALISATION_CANAUX} "
            f"input {_gmic_chemin(fichier_entree)} ge. 255 *. 255 max "
            f"output {_gmic_chemin(fichier_sortie)}")


def decouper(dossier, nb_images):
    """
    Étape 2 du pipeline : découpage de chaque canal en N niveaux d'intensité.

    Pour chaque image présente dans `1-cmyk`, génère plusieurs versions
    décalées en luminosité (par incréments de 100/nb_images %), puis re-clamp
    les valeurs dans [0, 255]. Cela revient à produire des "tranches"
    d'intensité comparables à des courbes de niveau de densité.

    Les fichiers sont aussi renommés à cette étape : les suffixes numériques
    `000000` à `000003` produits par G'MIC sont remplacés par les noms
    explicites de couleurs `cyan`, `magenta`, `yellow`, `black`.

    Le résultat est écrit dans le sous-dossier `2-cut`.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà `1-cmyk`).
    nb_images : int
        Nombre de tranches d'intensité à générer par couleur (typiquement 2 à 10).
    """
    dossier_entree = "1-cmyk"
    dossier_sortie = "2-cut"
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))
    liste_decalage = decalages_niveaux(nb_images)

    taches = []
    for fich in liste_fichiers:
        for decalage in liste_decalage:
            commande = commande_niveau(decalage)
            fichier_entree = os.path.join(chemin_entree, fich)
            fich_out = (fich.replace("000000", "cyan")
                           .replace("000001", "magenta")
                           .replace("000002", "yellow")
                           .replace("000003", "black")
                           .replace(".png", f"_{decalage}.png"))
            fichier_sortie = os.path.join(chemin_sortie, fich_out)
            cmd = f"input {_gmic_chemin(fichier_entree)} {commande} output {_gmic_chemin(fichier_sortie)}"
            taches.append((cmd, f"découpé : {fich_out}"))

    print(f"découpage de {len(liste_fichiers)} canaux en {nb_images} couches sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches)),
                             initializer=_init_gmic_worker) as pool:
        for _ in pool.map(_gmic_run_task, taches):
            pass


def graver(dossier, rayon, densite=50, coherence=18, seuil=40, aire_min=5,
           dossier_entree="2-cut", dossier_sortie="3-engrave", motif=None):
    """
    Étape 3 du pipeline (des deux modes) : filtre "gravure" sur chaque image.

    Applique le filtre G'MIC `fx_engrave` à toutes les images du dossier
    d'entrée (`2-cut` par défaut). Ce filtre simule une gravure au burin en
    transformant les zones sombres en hachures de traits parallèles, dont
    l'épaisseur dépend du paramètre `rayon`. Les paramètres non exposés
    (contours 0, suppression des zones plates 0.1, pas de fond coloré)
    restent fixes ; les valeurs par défaut de `densite`, `coherence`, `seuil`
    et `aire_min` sont celles trouvées expérimentalement pour le mode CMJN.

    Le résultat est écrit dans le dossier de sortie (`3-engrave` par défaut).

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà le dossier d'entrée).
    rayon : float
        Épaisseur des traits de gravure (typiquement 0 à 2).
    densite : float
        Densité des hachures (0 à 200).
    coherence : float
        À quel point les traits suivent les formes de l'image (0 à 40).
    seuil : float
        Niveau de gris (%) à partir duquel une zone est hachurée (0 à 100).
    aire_min : int
        Aire minimale des traits : supprime les petites taches (-256 à 256).
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    motif : re.Pattern ou None
        Si donné, seuls les fichiers dont le nom correspond sont traités.
    """
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(f for f in os.listdir(chemin_entree) if motif is None or motif.match(f))

    taches = []
    for fich in liste_fichiers:
        commande = f"fx_engrave {rayon},{densite},0,{coherence},{seuil},{aire_min},0.1,0,10,1,0,0,0,1"
        fichier_entree = os.path.join(chemin_entree, fich)
        fichier_sortie = os.path.join(chemin_sortie, fich)
        cmd = f"input {_gmic_chemin(fichier_entree)} {commande} output {_gmic_chemin(fichier_sortie)}"
        taches.append((cmd, f"gravé : {fich}"))

    print(f"gravure de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches)),
                             initializer=_init_gmic_worker) as pool:
        for _ in pool.map(_gmic_run_task, taches):
            pass


def amplitude_deformation(niveau):
    """Amplitude de la déformation d'un niveau du découpage : les niveaux
    clairs sont plus déformés (0 jusqu'à 33 %, 1 jusqu'à 66 %, 2 au-delà)."""
    if niveau > 66:
        return 2
    if niveau > 33:
        return 1
    return 0


def commande_deformation(graine, amplitude, luminosite=-7.8, contraste=100, gamma=-9.4):
    """Commande G'MIC de l'étape 4 CMJN : déformation aléatoire (graine
    donnée) puis tramage noir et blanc."""
    return (f"srand {graine} deform {amplitude} "
            f"fx_ditheredbw {luminosite},{contraste},{gamma},0,0,0")


def deformer(dossier, graine=0):
    """
    Étape 4 du pipeline : déformation légère et tramage (dithering noir et blanc).

    Pour chaque image du sous-dossier `3-engrave` :
    - applique une déformation dont l'amplitude dépend du suffixe numérique
      du fichier (0, 33, 66) : couches plus claires = plus déformées, ce qui
      apporte de la variété visuelle entre les tranches d'intensité ;
    - applique le filtre G'MIC `fx_ditheredbw` qui binarise l'image en
      utilisant un tramage stylisé.

    Le résultat est écrit dans le sous-dossier `4-deform`.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà `3-engrave`).
    graine : int
        Graine de la déformation, qui est aléatoire : chaque fichier reçoit
        sa propre graine dérivée de celle-ci et de son nom (`graine_calque`),
        si bien que deux exécutions donnent exactement le même résultat.
    """
    dossier_entree = "3-engrave"
    dossier_sortie = "4-deform"
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))

    taches = []
    for fich in liste_fichiers:
        numero = int(fich.split("_")[-1].split(".")[0])
        nom_calque = os.path.splitext(fich)[0].removeprefix("image_")  # cyan_34
        commande = commande_deformation(graine_calque(graine, nom_calque),
                                        amplitude_deformation(numero))
        fichier_entree = os.path.join(chemin_entree, fich)
        fichier_sortie = os.path.join(chemin_sortie, fich)
        cmd = f"input {_gmic_chemin(fichier_entree)} {commande} output {_gmic_chemin(fichier_sortie)}"
        taches.append((cmd, f"déformé/dithered : {fich}"))

    print(f"déformation + dithering de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches)),
                             initializer=_init_gmic_worker) as pool:
        for _ in pool.map(_gmic_run_task, taches):
            pass


def tramer(dossier, luminosite=-7.8, contraste=100, gamma=-9.4,
           dossier_entree="3-engrave", dossier_sortie="4-dither"):
    """
    Étape 4 du mode couleurs : tramage noir et blanc, sans déformation.

    Applique à chaque gravure le filtre G'MIC `fx_ditheredbw` (le même que
    l'étape 4 du mode CMJN, sans le `deform` qui la précède), pour donner à
    AutoTrace une image en noir et blanc.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà le dossier d'entrée).
    luminosite, contraste, gamma : float
        Réglages (%) appliqués avant le tramage, de -100 à 100. Avec un
        contraste de 100, le tramage revient à un seuil que la luminosité
        déplace.
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    """
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))

    taches = []
    for fich in liste_fichiers:
        commande = f"fx_ditheredbw {luminosite},{contraste},{gamma},0,0,0"
        fichier_entree = os.path.join(chemin_entree, fich)
        fichier_sortie = os.path.join(chemin_sortie, fich)
        cmd = f"input {_gmic_chemin(fichier_entree)} {commande} output {_gmic_chemin(fichier_sortie)}"
        taches.append((cmd, f"tramé : {fich}"))

    print(f"tramage de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches)),
                             initializer=_init_gmic_worker) as pool:
        for _ in pool.map(_gmic_run_task, taches):
            pass


def vectoriser(dossier, dossier_entree="4-deform", dossier_sortie="5-vector"):
    """
    Étape 5 du pipeline (des deux modes) : vectorisation des images binarisées.

    Convertit chaque PNG du dossier d'entrée (`4-deform` par défaut) en SVG en utilisant
    AutoTrace en mode `centerline`. Ce mode extrait les **lignes médianes**
    des traits binarisés (et non leur contour), ce qui est idéal pour un
    tracé au stylo : un trait épais devient une seule ligne suivant son
    axe, et non deux lignes le contournant.

    Le résultat est écrit dans le dossier de sortie (`5-vector` par défaut),
    avec un SVG par PNG d'entrée.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà le dossier d'entrée).
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    """
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))

    taches = []
    for fich in liste_fichiers:
        fichier_entree = os.path.join(chemin_entree, fich)
        fich_out = fich.replace(".png", ".svg")
        fichier_sortie = os.path.join(chemin_sortie, fich_out)
        taches.append((fichier_entree, fichier_sortie, fich))

    print(f"vectorisation de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches))) as pool:
        for _ in pool.map(_vectoriser_un_fichier, taches):
            pass


def _construire_arbre(chemins_propres, disponible):
    """
    Construit un k-d tree à partir des extrémités (start/end) des segments
    encore disponibles.

    Retourne (arbre, table_correspondance) où :
      - arbre : cKDTree contenant 2*n_dispo points 2D
      - table_correspondance[i] = (id_segment, est_debut)
        permet de retrouver à quel segment correspond le i-ème point indexé
        et si c'est son point de départ (True) ou de fin (False).
    """
    points = []
    table_correspondance = []
    for i in range(len(chemins_propres)):
        if disponible[i]:
            seg = chemins_propres[i]
            points.append([seg.start.real, seg.start.imag])
            table_correspondance.append((i, True))
            points.append([seg.end.real, seg.end.imag])
            table_correspondance.append((i, False))
    if not points:
        return None, []
    return cKDTree(np.array(points)), table_correspondance


def redimensionner(dossier, facteur_echelle, taille_nettoyage, taille_approximation,
                   dossier_entree="5-vector", dossier_sortie="6-resize", un_svg_par_couleur=False,
                   largeur_reference=None):
    """
    Étape 6 du pipeline : redimensionnement, nettoyage, optimisation et linéarisation.

    C'est l'étape la plus complexe et calculatoire. Pour chacune des quatre
    couleurs (black, cyan, magenta, yellow), elle effectue les opérations
    suivantes :

    1. **Lecture et fusion** : tous les SVG correspondant à la couleur
       (issus des différentes tranches d'intensité de l'étape 5) sont lus
       et leurs segments concaténés.
    2. **Nettoyage** : les segments dont la longueur (après mise à l'échelle)
       est inférieure à `taille_nettoyage` sont supprimés. Cela élimine les
       artefacts de vectorisation tout en préservant les détails utiles.
    3. **Optimisation du parcours** : recherche du plus proche voisin
       (algorithme glouton) pour ordonner les segments de manière à minimiser
       les déplacements à vide. Utilise un k-d tree (`scipy.spatial.cKDTree`)
       avec suppression paresseuse et reconstruction périodique pour rester
       en O(n log n) au lieu de O(n²).
       Pour chaque segment, les deux extrémités (start et end) sont candidates,
       et le sens de parcours retenu est celui qui minimise la distance.
    4. **Linéarisation des courbes de Bézier** : les `CubicBezier` sont
       approximés par une suite de segments droits dont la longueur cible
       est `taille_approximation`.
    5. **Sauvegarde** : un SVG final par couleur est écrit dans `6-resize`,
       accompagné de trois fichiers JSON :
       - `.sens` : sens de parcours de chaque segment original ;
       - `.meme` : True si la fin du segment précédent coïncide avec le début
         du courant (= continuité parfaite, pas besoin de lever l'outil) ;
       - `.meme2` : version étendue après linéarisation des Bézier, utilisée
         par l'étape 7 pour décider quand lever/baisser l'outil.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà `5-vector`).
    facteur_echelle : float
        Multiplicateur appliqué aux coordonnées : 1.0 conserve la taille
        en pixels d'origine, des valeurs plus petites/grandes redimensionnent
        proportionnellement.
    taille_nettoyage : float
        Longueur minimale (en mm une fois mis à l'échelle) en-dessous de
        laquelle un segment est jeté.
    taille_approximation : float
        Longueur cible (en mm) des segments droits utilisés pour approximer
        les courbes de Bézier.
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    un_svg_par_couleur : bool
        Mode couleurs : chaque SVG d'entrée est une couleur à lui seul et
        garde son nom. Sinon (CMJN), les SVG sont regroupés selon le nom de
        couleur qu'ils contiennent (black, cyan, magenta, yellow).
    largeur_reference : float ou None
        Largeur (px) de l'image à laquelle `facteur_echelle` se rapporte. Si
        les SVG sont plus larges (image agrandie avant la séparation), le
        facteur est réduit d'autant : la taille du dessin en mm ne change pas.
    """
    facteur_echelle = float(facteur_echelle)
    taille_nettoyage = float(taille_nettoyage)
    taille_approximation = float(taille_approximation)
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))

    # Une tâche par couleur : on ne passe au worker que la liste des SVGs
    # qui le concernent, pour éviter du pickle inutile.
    if largeur_reference:
        svgs = [f for f in liste_fichiers if f.endswith(".svg")]
        if svgs:
            with open(os.path.join(chemin_entree, svgs[0]), encoding="utf-8") as f:
                largeur_svg = _MOTIF_LARGEUR_SVG.search(f.read(2000))
            if largeur_svg and float(largeur_svg.group(1)) != float(largeur_reference):
                rapport = float(largeur_reference) / float(largeur_svg.group(1))
                facteur_echelle *= rapport
                print(f"tracés {1 / rapport:.4g} fois plus larges que l'image d'origine (agrandissement) : "
                      f"facteur d'échelle ramené à {facteur_echelle:.6g} mm/px")

    if un_svg_par_couleur:
        groupes = [(f[:-len(".svg")], [f]) for f in liste_fichiers if f.endswith(".svg")]
    else:
        groupes = [(couleur, [f for f in liste_fichiers if couleur in f])
                   for couleur in ["black", "cyan", "magenta", "yellow"]]
    taches = [(couleur, fichiers_couleur, chemin_entree, chemin_sortie,
               facteur_echelle, taille_nettoyage, taille_approximation)
              for couleur, fichiers_couleur in groupes]

    print(f"redimensionnement de {len(taches)} couleurs sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches))) as pool:
        for _ in pool.map(_traiter_couleur_etape6, taches):
            pass


def generer_gcode(dossier, hauteur_deplacement, hauteur_ecriture, inverser_y=False,
                  dossier_entree="6-resize", dossier_sortie="7-gcode"):
    """
    Étape 7 du pipeline : génération du G-code à partir des SVG optimisés.

    Pour chaque SVG du sous-dossier `6-resize`, génère un fichier `.gcode`
    contenant les instructions machine :

    - **Coordonnées absolues**, unités en **millimètres**, résolution 0.1 mm.
    - Pour chaque segment :
      - Si le fichier `.meme2` indique qu'il y a continuité avec le segment
        précédent (`True`), l'outil reste en position d'écriture et trace
        directement (`g.move`).
      - Sinon, l'outil est levé à `hauteur_deplacement` (mouvement rapide
        vers la nouvelle position de départ), puis abaissé à `hauteur_ecriture`,
        avant de tracer le segment.
    - À la fin du fichier, l'outil remonte à Z=5 et retourne à l'origine (0, 0).
    - Axe Y : par défaut le G-code garde la convention SVG (origine en haut à
      gauche, Y vers le bas). Avec `inverser_y=True`, Y est remplacé par
      `hauteur - Y` (origine en bas à gauche, convention CNC) et le fichier
      commence par le commentaire `MARQUEUR_Y_INVERSE`.

    Cette logique exploite directement le travail d'optimisation de l'étape 6
    (regroupement par couleur, ordre des segments, marqueurs de continuité)
    pour minimiser le nombre de levages d'outil et réduire le temps machine.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (contenant déjà `6-resize`).
    hauteur_deplacement : float
        Position Z (mm) lorsque l'outil se déplace à vide (typiquement 1 à 15).
    hauteur_ecriture : float
        Position Z (mm) lorsque l'outil trace (typiquement -10 à 0).
    inverser_y : bool
        Si True, produit un G-code avec Y vers le haut (convention CNC).
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    """
    hauteur_deplacement = float(hauteur_deplacement)
    hauteur_ecriture = float(hauteur_ecriture)
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)
    liste_fichiers = sorted(os.listdir(chemin_entree))

    taches = []
    for fich in liste_fichiers:
        if ".svg" in fich:
            fichier_entree = os.path.join(chemin_entree, fich)
            fich_out = fich.replace(".svg", ".gcode")
            fichier_sortie = os.path.join(chemin_sortie, fich_out)
            taches.append((fichier_entree, fichier_sortie, fich,
                           hauteur_deplacement, hauteur_ecriture, bool(inverser_y)))

    print(f"génération G-code de {len(taches)} fichiers sur {_nb_workers(len(taches))} workers")
    with ProcessPoolExecutor(max_workers=_nb_workers(len(taches))) as pool:
        for _ in pool.map(_generer_gcode_un_fichier, taches):
            pass

def previsualiser_gcode(dossier, dpi=150, marge_mm=10,
                        epaisseur_trait_mm=0.5, fond="white",
                        afficher_deplacements=False,
                        dossier_entree="7-gcode", dossier_sortie="8-preview"):
    """
    Génère une image PNG par fichier G-code + une image composite finale
    superposant les couleurs : les 4 encres CMJN, ou les stylos du mode
    couleurs, dont la couleur est lue dans le nom du fichier
    (`couleur2_49395d.gcode`).

    Deux passes parallèles (un worker par couleur) : lecture des G-code et
    calcul de la boîte englobante commune, puis rendu de chaque couleur. La
    composition multiplie ensuite les couches entre elles, comme des encres
    superposées.

    Paramètres
    ----------
    dossier : str
        Dossier racine du projet (celui qui contient 7-gcode).
    dpi : int
        Résolution de l'image générée. 150 dpi donne une bonne qualité.
    marge_mm : float
        Marge blanche autour du dessin, en millimètres.
    epaisseur_trait_mm : float
        Largeur du trait du stylo, en millimètres (convertie en pixels
        selon le dpi, 1 pixel minimum).
    fond : str
        Couleur de fond ("white", "black", ou code hex).
    afficher_deplacements : bool
        Si True, dessine aussi les déplacements à vide en pointillés gris
        (utile pour visualiser le parcours machine et l'efficacité de
        l'optimisation k-d tree).
    dossier_entree, dossier_sortie : str
        Sous-dossiers lus et écrits.
    """
    chemin_entree = os.path.join(dossier, dossier_entree)
    chemin_sortie = os.path.join(dossier, dossier_sortie)
    _preparer_dossier_sortie(chemin_sortie)

    entrees = []
    for fich in sorted(os.listdir(chemin_entree)):
        if not fich.endswith(".gcode"):
            continue
        couleur = fich.replace(".gcode", "")
        rgb = COULEURS_CMJN.get(couleur) or rgb_de_nom(fich)  # mode couleurs : dans le nom
        if rgb is None:
            print(f"  ⚠️  couleur inconnue ignorée : {fich}")
            continue
        entrees.append((couleur, os.path.join(chemin_entree, fich), rgb))
    rendre_gcode(entrees, chemin_sortie, dpi, marge_mm, epaisseur_trait_mm, fond, afficher_deplacements)


# Couleurs des encres CMJN, au format RGB, pour le rendu
COULEURS_CMJN = {
    "cyan":    (0, 174, 239),
    "magenta": (236, 0, 140),
    "yellow":  (255, 242, 0),
    "black":   (0, 0, 0),
}


def _nombre_mm(valeur):
    """Nombre court pour un SVG en mm : au centième, sans zéros inutiles.
    L'arrondi au millionième d'abord efface les écarts de calcul (un Y
    inversé puis redressé) qui feraient tomber un nombre de l'autre côté
    d'un demi-centième."""
    texte = f"{round(valeur, 6):.2f}".rstrip("0").rstrip(".")
    return "0" if texte in ("", "-0") else texte


def ecrire_svg_gcode(chemin, couches, xmin, ymin, largeur_mm, hauteur_mm, marge_mm):
    """SVG du dessin en mm, au cadrage et dans le sens du rendu PNG : un
    calque Inkscape par G-code, dans l'ordre de `couches` (liste de (nom,
    "#rrggbb", largeur du trait en mm, traces)), chacun fait d'un seul tracé
    sans remplissage. Couleur et largeur sont écrites sur le tracé lui-même
    et les coordonnées sans transformation, pour les logiciels qui lisent
    le SVG le plus simplement."""
    largeur, hauteur = _nombre_mm(largeur_mm), _nombre_mm(hauteur_mm)
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<svg xmlns="http://www.w3.org/2000/svg" '
              'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
              f'width="{largeur}mm" height="{hauteur}mm" viewBox="0 0 {largeur} {hauteur}">']
    for nom, hexa, epaisseur, traces in couches:
        morceaux, precedent = [], None
        for x0, y0, x1, y1 in traces:
            if precedent != (x0, y0):
                morceaux.append(f"M {_nombre_mm(x0 - xmin + marge_mm)} {_nombre_mm(y0 - ymin + marge_mm)}")
            morceaux.append(f"L {_nombre_mm(x1 - xmin + marge_mm)} {_nombre_mm(y1 - ymin + marge_mm)}")
            precedent = (x1, y1)
        nom_xml = escape(nom, {'"': "&quot;"})
        lignes.append(f'<g id="calque-{nom_xml}" inkscape:groupmode="layer" inkscape:label="{nom_xml}">')
        if morceaux:
            lignes.append(f'<path id="trace-{nom_xml}" fill="none" stroke="{hexa}" '
                          f'stroke-width="{_nombre_mm(epaisseur)}" stroke-linecap="round" '
                          f'stroke-linejoin="round" d="{" ".join(morceaux)}"/>')
        lignes.append("</g>")
    lignes.append("</svg>")
    with open(chemin, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")


def rendre_gcode(entrees, chemin_sortie, dpi=150, marge_mm=10, epaisseur_trait_mm=0.5,
                 fond="white", afficher_deplacements=False, epaisseurs=None, chemin_svg=None):
    """
    Rendu de G-code (voir `previsualiser_gcode`) : `entrees` est la liste des
    (nom de la couleur, fichier G-code, couleur RGB). Écrit `<nom>.png` pour
    chaque couleur qui a des traits et `compose.png` dans `chemin_sortie`, et
    retourne la liste des noms rendus (vide s'il n'y a aucun trait).
    `epaisseurs` donne, par nom, une largeur de trait (mm) autre que
    `epaisseur_trait_mm`. `chemin_svg` : écrit aussi le dessin en SVG
    (voir `ecrire_svg_gcode`).
    """
    couleurs = [nom for nom, _, _ in entrees]
    couleurs_rgb = {nom: rgb for nom, _, rgb in entrees}
    if not couleurs:
        print("⚠️  aucun fichier G-code trouvé")
        return []

    with ProcessPoolExecutor(max_workers=_nb_workers(len(couleurs))) as pool:
        # --- Première passe : lecture des G-code et bbox globale ---
        print(f"analyse de {len(couleurs)} fichiers G-code sur {_nb_workers(len(couleurs))} workers")
        chemins = [chemin for _, chemin, _ in entrees]
        donnees_par_couleur = dict(zip(couleurs, pool.map(_analyser_gcode_etape8, chemins)))

        bboxes = [bbox for (_, _, bbox) in donnees_par_couleur.values() if bbox is not None]
        if not bboxes:
            print("⚠️  aucun trait trouvé dans les G-code")
            return []
        xmin = min(b[0] for b in bboxes)
        ymin = min(b[1] for b in bboxes)
        xmax = max(b[2] for b in bboxes)
        ymax = max(b[3] for b in bboxes)
        largeur_mm = (xmax - xmin) + 2 * marge_mm
        hauteur_mm = (ymax - ymin) + 2 * marge_mm
        print(f"dimensions du dessin : {largeur_mm:.1f} × {hauteur_mm:.1f} mm")

        # Conversion mm -> pixels
        px_par_mm = dpi / 25.4
        largeur_px = int(largeur_mm * px_par_mm)
        hauteur_px = int(hauteur_mm * px_par_mm)
        epaisseur_px = max(1, round(epaisseur_trait_mm * px_par_mm))
        print(f"dimensions de l'image : {largeur_px} × {hauteur_px} px ({dpi} dpi), "
              f"trait {epaisseur_trait_mm} mm = {epaisseur_px} px")

        # --- Deuxième passe : rendu individuel par couleur ---
        taches_rendu = []
        for couleur, (traces, deplacements, _) in donnees_par_couleur.items():
            chemin_out = os.path.join(chemin_sortie, f"{couleur}.png")
            epaisseur = (epaisseurs or {}).get(couleur)
            taches_rendu.append((couleur, couleurs_rgb[couleur], traces, deplacements,
                                 largeur_px, hauteur_px, xmin, ymin, marge_mm, px_par_mm,
                                 epaisseur_px if epaisseur is None else max(1, round(epaisseur * px_par_mm)),
                                 fond, afficher_deplacements, chemin_out))
        print(f"rendu de {len(taches_rendu)} couleurs")
        facteurs = dict(pool.map(_rendre_couleur_etape8, taches_rendu))

    # --- Troisième passe : composition des couleurs ---
    # Mode "produit" : chaque couche (posée sur du blanc) multiplie l'image,
    # ce qui assombrit les zones où les encres se superposent.
    print("composition de l'image finale...")
    compose = Image.new("RGB", (largeur_px, hauteur_px), fond)
    ordre = [c for c in ["yellow", "magenta", "cyan", "black"] if c in facteurs]
    ordre += sorted(c for c in facteurs if c not in ordre)
    for couleur in ordre:
        compose = ImageChops.multiply(compose, facteurs[couleur])

    chemin_compose = os.path.join(chemin_sortie, "compose.png")
    compose.save(chemin_compose, compress_level=3)
    print(f"  écrit : {chemin_compose}")
    if chemin_svg:
        couches = [(nom, "#%02x%02x%02x" % tuple(couleurs_rgb[nom]),
                    (epaisseurs or {}).get(nom, epaisseur_trait_mm), traces)
                   for nom, (traces, _, _) in donnees_par_couleur.items()]
        ecrire_svg_gcode(chemin_svg, couches, xmin, ymin, largeur_mm, hauteur_mm, marge_mm)
        print(f"  écrit : {chemin_svg}")

    print("✅ prévisualisation terminée")
    return list(donnees_par_couleur)


def _parser_gcode(chemin_fichier):
    """
    Parse un fichier G-code et retourne `(traces, deplacements, y_inverse)` :
      - traces : liste de (x0, y0, x1, y1) pour les mouvements en écriture
      - deplacements : liste de (x0, y0, x1, y1) pour les mouvements à vide
      - y_inverse : True si le Y du fichier monte (vers le fond du traceur) :
        G-code « prêt » du traceur n°5 (`; traceur5:` en tête), ou ancien
        G-code avec `MARQUEUR_Y_INVERSE`

    Le critère "en écriture" est : Z <= 0 (les déplacements ont Z > 0).
    """
    traces = []
    deplacements = []
    y_inverse = False

    x, y, z = 0.0, 0.0, 0.0
    seuil_ecriture = 0.0  # Z <= 0 = en train d'écrire

    with open(chemin_fichier, "r") as f:
        for ligne in f:
            if ligne.startswith(MARQUEUR_Y_INVERSE) or ligne.startswith("; traceur5:"):
                y_inverse = True
            # Suppression des commentaires
            if ";" in ligne:
                ligne = ligne.split(";")[0]
            ligne = ligne.strip()
            if not ligne:
                continue

            # On s'intéresse aux G0 (rapide) et G1 (linéaire)
            if not (ligne.startswith("G0") or ligne.startswith("G1") or
                    ligne.startswith("G00") or ligne.startswith("G01")):
                continue

            # Extraction des nouvelles coordonnées
            nx, ny, nz = x, y, z
            tokens = ligne.split()
            for tok in tokens:
                if tok.startswith("X"):
                    try:
                        nx = float(tok[1:])
                    except ValueError:
                        pass
                elif tok.startswith("Y"):
                    try:
                        ny = float(tok[1:])
                    except ValueError:
                        pass
                elif tok.startswith("Z"):
                    try:
                        nz = float(tok[1:])
                    except ValueError:
                        pass

            # Classification du mouvement
            deplacement_xy = (nx != x) or (ny != y)
            if deplacement_xy:
                # On est "en écriture" si on était ET on reste sous le seuil
                if z <= seuil_ecriture and nz <= seuil_ecriture:
                    traces.append((x, y, nx, ny))
                else:
                    deplacements.append((x, y, nx, ny))

            x, y, z = nx, ny, nz

    return traces, deplacements, y_inverse


def _ligne_pointillee(draw, p0, p1, couleur, longueur_tiret=4, espace=4):
    """
    Dessine une ligne pointillée entre p0 et p1 sur un objet ImageDraw.

    Utilisée pour visualiser les déplacements à vide de la machine dans la
    prévisualisation. Découpe la ligne en tirets de longueur `longueur_tiret`
    pixels, séparés par des intervalles de `espace` pixels.

    Paramètres
    ----------
    draw : PIL.ImageDraw.ImageDraw
        Contexte de dessin sur lequel tracer.
    p0, p1 : tuple (x, y)
        Coordonnées (en pixels) des extrémités de la ligne.
    couleur : tuple
        Couleur du trait au format RGB ou RGBA.
    longueur_tiret : int
        Longueur de chaque tiret en pixels.
    espace : int
        Longueur de l'espace entre deux tirets en pixels.
    """
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    distance = math.hypot(dx, dy)
    if distance == 0:
        return
    ux, uy = dx / distance, dy / distance
    pas = longueur_tiret + espace
    nb_tirets = int(distance / pas)
    for i in range(nb_tirets + 1):
        d0 = i * pas
        d1 = min(d0 + longueur_tiret, distance)
        a = (x0 + ux * d0, y0 + uy * d0)
        b = (x0 + ux * d1, y0 + uy * d1)
        draw.line([a, b], fill=couleur, width=1)
