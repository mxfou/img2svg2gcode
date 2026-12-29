"""Objets 3D communs à toutes les toiles (fichiers STL, OBJ, glTF), rangés
comme la bibliothèque d'images. Un objet = trois fichiers, et ses textures :

- `fichiers/<id>.<ext>` : le fichier tel qu'envoyé (stl, obj, glb ou gltf) ;
- `textures/<id>/` : ses fichiers annexes (.mtl et images de texture d'un
  OBJ, .bin et images d'un .gltf), envoyés avec lui (ensemble, ou dans un
  .zip) ou ajoutés ensuite ;
- `apercu/<id>.svg` : un aperçu au trait (arêtes vives et contours, sans
  lignes cachées), calculé à l'envoi ;
- `meta/<id>.json` : sa fiche (nom, format, taille, nombre de sommets et de
  triangles après soudure, boîte englobante, empreinte sha256 du fichier ;
  `textures` : textures utilisées, fichiers manquants, empreinte des
  fichiers annexes).

Les identifiants ont le format de ceux des images (`AAAAMMJJ-HHMMSS-xxxxxx`) :
un objet a sa toile, de même identifiant, comme une image.
"""

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import time
import zipfile
from pathlib import Path

from PIL import Image

from moteur import maillage

RE_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
OCTETS_MAX = 256 * 1024 * 1024          # un envoi (fichier, .zip)
ANNEXES_OCTETS_MAX = 512 * 1024 * 1024  # toutes les textures d'un objet
ANNEXES_MAX = 64
TEXTURE_PIXELS_MAX = 16384 * 8192  # sous la limite de Pillow (178 Mpx), qui refuse plus grand
EXTENSIONS = ("stl", "obj", "glb", "gltf")
EXTENSIONS_ANNEXES = ("mtl", "bin", *maillage.EXTENSIONS_IMAGES)


def depaqueter(donnees, limite=ANNEXES_OCTETS_MAX):
    """Contenu d'un .zip : (nom, octets) de l'objet (None s'il n'y en a pas)
    et {nom: octets} de ses fichiers annexes ; le reste est ignoré."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(donnees))
    except zipfile.BadZipFile:
        raise ValueError("archive .zip illisible") from None
    objets, annexes, total = [], {}, 0
    with archive:
        for info in archive.infolist():
            nom = maillage.nom_annexe(info.filename)
            if info.is_dir() or "__MACOSX" in info.filename or not nom or info.filename.rsplit("/", 1)[-1].startswith("."):
                continue
            ext = maillage.extension(nom)
            if ext not in EXTENSIONS and ext not in EXTENSIONS_ANNEXES:
                continue
            total += info.file_size
            if total > limite or len(annexes) >= ANNEXES_MAX:
                raise ValueError(f"archive trop grosse ({limite // 2 ** 20} Mo et {ANNEXES_MAX} fichiers au plus)")
            octets = archive.read(info)
            if ext in EXTENSIONS:
                objets.append((nom, octets))
            else:
                annexes[nom] = octets
    if len(objets) > 1:
        raise ValueError("plusieurs objets 3D dans l'archive : un seul à la fois")
    return (objets[0] if objets else None), annexes


def verifier_annexe(nom, octets):
    """`ValueError` si le fichier annexe n'est pas d'un type accepté, ou si
    c'est une image illisible ou trop grande."""
    ext = maillage.extension(nom)
    if ext not in EXTENSIONS_ANNEXES:
        raise ValueError(f"« {nom} » : ni .mtl, ni image de texture, ni .bin")
    if ext in maillage.EXTENSIONS_IMAGES:
        trop = f"« {nom} » : texture trop grande ({TEXTURE_PIXELS_MAX // 1_000_000} Mpx au plus, 16384 × 8192)"
        try:
            with Image.open(io.BytesIO(octets)) as image:
                largeur, hauteur = image.size
        except Image.DecompressionBombError:
            raise ValueError(trop) from None
        except Exception:
            raise ValueError(f"« {nom} » : image illisible") from None
        if largeur * hauteur > TEXTURE_PIXELS_MAX:
            raise ValueError(trop)


