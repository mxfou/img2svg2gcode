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

    # Flèches : chaque entrée reçoit des sorties de type compatible ; les
    # sorties d'un nœud peuvent dépendre de la palette qu'il reçoit
    vue = {i: {**n, "entrees": noeuds[i].get("entrees") or {}} for i, n in propre["noeuds"].items()}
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
                sortie = next((p for p in sorties_du_noeud(vue, lien["noeud"]) if p.nom == lien.get("port")), None)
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
# Une toile par image ; branches et modèles
# ---------------------------------------------------------------------------
# Une toile appartient à une image de la bibliothèque (même identifiant) : son
# nœud `image` est l'image de départ. On y ajoute des branches, chacune tirée
# d'un modèle : les modèles intégrés (modeles/<nom>.json) et ceux enregistrés
# depuis une sélection de nœuds. Une branche est un document JSON :
#
#     {"noeuds": {...}, "notes": {...},
#      "entree": [{"noeud": "cmjn", "port": "image"}, ...]}
#
# `entree` liste les entrées de ses nœuds à brancher sur le point d'attache
# (l'image, ou un autre nœud) : toutes du même type de données.

NOEUD_IMAGE = "image"
NOEUD_OBJET = "objet"
# Sources d'une toile : type de son nœud de départ → (identifiant de ce nœud,
# réglage qui désigne la source). Une toile d'image part de son nœud Image,
# celle d'un objet 3D de son nœud Objet 3D.
SOURCES = {"image": (NOEUD_IMAGE, "image"), "objet3d": (NOEUD_OBJET, "objet")}
TAILLE_NOEUD = (210, 170)          # taille indicative d'un nœud Image (plan.js)
HAUTEUR_TITRE, HAUTEUR_PORT = 50, 28  # les autres : une ligne par entrée ou sortie
MARGES_CADRE = (30, 60, 30, 30)    # gauche, haut, droite, bas (editeur.js, ajouterCadre)
ECART_BRANCHES = 80
DECALAGE_BRANCHE = 260             # d'un nœud au suivant dans les modèles


def toile_d_image(image, nom=""):
    """Toile neuve d'une image : son seul nœud Image."""
    toile = nouvelle_toile(nom)
    toile["noeuds"][NOEUD_IMAGE] = {"type": "image", "position": [0, 0], "reglages": {"image": image},
                                    "entrees": {}}
    return valider(toile)[0]


def toile_d_objet(objet, nom=""):
    """Toile neuve d'un objet 3D : son seul nœud Objet 3D."""
    toile = nouvelle_toile(nom)
    toile["noeuds"][NOEUD_OBJET] = {"type": "objet3d", "position": [0, 0], "reglages": {"objet": objet},
                                    "entrees": {}}
    return valider(toile)[0]


def est_noeud_de_depart(toile, ident, source):
    """Le nœud `ident` est-il un nœud de départ (Image…) de la source `source`
    (celle de la toile) ?"""
    noeud = toile["noeuds"].get(ident)
    if not noeud or not source or noeud["type"] not in SOURCES:
        return False
    return noeud["reglages"].get(SOURCES[noeud["type"]][1]) == source


def noeud_de_depart(toile):
    """Identifiant du nœud de départ de la toile (son nœud Image…), sinon
    celui d'une toile d'image."""
    return next((ident for type_noeud, (ident, _) in SOURCES.items()
                 if (toile["noeuds"].get(ident) or {}).get("type") == type_noeud), NOEUD_IMAGE)


def source_de_la_toile(toile):
    """(type du nœud de départ, source) de la toile : son nœud de départ, sinon
    le premier nœud Image qui a une image ; (None, None) sans source."""
    depart = toile["noeuds"].get(noeud_de_depart(toile))
    noeuds = ([depart] if depart and depart["type"] in SOURCES else []) + list(toile["noeuds"].values())
    for noeud in noeuds:
        if noeud["type"] in SOURCES and noeud["reglages"].get(SOURCES[noeud["type"]][1]):
            return noeud["type"], noeud["reglages"][SOURCES[noeud["type"]][1]]
    return None, None


def _identifiant_libre(base, pris):
    """Comme `nouvelIdentifiant` de la page : `base`, sinon `base_2`, `base_3`…"""
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", base.removeprefix("gmic:"))[:32] or "noeud"
    ident, k = base, 2
    while ident in pris:
        ident, k = f"{base}_{k}", k + 1
    return ident


