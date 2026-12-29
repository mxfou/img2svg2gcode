"""Nœuds de tracé : vectorisation (AutoTrace, Potrace), G-code et rendu du G-code."""

import json
import os

import potrace
from PIL import Image

import img_process as ip
from moteur import traceur
from moteur.execution import versions
from moteur.noeuds.outils import encre, executer_en_parallele
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer


class Vectorisation(TypeNoeud):
    id = "autotrace"
    parallelisme = "calques"
    version = 2
    titre = "Vectorisation (AutoTrace)"
    categorie = "Tracé"
    description = ("Suit le milieu des traits noirs (lignes médianes, mode centerline) : chaque "
                   "calque en noir et blanc devient un tracé SVG, un trait de stylo par trait du dessin. "
                   "Les zones noires pleines deviennent des réseaux de lignes : pour elles, voir "
                   "« Contours (Potrace) ».")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("traces", "traces", "tracés"),)
    reglages = (
        Reglage("precision", "précision (px)", "reel", 2.0, 0.2, 10, 0.1,
                aide="écart permis entre la courbe et le dessin : plus bas, plus fidèle mais plus de "
                     "petits segments ; plus haut, plus lisse mais déforme"),
        Reglage("lissage", "lissage (passes)", "entier", 4, 0, 20, 1,
                aide="lissage du bord avant de poser les courbes : moins de passes suit les détails, "
                     "plus de passes donne des courbes douces"),
        Reglage("angles", "angles (°)", "reel", 100.0, 20, 180, 5,
                aide="un angle plus fermé devient un coin net : plus haut, plus de coins ; plus bas, "
                     "tout s'arrondit"),
        Reglage("droites", "lignes droites (px)", "reel", 1.0, 0, 10, 0.1,
                aide="une courbe qui s'écarte moins que cela d'une droite devient une droite"),
    )
    fonctions = (ip._vectoriser_un_fichier,)

    def empreinte_extra(self, reglages, env):
        return versions("pyautotrace", "numpy", "pillow")

    def executer(self, ctx):
        r = ctx.reglages
        options = {"error_threshold": r["precision"], "filter_iterations": r["lissage"],
                   "corner_threshold": r["angles"], "line_threshold": r["droites"]}
        calques = ctx.entrees["images"]
        print(f"vectorisation de {len(calques)} fichiers")
        executer_en_parallele(ip._vectoriser_un_fichier,
                              [(c["chemin"], ctx.chemin(f"{c['nom']}.svg"), c["nom"], options) for c in calques])
        for c in calques:
            ctx.ajouter("traces", f"{c['nom']}.svg", c["nom"], c["meta"])


def _nombre_svg(x):
    return f"{x:.3f}".rstrip("0").rstrip(".")


