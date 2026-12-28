"""Empreintes, états des nœuds, plan et exécution d'une toile.

L'*empreinte* d'un nœud résume tout ce qui détermine son résultat : son type
et la version de ce type, ses réglages, les empreintes des sorties branchées
sur ses entrées (dans l'ordre) et ce que le type y ajoute (versions des
bibliothèques, commande G'MIC exacte, contenu de l'image source…). Un nœud
est *à jour* si un résultat existe pour son empreinte actuelle.

Exécuter un nœud recalcule d'abord ceux dont il dépend et qui ne sont pas à
jour ; tout exécuter fait de même pour les nœuds terminaux. Les nœuds payants
(Venice) font exception : voir `empreintes` et `planifier`.

Une image transparente (un détourage de Venice…) arrive posée sur du blanc,
le papier, dans les nœuds de calcul : sous la transparence, l'image garde
souvent ses couleurs d'origine, que G'MIC, la séparation et AutoTrace
verraient sinon. Les nœuds Venice la reçoivent telle quelle, comme les
entrées qui s'en servent de masque (`Port.transparence`).
"""

import hashlib
import json
import os
import shutil
import time
from importlib import metadata

from PIL import Image

from moteur import registre
from moteur import toile as mt
from moteur.resultats import Resultats


class Environnement:
    """Ce que les nœuds peuvent consulter : la bibliothèque d'images, les
    objets 3D, et l'accès à Venice (nœuds payants, dans le serveur seulement)."""

    def __init__(self, bibliotheque, venice=None, objets3d=None):
        self.bibliotheque = bibliotheque
        self.venice = venice
        self.objets3d = objets3d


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


def empreinte_reglages(noeud):
    """Ce qu'une confirmation d'appel payant engage : type, version et
    réglages du nœud (pas ses entrées, dont le coût dépend : voir le plafond)."""
    type_noeud = registre.type_noeud(noeud["type"])
    return hacher({"type": type_noeud.id, "version": type_noeud.version, "reglages": noeud["reglages"]})[:16]


def empreintes(toile, env, dossier_toile=None):
    """
    {nœud: {"empreinte", "sortie", "lecture", "erreur", "attend", "garde"}} :

    - `empreinte` : identité du calcul du nœud (None s'il ne peut pas être
      calculé, voir `erreur`) ;
    - `sortie` : ce que les nœuds suivants mettent dans leur empreinte ;
    - `lecture` : empreinte du résultat que lisent les nœuds suivants.

    Pour un nœud ordinaire, les trois sont égales. Un nœud payant n'est jamais
    relancé de lui-même : tant qu'il a un résultat, même d'anciens réglages ou
    d'anciennes entrées (`garde`), les nœuds suivants l'utilisent, et sa
    `sortie` est l'empreinte du contenu des images reçues. Sans résultat, sa
    sortie est inconnue : les nœuds suivants l'`attend`ent.
    """
    resultats = Resultats(dossier_toile) if dossier_toile is not None else None
    calcul = {}
    for ident in mt.ordre_topologique(toile):
        noeud = toile["noeuds"][ident]
        type_noeud = registre.type_noeud(noeud["type"])
        manquantes = [p.libelle for p in type_noeud.entrees
                      if not p.optionnel and not noeud["entrees"].get(p.nom)]
        if manquantes:
            calcul[ident] = {"empreinte": None, "sortie": None,
                             "erreur": f"entrée non branchée : {', '.join(manquantes)}"}
            continue
        entrees, erreur, attend = {}, None, set()
        for port, liens in noeud["entrees"].items():
            entrees[port] = []
            for lien in liens:
                source = calcul[lien["noeud"]]
                if source["sortie"] is None:
                    if source["empreinte"] is not None:  # nœud payant jamais exécuté
                        attend.add(lien["noeud"])
                    elif source.get("attend"):
                        attend |= set(source["attend"])
                    else:
                        erreur = f"dépend du nœud {lien['noeud']}, qui ne peut pas s'exécuter"
                    continue
                entrees[port].append(f"{source['sortie']}:{lien['port']}")
        if erreur is None and attend:
            erreur = f"attend le résultat du nœud payant {', '.join(sorted(attend))}"
        if erreur is None:
            try:
                extra = type_noeud.empreinte_extra(noeud["reglages"], env)
            except ValueError as e:
                erreur = str(e)
        if erreur:
            calcul[ident] = {"empreinte": None, "sortie": None, "erreur": erreur, "attend": sorted(attend)}
            continue
        empreinte = hacher({"type": type_noeud.id, "version": type_noeud.version,
                            "reglages": noeud["reglages"], "entrees": entrees, "extra": extra})
        info = {"empreinte": empreinte, "sortie": empreinte, "lecture": empreinte}
        if type_noeud.payant:
            courant = resultats.lire(ident, empreinte) if resultats else None
            dernier = courant or (resultats.dernier(ident) if resultats else None)
            if dernier:
                info.update(sortie=dernier.get("empreinte_sortie") or dernier["empreinte"],
                            lecture=dernier["empreinte"], garde=courant is None)
            else:
                info.update(sortie=None, lecture=None)
        calcul[ident] = info
    return calcul