def _titre_libre(titre, pris):
    titre = titre.strip() or "Branche"
    propre, k = titre, 2
    while propre.casefold() in {p.casefold() for p in pris}:
        propre, k = f"{titre} {k}", k + 1
    return propre


def couleurs_recues(noeuds, noeud):
    """{entrée: nombre de couleurs} des palettes branchées sur les entrées qui
    fixent le nombre des sorties répétées d'un nœud (la Séparation en couleurs
    a une sortie par couleur de la palette reçue). `noeuds` : ceux de la
    toile, réglages validés."""
    recus = {}
    for p in registre.type_noeud(noeud["type"]).sorties:
        if len(p.repetition) < 3:
            continue
        liens = (noeud.get("entrees") or {}).get(p.repetition[2])
        if not isinstance(liens, list) or not liens or not isinstance(liens[0], dict):
            continue
        source = noeuds.get(liens[0].get("noeud"))
        if source is not None:
            n = registre.type_noeud(source["type"]).nombre_de_couleurs(source.get("reglages") or {})
            if n is not None:
                recus[p.repetition[2]] = n
    return recus


def sorties_du_noeud(noeuds, ident):
    """Sorties du nœud `ident` de la toile (voir `TypeNoeud.sorties_du_noeud`)."""
    noeud = noeuds[ident]
    return registre.type_noeud(noeud["type"]).sorties_du_noeud(noeud.get("reglages") or {},
                                                               couleurs_recues(noeuds, noeud))


def taille_noeud(noeud):
    """(largeur, hauteur) approchée d'un nœud tel que la page le dessine."""
    if noeud["type"] in SOURCES:
        return TAILLE_NOEUD
    try:
        type_noeud = registre.type_noeud(noeud["type"])
        lignes = max(len(type_noeud.entrees), len(type_noeud.sorties_du_noeud(noeud.get("reglages") or {})), 1)
    except (ValueError, KeyError):
        lignes = 3
    return TAILLE_NOEUD[0], HAUTEUR_TITRE + HAUTEUR_PORT * lignes


def _boites(toile, noeuds=None):
    """Rectangles [x0, y0, x1, y1] des nœuds (taille approchée), notes et cadres."""
    boites = []
    for ident, noeud in toile["noeuds"].items():
        if noeuds is None or ident in noeuds:
            x, y = noeud["position"]
            largeur, hauteur = taille_noeud(noeud)
            boites.append([x, y, x + largeur, y + hauteur])
    if noeuds is None:
        for champ in ("notes", "cadres"):
            for element in toile.get(champ, {}).values():
                x, y = element["position"]
                boites.append([x, y, x + element["taille"][0], y + element["taille"][1]])
    return boites


def _englobant(boites):
    if not boites:
        return None
    return [min(b[0] for b in boites), min(b[1] for b in boites), max(b[2] for b in boites), max(b[3] for b in boites)]


def cadre_du_noeud(toile, ident):
    """Titre du plus petit cadre qui contient le centre du nœud `ident` (la
    branche où il se trouve), ou ""."""
    x, y = toile["noeuds"][ident]["position"]
    x, y = x + TAILLE_NOEUD[0] / 2, y + HAUTEUR_TITRE / 2
    dedans = [c for c in toile.get("cadres", {}).values()
              if c["position"][0] <= x <= c["position"][0] + c["taille"][0]
              and c["position"][1] <= y <= c["position"][1] + c["taille"][1]]
    return min(dedans, key=lambda c: c["taille"][0] * c["taille"][1])["titre"].strip() if dedans else ""


def branche_du_gcode(toile, ident):
    """Ce qui distingue les fichiers du nœud G-code `ident` de ceux des autres
    nœuds G-code de la toile : le titre de sa branche (cadre), et son
    identifiant si un autre nœud G-code est dans la même (ou comme lui hors
    de tout cadre)."""
    branche = cadre_du_noeud(toile, ident)
    voisins = [i for i, n in toile["noeuds"].items()
               if i != ident and n["type"] == toile["noeuds"][ident]["type"]
               and cadre_du_noeud(toile, i).casefold() == branche.casefold()]
    return f"{branche}_{ident}" if voisins and branche else (ident if voisins else branche)


