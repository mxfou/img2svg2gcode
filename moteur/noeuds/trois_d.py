"""Nœuds 3D : un objet 3D (fichier STL, OBJ ou glTF), le relief d'une image,
leur dessin au trait et leur image (voir moteur/maillage.py).

Un objet 3D circule sur les flèches de type `objet3d` : un fichier
`objet.npz` (sommets soudés, axe Z vers le haut), avec `apercu3d.bin` à côté
(le fil de fer que la fenêtre « Orienter… » fait tourner). Un objet texturé
ou coloré a en plus, dans `objet.npz`, ses coordonnées de texture, ses
matériaux et couleurs (voir maillage.ecrire), et ses textures à côté
(`texture_<k>.<ext>`, nommées dans la méta `textures`, une par matériau).
"""

import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from moteur import maillage
from moteur.execution import versions
from moteur.noeuds import image3d, remplissage, traits3d
from moteur.noeuds.marques import _image_8_bits
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer

FONCTIONS_LECTURE = (maillage.lire, maillage.lire_complet, maillage.format_du_fichier, maillage._ressemble_a_obj,
                     maillage._lire_stl, maillage._lire_obj, maillage.lire_mtl, maillage._fichier_map,
                     maillage._materiaux_obj, maillage._lire_gltf, maillage._matrice_gltf, maillage._triangles_gltf,
                     maillage._transformer_uv, maillage.lineaire_vers_srgb, maillage.nom_annexe, maillage.extension,
                     maillage.souder, maillage.vers_z_haut, maillage.ecrire)
FONCTIONS_APERCU = (maillage.normaliser, maillage.aretes, maillage.aretes_vives, maillage.normales,
                    maillage.segments_apercu, maillage.apercu_binaire)


def ecrire_objet(ctx, port, sommets, triangles, meta=None, grille=None, habillage=None):
    """Écrit un objet 3D (et son aperçu pour « Orienter… ») sur la sortie `port`."""
    maillage.ecrire(ctx.chemin("objet.npz"), sommets, triangles, **(habillage or {}))
    segments = maillage.segments_apercu(sommets, triangles, grille=grille)
    Path(ctx.chemin("apercu3d.bin")).write_bytes(maillage.apercu_binaire(segments))
    boite = [[round(float(v), 4) for v in sommets.min(0)], [round(float(v), 4) for v in sommets.max(0)]]
    ctx.ajouter(port, "objet.npz", "objet", {**(meta or {}), "sommets": int(len(sommets)),
                                              "triangles": int(len(triangles)), "boite": boite,
                                              "apercu": "apercu3d.bin"})


def habille(objet):
    """Vrai si l'objet a de quoi être peint : une texture (avec ses
    coordonnées), une couleur de matériau ou des couleurs par sommet."""
    textures = objet["uv"] is not None and any(m.get("texture") for m in objet["materiaux"])
    return textures or objet["couleurs"] is not None or any(m.get("couleur") for m in objet["materiaux"])


def ecrire_textures(ctx, objet, annexes):
    """Écrit les textures de l'objet à côté d'objet.npz (une fois chacune) ;
    retourne (tableaux d'habillage pour maillage.ecrire, nom du fichier de
    texture de chaque matériau ou None)."""
    fichiers, par_matiere = {}, []
    for m in objet["materiaux"]:
        nom = m.get("texture") if objet["uv"] is not None else None
        if nom and nom not in fichiers:
            octets = objet["images"].get(nom) or annexes.lire(nom)
            if octets is None:
                nom = None
            else:
                fichiers[nom] = f"texture_{len(fichiers)}.{maillage.extension(nom) or 'png'}"
                Path(ctx.chemin(fichiers[nom])).write_bytes(octets)
        par_matiere.append(fichiers.get(nom) if nom else None)
    couleurs = np.array([m["couleur"] if m.get("couleur") else [np.nan] * 3 for m in objet["materiaux"]] or
                        np.empty((0, 3)), dtype=np.float32).reshape(-1, 3)
    teintes = np.array([m.get("teinte") or [1.0] * 3 for m in objet["materiaux"]] or np.empty((0, 3)),
                       dtype=np.float32).reshape(-1, 3)
    materiau = objet["materiau"] if objet["materiau"] is not None else np.zeros(len(objet["triangles"]), np.int32)
    habillage = {"uv": objet["uv"], "triangles_uv": objet["triangles_uv"], "materiau": materiau.astype(np.int32),
                 "couleurs_materiaux": couleurs, "teintes_materiaux": teintes, "couleurs": objet["couleurs"]}
    return habillage, par_matiere


