"""
G-code « prêt » pour le traceur n°5 (cahier des charges `traceur5`, version 1,
tenu par le dépôt du traceur) : la page du traceur le charge tel quel, sans
le préparer ; elle ne fait plus que cadrer, lancer et reprendre, et règle la
hauteur du stylo et la vitesse en direct.

- Millimètres, coordonnées absolues, repère G54 ; origine au coin avant
  gauche de la zone (418 × 472 mm), Y vers le fond : le Y du SVG (vers le
  bas) est retourné.
- La feuille (A3, A4 ou A5, portrait ou paysage) est calée au coin X0 Y0 ;
  le dessin part du coin bas gauche de la feuille, à la marge choisie.
- Deux valeurs de Z seulement (levé > 0, posé ≤ 0, entre −6 et +6) : le
  service les remplace par les hauteurs du stylo du jour.
- Déplacements à vide en G0 sans F ; poser en `G1 Z… F2200` ; l'avance
  d'écriture (celle du stylo, au plus 12000 mm/min) sur le premier segment ;
  lever en G0.
- 3 décimales au plus, lignes de 126 caractères au plus.
- En tête, des commentaires que la page lit au lieu de les calculer :
  `traceur5`, `source`, `stylo` (seulement un stylo nommé : la page cumule
  la longueur écrite par stylo), `couleur` et `bilan` (longueurs, posers du
  stylo, durée estimée et cadre de ce qui est écrit, calculés comme
  `bilan_gcode` de `preparer.py`, côté traceur).
"""

import json
import math
import re

VERSION = 1
ZONE = (418.0, 472.0)                                          # X, Y du traceur (mm)
FEUILLES = {"A3": (297.0, 420.0), "A4": (210.0, 297.0), "A5": (148.0, 210.0)}  # portrait
PARC = (2.0, 470.0)                                            # où la tête attend à la fin
VITESSE_VIDE = 12000.0                                         # mm/min (X/Y à vide)
ACCEL_XY = 3000.0                                              # mm/s²
VITESSE_Z = 2200.0                                             # mm/min : avance du poser
ACCEL_Z = 600.0                                                # mm/s²
VITESSE_MAX = 12000.0                                          # avance d'écriture la plus grande
TOLERANCE = 0.5                                                # mm hors zone ou feuille ramenés au bord
ENTETE = "G21 G90 G94 G17 G54"


def nombre(v):
    """3 décimales au plus, sans zéros inutiles (X57.237 Y182.4)."""
    texte = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if texte in ("-0", "") else texte


def dimensions_feuille(feuille, orientation):
    """(largeur, hauteur) de la feuille en mm, vue de dessus."""
    largeur, hauteur = FEUILLES[feuille]
    return (hauteur, largeur) if orientation == "paysage" else (largeur, hauteur)


def _borne(v, haut, axe, quoi):
    """v ramené dans [0, haut] s'il en sort d'au plus TOLERANCE (arrondis) ;
    ValueError au-delà."""
    if -TOLERANCE <= v <= haut + TOLERANCE:
        return min(max(v, 0.0), haut)
    raise ValueError(f"{quoi} : {axe}{nombre(v)} hors de 0 … {nombre(haut)}")


def placer(segments, hauteur_dessin, feuille, orientation, marge):
    """Segments (x0, y0, x1, y1) en mm du dessin (Y du SVG, vers le bas, dans
    un cadre de hauteur `hauteur_dessin`) en coordonnées du traceur : Y
    retourné, coin bas gauche du cadre à (marge, marge) sur la feuille. Ce
    qui est écrit doit tenir sur la feuille et dans la zone (ValueError)."""
    largeur_f, hauteur_f = dimensions_feuille(feuille, orientation)
    places = [(marge + x0, marge + hauteur_dessin - y0, marge + x1, marge + hauteur_dessin - y1)
              for x0, y0, x1, y1 in segments]
    if not places:
        return places
    xs = [v for s in places for v in (s[0], s[2])]
    ys = [v for s in places for v in (s[1], s[3])]
    if max(xs) > largeur_f + TOLERANCE or max(ys) > hauteur_f + TOLERANCE:
        raise ValueError(
            f"le dessin dépasse la feuille {feuille} {orientation} ({nombre(largeur_f)} × {nombre(hauteur_f)} mm) : "
            f"il va jusqu'à X{nombre(max(xs))} Y{nombre(max(ys))} avec la marge de {nombre(marge)} mm ; "
            "réduis sa taille ou la marge, ou prends une feuille plus grande")
    quoi = f"feuille {feuille} {orientation}"
    return [(_borne(x0, ZONE[0], "X", quoi), _borne(y0, ZONE[1], "Y", quoi),
             _borne(x1, ZONE[0], "X", quoi), _borne(y1, ZONE[1], "Y", quoi)) for x0, y0, x1, y1 in places]