def valider_branche(branche):
    """Branche contrôlée (nœuds valides, flèches internes, entrées d'un même
    type) et type de données de son entrée (None si elle n'en a pas)."""
    if not isinstance(branche, dict):
        raise ValueError("branche invalide")
    temporaire = valider({"format": FORMAT, "noeuds": branche.get("noeuds") or {},
                          "notes": branche.get("notes") or {}}, strict=False)[0]
    if not temporaire["noeuds"]:
        raise ValueError("branche sans nœud")
    entree, types = [], set()
    for e in branche.get("entree") or []:
        if not isinstance(e, dict) or e.get("noeud") not in temporaire["noeuds"]:
            raise ValueError("entrée de branche sur un nœud inconnu")
        noeud = temporaire["noeuds"][e["noeud"]]
        port = next((p for p in registre.type_noeud(noeud["type"]).entrees if p.nom == e.get("port")), None)
        if port is None:
            raise ValueError(f"entrée de branche inconnue : {e['noeud']}.{e.get('port')}")
        propre = {"noeud": e["noeud"], "port": port.nom}
        if propre not in entree:
            entree.append(propre)
            types.add(port.type)
    if len(types) > 1:
        raise ValueError("les entrées d'une branche doivent recevoir le même type de données")
    propre = {"noeuds": temporaire["noeuds"], "notes": temporaire["notes"], "entree": entree}
    return propre, (types.pop() if types else None)


def ajouter_branche(toile, branche, point=None, titre="", reglages=None, cadre=True, strict=True):
    """
    Ajoute `branche` à `toile` (copie) : ses entrées branchées sur la première
    sortie compatible du nœud `point` (par défaut, le nœud de départ de la
    toile), ses nœuds placés sous le contenu
    existant et entourés d'un cadre `titre` (rendu unique). `reglages`
    ({nœud du modèle: {clé: valeur}}) remplace des réglages du modèle.

    Retourne (toile, {nœud du modèle: nœud de la toile}, cadre ou None).
    """
    toile = copy.deepcopy(toile)
    branche, type_entree = valider_branche(branche)
    point = point or noeud_de_depart(toile)
    lien = None
    if type_entree is not None:
        if point not in toile["noeuds"]:
            raise ValueError("choisis le nœud sur lequel brancher la branche")
        sortie = next((p for p in sorties_du_noeud(toile["noeuds"], point) if p.type == type_entree), None)
        if sortie is None:
            raise ValueError(f"ce modèle reçoit des {registre.TYPES_DONNEES[type_entree]} : sélectionne un nœud "
                             "qui en produit (ou aucun nœud pour le brancher sur le nœud de départ)")
        lien = {"noeud": point, "port": sortie.nom}

    pris, correspondance = set(toile["noeuds"]), {}
    for ident in branche["noeuds"]:
        correspondance[ident] = _identifiant_libre(ident, pris)
        pris.add(correspondance[ident])
    for ident, valeurs in (reglages or {}).items():
        if ident not in branche["noeuds"]:
            raise ValueError(f"nœud inconnu dans le modèle : {ident}")
        branche["noeuds"][ident]["reglages"].update(valeurs)

    # Placement : à droite du point d'attache, sous tout ce qui n'est pas lui
    boite = _englobant(_boites(branche))
    if lien:
        x_depart, y_point = toile["noeuds"][point]["position"]
        x_depart += DECALAGE_BRANCHE
    else:
        x_depart, y_point = 0, 0
    autres = {**toile, "noeuds": {i: n for i, n in toile["noeuds"].items() if i != point}}
    occupe = _englobant(_boites(autres))
    y_depart = y_point if occupe is None else max(y_point, occupe[3] + ECART_BRANCHES + MARGES_CADRE[1])
    dx, dy = x_depart - boite[0], y_depart - boite[1]

    for ident, noeud in branche["noeuds"].items():
        neuf = copy.deepcopy(noeud)
        neuf["position"] = [noeud["position"][0] + dx, noeud["position"][1] + dy]
        neuf["entrees"] = {port: [{**l, "noeud": correspondance[l["noeud"]]} for l in liens]
                           for port, liens in noeud["entrees"].items()}
        toile["noeuds"][correspondance[ident]] = neuf
    for e in branche["entree"]:
        liens = toile["noeuds"][correspondance[e["noeud"]]]["entrees"].setdefault(e["port"], [])
        if lien not in liens:
            liens.insert(0, dict(lien))
    for note in branche["notes"].values():
        ident = _identifiant_libre("note", toile["notes"])
        toile["notes"][ident] = {**copy.deepcopy(note), "position": [note["position"][0] + dx, note["position"][1] + dy]}

    ident_cadre = None
    if cadre:
        x0, y0, x1, y1 = _englobant(_boites(toile, set(correspondance.values())))
        gauche, haut, droite, bas = MARGES_CADRE
        ident_cadre = _identifiant_libre("cadre", toile["cadres"])
        toile["cadres"][ident_cadre] = {
            "position": [x0 - gauche, y0 - haut], "taille": [x1 - x0 + gauche + droite, y1 - y0 + haut + bas],
            "titre": _titre_libre(titre, [c["titre"] for c in toile["cadres"].values()])}
    return valider(toile, strict=strict)[0], correspondance, ident_cadre