def etats(toile, dossier_toile, env):
    """
    État de chaque nœud : `a_jour` (résultat de l'empreinte actuelle),
    `perime` (seulement des résultats d'anciens réglages ou d'anciennes
    entrées), `jamais` (aucun résultat) ou `incomplet` (ne peut pas
    s'exécuter, voir `erreur`). `resultat` est le résultat à jour, ou à
    défaut le plus récent. Un nœud payant périmé dont le résultat reste
    utilisé a `garde` ; un nœud qui attend un nœud payant jamais exécuté a
    `attend` (il s'exécutera après lui).
    """
    resultats = Resultats(dossier_toile)
    calcul = empreintes(toile, env, dossier_toile)
    etat = {}
    for ident, em in calcul.items():
        courant = resultats.lire(ident, em["empreinte"]) if em["empreinte"] else None
        dernier = courant or resultats.dernier(ident)
        if courant:
            code = "a_jour"
        elif em["empreinte"] is None and not em.get("attend"):
            code = "incomplet"
        else:
            code = "perime" if dernier else "jamais"
        etat[ident] = {"etat": code, "empreinte": em["empreinte"], "erreur": em.get("erreur"),
                       "resultat": dernier, "garde": bool(em.get("garde")), "attend": em.get("attend") or []}
    return etat


def planifier(toile, dossier_toile, env, cible=None, forcer=False, confirmations=None):
    """
    Nœuds à exécuter, dans l'ordre, pour mettre à jour `cible` (ou tous les
    nœuds terminaux si `cible` est None). `forcer` recalcule `cible` même à
    jour.

    Un nœud payant ne s'exécute que s'il n'a encore aucun résultat, ou s'il
    est la `cible` elle-même (relance demandée), et seulement avec une
    confirmation valable dans `confirmations` ({nœud: {"reglages":
    empreinte_reglages, "plafond": dollars}}) ; sinon il est dans
    `a_confirmer` et rien ne doit être exécuté. Les nœuds qui attendent un
    nœud payant du plan s'exécutent après lui (leur empreinte n'est connue
    qu'alors).

    Retourne {"noeuds", "a_confirmer", "ignores": [(nœud, raison)],
    "empreintes", "lectures"}. `ValueError` si `cible` ne peut pas s'exécuter.
    """
    calcul = empreintes(toile, env, dossier_toile)
    resultats = Resultats(dossier_toile)
    confirmations = confirmations or {}
    if cible is not None and cible not in toile["noeuds"]:
        raise ValueError(f"nœud inconnu : {cible}")
    cibles = [cible] if cible else mt.terminaux(toile)
    ignores = []
    necessaires = set()
    for c in cibles:
        if calcul[c]["empreinte"] is None and not calcul[c].get("attend"):
            if cible:
                raise ValueError(f"le nœud {c} ne peut pas s'exécuter : {calcul[c]['erreur']}")
            ignores.append((c, calcul[c]["erreur"]))
            continue
        necessaires |= {c} | mt.ancetres(toile, c)
    a_executer, a_confirmer = [], []
    for ident in mt.ordre_topologique(toile):
        if ident not in necessaires:
            continue
        noeud, em = toile["noeuds"][ident], calcul[ident]
        if registre.type_noeud(noeud["type"]).payant:
            a_jour = em["empreinte"] is not None and not em.get("garde") and em.get("lecture") is not None
            jamais = em.get("lecture") is None
            if not (jamais or (ident == cible and (forcer or not a_jour))):
                continue  # garde son résultat
            confirmation = confirmations.get(ident) or {}
            if confirmation.get("reglages") == empreinte_reglages(noeud):
                a_executer.append(ident)
            else:
                a_confirmer.append(ident)
        elif em["empreinte"] is None:  # attend un nœud payant du plan
            if all(n in a_executer or n in a_confirmer for n in em.get("attend") or []):
                a_executer.append(ident)
        elif resultats.lire(ident, em["empreinte"]) is None or (forcer and ident == cible):
            a_executer.append(ident)
    return {"noeuds": a_executer, "a_confirmer": a_confirmer, "ignores": ignores,
            "empreintes": {i: em["empreinte"] for i, em in calcul.items()},
            "lectures": {i: em.get("lecture") for i, em in calcul.items()}}


