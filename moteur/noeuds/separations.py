"""Nœuds de séparation : CMJN, niveaux, déformation, séparation en couleurs
et sa normalisation. Ils reprennent les étapes des anciens pipelines, aux
mêmes frontières : couper une commande G'MIC en deux nœuds changerait le
résultat (les images passent par des PNG 8 bits entre deux nœuds)."""

import os
import shutil

import img_process as ip
from moteur.execution import versions
from moteur.noeuds.outils import executer_en_parallele, executer_gmic, meta_encre, palette_recue, q, versions_gmic
from moteur.registre import COULEURS_MAX, Port, Reglage, TypeNoeud, enregistrer

# Encres du mode CMJN, dans l'ordre des canaux de `rgb2cmyk`, avec leur
# couleur d'affichage (celle du rendu)
ENCRES_CMJN = [(nom, "#%02x%02x%02x" % ip.COULEURS_CMJN[nom]) for nom in ("cyan", "magenta", "yellow", "black")]
# Sortie de détail de chaque encre (nom du port, libellé)
PORTS_ENCRES = {"cyan": ("cyan", "cyan"), "magenta": ("magenta", "magenta"),
                "yellow": ("jaune", "jaune"), "black": ("noir", "noir")}


def _reglages_normalisation():
    return (
        Reglage("amplitude", "amplitude", "reel", 4.32, 0, 60, 0.01),
        Reglage("rayon", "rayon (px)", "entier", 11, 1, 64, 1),
        Reglage("lissage", "lissage moyen", "reel", 8.68, 0, 60, 0.01),
    )


class SeparationCmjn(TypeNoeud):
    id = "cmjn"
    parallelisme = "openmp"
    version = 3
    titre = "Séparation CMJN"
    categorie = "Séparation"
    description = ("Sépare l'image en 4 encres (cyan, magenta, jaune, noir), en négatif, puis équilibre "
                   "le contraste de chaque voisinage (fx_normalize_local).")
    entrees = (Port("image", "images", "image"),)
    sorties = (Port("encres", "images", "encres"),
               *(Port(port, "images", libelle, detail=True) for port, libelle in PORTS_ENCRES.values()))
    reglages = _reglages_normalisation()
    fonctions = (ip.commande_cmjn,)

    def _commande(self, r):
        return ip.commande_cmjn(r["amplitude"], r["rayon"], r["lissage"])

    def empreinte_extra(self, reglages, env):
        return {"commande": self._commande(reglages), **versions_gmic()}

    def executer(self, ctx):
        images = ctx.entrees["image"]
        commande = self._commande(ctx.reglages)
        executer_gmic([(f"input {q(c['chemin'])} {commande} output {q(ctx.chemin(f'cmjn{k}.png'))}",
                        f"séparé : {c['nom']}") for k, c in enumerate(images)], "séparation CMJN")
        for k, calque in enumerate(images):
            prefixe = "" if len(images) == 1 else f"{calque['nom']}_"
            for canal, (nom, hexa) in enumerate(ENCRES_CMJN):
                fichier = f"{prefixe}{nom}.png"
                os.replace(ctx.chemin(f"cmjn{k}_{canal:06d}.png"), ctx.chemin(fichier))
                meta = {**calque["meta"], "encre": {"nom": nom, "hex": hexa}}
                ctx.ajouter("encres", fichier, f"{prefixe}{nom}", meta)
                ctx.ajouter(PORTS_ENCRES[nom][0], fichier, f"{prefixe}{nom}", meta)


