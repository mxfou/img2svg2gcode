"""Format d'une toile, validation, ordre d'exécution et modèles.

Une toile est un document JSON :

    {
      "format": 1,
      "revision": 3,                  # incrémentée à chaque enregistrement
      "nom": "pont",
      "noeuds": {
        "image": {"type": "image", "position": [0, 0], "reglages": {...}, "entrees": {}},
        "cmjn": {"type": "cmjn", "position": [280, 0], "reglages": {...},
                 "entrees": {"image": [{"noeud": "image", "port": "image"}]}}
      },
      "notes": {"n1": {"position": [x, y], "taille": [l, h], "texte": "…"}},
      "cadres": {"c1": {"position": [x, y], "taille": [l, h], "titre": "…"}}
    }

Les flèches sont décrites du côté du nœud qui les reçoit : `entrees` donne,
pour chaque entrée, la liste ordonnée des sorties branchées dessus. L'ordre
compte (les calques se suivent dans cet ordre) et fait partie de l'empreinte.
"""

import copy
import json
import math
import re
from pathlib import Path

from moteur import registre

FORMAT = 1
MOTIF_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
DOSSIER_MODELES = Path(__file__).resolve().parent.parent / "modeles"
TEXTE_MAX = 5000


def nouvelle_toile(nom=""):
    return {"format": FORMAT, "revision": 0, "nom": nom, "noeuds": {}, "notes": {}, "cadres": {}}


def _nombres(valeur, n, quoi):
    if (not isinstance(valeur, list) or len(valeur) != n
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in valeur)):
        raise ValueError(f"{quoi} : {n} nombres attendus")
    return [float(v) for v in valeur]


def _texte(valeur, quoi, maximum):
    if not isinstance(valeur, str) or len(valeur) > maximum:
        raise ValueError(f"{quoi} : texte de {maximum} caractères au plus attendu")
    return valeur


def _element_libre(ident, element, champ_texte, maximum):
    """Note ou cadre : position, taille, texte (ou titre), couleur facultative."""
    if not MOTIF_ID.match(ident) or not isinstance(element, dict):
        raise ValueError(f"élément invalide : {ident!r}")
    propre = {"position": _nombres(element.get("position"), 2, f"{ident} : position"),
              "taille": _nombres(element.get("taille"), 2, f"{ident} : taille"),
              champ_texte: _texte(element.get(champ_texte, ""), f"{ident} : {champ_texte}", maximum)}
    if element.get("couleur") is not None:
        if not isinstance(element["couleur"], str) or not registre.MOTIF_HEX.match(element["couleur"]):
            raise ValueError(f"{ident} : couleur au format #rrggbb attendue")
        propre["couleur"] = element["couleur"]
    return propre


