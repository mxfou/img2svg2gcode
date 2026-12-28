"""Nœuds 3D : un objet 3D (fichier STL ou OBJ), le relief d'une image, et
leur dessin au trait (voir moteur/maillage.py).

Un objet 3D circule sur les flèches de type `objet3d` : un fichier
`objet.npz` (sommets soudés, axe Z vers le haut), avec `apercu3d.bin` à côté
(le fil de fer que la fenêtre « Orienter… » fait tourner).
"""

from pathlib import Path

from moteur import maillage
from moteur.execution import versions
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
