"""Types de nœuds : leurs entrées, leurs sorties, leurs réglages et leur exécution.

Un type de nœud est une instance de `TypeNoeud` enregistrée par
`enregistrer()`. Les modules de `moteur.noeuds` enregistrent les leurs à
l'import ; `types()` les charge à la première demande.

Ce qui circule entre deux nœuds est une liste de *calques* : un fichier et
ses métadonnées, sous la forme d'un dictionnaire
`{"fichier": "cyan_34.png", "nom": "cyan_34", "meta": {...}}`. Les
métadonnées connues :

- `encre` : `{"nom": "cyan", "hex": "#00aeef"}`, l'encre ou le stylo qui
  tracera ce calque (le G-code fait un fichier par encre) ;
- `niveau` : décalage (%) du découpage en niveaux du mode CMJN ;
- `reference` : luminosité de référence d'une couleur (séparation en couleurs) ;
- `largeur_source_px`, `hauteur_source_px` : taille de l'image de départ ;
- `agrandissement` : agrandissement appliqué à l'image (séparation en
  couleurs, nœud Agrandir), qui règle les distances de la normalisation ;
- `taille_mode`, `taille_valeur` : taille du dessin (sortie du nœud Taille
  du dessin), comme les réglages du G-code.
"""

import math
import re
from dataclasses import dataclass
from pathlib import Path

# Types des données qui circulent sur les flèches
TYPES_DONNEES = {
    "images": "images",
    "luminosite": "luminosité (PNG 16 bits)",
    "traces": "tracés (SVG)",
    "gcode": "G-code",
    "taille": "taille du dessin",
    "dessin": "dessin SVG en mm (à télécharger)",
    "palette": "palette de couleurs",
    "objet3d": "objet 3D (maillage)",
    "vue": "vue 3D (angles et lumière)",
}
MOTIF_NOM_CALQUE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
MOTIF_HEX = re.compile(r"^#[0-9a-f]{6}$")
MOTIF_ID_IMAGE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
# Caractères refusés dans un texte passé à G'MIC : guillemets, substitutions
# ($, {…}), échappements et retours à la ligne.
MOTIF_TEXTE_INTERDIT = re.compile(r'["$\\{}\x00-\x1f]')
COULEURS_MAX = 12
# Nom d'un stylo (« Stabilo bleu 41 ») : il va dans l'en-tête du G-code, et la
# page du traceur en garde 60 caractères au plus
STYLO_MAX = 60
MOTIF_STYLO_INTERDIT = re.compile(r"[\x00-\x1f\x7f]")
# Identifiant d'un modèle Venice, d'un format (« 16:9 », « 1024x1024 »)…
MOTIF_IDENTIFIANT = re.compile(r"^[A-Za-z0-9._:/+-]{0,100}$")
CONSIGNE_MAX = 4000
# Rangs de calques : « 1 », « 2, 4-6 »… (rangs de 1 à RANG_MAX)
MOTIF_RANGS = re.compile(r"^\s*\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*\s*$")
RANG_MAX = 999
STYLES_MAX = 100
EPAISSEUR_STYLE = (0.05, 3.0)  # largeur du trait d'un style (mm)
# Retouche à la main (voir moteur/noeuds/retouche.py) : coordonnées et
# tailles en dix-millièmes de la largeur (x, taille) et de la hauteur (y)
RETOUCHE_UNITE = 10000
RETOUCHE_OPERATIONS_MAX = 3000
RETOUCHE_POINTS_MAX = 40000  # en tout : la toile entière reste sous 2 Mo
RETOUCHE_EFFETS = ("effacer", "garder")
RETOUCHE_FORMES = ("trait", "zone", "tout")
RETOUCHE_CLES = {"effet", "forme", "calque", "taille", "points"}
# Dessins peints dans la page, mêmes coordonnées et mêmes limites que la
# retouche (voir moteur/noeuds/marques.py) : marques du détourage, taches de
# la colorisation
DESSINS = {
    "retouche": {"mot": "retouche", "effets": RETOUCHE_EFFETS, "formes": RETOUCHE_FORMES, "cles": RETOUCHE_CLES},
    "marques": {"mot": "marque", "effets": ("garder", "enlever", "gommer"), "formes": ("trait", "zone"),
                "cles": {"effet", "forme", "taille", "points"}},
    "taches": {"mot": "tache", "effets": ("couleur", "gommer"), "formes": ("trait", "zone"),
               "cles": {"effet", "forme", "taille", "points", "couleur"}},
}
TACHES_COULEURS_MAX = 64