def vectoriser_potrace(args):
    """Worker : contours des zones noires d'une image (pixels plus foncés que
    50 %) tracés par Potrace, écrits dans un SVG à la taille de l'image en
    pixels. Toutes les courbes forment un seul chemin rempli selon la règle
    pair-impair : les trous restent blancs. Retourne le nombre de courbes."""
    fichier_entree, fichier_sortie, etiquette, options = args
    with Image.open(fichier_entree) as image:
        image = image.convert("L")
    courbes = potrace.Bitmap(image).trace(
        turdsize=options["taches"], alphamax=options["arrondi"],
        opticurve=options["simplification"] > 0, opttolerance=options["simplification"])
    n = _nombre_svg
    morceaux = []
    for courbe in courbes:
        d = [f"M{n(courbe.start_point.x)} {n(courbe.start_point.y)}"]
        for s in courbe.segments:
            if s.is_corner:
                d.append(f"L{n(s.c.x)} {n(s.c.y)}L{n(s.end_point.x)} {n(s.end_point.y)}")
            else:
                d.append(f"C{n(s.c1.x)} {n(s.c1.y)} {n(s.c2.x)} {n(s.c2.y)} "
                         f"{n(s.end_point.x)} {n(s.end_point.y)}")
        morceaux.append("".join(d) + "Z")
    with open(fichier_sortie, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" standalone="yes"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{image.width}" height="{image.height}">\n')
        if morceaux:
            f.write(f'<path style="fill:#000000; fill-rule:evenodd; stroke:none;" d="{"".join(morceaux)}"/>\n')
        f.write("</svg>\n")
    print(f"contours : {etiquette} ({len(courbes)} courbes)")
    return len(courbes)


class Contours(TypeNoeud):
    id = "potrace"
    parallelisme = "calques"
    titre = "Contours (Potrace)"
    categorie = "Tracé"
    description = ("Trace le bord de chaque zone noire (pixels plus foncés que 50 % : un Seuil avant "
                   "permet de choisir) : chaque calque devient un tracé SVG aux courbes lisses. Une zone "
                   "pleine devient son contour, et un trait du dessin ses deux bords. Pour un dessin au "
                   "trait, voir « Vectorisation (AutoTrace) ».")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("traces", "traces", "tracés"),)
    reglages = (
        Reglage("taches", "taches ignorées (px)", "entier", 2, 0, 10000, 1,
                aide="les zones de moins de pixels que cela ne sont pas tracées"),
        Reglage("arrondi", "arrondi des angles", "reel", 1.0, 0, 1.34, 0.05,
                aide="0 : que des angles (polygones) ; 1,34 : aucun angle, tout est courbe"),
        Reglage("simplification", "simplification", "reel", 0.2, 0, 1, 0.05,
                aide="réunit les courbes voisines quand l'écart reste sous cette valeur ; 0 : aucune"),
    )
    fonctions = (vectoriser_potrace, _nombre_svg)

    def empreinte_extra(self, reglages, env):
        return versions("potracer", "pillow")

    def executer(self, ctx):
        calques = ctx.entrees["images"]
        print(f"contours de {len(calques)} fichiers")
        nombres = executer_en_parallele(vectoriser_potrace, [
            (c["chemin"], ctx.chemin(f"{c['nom']}.svg"), c["nom"], dict(ctx.reglages)) for c in calques])
        for c, nombre in zip(calques, nombres):
            if not nombre:
                ctx.avertir(f"{c['nom']} : aucune zone noire")
            ctx.ajouter("traces", f"{c['nom']}.svg", c["nom"], c["meta"])


def _preparer_encre(args):
    """Worker : tracé optimisé (SVG en mm) et G-code « prêt » du traceur
    d'une encre (voir moteur/traceur.py). Retourne le bilan du G-code, ou
    None si aucun trait ne reste après le nettoyage."""
    nom, fichiers, facteur, nettoyage, approximation, jonction, dossier, r, encre_ = args
    resultat = ip.optimiser_traces(fichiers, facteur, nettoyage, approximation, nom, jonction)
    if resultat is None:
        return None
    segments = resultat["segments"]
    ip._ecrire_svg_segments(os.path.join(dossier, f"{nom}.svg"), segments, resultat["attributs_svg"])
    places = traceur.placer(
        [(float(s.start.real), float(s.start.imag), float(s.end.real), float(s.end.imag)) for s in segments],
        float(resultat["attributs_svg"]["height"]), r["feuille"], r["orientation"], r["marge"])
    # « stylo » seulement s'il est nommé (nœud Palette) : la page du traceur
    # cumule la longueur écrite par stylo, un nom d'encre généré
    # (couleur1_1e1814) fausserait ces cumuls
    texte, bilan = traceur.texte_gcode(places, resultat["meme_point_final"], r["z_leve"], r["z_pose"],
                                       r["vitesse"], encre_.get("stylo") or None, encre_.get("hex"))
    with open(os.path.join(dossier, f"{nom}.gcode"), "w", encoding="utf-8") as f:
        f.write(texte)
    print(f"gcode : {nom} → terminé")
    return bilan


def reglages_taille(remplace_par=""):
    """Réglages de la taille du dessin, communs au G-code et au nœud Taille du dessin."""
    return (
        Reglage("taille_mode", "taille du dessin donnée par", "option", "largeur_mm",
                choix=(("largeur_mm", "sa largeur (mm)"), ("hauteur_mm", "sa hauteur (mm)"),
                       ("mm_par_px", "un facteur (mm par pixel de l'image source)")),
                remplace_par=remplace_par),
        Reglage("taille_valeur", "taille du dessin", "reel", 200.0, 0.001, 10000, 0.1, remplace_par=remplace_par),
    )


