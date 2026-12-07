"""Dossier des données : les toiles et la bibliothèque d'images.

    <données>/bibliotheque/        images communes (voir bibliotheque.py)
    <données>/toiles/<id>/toile.json
    <données>/toiles/<id>/resultats/...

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


def dossier_par_defaut():
    return Path(os.environ.get("IMG2SVG2GCODE_DONNEES")
                or Path.home() / ".local" / "share" / "img2svg2gcode")


class ConflitRevision(Exception):
    """La toile a été enregistrée entre-temps par quelqu'un d'autre."""

    def __init__(self, actuelle):
        super().__init__(f"la toile a été modifiée entre-temps (révision {actuelle})")
        self.actuelle = actuelle


class Donnees:
    def __init__(self, racine=None):
        self.racine = Path(racine or dossier_par_defaut()).resolve()
        self.toiles = self.racine / "toiles"
        self.toiles.mkdir(parents=True, exist_ok=True)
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
