"""Nœuds qui réorganisent les calques sans les modifier."""

import os
import shutil

from moteur.registre import Port, Reglage, TypeNoeud, enregistrer, lire_rangs


def _lier(source, destination):
    """Lien physique (pas de copie) si possible, sinon copie."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


class ChoisirCalques(TypeNoeud):
    id = "choisir_calques"
    titre = "Choisir des calques"
    categorie = "Calques"
    description = ("Garde certains des calques reçus, par leur rang (1 : le premier), pour leur appliquer "
                   "un traitement à part. « 2, 4-5 » garde le 2e, le 4e et le 5e, dans cet ordre.")
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques choisis"),)
    reglages = (Reglage("rangs", "rangs des calques à garder", "rangs", "1",
                        aide="« 1 », « 2, 4-5 »… dans l'ordre de l'entrée"),)

    def executer(self, ctx):
        calques = ctx.entrees["images"]
        rangs = lire_rangs(ctx.reglages["rangs"])
        absents = [str(r) for r in rangs if r > len(calques)]
        if absents:
            ctx.avertir(f"{len(calques)} calques reçus : pas de rang {', '.join(absents)}")
        for rang in rangs:
            if rang > len(calques):
                continue
            calque = calques[rang - 1]
            fichier = calque["nom"] + os.path.splitext(calque["chemin"])[1]
            _lier(calque["chemin"], ctx.chemin(fichier))
            ctx.ajouter("images", fichier, calque["nom"], calque["meta"])
        if not ctx.sorties["images"]:
            raise ValueError(f"{self.titre} : aucun calque à garder parmi les {len(calques)} reçus")


enregistrer(ChoisirCalques())