class TailleDessin(TypeNoeud):
    id = "taille_dessin"
    titre = "Taille du dessin"
    categorie = "Tracé"
    description = ("Donne la taille du dessin à plusieurs nœuds à la fois : brancher sa sortie sur le G-code "
                   "(elle remplace alors ses réglages de taille) et sur le Remplissage (qui en tire ses "
                   "espacements en mm).")
    entrees = ()
    sorties = (Port("taille", "taille", "taille"),)
    reglages = reglages_taille()
    fonctions = (reglages_taille,)

    def executer(self, ctx):
        taille = {"taille_mode": ctx.reglages["taille_mode"], "taille_valeur": ctx.reglages["taille_valeur"]}
        with open(ctx.chemin("taille.json"), "w", encoding="utf-8") as f:
            json.dump(taille, f)
        ctx.ajouter("taille", "taille.json", "taille", taille)


def dimensions_svg(calque):
    """(largeur, hauteur) d'un tracé, en unités du SVG."""
    with open(calque["chemin"], encoding="utf-8") as f:
        debut = f.read(2000)
    largeur = ip._MOTIF_LARGEUR_SVG.search(debut)
    hauteur = ip._MOTIF_HAUTEUR_SVG.search(debut)
    if not largeur or not hauteur:
        raise ValueError(f"{calque['nom']} : largeur ou hauteur du SVG introuvable")
    return float(largeur.group(1)), float(hauteur.group(1))


def _mm(x):
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def morceaux_perdus(calques, facteur, nettoyage):
    """Avertissements pour les tracés écrits en morceaux d'une longueur
    minimale (méta `prepare_pour` : 3D en traits, Remplissage) que le
    nettoyage retirerait : le dessin a été préparé pour une autre taille que
    celle du G-code, ou le nettoyage dépasse leurs morceaux."""
    messages = []
    for calque in calques:
        prevu = calque["meta"].get("prepare_pour")
        if not prevu or nettoyage <= 0:
            continue
        morceau = prevu["morceau_mm"] * facteur / prevu["mm_par_unite"]
        if morceau >= nettoyage - 1e-9:
            continue
        message = (f"{calque['nom']} : ses morceaux de {_mm(morceau)} mm passent sous "
                   f"le nettoyage ({_mm(nettoyage)} mm), une partie des traits est perdue")
        if facteur < prevu["mm_par_unite"] * (1 - 1e-6):
            largeur = dimensions_svg(calque)[0]
            message += (f" : il a été préparé pour {_mm(prevu['mm_par_unite'] * largeur)} mm de large, et le G-code "
                        f"le trace sur {_mm(facteur * largeur)} mm. Brancher la même « Taille du dessin » sur "
                        "les deux nœuds")
        else:
            message += f" : régler le nettoyage à {_mm(prevu['morceau_mm'] - 0.05)} mm ou moins"
        messages.append(message)
    return messages


