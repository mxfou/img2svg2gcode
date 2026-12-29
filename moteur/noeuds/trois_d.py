"""Nœuds 3D : un objet 3D (fichier STL ou OBJ), le relief d'une image, et
leur dessin au trait (voir moteur/maillage.py).

Un objet 3D circule sur les flèches de type `objet3d` : un fichier
`objet.npz` (sommets soudés, axe Z vers le haut), avec `apercu3d.bin` à côté
(le fil de fer que la fenêtre « Orienter… » fait tourner).
"""

from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from moteur import maillage
from moteur.execution import versions
from moteur.noeuds import remplissage, traits3d
from moteur.noeuds.marques import _image_8_bits
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer

FONCTIONS_LECTURE = (maillage.lire, maillage._ressemble_a_obj, maillage._lire_stl, maillage._lire_obj,
                     maillage.souder, maillage.vers_z_haut, maillage.ecrire)
FONCTIONS_APERCU = (maillage.normaliser, maillage.aretes, maillage.aretes_vives, maillage.normales,
                    maillage.segments_apercu, maillage.apercu_binaire)


def ecrire_objet(ctx, port, sommets, triangles, meta=None, grille=None):
    """Écrit un objet 3D (et son aperçu pour « Orienter… ») sur la sortie `port`."""
    maillage.ecrire(ctx.chemin("objet.npz"), sommets, triangles)
    segments = maillage.segments_apercu(sommets, triangles, grille=grille)
    Path(ctx.chemin("apercu3d.bin")).write_bytes(maillage.apercu_binaire(segments))
    boite = [[round(float(v), 4) for v in sommets.min(0)], [round(float(v), 4) for v in sommets.max(0)]]
    ctx.ajouter(port, "objet.npz", "objet", {**(meta or {}), "sommets": int(len(sommets)),
                                              "triangles": int(len(triangles)), "boite": boite,
                                              "apercu": "apercu3d.bin"})


class Objet3D(TypeNoeud):
    id = "objet3d"
    titre = "Objet 3D"
    categorie = "3D"
    description = ("Un objet 3D (fichier STL ou OBJ), qu'on dépose sur l'accueil comme une image : il a sa "
                   "toile. Ses sommets sont soudés, et l'axe choisi monte (Z pour la CAO et les STL, souvent "
                   "Y pour les OBJ des logiciels de modelage). À brancher sur « 3D en traits ».")
    sorties = (Port("objet", "objet3d", "objet 3D"),)
    reglages = (
        Reglage("objet", "objet 3D", "objet3d", ""),
        Reglage("haut", "axe vers le haut", "option", "auto",
                choix=(("auto", "automatique (Z pour un STL, Y pour un OBJ)"), ("z", "Z (CAO, impression 3D)"),
                       ("y", "Y"), ("x", "X"))),
    )
    fonctions = (ecrire_objet, *FONCTIONS_LECTURE, *FONCTIONS_APERCU)

    def empreinte_extra(self, reglages, env):
        if not reglages["objet"]:
            raise ValueError("aucun objet 3D choisi")
        fiche = env.objets3d.fiche(reglages["objet"]) if env.objets3d else None
        if fiche is None:
            raise ValueError("objet 3D introuvable")
        return {"objet": fiche["empreinte"], **versions("numpy")}

    def fichiers_donnees(self, reglages, env):
        return env.objets3d.fichiers(reglages["objet"]) if reglages.get("objet") and env.objets3d else []

    def executer(self, ctx):
        fiche = ctx.env.objets3d.fiche(ctx.reglages["objet"])
        chemin = ctx.env.objets3d.chemin(ctx.reglages["objet"])
        if fiche is None or chemin is None:
            raise ValueError("objet 3D introuvable")
        sommets, triangles, format_ = maillage.lire(chemin.read_bytes(), chemin.name)
        haut = ctx.reglages["haut"]
        if haut == "auto":
            haut = "y" if format_ == "obj" else "z"
        sommets = maillage.vers_z_haut(sommets, haut)
        ctx.journal(f"   {fiche.get('nom')} : {len(sommets)} sommets, {len(triangles)} triangles, axe {haut.upper()} vers le haut")
        ecrire_objet(ctx, "objet", sommets, triangles, {"nom": fiche.get("nom") or ""})


enregistrer(Objet3D())


