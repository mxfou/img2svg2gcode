"""Rangement des résultats des nœuds sur le disque.

    <dossier de la toile>/resultats/<nœud>/<empreinte>/
        les fichiers produits, et sortie.json écrit en dernier

Un nœud s'exécute dans `<nœud>/.tmp-<aléa>/`, renommé en `<empreinte>/` une
fois réussi : un arrêt brutal ne laisse qu'un dossier temporaire, effacé au
calcul suivant, et jamais un résultat incomplet. On garde le résultat de
l'empreinte courante et les `GARDER` plus récents des autres (périmés).
"""

import json
import os
import secrets
import shutil
from pathlib import Path

FICHIER_SORTIE = "sortie.json"
GARDER = 3


class Resultats:
    def __init__(self, dossier_toile):
        self.racine = Path(dossier_toile).resolve() / "resultats"

    def dossier(self, noeud, empreinte):
        return self.racine / noeud / empreinte

    def lire(self, noeud, empreinte):
        """sortie.json du résultat (avec la clé `dossier`), ou None."""
        chemin = self.dossier(noeud, empreinte) / FICHIER_SORTIE
        try:
            sortie = json.loads(chemin.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        sortie["dossier"] = str(chemin.parent)
        return sortie

    def tous(self, noeud):
        """Résultats d'un nœud, du plus récent au plus ancien."""
        dossier = self.racine / noeud
        if not dossier.is_dir():
            return []
        sorties = [s for d in dossier.iterdir() if not d.name.startswith(".")
                   if (s := self.lire(noeud, d.name)) is not None]
        return sorted(sorties, key=lambda s: s.get("fin", ""), reverse=True)

    def dernier(self, noeud):
        tous = self.tous(noeud)
        return tous[0] if tous else None

    def preparer(self, noeud):
        """Dossier temporaire vide où le nœud écrit ses fichiers."""
        dossier = self.racine / noeud
        dossier.mkdir(parents=True, exist_ok=True)
        for ancien in dossier.glob(".tmp-*"):
            shutil.rmtree(ancien, ignore_errors=True)
        temporaire = dossier / f".tmp-{secrets.token_hex(4)}"
        temporaire.mkdir()
        return temporaire

    def enregistrer(self, noeud, temporaire, empreinte, sortie):
        """Écrit sortie.json puis met le dossier temporaire à sa place."""
        temporaire = Path(temporaire)
        (temporaire / FICHIER_SORTIE).write_text(
            json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
        return self.installer(noeud, temporaire, empreinte)

    def installer(self, noeud, temporaire, empreinte):
        """Met à sa place un résultat complet (sortie.json compris) préparé
        dans le dossier temporaire du nœud : calculé ici, ou rapatrié d'une
        autre machine."""
        temporaire = Path(temporaire)
        if not (temporaire / FICHIER_SORTIE).is_file():
            raise RuntimeError(f"résultat du nœud {noeud} incomplet")
        cible = self.dossier(noeud, empreinte)
        ancien = None
        if cible.exists():  # même empreinte recalculée (calcul forcé)
            ancien = cible.with_name(f".ancien-{secrets.token_hex(4)}")
            os.replace(cible, ancien)
        os.replace(temporaire, cible)
        if ancien:
            shutil.rmtree(ancien, ignore_errors=True)
        self.elaguer(noeud, empreinte)
        return self.lire(noeud, empreinte)

    @staticmethod
    def abandonner(temporaire):
        shutil.rmtree(temporaire, ignore_errors=True)

    def elaguer(self, noeud, courante):
        """Garde le résultat `courante` et les `GARDER` plus récents des autres."""
        autres = [s for s in self.tous(noeud) if s.get("empreinte") != courante]
        for sortie in autres[GARDER:]:
            shutil.rmtree(sortie["dossier"], ignore_errors=True)

    def supprimer(self, noeud):
        """Tous les résultats d'un nœud (nœud retiré de la toile)."""
        shutil.rmtree(self.racine / noeud, ignore_errors=True)

    def nettoyer(self, noeuds_existants=None):
        """Efface les dossiers temporaires laissés par un arrêt brutal, et
        les résultats des nœuds qui ne sont plus dans la toile."""
        if not self.racine.is_dir():
            return
        for dossier in self.racine.iterdir():
            if noeuds_existants is not None and dossier.name not in noeuds_existants:
                shutil.rmtree(dossier, ignore_errors=True)
                continue
            for reste in list(dossier.glob(".tmp-*")) + list(dossier.glob(".ancien-*")):
                shutil.rmtree(reste, ignore_errors=True)