class Niveaux(TypeNoeud):
    id = "niveaux"
    parallelisme = "openmp"
    titre = "Niveaux"
    categorie = "Séparation"
    description = ("Fait de chaque calque plusieurs versions de plus en plus claires (décalées de "
                   "100/n %) : chaque niveau sera gravé à part, comme des courbes de densité.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("niveaux", "images", "niveaux"),)
    reglages = (Reglage("nombre", "nombre de niveaux", "entier", 5, 2, 10, 1),)
    fonctions = (ip.decalages_niveaux, ip.commande_niveau)

    def empreinte_extra(self, reglages, env):
        return versions_gmic()

    def executer(self, ctx):
        decalages = ip.decalages_niveaux(ctx.reglages["nombre"])
        taches, sorties = [], []
        for calque in ctx.entrees["images"]:
            for decalage in decalages:
                nom = f"{calque['nom']}_{decalage}"
                taches.append((f"input {q(calque['chemin'])} {ip.commande_niveau(decalage)} "
                               f"output {q(ctx.chemin(nom + '.png'))}", f"niveau : {nom}"))
                sorties.append((nom, {**calque["meta"], "niveau": decalage}))
        executer_gmic(taches, f"découpage en {len(decalages)} niveaux")
        for nom, meta in sorties:
            ctx.ajouter("niveaux", f"{nom}.png", nom, meta)


class DeformationTramage(TypeNoeud):
    id = "deformation"
    parallelisme = "openmp"
    titre = "Déformation et tramage"
    categorie = "Séparation"
    description = ("Déforme légèrement chaque calque, d'autant plus que son niveau est clair (rien "
                   "jusqu'à 33 %, 1 jusqu'à 66 %, 2 au-delà), puis le tramage en noir et blanc "
                   "(fx_ditheredbw). La déformation est aléatoire : la graine la rend reproductible.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)
    reglages = (
        Reglage("graine", "graine de la déformation", "entier", 0, 0, 999999, 1),
        Reglage("luminosite", "luminosité (%)", "reel", -7.8, -100, 100, 0.1),
        Reglage("contraste", "contraste (%)", "reel", 100.0, -100, 100, 0.1),
        Reglage("gamma", "gamma (%)", "reel", -9.4, -100, 100, 0.1),
    )
    fonctions = (ip.graine_calque, ip.amplitude_deformation, ip.commande_deformation)

    def empreinte_extra(self, reglages, env):
        return versions_gmic()

    def executer(self, ctx):
        r = ctx.reglages
        taches = []
        for calque in ctx.entrees["images"]:
            commande = ip.commande_deformation(
                ip.graine_calque(r["graine"], calque["nom"]),
                ip.amplitude_deformation(calque["meta"].get("niveau", 0)),
                r["luminosite"], r["contraste"], r["gamma"])
            taches.append((f"input {q(calque['chemin'])} {commande} output {q(ctx.chemin(calque['nom'] + '.png'))}",
                           f"déformé et tramé : {calque['nom']}"))
        executer_gmic(taches, "déformation et tramage")
        for calque in ctx.entrees["images"]:
            ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], calque["meta"])


def _separer_couleurs(args):
    """`ip.separer_couleurs_dans` dans un processus de calcul."""
    return ip.separer_couleurs_dans(*args)


class SeparationCouleurs(TypeNoeud):
    id = "separation_couleurs"
    parallelisme = "openmp"
    version = 3
    titre = "Séparation en couleurs"
    categorie = "Séparation"
    description = ("Découpe l'image en aplats d'une palette de stylos, trouvée automatiquement "
                   "(k-means) ou imposée, par son réglage ou par un nœud Palette branché (avec le nom de "
                   "chaque stylo) : une carte de densité par couleur, le papier n'est pas tracé. "
                   "Agrandir l'image donne des hachures plus fines et plus nombreuses.")
    entrees = (Port("image", "images", "image", multiple=False),
               Port("palette", "palette", "palette", multiple=False, optionnel=True))
    sorties = (Port("couleurs", "images", "couleurs"),
               # couleur1, couleur2… : une sortie par couleur de la palette
               Port("couleur", "images", "couleur", detail=True, repetition=("palette", "nombre", "palette")),
               Port("luminosite", "luminosite", "luminosité"),
               Port("aplats", "images", "aplats"))
    reglages = (
        Reglage("palette", "palette (vide : trouvée automatiquement)", "palette", [], remplace_par="palette"),
        Reglage("nombre", "nombre de couleurs (palette automatique)", "entier", 5, 2, 12, 1, remplace_par="palette"),
        Reglage("lissage", "lissage avant séparation (px)", "reel", 2.0, 0, 10, 0.1),
        Reglage("agrandissement", "agrandissement de l'image (×) : plus de traits, calcul plus long",
                "reel", 1.0, 1, 3, 0.5),
    )
    fonctions = (ip.separer_couleurs_dans, ip.nom_couleur, ip._tableau, palette_recue, meta_encre)

    def empreinte_extra(self, reglages, env):
        return {**versions_gmic(), **versions("numpy", "pillow")}

    def executer(self, ctx):
        images = ctx.entrees["image"]
        if len(images) != 1:
            raise ValueError(f"{self.titre} : une seule image attendue, {len(images)} reçues")
        r = ctx.reglages
        palette, stylos = r["palette"], {}
        recue = palette_recue(ctx)
        if recue is not None:  # la palette branchée remplace le réglage
            if not recue:
                raise ValueError(f"{self.titre} : la palette reçue est vide")
            if len(recue) > COULEURS_MAX:
                raise ValueError(f"{self.titre} : {COULEURS_MAX} couleurs au plus, la palette reçue en a {len(recue)}")
            palette = [c["hex"] for c in recue]
            stylos = {c["hex"]: c["stylo"] for c in recue if c["stylo"]}
            ctx.journal(f"palette reçue du nœud {ctx.entrees['palette'][0]['source']} : {len(palette)} couleurs")
        # G'MIC tourne dans un processus de calcul, jamais dans celui du nœud :
        # compilé avec OpenMP, il bloquerait les processus créés ensuite par copie
        (resume,) = executer_en_parallele(_separer_couleurs, [(
            images[0]["chemin"], str(ctx.dossier), r["nombre"], r["lissage"], palette, r["agrandissement"])])
        source = {"agrandissement": resume["agrandissement"], "largeur_source_px": resume["largeur_origine"],
                  "hauteur_source_px": resume["hauteur_origine"]}
        for rang, couleur in enumerate(resume["couleurs"], 1):
            if "reference" in couleur:  # une couleur sans pixel n'a pas de fichier
                meta = {**source, "encre": meta_encre(couleur["nom"], couleur["hex"], stylos),
                        "reference": couleur["reference"]}
                ctx.ajouter("couleurs", f"{couleur['nom']}.png", couleur["nom"], meta)
                if f"couleur{rang}" in ctx.sorties:
                    ctx.ajouter(f"couleur{rang}", f"{couleur['nom']}.png", couleur["nom"], meta)
        ctx.ajouter("luminosite", ip.FICHIER_LUMINOSITE, "luminosite", source)
        ctx.ajouter("aplats", "aplats.png", "aplats", source)
        ctx.infos["palette"] = resume