def lire_groupes(texte):
    """Groupes de rangs d'un texte comme « 1, 3, 7 ; 2, 4-5 » (vide : aucun groupe)."""
    return [lire_rangs(morceau) for morceau in texte.split(";")] if texte.strip() else []


def lire_rangs(texte):
    """Rangs (à partir de 1) d'un texte comme « 2, 4-6 », dans l'ordre donné
    et sans doublon ; un intervalle décroissant (« 6-4 ») est parcouru à rebours."""
    rangs = []
    for morceau in texte.split(","):
        bornes = [int(b) for b in morceau.split("-")]
        debut, fin = bornes[0], bornes[-1]
        pas = 1 if fin >= debut else -1
        for rang in range(debut, fin + pas, pas):
            if rang not in rangs:
                rangs.append(rang)
    return rangs


@dataclass(frozen=True)
class Port:
    """Entrée ou sortie d'un nœud."""
    nom: str
    type: str
    libelle: str
    multiple: bool = True     # entrée : plusieurs flèches, leurs calques se suivent
    optionnel: bool = False   # entrée : le nœud s'exécute sans flèche branchée
    # Entrée d'images : elles arrivent avec leur transparence, au lieu d'être
    # posées sur du blanc (un détourage qui sert de masque).
    transparence: bool = False
    # Sortie : une partie des calques d'une autre sortie (un calque, une
    # encre), pour lui appliquer un traitement à part ; ses fichiers sont ceux
    # de l'autre sortie.
    detail: bool = False
    # Sortie répétée : une sortie de détail par calque, nommées `nom1`,
    # `nom2`…, autant que d'éléments dans le réglage liste `repetition[0]` ou,
    # s'il est vide, que la valeur du réglage `repetition[1]` ; avec une
    # entrée `repetition[2]` branchée, autant que de couleurs de la palette
    # qu'elle reçoit (voir `moteur.toile.couleurs_recues`).
    repetition: tuple = ()

    def en_json(self):
        donnees = {"nom": self.nom, "type": self.type, "libelle": self.libelle,
                   "multiple": self.multiple, "optionnel": self.optionnel}
        if self.detail:
            donnees["detail"] = True
        if self.repetition:
            donnees["repetition"] = {"liste": self.repetition[0], "nombre": self.repetition[1]}
            if len(self.repetition) > 2:
                donnees["repetition"]["entree"] = self.repetition[2]
        return donnees