def estimer(toile, dossier_toile, env, ident):
    """(coût maximal en dollars, détail) d'un nœud payant, d'après le nombre
    de calques que ses entrées ont aujourd'hui (1 par flèche dont la source
    n'est pas encore calculée). `ValueError` si ses réglages ne conviennent pas."""
    noeud = toile["noeuds"][ident]
    type_noeud = registre.type_noeud(noeud["type"])
    calcul = empreintes(toile, env, dossier_toile)
    resultats = Resultats(dossier_toile)
    comptes = {}
    for port, liens in noeud["entrees"].items():
        comptes[port] = 0
        for lien in liens:
            lecture = calcul[lien["noeud"]].get("lecture")
            source = resultats.lire(lien["noeud"], lecture) if lecture else None
            comptes[port] += len(source["sorties"].get(lien["port"], [])) if source else 1
    if getattr(env, "venice", None) is None:
        raise ValueError("Venice n'est pas configuré sur ce serveur")
    prep = type_noeud.preparer(noeud["reglages"], comptes, env.venice)
    return prep["cout"], prep["detail"]


def _empreinte_contenu(dossier, sorties):
    """Empreinte du contenu des fichiers produits (sortie d'un nœud payant)."""
    contenu = {}
    for port, calques in sorties.items():
        contenu[port] = []
        for calque in calques:
            with open(os.path.join(dossier, calque["fichier"]), "rb") as f:
                contenu[port].append([calque["nom"], hashlib.sha256(f.read()).hexdigest()])
    return hacher(contenu)


DOSSIER_PAPIER = ".papier"


def _transparente(image):
    return image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
        image.mode == "P" and "transparency" in image.info)


def poser_sur_papier(entrees, type_noeud, dossier):
    """Calques des entrées d'images dont le fichier est transparent : une
    copie posée sur du blanc, écrite dans `dossier/.papier/`, les remplace
    (niveaux de gris gardés). Les autres calques ne changent pas, ni ceux des
    entrées qui veulent la transparence (`Port.transparence`)."""
    a_poser = {port.nom for port in type_noeud.entrees if port.type == "images" and not port.transparence}
    papier = os.path.join(dossier, DOSSIER_PAPIER)
    resultat = {}
    for port, calques in entrees.items():
        if port not in a_poser:
            resultat[port] = calques
            continue
        resultat[port] = []
        for calque in calques:
            try:
                image = Image.open(calque["chemin"])
            except OSError:  # pas une image lisible : le nœud le signalera
                resultat[port].append(calque)
                continue
            with image:
                if _transparente(image):
                    gris = image.mode in ("LA", "La")
                    fond = Image.new("RGBA", image.size, (255, 255, 255, 255))
                    image = Image.alpha_composite(fond, image.convert("RGBA")).convert("L" if gris else "RGB")
                    os.makedirs(papier, exist_ok=True)
                    copie = os.path.join(papier, f"{len(os.listdir(papier))}.png")
                    image.save(copie)
                    calque = {**calque, "chemin": copie}
            resultat[port].append(calque)
    return resultat