def commandes(segments, meme_point, z_leve, z_pose, vitesse):
    """Lignes de commandes (sans l'en-tête de commentaires) : `segments` en
    coordonnées du traceur, dans l'ordre du tracé ; `meme_point[k]` vrai si
    le segment k part du point où finit le précédent (stylo resté posé)."""
    n = nombre
    lever, poser = f"G0 Z{n(z_leve)}", f"G1 Z{n(z_pose)} F{n(VITESSE_Z)}"
    lignes = [ENTETE, lever]
    pose = False
    for continu, (x0, y0, x1, y1) in zip(meme_point, segments):
        if not (continu and pose):
            if pose:
                lignes.append(lever)
            lignes.append(f"G0 X{n(x0)} Y{n(y0)}")
            lignes.append(poser)
            lignes.append(f"G1 X{n(x1)} Y{n(y1)} F{n(vitesse)}")
            pose = True
        else:
            lignes.append(f"G1 X{n(x1)} Y{n(y1)}")
    if pose:
        lignes.append(lever)
    lignes += [f"G0 X{n(PARC[0])} Y{n(PARC[1])}", "M2"]
    return lignes


_MOT = re.compile(r"([A-Z])([-+]?\d*\.?\d+)")


def _trapeze(d, v, a):
    """Secondes pour d mm, départ et arrivée à l'arrêt (v mm/s, a mm/s²)."""
    if d <= 0:
        return 0.0
    if d <= v * v / a:
        return 2.0 * math.sqrt(d / a)
    return d / v + v / a


def bilan(lignes, z_leve):
    """Bilan du G-code, comme `bilan_gcode` de preparer.py (côté traceur) :
    lignes de commandes, longueurs écrite et à vide (X/Y), posers du stylo,
    durée estimée (G0 en trapèze, X/Y et Z ; G1 à l'avance F, sans
    accélération, ou le trapèze de son Z s'il est plus long), cadre de ce
    qui est écrit et avances d'écriture."""
    vxy, axy, vz, az = VITESSE_VIDE / 60.0, ACCEL_XY, VITESSE_Z / 60.0, ACCEL_Z
    x, y, z = PARC[0], PARC[1], z_leve
    f, mode = VITESSE_VIDE, 0
    ecrit = vide = secondes = 0.0
    levees, commandes_ = 0, 0
    cadre, vitesses = None, set()
    for ligne in lignes:
        texte = ligne.split(";")[0].strip().upper()
        if not texte:
            continue
        commandes_ += 1
        axes = {}
        for lettre, valeur in _MOT.findall(texte):
            valeur = float(valeur)
            if lettre == "G" and round(valeur, 1) in (0, 1, 2, 3):
                mode = int(round(valeur))
            elif lettre == "F":
                f = valeur
            elif lettre in "XYZ":
                axes[lettre] = valeur
        if not axes:
            continue
        nx, ny, nz = axes.get("X", x), axes.get("Y", y), axes.get("Z", z)
        d, dz = math.hypot(nx - x, ny - y), abs(nz - z)
        if mode == 0:
            secondes += max(_trapeze(d, vxy, axy), _trapeze(dz, vz, az))
        else:
            v = min(f, VITESSE_VIDE) / 60.0
            secondes += max(d / v if v > 0 else 0.0, _trapeze(dz, min(v, vz), az))
        if d:
            if mode != 0 and z <= 0 and nz <= 0:
                ecrit += d
                vitesses.add(f)
                for px, py in ((x, y), (nx, ny)):
                    cadre = (px, py, px, py) if cadre is None else (
                        min(cadre[0], px), min(cadre[1], py), max(cadre[2], px), max(cadre[3], py))
            else:
                vide += d
        if z > 0 >= nz:
            levees += 1
        x, y, z = nx, ny, nz
    resultat = {"lignes": commandes_, "ecrit_mm": round(ecrit, 1), "vide_mm": round(vide, 1), "levees": levees,
                "duree_s": round(secondes),
                "cadre": ({"xmin": round(cadre[0], 3), "ymin": round(cadre[1], 3), "xmax": round(cadre[2], 3),
                           "ymax": round(cadre[3], 3)} if cadre else None)}
    if vitesses:
        resultat["vitesses"] = sorted(vitesses)
    return resultat