@dataclass(frozen=True)
class Reglage:
    """
    Réglage d'un nœud. Types :

    - `reel`, `entier` : nombre borné par `min` / `max` ;
    - `booleen` ;
    - `choix` : index (0, 1…) dans la liste de libellés `choix` ;
    - `option` : une des valeurs de `choix`, liste de couples (valeur, libellé) ;
    - `couleur` : liste [r, g, b] (ou [r, g, b, a] si `alpha`), de 0 à 255 ;
    - `point` : liste [x, y] (en % de l'image pour les filtres G'MIC) ;
    - `texte` : sans guillemets, `$`, accolades ni retour à la ligne ;
    - `commande` : commande G'MIC libre (4000 caractères au plus) ;
    - `palette` : liste de couleurs "#rrggbb" (vide : automatique) ;
    - `stylos` : liste de couleurs `{"hex": "#rrggbb", "stylo": "nom du
      stylo"}` (nom facultatif, `STYLO_MAX` caractères), toutes différentes ;
    - `image` : identifiant d'une image de la bibliothèque ;
    - `objet3d` : identifiant d'un objet 3D (STL, OBJ ; vide : aucun) ;
    - `rangs` : rangs de calques, « 1 », « 2, 4-6 »… (voir `lire_rangs`) ;
    - `groupes` : groupes de rangs séparés par « ; », « 1, 3 ; 2, 4-5 » (vide : aucun) ;
    - `identifiant` : modèle Venice, format, résolution… (vide : celui par défaut) ;
    - `consigne` : texte libre envoyé à Venice (jamais à G'MIC), sur plusieurs lignes ;
    - `styles` : par nom de calque reçu, `{"couleur": "#rrggbb", "epaisseur": mm}`
      (l'un ou l'autre ; vide : ceux par défaut) ;
    - `retouche` : liste d'opérations appliquées dans l'ordre, chacune
      `{"effet": "effacer" | "garder", "forme": "trait" | "zone" | "tout",
      "calque": nom du calque visé ("" : tous), "taille": diamètre (trait),
      "points": [x0, y0, x1, y1…] (trait : 1 point au moins, zone : 3)}`,
      nombres entiers en `RETOUCHE_UNITE` de l'image ;
    - `marques` : comme `retouche`, sans calque ni « tout », l'effet
      « garder », « enlever » ou « gommer » (une marque) ;
    - `taches` : comme `marques`, l'effet « couleur » (avec `"couleur":
      "#rrggbb"`, `TACHES_COULEURS_MAX` couleurs au plus) ou « gommer ».
    """
    cle: str
    libelle: str
    type: str
    defaut: object
    min: float | None = None
    max: float | None = None
    pas: float | None = None
    choix: tuple = ()
    aide: str = ""
    alpha: bool = False
    # entrée qui, branchée, remplace ce réglage (il est alors grisé dans la page)
    remplace_par: str = ""

    def en_json(self):
        donnees = {"cle": self.cle, "libelle": self.libelle, "type": self.type, "defaut": self.defaut}
        for nom in ("min", "max", "pas", "aide", "remplace_par"):
            if getattr(self, nom) not in (None, ""):
                donnees[nom] = getattr(self, nom)
        if self.choix:
            donnees["choix"] = [list(c) if isinstance(c, tuple) else c for c in self.choix]
        if self.alpha:
            donnees["alpha"] = True
        return donnees

    def _erreur(self, message):
        return ValueError(f"{self.libelle} : {message}")

    def _nombre(self, valeur, entier):
        if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or not math.isfinite(valeur):
            raise self._erreur("nombre attendu")
        if entier:
            if float(valeur) != int(valeur):
                raise self._erreur("nombre entier attendu")
            valeur = int(valeur)
        else:
            valeur = float(valeur)
        if self.min is not None and valeur < self.min:
            raise self._erreur(f"au moins {self.min:g}")
        if self.max is not None and valeur > self.max:
            raise self._erreur(f"au plus {self.max:g}")
        return valeur

    def _stylos(self, valeur):
        if not isinstance(valeur, list) or len(valeur) > COULEURS_MAX:
            raise self._erreur(f"liste de {COULEURS_MAX} couleurs au plus attendue")
        couleurs, vues = [], set()
        for element in valeur:
            if not isinstance(element, dict) or set(element) - {"hex", "stylo"}:
                raise self._erreur("couleurs {hex, stylo} attendues")
            hexa = element.get("hex")
            hexa = hexa.lower() if isinstance(hexa, str) else hexa
            if not isinstance(hexa, str) or not MOTIF_HEX.match(hexa):
                raise self._erreur("couleurs au format #rrggbb attendues")
            if hexa in vues:
                raise self._erreur(f"{hexa} est deux fois dans la palette")
            vues.add(hexa)
            stylo = element.get("stylo", "")
            if not isinstance(stylo, str) or MOTIF_STYLO_INTERDIT.search(stylo):
                raise self._erreur("nom de stylo sur une ligne attendu")
            stylo = " ".join(stylo.split())
            if len(stylo) > STYLO_MAX:
                raise self._erreur(f"nom de stylo de {STYLO_MAX} caractères au plus : « {stylo[:20]}… »")
            couleurs.append({"hex": hexa, "stylo": stylo})
        return couleurs

    def _styles(self, valeur):
        if not isinstance(valeur, dict) or len(valeur) > STYLES_MAX:
            raise self._erreur(f"styles de {STYLES_MAX} calques au plus attendus")
        styles = {}
        for nom, style in valeur.items():
            if not isinstance(nom, str) or not MOTIF_NOM_CALQUE.match(nom):
                raise self._erreur(f"nom de calque invalide : {str(nom)[:40]!r}")
            if not isinstance(style, dict) or not set(style) <= {"couleur", "epaisseur"}:
                raise self._erreur(f"{nom} : couleur et largeur attendues")
            propre = {}
            if "couleur" in style:
                couleur = style["couleur"].lower() if isinstance(style["couleur"], str) else None
                if not couleur or not MOTIF_HEX.match(couleur):
                    raise self._erreur(f"{nom} : couleur au format #rrggbb attendue")
                propre["couleur"] = couleur
            if "epaisseur" in style:
                epaisseur = style["epaisseur"]
                if (isinstance(epaisseur, bool) or not isinstance(epaisseur, (int, float))
                        or not EPAISSEUR_STYLE[0] <= epaisseur <= EPAISSEUR_STYLE[1]):
                    raise self._erreur(f"{nom} : largeur de {EPAISSEUR_STYLE[0]:g} à "
                                       f"{EPAISSEUR_STYLE[1]:g} mm attendue")
                propre["epaisseur"] = float(epaisseur)
            if propre:
                styles[nom] = propre
        return styles

    def _dessin(self, valeur):
        """Opérations d'un dessin peint (`retouche`, `marques` ou `taches`)."""
        sorte = DESSINS[self.type]
        mot = sorte["mot"]
        if not isinstance(valeur, list) or len(valeur) > RETOUCHE_OPERATIONS_MAX:
            raise self._erreur(f"liste de {RETOUCHE_OPERATIONS_MAX} {mot}s au plus attendue")
        def entier(v, bas, haut):
            return isinstance(v, int) and not isinstance(v, bool) and bas <= v <= haut

        operations, total, couleurs = [], 0, set()
        for k, operation in enumerate(valeur, 1):
            if not isinstance(operation, dict) or not set(operation) <= sorte["cles"]:
                raise self._erreur(f"{mot} {k} : {', '.join(sorted(sorte['cles']))} attendus")
            effet, forme = operation.get("effet"), operation.get("forme")
            if effet not in sorte["effets"] or forme not in sorte["formes"]:
                raise self._erreur(f"{mot} {k} : effet ou forme inconnus")
            propre = {"effet": effet, "forme": forme}
            if "calque" in sorte["cles"]:
                calque = operation.get("calque", "")
                if not isinstance(calque, str) or (calque and not MOTIF_NOM_CALQUE.match(calque)):
                    raise self._erreur(f"{mot} {k} : nom de calque invalide")
                propre["calque"] = calque
            if effet == "couleur":
                couleur = operation.get("couleur")
                if not isinstance(couleur, str) or not MOTIF_HEX.match(couleur):
                    raise self._erreur(f"{mot} {k} : couleur #rrggbb attendue")
                couleurs.add(couleur)
                if len(couleurs) > TACHES_COULEURS_MAX:
                    raise self._erreur(f"{TACHES_COULEURS_MAX} couleurs au plus")
                propre["couleur"] = couleur
            elif "couleur" in operation:
                raise self._erreur(f"{mot} {k} : couleur inattendue")
            if forme != "tout":
                points = operation.get("points")
                minimum = 2 if forme == "trait" else 6
                if (not isinstance(points, list) or len(points) < minimum or len(points) % 2
                        or not all(entier(v, -RETOUCHE_UNITE, 2 * RETOUCHE_UNITE) for v in points)):
                    raise self._erreur(f"{mot} {k} : points attendus, en entiers de {-RETOUCHE_UNITE} "
                                       f"à {2 * RETOUCHE_UNITE}")
                total += len(points) // 2
                if total > RETOUCHE_POINTS_MAX:
                    raise self._erreur(f"{mot}s trop détaillées : {RETOUCHE_POINTS_MAX} points au plus en tout")
                propre["points"] = list(points)
            if forme == "trait":
                if not entier(operation.get("taille"), 1, RETOUCHE_UNITE):
                    raise self._erreur(f"{mot} {k} : taille de 1 à {RETOUCHE_UNITE} attendue")
                propre["taille"] = operation["taille"]
            operations.append(propre)
        return operations

    def valider(self, valeur):
        """Valeur contrôlée et normalisée, ou `ValueError` au libellé clair."""
        if self.type in ("reel", "entier"):
            return self._nombre(valeur, self.type == "entier")
        if self.type == "booleen":
            if not isinstance(valeur, bool):
                raise self._erreur("vrai ou faux attendu")
            return valeur
        if self.type == "choix":
            if isinstance(valeur, bool) or not isinstance(valeur, int) or not 0 <= valeur < len(self.choix):
                raise self._erreur("choix inconnu")
            return valeur
        if self.type == "option":
            if valeur not in [v for v, _ in self.choix]:
                raise self._erreur("choix inconnu")
            return valeur
        if self.type == "couleur":
            n = 4 if self.alpha else 3
            if (not isinstance(valeur, list) or len(valeur) != n
                    or any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for v in valeur)):
                raise self._erreur(f"{n} entiers de 0 à 255 attendus")
            return list(valeur)
        if self.type == "point":
            if (not isinstance(valeur, list) or len(valeur) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                           for v in valeur)):
                raise self._erreur("deux nombres attendus")
            return [float(v) for v in valeur]
        if self.type == "texte":
            if not isinstance(valeur, str) or len(valeur) > 500 or MOTIF_TEXTE_INTERDIT.search(valeur):
                raise self._erreur("texte sans guillemets, $, accolades, barre oblique inverse "
                                   "ni retour à la ligne (500 caractères au plus)")
            return valeur
        if self.type == "commande":  # commande G'MIC libre : tout est permis
            if not isinstance(valeur, str) or len(valeur) > 4000 or "\x00" in valeur:
                raise self._erreur("commande de 4000 caractères au plus attendue")
            return valeur
        if self.type == "palette":
            if not isinstance(valeur, list) or len(valeur) > COULEURS_MAX:
                raise self._erreur(f"liste de {COULEURS_MAX} couleurs au plus attendue")
            valeur = [v.lower() if isinstance(v, str) else v for v in valeur]
            if not all(isinstance(v, str) and MOTIF_HEX.match(v) for v in valeur):
                raise self._erreur("couleurs au format #rrggbb attendues")
            return valeur
        if self.type == "stylos":
            return self._stylos(valeur)
        if self.type == "image":
            if not isinstance(valeur, str) or (valeur and not MOTIF_ID_IMAGE.match(valeur)):
                raise self._erreur("identifiant d'image de la bibliothèque attendu")
            return valeur
        if self.type == "objet3d":
            if not isinstance(valeur, str) or (valeur and not MOTIF_ID_IMAGE.match(valeur)):
                raise self._erreur("identifiant d'objet 3D attendu")
            return valeur
        if self.type == "identifiant":
            if not isinstance(valeur, str) or not MOTIF_IDENTIFIANT.match(valeur):
                raise self._erreur("identifiant attendu (lettres, chiffres, . _ : / + -)")
            return valeur
        if self.type == "consigne":
            if (not isinstance(valeur, str) or len(valeur) > CONSIGNE_MAX
                    or re.search(r"[\x00-\x08\x0b-\x1f]", valeur)):
                raise self._erreur(f"texte de {CONSIGNE_MAX} caractères au plus attendu")
            return valeur
        if self.type == "groupes":
            if not isinstance(valeur, str) or len(valeur) > 500:
                raise self._erreur("groupes de rangs attendus : « 1, 3, 7 ; 2, 4-5 »")
            if not valeur.strip():
                return ""
            morceaux = valeur.split(";")
            if (not all(MOTIF_RANGS.match(m) for m in morceaux)
                    or not all(1 <= int(n) <= RANG_MAX for n in re.findall(r"\d+", valeur))):
                raise self._erreur(f"groupes de rangs attendus, de 1 à {RANG_MAX} : « 1, 3, 7 ; 2, 4-5 »")
            vus = set()
            for groupe in lire_groupes(valeur):
                if vus & set(groupe):
                    raise self._erreur(f"le rang {min(vus & set(groupe))} est dans deux groupes")
                vus |= set(groupe)
            return " ; ".join(", ".join(r.strip().replace(" ", "") for r in m.split(",")) for m in morceaux)
        if self.type == "styles":
            return self._styles(valeur)
        if self.type in DESSINS:
            return self._dessin(valeur)
        if self.type == "rangs":
            if (not isinstance(valeur, str) or len(valeur) > 200 or not MOTIF_RANGS.match(valeur)
                    or not all(1 <= int(n) <= RANG_MAX for n in re.findall(r"\d+", valeur))):
                raise self._erreur(f"rangs attendus, de 1 à {RANG_MAX} : « 1 », « 2, 4-6 »…")
            return ", ".join(m.strip().replace(" ", "") for m in valeur.split(","))
        raise self._erreur(f"type de réglage inconnu : {self.type}")