class GCode(TypeNoeud):
    id = "gcode"
    parallelisme = "calques"
    version = 4
    titre = "G-code"
    categorie = "Tracé"
    description = ("Met les tracés à la taille du dessin (ses réglages, ou l'entrée taille si elle est "
                   "branchée), supprime les traits trop courts, ordonne les traits pour réduire les "
                   "déplacements à vide, joint les traits presque bout à bout pour lever moins souvent le "
                   "stylo et écrit un G-code par encre, « prêt » pour le traceur n°5 : le dessin part du "
                   "coin bas gauche de la feuille (calée au coin de la machine), à la marge choisie, avec "
                   "son bilan (longueurs, durée) et le nom du stylo (donné par un nœud Palette) en tête "
                   "du fichier.")
    entrees = (Port("traces", "traces", "tracés"),
               Port("taille", "taille", "taille du dessin", multiple=False, optionnel=True))
    sorties = (Port("gcode", "gcode", "G-code"), Port("traces", "traces", "tracés en mm"))
    reglages = (
        *reglages_taille(remplace_par="taille"),
        Reglage("nettoyage", "longueur min des traits (mm)", "reel", 1.0, 0, 50, 0.1),
        Reglage("approximation", "longueur des segments d'approximation des courbes (mm)", "reel", 0.5,
                0.01, 2, 0.01),
        Reglage("jonction", "joindre les traits distants de moins de (mm)", "reel", 0.5, 0, 5, 0.05,
                aide="le stylo reste posé et trace un pont droit par-dessus l'écart, au lieu de se lever ; "
                     "le garder sous la largeur du trait du stylo ; 0 : jamais"),
        Reglage("feuille", "feuille", "option", "A3", choix=(("A3", "A3 (297 × 420)"), ("A4", "A4 (210 × 297)"),
                                                             ("A5", "A5 (148 × 210)"))),
        Reglage("orientation", "orientation de la feuille", "option", "portrait",
                choix=(("portrait", "portrait"), ("paysage", "paysage"))),
        Reglage("marge", "marge (mm)", "reel", 0.0, 0, 200, 1,
                aide="écart entre le coin bas gauche de la feuille et celui du dessin"),
        Reglage("vitesse", "avance d'écriture (mm/min)", "reel", 3500.0, 100, traceur.VITESSE_MAX, 100,
                aide="celle du stylo ; la page du traceur l'ajuste en direct (10 à 200 %)"),
        Reglage("z_leve", "stylo levé : Z (mm)", "reel", 3.0, 0.1, 6, 0.1,
                aide="la page du traceur remplace les deux Z par les hauteurs du stylo du jour"),
        Reglage("z_pose", "stylo posé : Z (mm)", "reel", -3.0, -6, 0, 0.1),
    )
    fonctions = (reglages_taille, dimensions_svg, _mm, morceaux_perdus, _preparer_encre, ip.optimiser_traces,
                 ip._construire_arbre,
                 ip._ecrire_svg_segments, traceur.nombre, traceur.dimensions_feuille, traceur._borne,
                 traceur.placer, traceur.commandes, traceur._trapeze, traceur.bilan, traceur.texte_gcode)

    def empreinte_extra(self, reglages, env):
        return versions("svgpathtools", "scipy", "numpy")

    @staticmethod
    def facteur(reglages, calque):
        """mm par unité du SVG, d'après le premier tracé. En mm par pixel, le
        facteur se rapporte à l'image source : un tracé fait sur une image
        agrandie est réduit d'autant, et le dessin garde sa taille."""
        largeur, hauteur = dimensions_svg(calque)
        mode, valeur = reglages["taille_mode"], reglages["taille_valeur"]
        if mode == "largeur_mm":
            return valeur / largeur
        if mode == "hauteur_mm":
            return valeur / hauteur
        facteur = valeur
        source = calque["meta"].get("largeur_source_px")
        if source and largeur != float(source):
            facteur *= float(source) / largeur
        return facteur

    def executer(self, ctx):
        r = ctx.reglages
        calques = ctx.entrees["traces"]
        if not calques:
            ctx.avertir("aucun tracé reçu")
            return
        taille = ctx.entrees.get("taille") or []
        if taille:
            ctx.journal(f"taille du dessin reçue du nœud {taille[0]['source']}")
        facteur = self.facteur(taille[0]["meta"] if taille else r, calques[0])
        groupes = {}
        for calque in calques:  # un G-code par encre, ses calques dans l'ordre reçu
            groupes.setdefault(encre(calque), []).append(calque)
        print(f"G-code de {len(groupes)} encres, {facteur:.6g} mm par unité du tracé")
        for message in morceaux_perdus(calques, facteur, r["nettoyage"]):
            ctx.avertir(message)
        encres = {nom: membres[0]["meta"].get("encre") or {"nom": nom} for nom, membres in groupes.items()}
        reglages = {c: r[c] for c in ("feuille", "orientation", "marge", "vitesse", "z_leve", "z_pose")}
        bilans = executer_en_parallele(_preparer_encre, [
            (nom, [c["chemin"] for c in membres], facteur, r["nettoyage"], r["approximation"], r["jonction"],
             str(ctx.dossier), reglages, encres[nom])
            for nom, membres in groupes.items()])
        largeur_f, hauteur_f = traceur.dimensions_feuille(r["feuille"], r["orientation"])
        for nom, bilan in zip(groupes, bilans):
            if bilan is None:
                ctx.avertir(f"{nom} : aucun trait après le nettoyage")
                continue
            meta = {"encre": encres[nom], "traceur": {"vitesse": r["vitesse"], "bilan": bilan}}
            ctx.ajouter("gcode", f"{nom}.gcode", nom, meta)
            ctx.ajouter("traces", f"{nom}.svg", nom, {"encre": encres[nom]})
        ctx.infos["facteur_mm"] = facteur
        ctx.infos["feuille"] = {"format": r["feuille"], "orientation": r["orientation"],
                                "largeur_mm": largeur_f, "hauteur_mm": hauteur_f, "marge_mm": r["marge"]}


