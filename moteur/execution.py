"""Empreintes, états des nœuds, plan et exécution d'une toile.

L'*empreinte* d'un nœud résume tout ce qui détermine son résultat : son type
et la version de ce type, ses réglages, les empreintes des sorties branchées
sur ses entrées (dans l'ordre) et ce que le type y ajoute (versions des
bibliothèques, commande G'MIC exacte, contenu de l'image source…). Un nœud
est *à jour* si un résultat existe pour son empreinte actuelle.

Exécuter un nœud recalcule d'abord ceux dont il dépend et qui ne sont pas à
jour ; tout exécuter fait de même pour les nœuds terminaux.
"""

import hashlib
import json
import os
import time
from importlib import metadata

from moteur import registre
from moteur import toile as mt
from moteur.resultats import Resultats


class Environnement:
    """Ce que les nœuds peuvent consulter : la bibliothèque d'images."""

    def __init__(self, bibliotheque):
        self.bibliotheque = bibliotheque


def hacher(donnees):
    texte = json.dumps(donnees, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()[:24]


_VERSIONS = {}


def versions(*paquets):
    """Versions installées des paquets donnés (pour les empreintes)."""
    for paquet in paquets:
        if paquet not in _VERSIONS:
            try:
                _VERSIONS[paquet] = metadata.version(paquet)
            except metadata.PackageNotFoundError:
                _VERSIONS[paquet] = None
    return {p: _VERSIONS[p] for p in paquets}


def _maintenant():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def empreintes(toile, env):
    """{nœud: {"empreinte": str ou None, "erreur": message si incalculable}}."""
    calcul = {}
    for ident in mt.ordre_topologique(toile):
        noeud = toile["noeuds"][ident]
        type_noeud = registre.type_noeud(noeud["type"])
        manquantes = [p.libelle for p in type_noeud.entrees
                      if not p.optionnel and not noeud["entrees"].get(p.nom)]
        if manquantes:
            calcul[ident] = {"empreinte": None, "erreur": f"entrée non branchée : {', '.join(manquantes)}"}
            continue
        entrees, erreur = {}, None
        for port, liens in noeud["entrees"].items():
            entrees[port] = []
            for lien in liens:
                source = calcul[lien["noeud"]]
                if source["empreinte"] is None:
                    erreur = f"dépend du nœud {lien['noeud']}, qui ne peut pas s'exécuter"
                    break
                entrees[port].append(f"{source['empreinte']}:{lien['port']}")
        if erreur is None:
            try:
                extra = type_noeud.empreinte_extra(noeud["reglages"], env)
            except ValueError as e:
                erreur = str(e)
        if erreur:
            calcul[ident] = {"empreinte": None, "erreur": erreur}
            continue
        calcul[ident] = {"empreinte": hacher({"type": type_noeud.id, "version": type_noeud.version,
                                              "reglages": noeud["reglages"], "entrees": entrees,
                                              "extra": extra})}
    return calcul


def etats(toile, dossier_toile, env):
    """
    État de chaque nœud : `a_jour` (résultat de l'empreinte actuelle),
    `perime` (seulement des résultats d'anciens réglages ou d'anciennes
    entrées), `jamais` (aucun résultat) ou `incomplet` (ne peut pas
    s'exécuter, voir `erreur`). `resultat` est le résultat à jour, ou à
    défaut le plus récent.
    """
    resultats = Resultats(dossier_toile)
    calcul = empreintes(toile, env)
    etat = {}
    for ident, em in calcul.items():
        courant = resultats.lire(ident, em["empreinte"]) if em["empreinte"] else None
        dernier = courant or resultats.dernier(ident)
        if em["empreinte"] is None:
            code = "incomplet"
        elif courant:
            code = "a_jour"
        else:
            code = "perime" if dernier else "jamais"
        etat[ident] = {"etat": code, "empreinte": em["empreinte"], "erreur": em.get("erreur"),
                       "resultat": dernier}
    return etat


def planifier(toile, dossier_toile, env, cible=None, forcer=False):
    """
    Nœuds à exécuter, dans l'ordre, pour mettre à jour `cible` (ou tous les
    nœuds terminaux si `cible` est None). `forcer` recalcule `cible` même à
    jour. Retourne {"noeuds": [...], "empreintes": {nœud: empreinte},
    "ignores": [(nœud, raison)]}. `ValueError` si `cible` ne peut pas
    s'exécuter.
    """
    calcul = empreintes(toile, env)
    resultats = Resultats(dossier_toile)
    if cible is not None and cible not in toile["noeuds"]:
        raise ValueError(f"nœud inconnu : {cible}")
    cibles = [cible] if cible else mt.terminaux(toile)
    ignores = []
    necessaires = set()
    for c in cibles:
        if calcul[c]["empreinte"] is None:
            if cible:
                raise ValueError(f"le nœud {c} ne peut pas s'exécuter : {calcul[c]['erreur']}")
            ignores.append((c, calcul[c]["erreur"]))
            continue
        necessaires |= {c} | mt.ancetres(toile, c)
    a_executer = [i for i in mt.ordre_topologique(toile) if i in necessaires
                  and (resultats.lire(i, calcul[i]["empreinte"]) is None or (forcer and i == cible))]
    return {"noeuds": a_executer, "ignores": ignores,
            "empreintes": {i: em["empreinte"] for i, em in calcul.items()}}


def executer_noeud(toile, dossier_toile, env, ident, empreintes_plan, journal=print):
    """Exécute un nœud dont les entrées sont déjà calculées ; retourne son
    sortie.json. Les fichiers partiels sont effacés en cas d'erreur."""
    resultats = Resultats(dossier_toile)
    noeud = toile["noeuds"][ident]
    type_noeud = registre.type_noeud(noeud["type"])
    empreinte = empreintes_plan[ident]
    entrees = {}
    for port, liens in noeud["entrees"].items():
        calques, noms = [], set()
        for lien in liens:
            source = resultats.lire(lien["noeud"], empreintes_plan[lien["noeud"]])
            if source is None:
                raise RuntimeError(f"résultat du nœud {lien['noeud']} introuvable")
            for calque in source["sorties"].get(lien["port"], []):
                calque = {**calque, "chemin": os.path.join(source["dossier"], calque["fichier"]),
                          "source": lien["noeud"]}
                nom, k = calque["nom"], 2
                while calque["nom"] in noms:  # deux flèches apportent le même nom
                    calque["nom"] = f"{nom}_{k}"
                    k += 1
                noms.add(calque["nom"])
                calques.append(calque)
        entrees[port] = calques
    for port in type_noeud.entrees:
        entrees.setdefault(port.nom, [])

    temporaire = resultats.preparer(ident)
    ctx = registre.Contexte(ident, type_noeud, noeud["reglages"], entrees, temporaire, env, journal)
    debut, chrono = _maintenant(), time.monotonic()
    # Le nœud travaille dans son dossier : un filtre G'MIC qui écrit un
    # fichier de son propre chef (export RGB-565…) ne salit rien d'autre.
    repertoire = os.getcwd()
    os.chdir(temporaire)
    try:
        type_noeud.executer(ctx)
    except BaseException:
        resultats.abandonner(temporaire)
        raise
    finally:
        os.chdir(repertoire)
    sortie = {"format": 1, "noeud": ident, "type": type_noeud.id, "version": type_noeud.version,
              "empreinte": empreinte, "debut": debut, "fin": _maintenant(),
              "duree": round(time.monotonic() - chrono, 2),
              "sorties": ctx.sorties, "infos": ctx.infos, "avertissements": ctx.avertissements}
    return resultats.enregistrer(ident, temporaire, empreinte, sortie)


def executer(toile, dossier_toile, env, cible=None, forcer=False, journal=print):
    """Exécute dans ce processus, l'un après l'autre, les nœuds nécessaires
    (voir `planifier`) ; retourne le plan exécuté."""
    Resultats(dossier_toile).nettoyer(set(toile["noeuds"]))
    plan = planifier(toile, dossier_toile, env, cible, forcer)
    for ident, raison in plan["ignores"]:
        journal(f"⚠️  nœud {ident} ignoré : {raison}")
    total = len(plan["noeuds"])
    if not total:
        journal("tout est à jour")
    for k, ident in enumerate(plan["noeuds"], 1):
        type_noeud = registre.type_noeud(toile["noeuds"][ident]["type"])
        journal(f"[{k}/{total}] {type_noeud.titre} ({ident})")
        sortie = executer_noeud(toile, dossier_toile, env, ident, plan["empreintes"], journal)
        journal(f"   terminé en {sortie['duree']:g} s")
    return plan
