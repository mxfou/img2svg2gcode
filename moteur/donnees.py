"""Dossier des données : les toiles, la bibliothèque d'images et les modèles
enregistrés depuis une toile.

    <données>/bibliotheque/        images communes (voir bibliotheque.py)
    <données>/toiles/<id>/toile.json
    <données>/toiles/<id>/resultats/...
    <données>/modeles/<id>.json    {"titre", "cree", "modifie", "toile"}

Par défaut `~/.local/share/img2svg2gcode`, hors du clone du dépôt : un
`git clean` ou un nouveau clone ne peut pas effacer des images payées. La
variable d'environnement `IMG2SVG2GCODE_DONNEES` ou l'option `--donnees`
le remplacent.
"""

import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from moteur import toile as mt
from moteur.bibliotheque import Bibliotheque
from moteur.execution import Environnement

MOTIF_ID_TOILE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
TITRE_MODELE_MAX = 80


def dossier_par_defaut():
    return Path(os.environ.get("IMG2SVG2GCODE_DONNEES")
                or Path.home() / ".local" / "share" / "img2svg2gcode")


class ConflitRevision(Exception):
    """La toile a été enregistrée entre-temps par quelqu'un d'autre."""

    def __init__(self, actuelle):
        super().__init__(f"la toile a été modifiée entre-temps (révision {actuelle})")
        self.actuelle = actuelle


class ModeleExistant(Exception):
    """Un modèle porte déjà ce nom."""

    def __init__(self, ident, titre):
        super().__init__(f"un modèle s'appelle déjà « {titre} »")
        self.ident = ident


def _ecrire_json(chemin, donnees):
    temporaire = chemin.with_name(f".{chemin.stem}-{secrets.token_hex(4)}.json")
    temporaire.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporaire, chemin)


def _titre_modele(titre):
    titre = " ".join(titre.split()) if isinstance(titre, str) else ""
    if not titre or len(titre) > TITRE_MODELE_MAX:
        raise ValueError(f"nom du modèle : de 1 à {TITRE_MODELE_MAX} caractères")
    return titre


class Donnees:
    def __init__(self, racine=None):
        self.racine = Path(racine or dossier_par_defaut()).resolve()
        self.toiles = self.racine / "toiles"
        self.toiles.mkdir(parents=True, exist_ok=True)
        self.modeles = self.racine / "modeles"
        self.modeles.mkdir(exist_ok=True)
        self.bibliotheque = Bibliotheque(self.racine / "bibliotheque")
        self.env = Environnement(self.bibliotheque)

    def dossier_toile(self, ident):
        if not isinstance(ident, str) or not MOTIF_ID_TOILE.match(ident):
            raise KeyError(ident)
        return self.toiles / ident

    def existe(self, ident):
        try:
            return (self.dossier_toile(ident) / "toile.json").is_file()
        except KeyError:
            return False

    def lire(self, ident):
        """Toile enregistrée, validée sans refuser les réglages devenus inconnus."""
        chemin = self.dossier_toile(ident) / "toile.json"
        if not chemin.is_file():
            raise KeyError(ident)
        return mt.valider(json.loads(chemin.read_text(encoding="utf-8")), strict=False)[0]

    def _ecrire(self, ident, toile):
        dossier = self.dossier_toile(ident)
        dossier.mkdir(parents=True, exist_ok=True)
        temporaire = dossier / f".toile-{secrets.token_hex(4)}.json"
        temporaire.write_text(json.dumps(toile, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporaire, dossier / "toile.json")

    def creer(self, toile):
        """Enregistre une nouvelle toile ; retourne son identifiant."""
        toile = mt.valider(toile)[0]
        toile["revision"] = 1
        toile.setdefault("cree", time.strftime("%Y-%m-%dT%H:%M:%S"))
        ident = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        self._ecrire(ident, toile)
        return ident

    def enregistrer(self, ident, toile, revision_attendue=None):
        """Remplace la toile si sa révision est toujours `revision_attendue`
        (sinon `ConflitRevision`) ; retourne la toile avec sa nouvelle révision."""
        actuelle = self.lire(ident)
        if revision_attendue is not None and revision_attendue != actuelle["revision"]:
            raise ConflitRevision(actuelle["revision"])
        toile = mt.valider(toile)[0]
        toile["revision"] = actuelle["revision"] + 1
        if "cree" in actuelle:
            toile["cree"] = actuelle["cree"]
        self._ecrire(ident, toile)
        return toile

    def supprimer(self, ident):
        shutil.rmtree(self.dossier_toile(ident), ignore_errors=True)

    def lister(self):
        """Identifiants des toiles, de la plus récente à la plus ancienne."""
        return sorted((d.name for d in self.toiles.iterdir()
                       if MOTIF_ID_TOILE.match(d.name) and (d / "toile.json").is_file()), reverse=True)

    # --- modèles enregistrés depuis une toile -------------------------------------
    def _chemin_modele(self, ident):
        if not isinstance(ident, str) or not MOTIF_ID_TOILE.match(ident):
            raise KeyError(ident)
        return self.modeles / f"{ident}.json"

    def lire_modele(self, ident):
        chemin = self._chemin_modele(ident)
        if not chemin.is_file():
            raise KeyError(ident)
        return json.loads(chemin.read_text(encoding="utf-8"))

    def lister_modeles(self):
        """[{id, titre, noeuds, cree, modifie}], par ordre alphabétique."""
        liste = []
        for chemin in self.modeles.glob("*.json"):
            if not MOTIF_ID_TOILE.match(chemin.stem):
                continue
            try:
                modele = json.loads(chemin.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            liste.append({"id": chemin.stem, "titre": modele.get("titre") or chemin.stem,
                          "noeuds": len(modele.get("toile", {}).get("noeuds", {})),
                          "cree": modele.get("cree"), "modifie": modele.get("modifie")})
        return sorted(liste, key=lambda m: m["titre"].casefold())

    def _homonyme(self, titre, sauf=None):
        return next((m for m in self.lister_modeles()
                     if m["titre"].casefold() == titre.casefold() and m["id"] != sauf), None)

    def enregistrer_modele(self, toile, titre, remplacer=False):
        """Enregistre `toile` comme modèle ; retourne son identifiant. Un
        modèle du même nom est remplacé si `remplacer`, sinon `ModeleExistant`."""
        titre = _titre_modele(titre)
        contenu = mt.modele_depuis_toile(toile)
        existant = self._homonyme(titre)
        if existant and not remplacer:
            raise ModeleExistant(existant["id"], existant["titre"])
        maintenant = time.strftime("%Y-%m-%dT%H:%M:%S")
        ident = existant["id"] if existant else time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        _ecrire_json(self._chemin_modele(ident), {
            "titre": titre, "cree": (existant or {}).get("cree") or maintenant, "modifie": maintenant,
            "toile": contenu})
        return ident

    def renommer_modele(self, ident, titre):
        modele = self.lire_modele(ident)
        titre = _titre_modele(titre)
        existant = self._homonyme(titre, sauf=ident)
        if existant:
            raise ModeleExistant(existant["id"], existant["titre"])
        modele.update(titre=titre, modifie=time.strftime("%Y-%m-%dT%H:%M:%S"))
        _ecrire_json(self._chemin_modele(ident), modele)

    def supprimer_modele(self, ident):
        self._chemin_modele(ident).unlink(missing_ok=True)

    def toile_depuis_modele(self, ident, image="", nom_toile=""):
        return mt.toile_depuis_modele(self.lire_modele(ident)["toile"], image, nom_toile)