def valider(toile, strict=True):
    """
    Toile contrôlée et normalisée (réglages complétés par leurs valeurs par
    défaut), et liste d'avertissements. `ValueError` si elle est invalide.

    `strict=False` ignore les réglages inconnus au lieu de les refuser : c'est
    le cas d'une toile enregistrée avant une mise à jour qui a retiré un
    réglage d'un nœud.
    """
    if not isinstance(toile, dict) or toile.get("format") != FORMAT:
        raise ValueError(f"toile au format {FORMAT} attendue")
    revision = toile.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("révision invalide")
    propre = {"format": FORMAT, "revision": revision,
              "nom": _texte(toile.get("nom", ""), "nom de la toile", 120),
              "noeuds": {}, "notes": {}, "cadres": {}}
    if isinstance(toile.get("cree"), str):
        propre["cree"] = toile["cree"][:40]
    avertissements = []
    noeuds = toile.get("noeuds") or {}
    if not isinstance(noeuds, dict):
        raise ValueError("noeuds : dictionnaire attendu")

    for ident, noeud in noeuds.items():
        if not MOTIF_ID.match(ident) or not isinstance(noeud, dict):
            raise ValueError(f"nœud invalide : {ident!r}")
        type_noeud = registre.type_noeud(noeud.get("type"))
        try:
            reglages, avert = type_noeud.valider_reglages(noeud.get("reglages"), strict=strict)
        except ValueError as e:
            raise ValueError(f"nœud {ident} : {e}") from None
        avertissements += [f"nœud {ident} : {a}" for a in avert]
        propre_noeud = {"type": type_noeud.id,
                        "position": _nombres(noeud.get("position", [0, 0]), 2, f"nœud {ident} : position"),
                        "reglages": reglages, "entrees": {}}
        if noeud.get("titre"):
            propre_noeud["titre"] = _texte(noeud["titre"], f"nœud {ident} : titre", 80)
        propre["noeuds"][ident] = propre_noeud

    # Flèches : chaque entrée reçoit des sorties de type compatible
    for ident, noeud in noeuds.items():
        type_noeud = registre.type_noeud(noeud["type"])
        ports = {p.nom: p for p in type_noeud.entrees}
        entrees = noeud.get("entrees") or {}
        if not isinstance(entrees, dict):
            raise ValueError(f"nœud {ident} : entrées invalides")
        for nom_port, liens in entrees.items():
            if nom_port not in ports:
                raise ValueError(f"nœud {ident} : entrée inconnue {nom_port!r}")
            port = ports[nom_port]
            if not isinstance(liens, list):
                raise ValueError(f"nœud {ident} : entrée {nom_port} invalide")
            if len(liens) > 1 and not port.multiple:
                raise ValueError(f"{type_noeud.titre} ({ident}) : l'entrée « {port.libelle} » "
                                 "n'accepte qu'une flèche")
            propres = []
            for lien in liens:
                if not isinstance(lien, dict) or lien.get("noeud") not in propre["noeuds"]:
                    raise ValueError(f"nœud {ident} : flèche depuis un nœud inconnu")
                noeud_source = propre["noeuds"][lien["noeud"]]
                source = registre.type_noeud(noeud_source["type"])
                sortie = next((p for p in source.sorties_du_noeud(noeud_source["reglages"])
                               if p.nom == lien.get("port")), None)
                if sortie is None:
                    # une sortie répétée disparaît quand on réduit le nombre de couleurs
                    message = f"nœud {ident} : sortie inconnue {lien.get('port')!r} du nœud {lien['noeud']}"
                    if strict:
                        raise ValueError(message)
                    avertissements.append(f"{message} : flèche retirée")
                    continue
                if sortie.type != port.type:
                    raise ValueError(
                        f"{type_noeud.titre} ({ident}) : l'entrée « {port.libelle} » attend des "
                        f"{registre.TYPES_DONNEES[port.type]}, pas des {registre.TYPES_DONNEES[sortie.type]}")
                propre_lien = {"noeud": lien["noeud"], "port": sortie.nom}
                if propre_lien in propres:
                    raise ValueError(f"nœud {ident} : flèche en double sur « {port.libelle} »")
                propres.append(propre_lien)
            if propres:
                propre["noeuds"][ident]["entrees"][nom_port] = propres

    ordre_topologique(propre)  # refuse les boucles

    for champ, texte, maximum in (("notes", "texte", TEXTE_MAX), ("cadres", "titre", 120)):
        elements = toile.get(champ) or {}
        if not isinstance(elements, dict):
            raise ValueError(f"{champ} : dictionnaire attendu")
        for ident, element in elements.items():
            propre[champ][ident] = _element_libre(ident, element, texte, maximum)
    return propre, avertissements


def predecesseurs(toile, ident):
    """Nœuds branchés sur les entrées de `ident`, sans doublon, dans l'ordre."""
    vus = []
    for liens in toile["noeuds"][ident].get("entrees", {}).values():
        for lien in liens:
            if lien["noeud"] not in vus:
                vus.append(lien["noeud"])
    return vus