class Objet3D(TypeNoeud):
    id = "objet3d"
    titre = "Objet 3D"
    categorie = "3D"
    description = ("Un objet 3D (fichier STL, OBJ ou glTF), qu'on dépose sur l'accueil comme une image : il a "
                   "sa toile. Un OBJ vient avec ses textures (le .mtl et ses images, déposés ensemble ou dans un "
                   ".zip, ou ajoutés ensuite) ; un .glb les contient. Ses sommets sont soudés, et l'axe choisi "
                   "monte (Z pour la CAO et les STL, Y pour les OBJ et les glTF). À brancher sur « 3D en traits » "
                   "ou « Image d'un objet 3D ».")
    sorties = (Port("objet", "objet3d", "objet 3D"),)
    reglages = (
        Reglage("objet", "objet 3D", "objet3d", ""),
        Reglage("haut", "axe vers le haut", "option", "auto",
                choix=(("auto", "automatique (Z pour un STL, Y pour un OBJ ou un glTF)"), ("z", "Z (CAO, impression 3D)"),
                       ("y", "Y"), ("x", "X"))),
    )
    fonctions = (ecrire_objet, habille, ecrire_textures, *FONCTIONS_LECTURE, *FONCTIONS_APERCU)

    def empreinte_extra(self, reglages, env):
        if not reglages["objet"]:
            raise ValueError("aucun objet 3D choisi")
        fiche = env.objets3d.fiche(reglages["objet"]) if env.objets3d else None
        if fiche is None:
            raise ValueError("objet 3D introuvable")
        textures = (fiche.get("textures") or {}).get("empreinte")
        return {"objet": fiche["empreinte"], **({"textures": textures} if textures else {}), **versions("numpy")}

    def fichiers_donnees(self, reglages, env):
        return env.objets3d.fichiers(reglages["objet"]) if reglages.get("objet") and env.objets3d else []

    def executer(self, ctx):
        fiche = ctx.env.objets3d.fiche(ctx.reglages["objet"])
        chemin = ctx.env.objets3d.chemin(ctx.reglages["objet"])
        if fiche is None or chemin is None:
            raise ValueError("objet 3D introuvable")
        annexes = ctx.env.objets3d.annexes(ctx.reglages["objet"])
        objet = maillage.lire_complet(chemin.read_bytes(), chemin.name, annexes)
        sommets, triangles, format_ = objet["sommets"], objet["triangles"], objet["format"]
        haut = ctx.reglages["haut"]
        if haut == "auto":
            haut = "z" if format_ == "stl" else "y"
        sommets = maillage.vers_z_haut(sommets, haut)
        ctx.journal(f"   {fiche.get('nom')} : {len(sommets)} sommets, {len(triangles)} triangles, axe {haut.upper()} vers le haut")
        if objet["manquants"]:
            ctx.avertir(f"fichiers de texture manquants : {', '.join(objet['manquants'])} (« Ajouter la texture… » "
                        "dans les réglages de ce nœud)")
        meta, habillage = {"nom": fiche.get("nom") or ""}, None
        if habille(objet):
            habillage, meta["textures"] = ecrire_textures(ctx, objet, annexes)
            utilisees = [t for t in meta["textures"] if t]
            ctx.journal(f"   {len(objet['materiaux'])} matériaux, {len(set(utilisees))} textures"
                        + (", couleurs par sommet" if objet["couleurs"] is not None else ""))
        ecrire_objet(ctx, "objet", sommets, triangles, meta, habillage=habillage)


enregistrer(Objet3D())


REGLAGES_VUE = ("azimut", "elevation", "roulis", "perspective")
REGLAGES_LUMIERE = ("lumiere_azimut", "lumiere_hauteur")