class Rendu(TypeNoeud):
    id = "rendu"
    parallelisme = "calques"
    version = 4
    titre = "Rendu du G-code"
    categorie = "Tracé"
    description = ("Dessine ce que tracera la machine : une image par encre et leur superposition, "
                   "comme des encres qui se mélangent ; et le dessin en SVG, à la taille réelle en mm, "
                   "un calque par G-code (Inkscape, logiciel du traceur…).")
    entrees = (Port("gcode", "gcode", "G-code"),)
    sorties = (Port("apercu", "images", "superposition"), Port("couches", "images", "une image par encre"),
               Port("dessin", "dessin", "dessin SVG (un calque par G-code)"))
    reglages = (
        Reglage("dpi", "résolution (dpi)", "entier", 150, 50, 600, 10),
        Reglage("marge_mm", "marge (mm)", "reel", 10.0, 0, 50, 1),
        Reglage("epaisseur_trait_mm", "largeur du trait du stylo (mm)", "reel", 0.5, 0.05, 3, 0.05),
        Reglage("afficher_deplacements", "afficher les déplacements à vide", "booleen", False),
        Reglage("styles", "couleur et largeur du trait de chaque G-code", "styles", {},
                aide="vide : la couleur de son encre (noir sans encre) et la largeur ci-dessus"),
    )
    fonctions = (ip.rendre_gcode, ip._analyser_gcode_etape8, ip._rendre_couleur_etape8, ip._parser_gcode,
                 ip._ligne_pointillee, ip.ecrire_svg_gcode, ip._nombre_mm)

    def empreinte_extra(self, reglages, env):
        return versions("pillow")

    def executer(self, ctx):
        r = ctx.reglages
        entrees, encres, epaisseurs = [], {}, {}
        for calque in ctx.entrees["gcode"]:
            nom = encre(calque)
            if nom == "compose" or nom in encres:
                nom = f"{nom}_{len(encres) + 1}"
            style = r["styles"].get(calque["nom"], {})
            hexa = style.get("couleur") or (calque["meta"].get("encre") or {}).get("hex") or "#000000"
            encres[nom] = {**(calque["meta"].get("encre") or {"nom": nom}), "hex": hexa}
            if "epaisseur" in style:
                epaisseurs[nom] = style["epaisseur"]
            if style:
                largeur = style.get("epaisseur", r["epaisseur_trait_mm"])
                ctx.journal(f"   {calque['nom']} : {hexa}, trait de {largeur:g} mm")
            entrees.append((nom, calque["chemin"], tuple(int(hexa[i:i + 2], 16) for i in (1, 3, 5))))
        rendus = ip.rendre_gcode(entrees, str(ctx.dossier), r["dpi"], r["marge_mm"], r["epaisseur_trait_mm"],
                                 "white", r["afficher_deplacements"], epaisseurs, ctx.chemin("dessin.svg"))
        if not rendus:
            ctx.avertir("aucun trait à dessiner")
            return
        ctx.ajouter("apercu", "compose.png", "compose")
        for nom in rendus:
            ctx.ajouter("couches", f"{nom}.png", nom, {"encre": encres[nom]})
        ctx.ajouter("dessin", "dessin.svg", "dessin")


for _type in (Vectorisation, Contours, TailleDessin, GCode, Rendu):
    enregistrer(_type())