def grille_relief(hauteurs, hauteur_relative):
    """Maillage d'un relief : une grille de sommets (X selon les colonnes, Y
    selon les lignes, le haut de l'image au loin), Z = hauteur (0 à 1) ×
    `hauteur_relative` × largeur ; deux triangles par case."""
    lignes, colonnes = hauteurs.shape
    y, x = np.mgrid[:lignes, :colonnes].astype(np.float64)
    sommets = np.column_stack([x.ravel(), (lignes - 1 - y).ravel(),
                               hauteurs.ravel() * hauteur_relative * (colonnes - 1)])
    i = (np.arange(lignes - 1)[:, None] * colonnes + np.arange(colonnes - 1)[None, :]).ravel()
    triangles = np.concatenate([np.column_stack([i, i + colonnes, i + 1]),
                                np.column_stack([i + 1, i + colonnes, i + colonnes + 1])]).astype(np.int32)
    return sommets, triangles


class Relief3D(TypeNoeud):
    id = "relief3d"
    titre = "Relief 3D"
    categorie = "3D"
    description = ("Fait d'une image un relief : une grille de points dont la hauteur suit la luminosité (le "
                   "clair en bosse, ou en creux). À brancher sur « 3D en traits » : tranches en lignes pour "
                   "l'effet « Unknown Pleasures », courbes de niveau, grille…")
    entrees = (Port("image", "images", "image", multiple=False),)
    sorties = (Port("objet", "objet3d", "relief"),)
    reglages = (
        Reglage("resolution", "résolution (points sur le grand côté)", "entier", 160, 10, 1000, 10,
                aide="la finesse du relief ; la densité des traits se règle dans « 3D en traits »"),
        Reglage("hauteur", "hauteur du relief (% de la largeur)", "reel", 15.0, 0, 100, 0.5),
        Reglage("lissage", "lissage (points)", "reel", 1.0, 0, 20, 0.1),
        Reglage("inverser", "le clair en creux (sinon en bosse)", "booleen", False),
    )
    fonctions = (grille_relief, ecrire_objet, _image_8_bits, maillage.ecrire, *FONCTIONS_APERCU)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "pillow", "scipy")

    def executer(self, ctx):
        images = ctx.entrees["image"]
        if len(images) != 1:
            raise ValueError(f"{self.titre} : une seule image attendue, {len(images)} reçues")
        r = ctx.reglages
        with Image.open(images[0]["chemin"]) as image:
            image.load()
        gris = _image_8_bits(image).convert("L")
        echelle = r["resolution"] / max(gris.size)
        taille = (max(2, round(gris.width * echelle)), max(2, round(gris.height * echelle)))
        hauteurs = np.asarray(gris.resize(taille, Image.Resampling.BOX), dtype=np.float64) / 255
        if r["lissage"] > 0:
            hauteurs = ndimage.gaussian_filter(hauteurs, r["lissage"], mode="nearest")
        if r["inverser"]:
            hauteurs = 1 - hauteurs
        sommets, triangles = grille_relief(hauteurs, r["hauteur"] / 100)
        ctx.journal(f"   relief de {taille[0]} × {taille[1]} points, {len(triangles)} triangles")
        ecrire_objet(ctx, "objet", sommets, triangles, {"grille": [taille[1], taille[0]]},
                     grille=(taille[1], taille[0]))