class Objets3d:
    def __init__(self, racine, identifiant_pris=lambda ident: False):
        """`identifiant_pris(ident)` : vrai si une image ou une toile porte déjà
        cet identifiant (les toiles d'images et d'objets partagent leurs noms)."""
        self.racine = Path(racine).resolve()
        self.identifiant_pris = identifiant_pris
        for sous in ("fichiers", "apercu", "meta", "textures"):
            (self.racine / sous).mkdir(parents=True, exist_ok=True)

    # --- écriture ----------------------------------------------------------
    def ajouter(self, donnees, nom="", annexes=None):
        """Enregistre un fichier STL, OBJ ou glTF (ou un .zip qui en contient
        un, avec ses textures) et sa fiche ; `annexes` ({nom: octets}) : ses
        fichiers annexes envoyés avec lui. Retourne la fiche. `ValueError`
        (message clair) s'il est illisible ou trop gros. Un objet déjà présent
        (mêmes octets) revient avec `"deja": True`, ses annexes ajoutées."""
        if len(donnees) > OCTETS_MAX:
            raise ValueError(f"fichier trop gros ({len(donnees) // 1_000_000} Mo, {OCTETS_MAX // 1_000_000} Mo au plus)")
        annexes = dict(annexes or {})
        if maillage.extension(nom) == "zip" or donnees[:4] == b"PK\x03\x04":
            objet, contenu = depaqueter(donnees)
            if objet is None:
                raise ValueError("l'archive ne contient pas d'objet 3D (STL, OBJ, GLB ou glTF)")
            (nom, donnees), annexes = objet, {**contenu, **annexes}
        for nom_annexe, octets in annexes.items():
            verifier_annexe(nom_annexe, octets)
        empreinte = hashlib.sha256(donnees).hexdigest()
        existante = self.chercher(empreinte)
        if existante is not None:
            fiche = self.ajouter_annexes(existante["id"], annexes) if annexes else existante
            return {**fiche, "deja": True}
        objet = maillage.lire_complet(donnees, nom, maillage.Annexes(annexes))
        sommets, triangles, format_ = objet["sommets"], objet["triangles"], objet["format"]
        ident = self._nouvel_identifiant()
        (self.racine / "fichiers" / f"{ident}.{format_}").write_bytes(donnees)
        self._ecrire(self.racine / "apercu" / f"{ident}.svg", maillage.apercu_svg(sommets, triangles))
        nom = " ".join(str(nom or "").split())[:120] or f"objet.{format_}"
        fiche = {"nom": nom, "id": ident, "cree": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "ext": format_, "octets": len(donnees), "sommets": int(len(sommets)),
                 "triangles": int(len(triangles)),
                 "boite": [[round(float(v), 6) for v in sommets.min(0)], [round(float(v), 6) for v in sommets.max(0)]],
                 "empreinte": empreinte}
        if annexes:
            self._ranger_annexes(ident, annexes)
        fiche.update(self._etat_textures(ident, objet))
        self._ecrire_fiche(fiche)
        return fiche

    # --- textures ----------------------------------------------------------
    def ajouter_annexes(self, ident, fichiers):
        """Ajoute à l'objet ses fichiers annexes ({nom: octets} ; un .zip est
        ouvert) ; un fichier de même nom est remplacé. Retourne la fiche, son
        état des textures à jour."""
        fiche = self.fiche(ident)
        if fiche is None:
            raise KeyError(ident)
        annexes = {}
        for nom, octets in fichiers.items():
            if maillage.extension(nom) == "zip" or octets[:4] == b"PK\x03\x04":
                annexes.update(depaqueter(octets)[1])  # un objet dans l'archive est ignoré
            else:
                annexes[nom] = octets
        if not annexes:
            raise ValueError("aucun fichier de texture (.mtl, images, .bin)")
        for nom, octets in annexes.items():
            verifier_annexe(nom, octets)
        self._ranger_annexes(ident, annexes)
        return self.actualiser_textures(ident)

    def retirer_annexes(self, ident):
        """Retire toutes les textures de l'objet ; retourne sa fiche."""
        if self.fiche(ident) is None:
            raise KeyError(ident)
        shutil.rmtree(self.racine / "textures" / ident, ignore_errors=True)
        return self.actualiser_textures(ident)

    def actualiser_textures(self, ident):
        fiche = self.fiche(ident)
        chemin = self.chemin(ident)
        objet = maillage.lire_complet(chemin.read_bytes(), chemin.name, self.annexes(ident))
        fiche = {k: v for k, v in fiche.items() if k != "textures"}
        fiche.update(self._etat_textures(ident, objet))
        self._ecrire_fiche(fiche)
        return fiche

    def _ranger_annexes(self, ident, annexes):
        dossier = self.racine / "textures" / ident
        dossier.mkdir(parents=True, exist_ok=True)
        deja = {p.name.lower(): p for p in dossier.iterdir() if p.is_file()}
        nouveaux = {maillage.nom_annexe(n): o for n, o in annexes.items() if maillage.nom_annexe(n)}
        total = sum(p.stat().st_size for k, p in deja.items() if k not in {n.lower() for n in nouveaux})
        total += sum(len(o) for o in nouveaux.values())
        if total > ANNEXES_OCTETS_MAX or len(set(deja) | {n.lower() for n in nouveaux}) > ANNEXES_MAX:
            raise ValueError(f"textures trop grosses pour un objet ({ANNEXES_OCTETS_MAX // 2 ** 20} Mo et "
                             f"{ANNEXES_MAX} fichiers au plus)")
        for nom, octets in nouveaux.items():
            if nom.lower() in deja:
                deja[nom.lower()].unlink()
            temporaire = dossier / f".{secrets.token_hex(4)}"
            temporaire.write_bytes(octets)
            os.replace(temporaire, dossier / nom)

    def _etat_textures(self, ident, objet):
        """Champs de la fiche sur l'habillage de l'objet : `textures` (images
        utilisées, fichiers annexes, manquants, empreinte des annexes), `uv`."""
        fichiers = self.annexes(ident).noms()
        utilisees = sorted({m["texture"] for m in objet["materiaux"] if m.get("texture")})
        etat = {"uv": objet["uv"] is not None}
        if fichiers or utilisees or objet["manquants"]:
            empreinte = hashlib.sha256()
            dossier = self.racine / "textures" / ident
            for nom in fichiers:
                empreinte.update(nom.lower().encode() + b"\0" + hashlib.sha256((dossier / nom).read_bytes()).digest())
            etat["textures"] = {"utilisees": utilisees, "fichiers": fichiers, "manquants": objet["manquants"],
                                "empreinte": empreinte.hexdigest() if fichiers else None}
        return etat

    def annexes(self, ident):
        """Les fichiers annexes de l'objet (maillage.Annexes)."""
        if not isinstance(ident, str) or not RE_ID.match(ident):
            return maillage.Annexes()
        return maillage.Annexes(dossier=self.racine / "textures" / ident)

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
        shutil.rmtree(self.racine / "textures" / ident, ignore_errors=True)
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
        """Fiche, fichier et annexes de l'objet (ce qu'il faut envoyer à une
        machine de calcul), ou [] s'il n'existe pas."""
        fiche = self.fiche(ident)
        if fiche is None:
            return []
        dossier = self.racine / "textures" / ident
        annexes = sorted(p for p in dossier.iterdir() if p.is_file() and not p.name.startswith(".")) if dossier.is_dir() else []
        return [self.racine / "meta" / f"{ident}.json", self.racine / "fichiers" / f"{ident}.{fiche['ext']}", *annexes]

    def lister(self):
        """Toutes les fiches, de la plus récente à la plus ancienne."""
        idents = sorted((p.stem for p in (self.racine / "meta").glob("*.json") if RE_ID.match(p.stem)), reverse=True)
        return [f for i in idents if (f := self.fiche(i)) is not None]