def branche_depuis_selection(toile, noeuds, notes=(), source=None):
    """
    Branche faite des nœuds `noeuds` de `toile` (et des notes `notes`), avec
    leurs réglages et les flèches entre eux. Les nœuds de départ de la source
    `source` (l'image de la toile…) n'en font pas partie : les flèches qui en
    partent, comme toutes celles venues de l'extérieur, deviennent l'entrée
    de la branche, et doivent donc toutes venir d'une même sortie.
    """
    toile = valider(toile, strict=False)[0]
    choisis = [i for i in dict.fromkeys(noeuds) if i in toile["noeuds"]
               and not est_noeud_de_depart(toile, i, source)]
    if not choisis:
        raise ValueError("sélectionne au moins un nœud (autre que le nœud de départ de la toile)")
    garde, sources, entree, propres = set(choisis), set(), [], {}
    for ident in choisis:
        noeud = copy.deepcopy(toile["noeuds"][ident])
        for port, liens in list(noeud["entrees"].items()):
            internes = [l for l in liens if l["noeud"] in garde]
            for l in liens:
                if l["noeud"] not in garde:
                    sources.add((l["noeud"], l["port"]))
                    entree.append({"noeud": ident, "port": port})
            if internes:
                noeud["entrees"][port] = internes
            else:
                del noeud["entrees"][port]
        propres[ident] = noeud
    if len(sources) > 1:
        noms = ", ".join(f"{n} ({p})" for n, p in sorted(sources))
        raise ValueError(f"les nœuds choisis reçoivent des données de plusieurs sorties extérieures ({noms}) : "
                         "une branche n'a qu'une entrée, ajoute ces nœuds à la sélection")
    notes_gardees = {i: toile["notes"][i] for i in notes if i in toile["notes"]}
    return valider_branche({"noeuds": propres, "notes": notes_gardees, "entree": entree})[0]


def branche_depuis_ancien_modele(toile):
    """Modèle enregistré avant les branches (une toile entière) : son premier
    nœud Image devient l'entrée de la branche."""
    toile = valider(toile, strict=False)[0]
    image = next((i for i, n in toile["noeuds"].items() if n["type"] == "image"), None)
    return branche_depuis_selection(toile, [i for i in toile["noeuds"] if i != image], toile["notes"])


def modeles():
    """[{nom, titre, description, entree}] des modèles intégrés ; `entree` :
    le type de données qu'ils reçoivent (None s'ils n'en reçoivent pas)."""
    liste = []
    for chemin in sorted(DOSSIER_MODELES.glob("*.json")):
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
        liste.append({"nom": chemin.stem, "titre": donnees.get("titre", chemin.stem),
                      "description": donnees.get("description", ""),
                      "entree": valider_branche({k: donnees.get(k) for k in ("noeuds", "notes", "entree")})[1]})
    return liste


def branche_integree(nom):
    """(titre, branche) du modèle intégré `nom`."""
    if not MOTIF_ID.match(nom) or not (DOSSIER_MODELES / f"{nom}.json").is_file():
        raise ValueError(f"modèle inconnu : {nom}")
    modele = json.loads((DOSSIER_MODELES / f"{nom}.json").read_text(encoding="utf-8"))
    return modele.get("titre", nom), {k: modele.get(k) for k in ("noeuds", "notes", "entree")}


def instancier_modele(nom, image="", nom_toile="", reglages=None):
    """
    Nouvelle toile de l'image `image` (identifiant dans la bibliothèque) avec
    une branche du modèle intégré `nom`. `reglages` ({nœud: {clé: valeur}})
    remplace des réglages du modèle ; les nœuds gardent les identifiants du
    modèle (et le nœud Image s'appelle `image`).
    """
    titre, branche = branche_integree(nom)
    toile = nouvelle_toile(nom_toile)
    toile["noeuds"][NOEUD_IMAGE] = {"type": "image", "position": [0, 0], "reglages": {"image": image}}
    reglages = dict(reglages or {})
    toile["noeuds"][NOEUD_IMAGE]["reglages"].update(reglages.pop(NOEUD_IMAGE, {}))
    toile = valider(toile)[0]
    return ajouter_branche(toile, branche, NOEUD_IMAGE, titre, reglages)[0]