class Traits3D(TypeNoeud):
    id = "traits3d"
    titre = "3D en traits"
    categorie = "3D"
    description = ("Dessine un objet 3D (Objet 3D, Relief 3D) au trait, en vrais segments prêts pour le "
                   "G-code : arêtes vives et contours (comme un dessin technique), tranches parallèles à "
                   "densité réglable (lignes, colonnes, grille, courbes de niveau), fil de fer, et ombres en "
                   "hachures. Les traits cachés sont retirés et donnés à part (un autre stylo, ou rien). La vue "
                   "se règle aussi dans la fenêtre « Orienter… ». Branchée sur son entrée taille, la Taille du "
                   "dessin (celle du G-code) garde chaque morceau de trait au-dessus du nettoyage du G-code ; "
                   "sans elle, le dessin est supposé faire 200 mm de large.")
    entrees = (Port("objet", "objet3d", "objet 3D", multiple=False),
               Port("taille", "taille", "taille du dessin", multiple=False, optionnel=True))
    sorties = (Port("traces", "traces", "tracés"), Port("caches", "traces", "traits cachés"))
    reglages = (
        Reglage("azimut", "vue : tourner (°)", "reel", 30.0, -180, 180, 0.1),
        Reglage("elevation", "vue : incliner (°, 90 : de dessus)", "reel", 25.0, -90, 90, 0.1),
        Reglage("roulis", "vue : pencher (°)", "reel", 0.0, -180, 180, 0.1),
        Reglage("perspective", "perspective : angle de champ (°, 0 : vue parallèle)", "reel", 25.0, 0, 120, 0.5),
        Reglage("largeur", "largeur du tracé (px)", "entier", 2000, 500, 4000, 100,
                aide="la précision des lignes cachées ; la taille réelle se règle au G-code"),
        Reglage("style", "traits", "option", "aretes",
                choix=(("aretes", "arêtes vives et contours"), ("tranches", "tranches parallèles"),
                       ("fil", "fil de fer (toutes les arêtes)"), ("contour", "contour seul"))),
        Reglage("angle", "arêtes vives : angle minimal (°)", "reel", 30.0, 1, 90, 1),
        Reglage("contours", "contours en plus des tranches", "booleen", True),
        Reglage("direction", "tranches : direction", "option", "x",
                choix=(("x", "lignes (le long de X)"), ("y", "colonnes (le long de Y)"),
                       ("xy", "grille (X et Y)"), ("z", "courbes de niveau (Z)"),
                       ("xyz", "les trois (X, Y et Z)"))),
        Reglage("tranches", "tranches : nombre (densité)", "entier", 80, 2, 2000, 1),
        Reglage("ombres", "ombres en hachures", "booleen", False),
        Reglage("lumiere_azimut", "lumière : direction (°, 0 : de face, négatif : de gauche)", "reel", -45.0,
                -180, 180, 1),
        Reglage("lumiere_hauteur", "lumière : hauteur (°)", "reel", 45.0, 0, 90, 1),
        Reglage("paliers", "ombres : paliers", "entier", 3, 1, 4, 1,
                aide="chaque palier plus sombre ajoute des hachures croisées"),
        Reglage("espacement", "ombres : espacement des hachures (px du tracé)", "reel", 12.0, 2, 200, 0.5),
        Reglage("ombres_stylo", "ombres sur un stylo à part", "booleen", False),
        Reglage("caches", "retirer les traits cachés (donnés sur la sortie « traits cachés »)", "booleen", True),
    )
    fonctions = (traits3d.dessiner, traits3d.tranches, traits3d.aretes_a_tracer, traits3d.tampon_profondeur,
                 traits3d.plans, traits3d.visibilite, traits3d._echantillons, traits3d._parties,
                 traits3d.decouper, traits3d.direction_lumiere, traits3d.eclairage, traits3d.hachures, traits3d.enchainer,
                 traits3d.ecrire_svg, traits3d._polylignes, traits3d._longueur, traits3d.mm_par_pixel,
                 remplissage.droites, remplissage.garder_parties, remplissage.morceaux, remplissage._chemin_svg,
                 remplissage._nombre, maillage.charger, maillage.normaliser, maillage.camera, maillage.projeter,
                 maillage.cadrage, maillage.en_pixels, maillage.aretes, maillage.aretes_vives, maillage.normales,
                 maillage.silhouettes)

    def empreinte_extra(self, reglages, env):
        return versions("numpy")

    def executer(self, ctx):
        objets = ctx.entrees["objet"]
        if len(objets) != 1:
            raise ValueError(f"{self.titre} : un seul objet 3D attendu, {len(objets)} reçus")
        taille = ctx.entrees.get("taille") or []
        resume = traits3d.dessiner(objets[0]["chemin"], str(ctx.dossier), dict(ctx.reglages),
                                   taille[0]["meta"] if taille else None)
        meta = {"largeur_source_px": resume["largeur"], "hauteur_source_px": resume["hauteur"],
                "prepare_pour": {"mm_par_unite": resume["mm_par_px"], "morceau_mm": traits3d.LONGUEUR_MORCEAU_MM}}
        encres = {"traits": ("traits", "#000000"), "ombres": ("ombres", "#5a5a5a"), "caches": ("caches", "#9e9e9e")}
        for nom, sortie in resume["sorties"].items():
            port = "caches" if nom == "caches" else "traces"
            ctx.ajouter(port, f"{nom}.svg", nom, {**meta, "encre": {"nom": encres[nom][0], "hex": encres[nom][1]}})
            ctx.journal(f"   {nom} : {sortie['segments']} segments")
        ctx.infos["dessin"] = {"largeur": resume["largeur"], "hauteur": resume["hauteur"],
                               "triangles": resume["triangles"],
                               "segments": {n: s["segments"] for n, s in resume["sorties"].items()}}


enregistrer(Relief3D())
enregistrer(Traits3D())