class TypeNoeud:
    """Type de nœud. Les sous-classes définissent les attributs et `executer`."""
    id = ""
    titre = ""
    categorie = ""
    description = ""
    entrees = ()
    sorties = ()
    reglages = ()
    # À monter à chaque changement qui modifie les résultats : les résultats
    # déjà calculés par ce type deviennent périmés (voir moteur/versions.json).
    version = 1
    # Appel payant (Venice) : exécuté dans le serveur, après confirmation du
    # coût, jamais relancé de lui-même (voir moteur.execution)
    payant = False
    # Cœurs que le nœud sait occuper, pour l'ordonnanceur du serveur :
    # None (un seul), "calques" (un processus par calque reçu) ou "openmp"
    # (G'MIC : un processus par calque, et chaque filtre sur plusieurs cœurs)
    parallelisme = None
    # Fonctions d'img_process dont dépendent les résultats : leur code entre
    # dans la vérification des versions (tests/test_moteur.py).
    fonctions = ()

    def reglage(self, cle):
        return next((r for r in self.reglages if r.cle == cle), None)

    def sorties_du_noeud(self, reglages, recus=None):
        """Sorties d'un nœud de ce type selon ses réglages (validés) : chaque
        sortie répétée devient `nom1`, `nom2`… (voir `Port.repetition`).
        `recus` : {entrée: nombre de couleurs de la palette branchée}."""
        ports = []
        for p in self.sorties:
            if not p.repetition:
                ports.append(p)
                continue
            liste, nombre, *entree = p.repetition
            if entree and entree[0] in (recus or {}):
                n = recus[entree[0]]
            else:
                n = len(reglages.get(liste) or []) or int(reglages.get(nombre) or 0)
            ports += [Port(f"{p.nom}{k}", p.type, f"{p.libelle} {k}", detail=True) for k in range(1, n + 1)]
        return ports

    def fichiers_donnees(self, reglages, env):
        """Fichiers du dossier des données (hors résultats) que lit un nœud de
        ce type : envoyés avec lui quand il est calculé sur une autre machine
        (l'image d'un nœud Image…)."""
        return []

    def nombre_de_couleurs(self, reglages):
        """Nombre de couleurs de la palette que produit un nœud de ce type
        (None s'il n'en produit pas) : il fixe les sorties répétées des nœuds
        qui la reçoivent."""
        return None

    def reglages_par_defaut(self):
        return {r.cle: r.defaut for r in self.reglages}

    def valider_reglages(self, reglages, strict=True):
        """Réglages complétés par les valeurs par défaut. Une clé inconnue est
        refusée (`strict`) ou ignorée ; retourne (réglages, avertissements)."""
        reglages = dict(reglages or {})
        avertissements = []
        inconnues = sorted(set(reglages) - {r.cle for r in self.reglages})
        if inconnues:
            if strict:
                raise ValueError(f"{self.titre} : réglages inconnus : {', '.join(inconnues)}")
            avertissements.append(f"réglages ignorés (plus utilisés par ce nœud) : {', '.join(inconnues)}")
        valides = {}
        for r in self.reglages:
            valides[r.cle] = r.valider(reglages[r.cle]) if r.cle in reglages else r.defaut
        return valides, avertissements

    def empreinte_extra(self, reglages, env):
        """Ce qui détermine le résultat en plus du type, de sa version, des
        réglages et des entrées : versions des bibliothèques, commande exacte…"""
        return {}

    def executer(self, ctx):
        raise NotImplementedError

    def en_json(self):
        return {"id": self.id, "titre": self.titre, "categorie": self.categorie,
                "description": self.description, "payant": self.payant,
                "entrees": [p.en_json() for p in self.entrees],
                "sorties": [p.en_json() for p in self.sorties],
                "reglages": [r.en_json() for r in self.reglages]}