def reglages_vue(remplace_par=""):
    """La vue d'un objet 3D (moteur/maillage.py, camera et projeter) : les mêmes
    réglages pour 3D en traits, Image d'un objet 3D et Vue 3D."""
    return (
        Reglage("azimut", "vue : tourner (°)", "reel", 30.0, -180, 180, 0.1, remplace_par=remplace_par),
        Reglage("elevation", "vue : incliner (°, 90 : de dessus)", "reel", 25.0, -90, 90, 0.1, remplace_par=remplace_par),
        Reglage("roulis", "vue : pencher (°)", "reel", 0.0, -180, 180, 0.1, remplace_par=remplace_par),
        Reglage("perspective", "perspective : angle de champ (°, 0 : vue parallèle)", "reel", 25.0, 0, 120, 0.5,
                remplace_par=remplace_par),
    )


def reglages_lumiere(remplace_par=""):
    """La lumière, dans le repère de la vue (traits3d.direction_lumiere)."""
    return (
        Reglage("lumiere_azimut", "lumière : direction (°, 0 : de face, négatif : de gauche)", "reel", -45.0,
                -180, 180, 1, remplace_par=remplace_par),
        Reglage("lumiere_hauteur", "lumière : hauteur (°)", "reel", 45.0, 0, 90, 1, remplace_par=remplace_par),
    )


def vue_recue(ctx):
    """Les réglages du nœud, sa vue (et sa lumière, si elle est partagée)
    remplacée par celle du nœud Vue 3D branché sur son entrée « vue »."""
    reglages = dict(ctx.reglages)
    vues = ctx.entrees.get("vue") or []
    if vues:
        meta = vues[0]["meta"]
        reglages.update({cle: meta[cle] for cle in REGLAGES_VUE})
        if meta.get("lumiere"):
            reglages.update({cle: meta[cle] for cle in REGLAGES_LUMIERE})
        ctx.journal(f"   vue reçue du nœud {vues[0]['source']}" + (", lumière comprise" if meta.get("lumiere") else ""))
    return reglages


class Vue3D(TypeNoeud):
    id = "vue3d"
    titre = "Vue 3D"
    categorie = "3D"
    description = ("La vue d'un objet 3D, partagée : branchée sur plusieurs nœuds « 3D en traits » et « Image d'un "
                   "objet 3D », elle remplace leurs réglages de vue (et de lumière, si elle la partage) ; changée "
                   "ici ou dans « Orienter… » de l'un d'eux, elle les change tous, qui restent superposés. Les "
                   "ombres hachurées tombent alors sur les ombres de l'image.")
    sorties = (Port("vue", "vue", "vue"),)
    reglages = (*reglages_vue(), Reglage("lumiere", "partager aussi la lumière", "booleen", True),
                *reglages_lumiere())
    fonctions = (reglages_vue, reglages_lumiere)

    def executer(self, ctx):
        r = ctx.reglages
        vue = {cle: r[cle] for cle in REGLAGES_VUE}
        vue["lumiere"] = bool(r["lumiere"])
        if vue["lumiere"]:
            vue.update({cle: r[cle] for cle in REGLAGES_LUMIERE})
        with open(ctx.chemin("vue.json"), "w", encoding="utf-8") as f:
            json.dump(vue, f)
        ctx.ajouter("vue", "vue.json", "vue", vue)