def ordre_topologique(toile):
    """Identifiants des nœuds, chacun après ceux dont il reçoit des calques.
    À égalité, l'ordre du document est gardé. `ValueError` sur une boucle."""
    restants = {i: set(predecesseurs(toile, i)) for i in toile["noeuds"]}
    ordre = []
    while restants:
        prets = [i for i, avant in restants.items() if not avant]
        if not prets:
            raise ValueError(f"boucle entre les nœuds : {', '.join(sorted(restants))}")
        for i in prets:
            ordre.append(i)
            del restants[i]
        for avant in restants.values():
            avant.difference_update(prets)
    return ordre


def ancetres(toile, ident):
    """Tous les nœuds dont `ident` dépend, directement ou non."""
    vus, a_voir = set(), list(predecesseurs(toile, ident))
    while a_voir:
        i = a_voir.pop()
        if i not in vus:
            vus.add(i)
            a_voir += predecesseurs(toile, i)
    return vus


def terminaux(toile):
    """Nœuds dont aucune sortie n'est branchée ailleurs."""
    utilises = {lien["noeud"] for n in toile["noeuds"].values()
                for liens in n.get("entrees", {}).values() for lien in liens}
    return [i for i in toile["noeuds"] if i not in utilises]


# ---------------------------------------------------------------------------
# Modèles : toiles toutes faites (modeles/<nom>.json)
# ---------------------------------------------------------------------------
def modeles():
    """[{nom, titre, description}] des modèles disponibles."""
    liste = []
    for chemin in sorted(DOSSIER_MODELES.glob("*.json")):
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
        liste.append({"nom": chemin.stem, "titre": donnees.get("titre", chemin.stem),
                      "description": donnees.get("description", "")})
    return liste


def modele_depuis_toile(toile):
    """Toile prête à servir de modèle : ses nœuds, flèches, notes et cadres,
    sans nom ni l'image de ses nœuds Image (celle de chaque nouvelle toile)."""
    toile = valider(toile, strict=False)[0]
    modele = {"format": FORMAT, "revision": 0, "nom": "", "noeuds": toile["noeuds"],
              "notes": toile["notes"], "cadres": toile["cadres"]}
    for noeud in modele["noeuds"].values():
        if noeud["type"] == "image":
            noeud["reglages"].pop("image", None)
    return valider(modele, strict=False)[0]


def toile_depuis_modele(modele, image="", nom_toile=""):
    """Nouvelle toile d'après un modèle enregistré (`modele_depuis_toile`) :
    `image` (identifiant dans la bibliothèque) va dans chaque nœud Image."""
    toile = copy.deepcopy(modele)
    toile.update(revision=0, nom=nom_toile)
    toile.pop("cree", None)
    for noeud in toile["noeuds"].values():
        if noeud["type"] == "image" and image:
            noeud["reglages"]["image"] = image
    # un modèle ancien peut avoir des réglages retirés depuis : ils sont ignorés
    return valider(toile, strict=False)[0]


def instancier_modele(nom, image="", nom_toile="", reglages=None):
    """
    Nouvelle toile à partir du modèle `nom`. `image` (identifiant dans la
    bibliothèque) est placé dans chaque nœud Image ; `reglages`
    ({nœud: {clé: valeur}}) remplace des réglages du modèle.
    """
    if not MOTIF_ID.match(nom) or not (DOSSIER_MODELES / f"{nom}.json").is_file():
        raise ValueError(f"modèle inconnu : {nom}")
    modele = json.loads((DOSSIER_MODELES / f"{nom}.json").read_text(encoding="utf-8"))
    toile = nouvelle_toile(nom_toile)
    toile["noeuds"] = copy.deepcopy(modele["noeuds"])
    toile["notes"] = copy.deepcopy(modele.get("notes", {}))
    toile["cadres"] = copy.deepcopy(modele.get("cadres", {}))
    for noeud in toile["noeuds"].values():
        noeud.setdefault("reglages", {})
        noeud.setdefault("entrees", {})
        if noeud["type"] == "image" and image:
            noeud["reglages"]["image"] = image
    for ident, valeurs in (reglages or {}).items():
        if ident not in toile["noeuds"]:
            raise ValueError(f"modèle {nom} : nœud inconnu {ident}")
        toile["noeuds"][ident]["reglages"].update(valeurs)
    return valider(toile)[0]
