"""Dossier des données : les toiles, la bibliothèque d'images et les modèles
enregistrés depuis une sélection de nœuds.

    <données>/bibliotheque/        images communes (voir bibliotheque.py)
    <données>/toiles/<id>/toile.json
    <données>/toiles/<id>/resultats/...
    <données>/modeles/<id>.json    {"titre", "cree", "modifie", "branche"}
    <données>/palettes/<id>.json   {"titre", "cree", "modifie", "couleurs"} (« Mes palettes »)
    <données>/objets3d/            objets 3D (STL, OBJ) communs (voir objets3d.py)

Une image de la bibliothèque, comme un objet 3D, a au plus une toile, de
même identifiant : son nœud de départ (`image`, ou `objet`) ne peut être ni
retiré ni changé, et le nom de la toile est celui de l'image (de l'objet). La toile `generation` (cachée) sert
à créer des images avec Venice depuis l'accueil. Les modèles enregistrés
avant les branches (`"toile"` : une toile entière) sont lus comme une branche.

Par défaut `~/.local/share/img2svg2gcode`, hors du clone du dépôt : un
`git clean` ou un nouveau clone ne peut pas effacer des images payées. La
variable d'environnement `IMG2SVG2GCODE_DONNEES` ou l'option `--donnees`
le remplacent.
"""

import contextlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from moteur import registre
from moteur import toile as mt
from moteur.bibliotheque import Bibliotheque
from moteur.objets3d import Objets3d
from moteur.execution import Environnement

MOTIF_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
TOILE_GENERATION = "generation"
MOTIF_ID_TOILE = re.compile(rf"^(\d{{8}}-\d{{6}}-[0-9a-f]{{6}}|{TOILE_GENERATION})$")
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


class PaletteExistante(Exception):
    """Une palette enregistrée porte déjà ce nom."""

    def __init__(self, ident, titre):
        super().__init__(f"une palette s'appelle déjà « {titre} »")
        self.ident = ident


def _ecrire_json(chemin, donnees):
    temporaire = chemin.with_name(f".{chemin.stem}-{secrets.token_hex(4)}.json")
    temporaire.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporaire, chemin)


def _titre_modele(titre, quoi="du modèle"):
    titre = " ".join(titre.split()) if isinstance(titre, str) else ""
    if not titre or len(titre) > TITRE_MODELE_MAX:
        raise ValueError(f"nom {quoi} : de 1 à {TITRE_MODELE_MAX} caractères")
    return titre


def _couleurs_palette(couleurs):
    """Couleurs d'une palette enregistrée, contrôlées comme le réglage du
    nœud Palette ; au moins une."""
    couleurs = registre.type_noeud("palette").reglage("couleurs").valider(couleurs)
    if not couleurs:
        raise ValueError("palette vide : ajoute au moins une couleur")
    return couleurs