class NormalisationCouleurs(TypeNoeud):
    id = "normalisation_couleurs"
    parallelisme = "openmp"
    version = 2
    titre = "Normalisation par couleur"
    categorie = "Séparation"
    description = ("Équilibre le contraste de chaque voisinage (fx_normalize_local), calculé sur la "
                   "densité de la couleur dans toute l'image puis limité à sa zone : appliqué à la carte "
                   "seule, le filtre noircissait les zones et la gravure les laissait vides. Amplitude 0 : "
                   "cartes inchangées.")
    entrees = (Port("couleurs", "images", "couleurs"),
               Port("luminosite", "luminosite", "luminosité", multiple=False))
    sorties = (Port("couleurs", "images", "couleurs"),)
    reglages = _reglages_normalisation()
    fonctions = (ip.distances_normalisation, ip.commande_normalisation_couleur)

    def empreinte_extra(self, reglages, env):
        return versions_gmic()

    def executer(self, ctx):
        r = ctx.reglages
        couleurs = ctx.entrees["couleurs"]
        if r["amplitude"] == 0:
            for calque in couleurs:
                shutil.copyfile(calque["chemin"], ctx.chemin(f"{calque['nom']}.png"))
            ctx.journal(f"amplitude 0 : {len(couleurs)} cartes reprises telles quelles")
        else:
            if len(ctx.entrees["luminosite"]) != 1:
                raise ValueError(f"{self.titre} : une luminosité attendue")
            luminosite = ctx.entrees["luminosite"][0]["chemin"]
            distances, taches = {}, []
            for calque in couleurs:
                reference = calque["meta"].get("reference")
                if reference is None:
                    raise ValueError(f"{calque['nom']} : luminosité de référence inconnue (brancher la sortie "
                                     "« couleurs » d'une séparation en couleurs)")
                agrandissement = calque["meta"].get("agrandissement", 1)
                if agrandissement not in distances:
                    distances[agrandissement] = ip.distances_normalisation(r["rayon"], r["lissage"], agrandissement)
                taches.append((ip.commande_normalisation_couleur(
                    luminosite, calque["chemin"], ctx.chemin(f"{calque['nom']}.png"), reference,
                    r["amplitude"], distances[agrandissement]), f"normalisé : {calque['nom']}"))
            executer_gmic(taches, "normalisation locale")
        for calque in couleurs:
            ctx.ajouter("couleurs", f"{calque['nom']}.png", calque["nom"], calque["meta"])


for _type in (SeparationCmjn, Niveaux, DeformationTramage, SeparationCouleurs, NormalisationCouleurs):
    enregistrer(_type())