def texte_gcode(segments, meme_point, z_leve, z_pose, vitesse, stylo, couleur):
    """(G-code complet d'un stylo, son bilan) : en-tête (sans la source,
    ajoutée à l'export) puis commandes. `segments` en coordonnées du
    traceur."""
    if not (0 < z_leve <= 6 and -6 <= z_pose <= 0):
        raise ValueError("stylo levé entre 0 et +6 mm, posé entre −6 et 0 mm")
    if not 0 < vitesse <= VITESSE_MAX:
        raise ValueError(f"avance d'écriture entre 0 et {nombre(VITESSE_MAX)} mm/min")
    lignes = commandes(segments, meme_point, z_leve, z_pose, vitesse)
    entete = [f"; traceur5: {VERSION}"]
    if stylo:
        entete.append(f"; stylo: {_sur_une_ligne(stylo)}")
    if couleur and re.fullmatch(r"#[0-9a-fA-F]{6}", couleur):
        entete.append(f"; couleur: {couleur.lower()}")
    resume = bilan(lignes, z_leve)
    entete.append(f"; bilan: {json.dumps(resume, ensure_ascii=False)}")
    return "\n".join(entete + lignes) + "\n", resume


def _sur_une_ligne(texte):
    return " ".join(str(texte).split())[:120]


def est_pret(texte):
    """Vrai si le G-code suit ce cahier des charges (première ligne)."""
    return texte.startswith(f"; traceur5: {VERSION}\n")


def exporter(texte, source):
    """Le G-code tel qu'il part : la source (le dessin d'où il vient) ajoutée
    à l'en-tête, après la version."""
    if not est_pret(texte) or not source:
        return texte
    premiere, reste = texte.split("\n", 1)
    return f"{premiere}\n; source: {_sur_une_ligne(source)}\n{reste}"


def nom_export(dessin, couleur, vitesse, nom_encre="", branche=""):
    """`<dessin>_<branche>_<couleur>_<vitesse>.gcode` (sans branche :
    `<dessin>_<couleur>_<vitesse>.gcode`) : un nom simple, sans `/`, ne
    commençant pas par un point. Sans couleur connue, le nom de l'encre."""
    dessin = re.sub(r"\.(png|jpe?g|webp|svg|gif|bmp|tiff?)$", "", " ".join(str(dessin or "").split()), flags=re.I)
    branche = " ".join(str(branche or "").split())
    if branche:
        dessin = f"{dessin}_{branche[:40]}"
    dessin = re.sub(r"[\x00-\x1f/\\:]+", "-", dessin).lstrip(". ")[:120] or "dessin"
    teinte = (couleur or "").lstrip("#").lower() if re.fullmatch(r"#?[0-9a-fA-F]{6}", couleur or "") else ""
    teinte = teinte or re.sub(r"[^A-Za-z0-9_-]+", "-", nom_encre or "stylo")
    return f"{dessin}_{teinte}_{nombre(vitesse)}.gcode"
