"""Objets 3D communs à toutes les toiles (fichiers STL et OBJ), rangés comme
la bibliothèque d'images. Un objet = trois fichiers :

- `fichiers/<id>.<ext>` : le fichier tel qu'envoyé (stl ou obj) ;
- `apercu/<id>.svg` : un aperçu au trait (arêtes vives et contours, sans
  lignes cachées), calculé à l'envoi ;
- `meta/<id>.json` : sa fiche (nom, format, taille, nombre de sommets et de
  triangles après soudure, boîte englobante, empreinte sha256 du fichier).

Les identifiants ont le format de ceux des images (`AAAAMMJJ-HHMMSS-xxxxxx`) :
un objet a sa toile, de même identifiant, comme une image.
"""

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from moteur import maillage

RE_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
OCTETS_MAX = 64 * 1024 * 1024
EXTENSIONS = ("stl", "obj")


class Objets3d:
    def __init__(self, racine, identifiant_pris=lambda ident: False):
        """`identifiant_pris(ident)` : vrai si une image ou une toile porte déjà
        cet identifiant (les toiles d'images et d'objets partagent leurs noms)."""
        self.racine = Path(racine).resolve()
        self.identifiant_pris = identifiant_pris
        for sous in ("fichiers", "apercu", "meta"):
            (self.racine / sous).mkdir(parents=True, exist_ok=True)

    # --- écriture ----------------------------------------------------------
    def ajouter(self, donnees, nom=""):
        """Enregistre un fichier STL ou OBJ et sa fiche ; retourne la fiche.
        `ValueError` (message clair) s'il est illisible ou trop gros. Un objet
        déjà présent (mêmes octets) revient avec `"deja": True`."""
        if len(donnees) > OCTETS_MAX:
            raise ValueError(f"fichier trop gros ({len(donnees) // 1_000_000} Mo, {OCTETS_MAX // 1_000_000} Mo au plus)")
        empreinte = hashlib.sha256(donnees).hexdigest()
        existante = self.chercher(empreinte)
        if existante is not None:
            return {**existante, "deja": True}
        sommets, triangles, format_ = maillage.lire(donnees, nom)
        ident = self._nouvel_identifiant()
        (self.racine / "fichiers" / f"{ident}.{format_}").write_bytes(donnees)
        self._ecrire(self.racine / "apercu" / f"{ident}.svg", maillage.apercu_svg(sommets, triangles))
        nom = " ".join(str(nom or "").split())[:120] or f"objet.{format_}"
        fiche = {"nom": nom, "id": ident, "cree": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "ext": format_, "octets": len(donnees), "sommets": int(len(sommets)),
                 "triangles": int(len(triangles)),
                 "boite": [[round(float(v), 6) for v in sommets.min(0)], [round(float(v), 6) for v in sommets.max(0)]],
                 "empreinte": empreinte}
        self._ecrire_fiche(fiche)
        return fiche

    def _nouvel_identifiant(self):
        while True:
            ident = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(3)
            if not (self.racine / "meta" / f"{ident}.json").exists() and not self.identifiant_pris(ident):
                return ident

    @staticmethod
    def _ecrire(chemin, texte):
        temporaire = chemin.with_name(f".{chemin.stem}-{secrets.token_hex(4)}{chemin.suffix}")
        temporaire.write_text(texte, encoding="utf-8")
        os.replace(temporaire, chemin)

    def _ecrire_fiche(self, fiche):
        self._ecrire(self.racine / "meta" / f"{fiche['id']}.json", json.dumps(fiche, ensure_ascii=False, indent=1))

    def renommer(self, ident, nom):
        """Change le nom de l'objet (celui de sa toile)."""
        fiche = self.fiche(ident)
        if fiche is None:
            raise KeyError(ident)
        nom = " ".join(str(nom).split())[:120]
        if nom and nom != fiche.get("nom"):
            self._ecrire_fiche({**fiche, "nom": nom})

    def supprimer(self, ident):
        fiche = self.fiche(ident)
        if fiche is None:
            return False
        for chemin in (self.racine / "fichiers" / f"{ident}.{fiche['ext']}",
                       self.racine / "apercu" / f"{ident}.svg",
                       self.racine / "meta" / f"{ident}.json"):
            chemin.unlink(missing_ok=True)
        return True

    # --- lecture -----------------------------------------------------------
    def fiche(self, ident):
        if not isinstance(ident, str) or not RE_ID.match(ident):
            return None
        try:
            return json.loads((self.racine / "meta" / f"{ident}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def chercher(self, empreinte):
        """Fiche de l'objet dont le fichier a cette empreinte sha256, ou None."""
        for chemin in (self.racine / "meta").glob("*.json"):
            if RE_ID.match(chemin.stem):
                fiche = self.fiche(chemin.stem)
                if fiche and fiche.get("empreinte") == empreinte:
                    return fiche
        return None

    def chemin(self, ident):
        """Chemin du fichier de l'objet, ou None."""
        fiche = self.fiche(ident)
        if fiche is None or fiche.get("ext") not in EXTENSIONS:
            return None
        chemin = self.racine / "fichiers" / f"{ident}.{fiche['ext']}"
        return chemin if chemin.is_file() else None

    def chemin_apercu(self, ident):
        if not isinstance(ident, str) or not RE_ID.match(ident):
            return None
        chemin = self.racine / "apercu" / f"{ident}.svg"
        return chemin if chemin.is_file() else None

    def fichiers(self, ident):
        """Fiche et fichier de l'objet (ce qu'il faut envoyer à une machine de
        calcul), ou [] s'il n'existe pas."""
        fiche = self.fiche(ident)
        if fiche is None:
            return []
        return [self.racine / "meta" / f"{ident}.json", self.racine / "fichiers" / f"{ident}.{fiche['ext']}"]

    def lister(self):
        """Toutes les fiches, de la plus récente à la plus ancienne."""
        idents = sorted((p.stem for p in (self.racine / "meta").glob("*.json") if RE_ID.match(p.stem)), reverse=True)
        return [f for i in idents if (f := self.fiche(i)) is not None]