def executer_noeud(toile, dossier_toile, env, ident, empreintes_plan, journal=print, lectures=None,
                   confirmation=None):
    """Exécute un nœud dont les entrées sont déjà calculées ; retourne son
    sortie.json. Les fichiers partiels sont effacés en cas d'erreur.
    `lectures` : empreinte du résultat à lire pour chaque source (par défaut
    son empreinte) ; `confirmation` : celle d'un nœud payant."""
    resultats = Resultats(dossier_toile)
    noeud = toile["noeuds"][ident]
    type_noeud = registre.type_noeud(noeud["type"])
    empreinte = empreintes_plan[ident]
    if empreinte is None:
        raise ValueError(f"le nœud {ident} ne peut pas s'exécuter")
    if type_noeud.payant and (confirmation or {}).get("reglages") != empreinte_reglages(noeud):
        raise ValueError(f"{type_noeud.titre} ({ident}) : appel payant non confirmé, "
                         "ou réglages changés depuis la confirmation")
    lectures = lectures or {}
    entrees = {}
    for port, liens in noeud["entrees"].items():
        calques, noms = [], set()
        for lien in liens:
            source = resultats.lire(lien["noeud"], lectures.get(lien["noeud"]) or empreintes_plan[lien["noeud"]])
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
    if not type_noeud.payant:
        try:
            entrees = poser_sur_papier(entrees, type_noeud, temporaire)
        except BaseException:
            resultats.abandonner(temporaire)
            raise
    ctx = registre.Contexte(ident, type_noeud, noeud["reglages"], entrees, temporaire, env, journal,
                            mt.couleurs_recues(toile["noeuds"], noeud))
    ctx.confirmation = confirmation
    debut, chrono = _maintenant(), time.monotonic()
    # Le nœud travaille dans son dossier : un filtre G'MIC qui écrit un
    # fichier de son propre chef (export RGB-565…) ne salit rien d'autre.
    # Pas un nœud payant : il tourne dans le serveur, dont on ne change pas
    # le répertoire courant.
    repertoire = os.getcwd()
    if not type_noeud.payant:
        os.chdir(temporaire)
    try:
        type_noeud.executer(ctx)
    except BaseException:
        resultats.abandonner(temporaire)
        raise
    finally:
        os.chdir(repertoire)
    shutil.rmtree(temporaire / DOSSIER_PAPIER, ignore_errors=True)
    sortie = {"format": 1, "noeud": ident, "type": type_noeud.id, "version": type_noeud.version,
              "empreinte": empreinte, "debut": debut, "fin": _maintenant(),
              "duree": round(time.monotonic() - chrono, 2),
              "sorties": ctx.sorties, "infos": ctx.infos, "avertissements": ctx.avertissements}
    if type_noeud.payant:
        sortie["empreinte_sortie"] = _empreinte_contenu(temporaire, ctx.sorties)
    return resultats.enregistrer(ident, temporaire, empreinte, sortie)


def calques_en_entree(toile, dossier_toile, ident, empreintes_plan, lectures=None):
    """Nombre de calques que le nœud recevra (ses entrées sont calculées)."""
    resultats, lectures, total = Resultats(dossier_toile), lectures or {}, 0
    for liens in (toile["noeuds"][ident].get("entrees") or {}).values():
        for lien in liens:
            source = resultats.lire(lien["noeud"], lectures.get(lien["noeud"]) or empreintes_plan[lien["noeud"]])
            if source is not None:
                total += len(source["sorties"].get(lien["port"], []))
    return total


def preparer_noeud(toile, dossier_toile, env, ident, cible=None, forcer=False):
    """Juste avant d'exécuter un nœud du plan : empreintes recalculées (celles
    qui attendaient un nœud payant sont maintenant connues). Retourne
    (empreintes, lectures, à exécuter ?)."""
    calcul = empreintes(toile, env, dossier_toile)
    em = calcul[ident]
    if em["empreinte"] is None:
        raise ValueError(f"le nœud {ident} ne peut pas s'exécuter : {em['erreur']}")
    a_faire = True
    if not registre.type_noeud(toile["noeuds"][ident]["type"]).payant and not (forcer and ident == cible):
        a_faire = Resultats(dossier_toile).lire(ident, em["empreinte"]) is None
    return ({i: c["empreinte"] for i, c in calcul.items()}, {i: c.get("lecture") for i, c in calcul.items()},
            a_faire)


def executer(toile, dossier_toile, env, cible=None, forcer=False, journal=print, confirmations=None):
    """Exécute dans ce processus, l'un après l'autre, les nœuds nécessaires
    (voir `planifier`) ; retourne le plan exécuté. `ValueError` si des nœuds
    payants attendent une confirmation."""
    Resultats(dossier_toile).nettoyer(set(toile["noeuds"]))
    confirmations = confirmations or {}
    plan = planifier(toile, dossier_toile, env, cible, forcer, confirmations)
    if plan["a_confirmer"]:
        raise ValueError(f"appels payants à confirmer : {', '.join(plan['a_confirmer'])}")
    for ident, raison in plan["ignores"]:
        journal(f"⚠️  nœud {ident} ignoré : {raison}")
    total = len(plan["noeuds"])
    if not total:
        journal("tout est à jour")
    for k, ident in enumerate(plan["noeuds"], 1):
        type_noeud = registre.type_noeud(toile["noeuds"][ident]["type"])
        journal(f"[{k}/{total}] {type_noeud.titre} ({ident})")
        empreintes_noeud, lectures, a_faire = preparer_noeud(toile, dossier_toile, env, ident, cible, forcer)
        if not a_faire:
            journal("   déjà à jour")
            continue
        sortie = executer_noeud(toile, dossier_toile, env, ident, empreintes_noeud, journal, lectures,
                                confirmations.get(ident))
        journal(f"   terminé en {sortie['duree']:g} s")
    return plan