def nom_sur(nom):
    """Nom de calque utilisable comme nom de fichier : lettres, chiffres, _ et -."""
    nom = re.sub(r"[^A-Za-z0-9_-]+", "_", str(nom)).strip("_")[:80]
    return nom or "calque"


class Contexte:
    """Ce qu'un nœud reçoit pour s'exécuter : ses réglages, les calques de
    ses entrées (avec leur chemin), son dossier de sortie, et de quoi
    déclarer ses calques produits."""

    def __init__(self, noeud, type_noeud, reglages, entrees, dossier, env=None, journal=print, recus=None):
        self.noeud = noeud
        self.type = type_noeud
        self.reglages = reglages
        self.entrees = entrees
        self.dossier = Path(dossier)
        self.env = env
        self._journal = journal
        self.sorties = {p.nom: [] for p in type_noeud.sorties_du_noeud(reglages, recus)}
        self.infos = {}
        self.avertissements = []
        self.confirmation = None  # nœud payant : {"reglages": empreinte, "plafond": dollars}

    def journal(self, message):
        self._journal(message)

    def avertir(self, message):
        self.avertissements.append(message)
        self._journal(f"⚠️  {message}")

    def chemin(self, fichier):
        return str(self.dossier / fichier)

    def ajouter(self, port, fichier, nom, meta=None):
        """Déclare un calque produit sur la sortie `port` ; le fichier doit
        déjà être dans le dossier du nœud."""
        if port not in self.sorties:
            raise ValueError(f"sortie inconnue : {port}")
        if not (self.dossier / fichier).is_file():
            raise FileNotFoundError(f"{self.type.titre} : fichier non produit : {fichier}")
        if not MOTIF_NOM_CALQUE.match(nom):
            raise ValueError(f"nom de calque invalide : {nom!r}")
        if any(c["nom"] == nom for c in self.sorties[port]):
            raise ValueError(f"nom de calque en double : {nom}")
        calque = {"fichier": fichier, "nom": nom, "meta": dict(meta or {})}
        self.sorties[port].append(calque)
        return calque


_REGISTRE = {}
_charge = False


def enregistrer(type_noeud):
    if type_noeud.id in _REGISTRE:
        raise ValueError(f"type de nœud déjà enregistré : {type_noeud.id}")
    _REGISTRE[type_noeud.id] = type_noeud
    return type_noeud


def types():
    """Tous les types de nœuds, chargés à la première demande."""
    global _charge
    if not _charge:
        _charge = True
        import moteur.noeuds  # noqa: F401  (enregistre les types)
    return _REGISTRE


def type_noeud(ident):
    try:
        return types()[ident]
    except KeyError:
        raise ValueError(f"type de nœud inconnu : {ident}") from None