class Donnees:
    def __init__(self, racine=None):
        self.racine = Path(racine or dossier_par_defaut()).resolve()
        self.toiles = self.racine / "toiles"
        self.toiles.mkdir(parents=True, exist_ok=True)
        self.modeles = self.racine / "modeles"
        self.modeles.mkdir(exist_ok=True)
        self.palettes = self.racine / "palettes"
        self.palettes.mkdir(exist_ok=True)
        self.bibliotheque = Bibliotheque(self.racine / "bibliotheque")
        self.objets3d = Objets3d(self.racine / "objets3d",
                                 lambda ident: self.existe(ident) or self.bibliotheque.fiche(ident) is not None)
        self.env = Environnement(self.bibliotheque, objets3d=self.objets3d)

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

    def creer(self, toile, ident=None):
        """Enregistre une nouvelle toile (sous `ident`, sinon un identifiant
        neuf) ; retourne son identifiant. `FileExistsError` si elle existe."""
        toile = mt.valider(toile)[0]
        toile["revision"] = 1
        toile.setdefault("cree", time.strftime("%Y-%m-%dT%H:%M:%S"))
        ident = ident or time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        if self.existe(ident):
            raise FileExistsError(ident)
        self._ecrire(ident, toile)
        return ident

    def toile_de_l_image(self, image):
        """Identifiant de la toile de l'image `image`, créée au besoin (son seul
        nœud Image). `KeyError` si l'image n'est pas dans la bibliothèque."""
        fiche = self.bibliotheque.fiche(image)
        if fiche is None:
            raise KeyError(image)
        if not self.existe(image):
            with contextlib.suppress(FileExistsError):  # créée entre-temps
                self.creer(mt.toile_d_image(image, fiche.get("nom") or ""), image)
        return image

    def toile_de_l_objet(self, objet):
        """Identifiant de la toile de l'objet 3D `objet`, créée au besoin (son
        seul nœud Objet 3D). `KeyError` si l'objet n'existe pas."""
        fiche = self.objets3d.fiche(objet)
        if fiche is None:
            raise KeyError(objet)
        if not self.existe(objet):
            with contextlib.suppress(FileExistsError):
                self.creer(mt.toile_d_objet(objet, fiche.get("nom") or ""), objet)
        return objet

    def _source_principale(self, ident, toile):
        """Toile d'une image (d'un objet 3D) : son nœud de départ doit rester,
        sur cette image (cet objet), et son nom est celui de la source (le
        renommer la renomme)."""
        for magasin, noeud, quoi in ((self.bibliotheque, mt.NOEUD_IMAGE, "le nœud Image de la toile (son image de départ)"),
                                     (self.objets3d, mt.NOEUD_OBJET, "le nœud Objet 3D de la toile (son objet de départ)")):
            fiche = magasin.fiche(ident)
            if fiche is None:
                continue
            if not mt.est_noeud_de_depart(toile, noeud, ident):
                raise ValueError(f"{quoi} ne peut être ni retiré ni changé")
            nom = toile["nom"].strip()
            if nom and nom != fiche.get("nom"):
                magasin.renommer(ident, nom)
            toile["nom"] = nom or fiche.get("nom") or ""
            return toile
        return toile

    def enregistrer(self, ident, toile, revision_attendue=None):
        """Remplace la toile si sa révision est toujours `revision_attendue`
        (sinon `ConflitRevision`) ; retourne la toile avec sa nouvelle révision."""
        actuelle = self.lire(ident)
        if revision_attendue is not None and revision_attendue != actuelle["revision"]:
            raise ConflitRevision(actuelle["revision"])
        toile = self._source_principale(ident, mt.valider(toile)[0])
        toile["revision"] = actuelle["revision"] + 1
        if "cree" in actuelle:
            toile["cree"] = actuelle["cree"]
        self._ecrire(ident, toile)
        return toile

    def supprimer(self, ident):
        shutil.rmtree(self.dossier_toile(ident), ignore_errors=True)

    def lister(self):
        """Identifiants des toiles (sauf `generation`), de la plus récente à la
        plus ancienne."""
        return sorted((d.name for d in self.toiles.iterdir()
                       if MOTIF_ID.match(d.name) and (d / "toile.json").is_file()), reverse=True)

    # --- modèles enregistrés depuis une sélection ----------------------------------
    def _chemin_modele(self, ident):
        if not isinstance(ident, str) or not MOTIF_ID.match(ident):
            raise KeyError(ident)
        return self.modeles / f"{ident}.json"

    def lire_modele(self, ident):
        chemin = self._chemin_modele(ident)
        if not chemin.is_file():
            raise KeyError(ident)
        return json.loads(chemin.read_text(encoding="utf-8"))

    def branche_du_modele(self, ident):
        """(titre, branche) d'un modèle enregistré (ancien format compris)."""
        modele = self.lire_modele(ident)
        if "branche" in modele:
            return modele["titre"], modele["branche"]
        return modele["titre"], mt.branche_depuis_ancien_modele(modele.get("toile") or {})

    def lister_modeles(self):
        """[{id, titre, noeuds, entree, cree, modifie}], par ordre alphabétique ;
        `entree` : le type de données que le modèle reçoit (None sans entrée)."""
        liste = []
        for chemin in self.modeles.glob("*.json"):
            if not MOTIF_ID.match(chemin.stem):
                continue
            try:
                modele = json.loads(chemin.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            contenu = modele.get("branche") or modele.get("toile") or {}
            try:
                branche = modele["branche"] if "branche" in modele else mt.branche_depuis_ancien_modele(contenu)
                entree = mt.valider_branche(branche)[1]
            except (ValueError, KeyError):
                entree = None
            liste.append({"id": chemin.stem, "titre": modele.get("titre") or chemin.stem,
                          "noeuds": len(contenu.get("noeuds", {})), "entree": entree,
                          "cree": modele.get("cree"), "modifie": modele.get("modifie")})
        return sorted(liste, key=lambda m: m["titre"].casefold())

    def _homonyme(self, titre, sauf=None):
        return next((m for m in self.lister_modeles()
                     if m["titre"].casefold() == titre.casefold() and m["id"] != sauf), None)

    def enregistrer_modele(self, branche, titre, remplacer=False):
        """Enregistre `branche` comme modèle ; retourne son identifiant. Un
        modèle du même nom est remplacé si `remplacer`, sinon `ModeleExistant`."""
        titre = _titre_modele(titre)
        contenu = mt.valider_branche(branche)[0]
        existant = self._homonyme(titre)
        if existant and not remplacer:
            raise ModeleExistant(existant["id"], existant["titre"])
        maintenant = time.strftime("%Y-%m-%dT%H:%M:%S")
        ident = existant["id"] if existant else time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        _ecrire_json(self._chemin_modele(ident), {
            "titre": titre, "cree": (existant or {}).get("cree") or maintenant, "modifie": maintenant,
            "branche": contenu})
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

    # --- palettes enregistrées (« Mes palettes ») ------------------------------------
    def _chemin_palette(self, ident):
        if not isinstance(ident, str) or not MOTIF_ID.match(ident):
            raise KeyError(ident)
        return self.palettes / f"{ident}.json"

    def lire_palette(self, ident):
        chemin = self._chemin_palette(ident)
        if not chemin.is_file():
            raise KeyError(ident)
        return json.loads(chemin.read_text(encoding="utf-8"))

    def lister_palettes(self):
        """[{id, titre, couleurs, cree, modifie}], par ordre alphabétique."""
        liste = []
        for chemin in self.palettes.glob("*.json"):
            if not MOTIF_ID.match(chemin.stem):
                continue
            try:
                palette = json.loads(chemin.read_text(encoding="utf-8"))
                couleurs = _couleurs_palette(palette.get("couleurs"))
            except (OSError, ValueError):
                continue
            liste.append({"id": chemin.stem, "titre": palette.get("titre") or chemin.stem, "couleurs": couleurs,
                          "cree": palette.get("cree"), "modifie": palette.get("modifie")})
        return sorted(liste, key=lambda p: p["titre"].casefold())

    def _palette_homonyme(self, titre, sauf=None):
        return next((p for p in self.lister_palettes()
                     if p["titre"].casefold() == titre.casefold() and p["id"] != sauf), None)

    def enregistrer_palette(self, couleurs, titre, remplacer=False):
        """Enregistre une palette ; retourne son identifiant. Une palette du
        même nom est remplacée si `remplacer`, sinon `PaletteExistante`."""
        titre = _titre_modele(titre, "de la palette")
        couleurs = _couleurs_palette(couleurs)
        existante = self._palette_homonyme(titre)
        if existante and not remplacer:
            raise PaletteExistante(existante["id"], existante["titre"])
        maintenant = time.strftime("%Y-%m-%dT%H:%M:%S")
        ident = existante["id"] if existante else time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        _ecrire_json(self._chemin_palette(ident), {
            "titre": titre, "cree": (existante or {}).get("cree") or maintenant, "modifie": maintenant,
            "couleurs": couleurs})
        return ident

    def renommer_palette(self, ident, titre):
        palette = self.lire_palette(ident)
        titre = _titre_modele(titre, "de la palette")
        existante = self._palette_homonyme(titre, sauf=ident)
        if existante:
            raise PaletteExistante(existante["id"], existante["titre"])
        palette.update(titre=titre, modifie=time.strftime("%Y-%m-%dT%H:%M:%S"))
        _ecrire_json(self._chemin_palette(ident), palette)

    def supprimer_palette(self, ident):
        self._chemin_palette(ident).unlink(missing_ok=True)