enregistrer(Vue3D())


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
               Port("taille", "taille", "taille du dessin", multiple=False, optionnel=True),
               Port("vue", "vue", "vue 3D", multiple=False, optionnel=True))
    sorties = (Port("traces", "traces", "tracés"), Port("caches", "traces", "traits cachés"))
    reglages = (
        *reglages_vue("vue"),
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
        *reglages_lumiere("vue:lumiere"),
        Reglage("paliers", "ombres : paliers", "entier", 3, 1, 4, 1,
                aide="chaque palier plus sombre ajoute des hachures croisées"),
        Reglage("espacement", "ombres : espacement des hachures (px du tracé)", "reel", 12.0, 2, 200, 0.5),
        Reglage("ombres_stylo", "ombres sur un stylo à part", "booleen", False),
        Reglage("caches", "retirer les traits cachés (donnés sur la sortie « traits cachés »)", "booleen", True),
    )
    fonctions = (reglages_vue, reglages_lumiere, vue_recue, traits3d.dessiner, traits3d.tranches, traits3d.aretes_a_tracer, traits3d.tampon_profondeur,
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
        resume = traits3d.dessiner(objets[0]["chemin"], str(ctx.dossier), vue_recue(ctx),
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


class Image3D(TypeNoeud):
    id = "image3d"
    titre = "Image d'un objet 3D"
    categorie = "3D"
    description = ("L'image d'un objet 3D vu sous un angle : sa texture (un scan, un OBJ avec ses images, un "
                   ".glb) ou ses couleurs, éclairées ou non, ou l'objet en gris éclairé. Elle va dans tout ce qui "
                   "prend une image (Couleurs, CMJN, G'MIC, AutoTrace…). Avec la même vue et la même largeur que "
                   "« 3D en traits », l'image tombe exactement sous ses traits. Donne aussi la profondeur (le "
                   "plus proche en blanc, pour un Relief ou un filtre) et le masque de l'objet. La vue se règle "
                   "dans « Orienter… ».")
    entrees = (Port("objet", "objet3d", "objet 3D", multiple=False),
               Port("vue", "vue", "vue 3D", multiple=False, optionnel=True))
    sorties = (Port("image", "images", "image"), Port("profondeur", "images", "profondeur"),
               Port("masque", "images", "masque"))
    reglages = (
        *reglages_vue("vue"),
        Reglage("largeur", "largeur de l'image (px)", "entier", 2000, 200, 6000, 100,
                aide="la même que « 3D en traits » pour que l'image tombe sous ses traits"),
        Reglage("rendu", "rendu", "option", "eclaire",
                choix=(("eclaire", "couleurs éclairées (texture et lumière)"),
                       ("couleurs", "couleurs seules (la texture telle quelle)"),
                       ("gris", "gris éclairé (sans les couleurs)"))),
        *reglages_lumiere("vue:lumiere"),
        Reglage("ambiance", "lumière ambiante (%)", "reel", 35.0, 0, 100, 1,
                aide="la part de lumière venue de partout : plus haut, des ombres plus douces"),
        Reglage("fond", "fond", "option", "blanc",
                choix=(("blanc", "blanc"), ("transparent", "transparent"), ("noir", "noir"))),
        Reglage("lissage", "bords adoucis (points par pixel, de côté)", "entier", 2, 1, 4, 1,
                aide="1 : bords en escalier ; 2 à 4 : plus doux, plus long à calculer"),
    )
    fonctions = (reglages_vue, reglages_lumiere, vue_recue, image3d.rendre, image3d.ponderations, image3d.reduction_texture, image3d._aires, image3d.charger_texture,
                 image3d.echantillonner, traits3d.tampon_profondeur, traits3d.plans, traits3d.eclairage,
                 traits3d.direction_lumiere, maillage.charger, maillage.charger_habillage, maillage.normaliser,
                 maillage.camera, maillage.projeter, maillage.cadrage, maillage.en_pixels, maillage.normales)

    def empreinte_extra(self, reglages, env):
        return versions("numpy", "pillow")

    def executer(self, ctx):
        objets = ctx.entrees["objet"]
        if len(objets) != 1:
            raise ValueError(f"{self.titre} : un seul objet 3D attendu, {len(objets)} reçus")
        objet = objets[0]
        dossier = Path(objet["chemin"]).parent
        textures = [str(dossier / nom) if nom else None for nom in objet["meta"].get("textures") or []]
        if ctx.reglages["rendu"] == "couleurs" and "textures" not in objet["meta"]:
            ctx.avertir("l'objet n'a ni texture ni couleur : sans lumière, ce n'est qu'une silhouette "
                        "(choisir « couleurs éclairées » ou « gris éclairé »)")
        resume = image3d.rendre(objet["chemin"], textures, str(ctx.dossier), vue_recue(ctx))
        meta = {"largeur_source_px": resume["largeur"], "hauteur_source_px": resume["hauteur"]}
        for nom in ("image", "profondeur", "masque"):
            ctx.ajouter(nom, f"{nom}.png", nom, meta)
        ctx.journal(f"   {resume['largeur']} × {resume['hauteur']} px, {resume['vus']} triangles vus sur "
                    f"{resume['triangles']}, {resume['textures']} textures")
        ctx.infos["image"] = resume


enregistrer(Relief3D())
enregistrer(Traits3D())
enregistrer(Image3D())

