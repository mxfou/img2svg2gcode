"""Fusion des toiles : une toile par image.

Avant, une image pouvait avoir plusieurs toiles. Chaque toile est rattachée à
son image de départ (celle de son premier nœud Image) ; les toiles d'une même
image deviennent une seule toile, d'identifiant celui de l'image :

- chacune y est une branche, entourée d'un cadre (son nom, ou « branche du
  JJ/MM HH:MM »), placée sous la précédente ; la plus ancienne garde ses
  identifiants et ses positions, les nœuds des suivantes reçoivent un
  suffixe s'il le faut ;
- leurs nœuds Image de l'image de départ deviennent le nœud `image` (ceux
  qui ont d'autres réglages, comme la réduction, restent à part) ;
- les résultats sont repris par liens physiques (les empreintes ne
  dépendent pas des identifiants des nœuds) : rien n'est recalculé, et les
  appels Venice payés restent ;
- les fichiers de l'ancien pipeline (`ancien/`) sont réunis.

Une toile seule pour son image est reprise de la même façon (sans cadre) ;
si elle porte un nom à elle, l'image prend ce nom. Une toile sans image est
laissée de côté (dans `toiles-avant-fusion/`).

Tout est préparé dans `<données>/.fusion/`, puis vérifié : chaque nœud doit
garder son état (à jour, périmé…) et son résultat. En cas d'écart, rien
n'est changé. Sinon, les anciens dossiers vont dans
`<données>/toiles-avant-fusion/` (rien n'est effacé) et les nouveaux les
remplacent. À blanc, le dossier de préparation est effacé.
"""

import copy
import datetime
import json
import os
import shutil
from pathlib import Path

from moteur import execution
from moteur import toile as mt

DOSSIER_PREPARATION = ".fusion"
DOSSIER_ANCIENNES = "toiles-avant-fusion"


def image_de_depart(toile):
    """(nœud, image) du premier nœud Image qui a une image, ou (None, None)."""
    for ident, noeud in toile["noeuds"].items():
        if noeud["type"] == "image" and noeud["reglages"].get("image"):
            return ident, noeud["reglages"]["image"]
    return None, None


def regrouper(donnees):
    """({image: [(toile, document)] de la plus ancienne à la plus récente},
    [toiles sans image]). Les toiles d'objets 3D ne sont ni regroupées ni
    écartées : elles restent telles quelles."""
    groupes, sans_image = {}, []
    for ident in donnees.lister():
        if donnees.objets3d.fiche(ident) is not None:
            continue
        toile = donnees.lire(ident)
        _, image = image_de_depart(toile)
        if image is None or donnees.bibliotheque.fiche(image) is None:
            sans_image.append(ident)
            continue
        groupes.setdefault(image, []).append((ident, toile))
    for membres in groupes.values():
        # la toile déjà à l'identifiant de l'image d'abord (fusion déjà faite), puis par date
        membres.sort(key=lambda m: (m[0] != image_de_depart(m[1])[1], m[1].get("cree") or m[0], m[0]))
    return groupes, sans_image


def _titre_branche(ident, toile, nom_image):
    nom = toile["nom"].strip()
    if nom and nom != nom_image:
        return nom
    try:
        date = datetime.datetime.strptime(toile.get("cree") or ident[:15], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        date = datetime.datetime.strptime(ident[:15], "%Y%m%d-%H%M%S")
    return f"branche du {date:%d/%m %H:%M}"


def fusionner_toiles(image, membres, nom_image):
    """Toile fusionnée des `membres` ([(identifiant, toile)]) de l'image
    `image`, et {identifiant d'une ancienne toile: {nœud: nouveau nœud}}."""
    premiere = membres[0][1]
    neuve = mt.nouvelle_toile(nom_image)
    if premiere.get("cree"):
        neuve["cree"] = premiere["cree"]
    noeud_depart, _ = image_de_depart(premiere)
    neuve["noeuds"][mt.NOEUD_IMAGE] = copy.deepcopy(premiere["noeuds"][noeud_depart])
    reglages_depart = neuve["noeuds"][mt.NOEUD_IMAGE]["reglages"]
    correspondances = {}
    plusieurs = len(membres) > 1

    for k, (ident, toile) in enumerate(membres):
        # nœuds Image de l'image de départ, mêmes réglages : le nœud `image`
        communs = {i for i, n in toile["noeuds"].items()
                   if n["type"] == "image" and n["reglages"] == reglages_depart}
        correspondance = {i: mt.NOEUD_IMAGE for i in communs}
        pris = set(neuve["noeuds"])
        for i in toile["noeuds"]:
            if i not in communs:
                correspondance[i] = mt._identifiant_libre(i, pris)
                pris.add(correspondance[i])
        propres = [i for i in toile["noeuds"] if i not in communs]

        # placement : la première reste où elle est, les suivantes en dessous
        dy = 0
        if k:
            contenu = mt._englobant(mt._boites({"noeuds": {i: toile["noeuds"][i] for i in propres},
                                                "notes": toile["notes"], "cadres": toile["cadres"]}))
            occupe = mt._englobant(mt._boites(neuve))
            if contenu and occupe:
                dy = occupe[3] + mt.ECART_BRANCHES + mt.MARGES_CADRE[1] - contenu[1]
        for i in propres:
            noeud = copy.deepcopy(toile["noeuds"][i])
            noeud["position"] = [noeud["position"][0], noeud["position"][1] + dy]
            noeud["entrees"] = {port: [{**lien, "noeud": correspondance[lien["noeud"]]} for lien in liens]
                                for port, liens in noeud["entrees"].items()}
            neuve["noeuds"][correspondance[i]] = noeud
        for champ, prefixe in (("notes", "note"), ("cadres", "cadre")):
            for element in toile[champ].values():
                neuve[champ][mt._identifiant_libre(prefixe, neuve[champ])] = {
                    **copy.deepcopy(element), "position": [element["position"][0], element["position"][1] + dy]}
        if plusieurs and propres:
            x0, y0, x1, y1 = mt._englobant(mt._boites(neuve, {correspondance[i] for i in propres}))
            gauche, haut, droite, bas = mt.MARGES_CADRE
            neuve["cadres"][mt._identifiant_libre("cadre", neuve["cadres"])] = {
                "position": [x0 - gauche, y0 - haut], "taille": [x1 - x0 + gauche + droite, y1 - y0 + haut + bas],
                "titre": mt._titre_libre(_titre_branche(ident, toile, nom_image),
                                         [c["titre"] for c in neuve["cadres"].values()])}
        correspondances[ident] = correspondance
    return mt.valider(neuve, strict=False)[0], correspondances


def _lier(source, cible):
    """Copie l'arborescence `source` dans `cible` par liens physiques (les
    fichiers déjà présents sont gardés)."""
    for dossier, _, fichiers in os.walk(source):
        relatif = Path(dossier).relative_to(source)
        if any(p.startswith(".") for p in relatif.parts):  # résultats en cours, miniatures
            continue
        (cible / relatif).mkdir(parents=True, exist_ok=True)
        for f in fichiers:
            if not (cible / relatif / f).exists():
                os.link(Path(dossier) / f, cible / relatif / f)


def _etats(toile, dossier, env):
    return {i: (e["etat"], e["empreinte"], (e["resultat"] or {}).get("empreinte"), e["garde"])
            for i, e in execution.etats(toile, dossier, env).items()}


# un nœud jamais exécuté (ou périmé) peut devenir à jour : son nœud fusionné
# a le résultat d'une autre toile (même calcul)
MIEUX = {("jamais", "a_jour"), ("perime", "a_jour"), ("jamais", "perime")}


def _ecart(avant, apres):
    """Ce qui empêche la fusion pour un nœud : même calcul (empreinte), et ni
    perte d'un résultat à jour, ni changement d'un résultat payé gardé."""
    etat, empreinte, resultat, garde = avant
    if empreinte != apres[1]:
        return "calcul différent"
    if garde and (not apres[3] or resultat != apres[2]):
        return "résultat payé changé"
    if etat != apres[0] and (etat, apres[0]) not in MIEUX:
        return f"{etat} → {apres[0]}"
    return None


def fusionner(donnees, a_blanc=False, journal=print):
    """Fusionne les toiles de `donnees` (une par image) ; retourne le rapport
    {"groupes": [...], "sans_image": [...], "ecarts": [...], "fait": bool}."""
    groupes, sans_image = regrouper(donnees)
    preparation = donnees.racine / DOSSIER_PREPARATION
    shutil.rmtree(preparation, ignore_errors=True)
    preparation.mkdir()
    rapport = {"groupes": [], "sans_image": sans_image, "ecarts": [], "fait": False}
    try:
        for image, membres in sorted(groupes.items()):
            if len(membres) == 1 and membres[0][0] == image:
                continue  # déjà la toile de son image
            fiche = donnees.bibliotheque.fiche(image)
            nom_image = fiche.get("nom") or ""
            renommer = ""
            if len(membres) == 1 and membres[0][1]["nom"].strip() not in ("", nom_image):
                renommer = nom_image = membres[0][1]["nom"].strip()
            neuve, correspondances = fusionner_toiles(image, membres, nom_image)
            dossier = preparation / image
            dossier.mkdir()
            liens = 0
            for ident, _ in membres:
                ancien = donnees.dossier_toile(ident)
                for vieux, nouveau in correspondances[ident].items():
                    if (ancien / "resultats" / vieux).is_dir():
                        _lier(ancien / "resultats" / vieux, dossier / "resultats" / nouveau)
                        liens += 1
                if (ancien / "ancien").is_dir():
                    for f in sorted((ancien / "ancien").iterdir()):
                        nom = f.name if not (dossier / "ancien" / f.name).exists() else f"{ident}_{f.name}"
                        (dossier / "ancien").mkdir(exist_ok=True)
                        os.link(f, dossier / "ancien" / nom)
            neuve["revision"] = 1
            (dossier / "toile.json").write_text(json.dumps(neuve, ensure_ascii=False, indent=1), encoding="utf-8")

            # chaque nœud garde son état et son résultat
            apres = _etats(neuve, dossier, donnees.env)
            for ident, toile in membres:
                avant = _etats(toile, donnees.dossier_toile(ident), donnees.env)
                for vieux, nouveau in correspondances[ident].items():
                    if raison := _ecart(avant[vieux], apres[nouveau]):
                        rapport["ecarts"].append(f"{image} : {ident}/{vieux} → {nouveau} : {raison}")
            rapport["groupes"].append({
                "image": image, "nom": nom_image, "renommer": renommer, "noeuds": len(neuve["noeuds"]),
                "branches": [c["titre"] for c in neuve["cadres"].values()],
                "toiles": [(ident, t["nom"], len(t["noeuds"])) for ident, t in membres], "resultats": liens})
            journal(f"{image}  {nom_image[:40]:40} ← {len(membres)} toile(s), {len(neuve['noeuds'])} nœuds"
                    + (f", branches : {', '.join(rapport['groupes'][-1]['branches'])}" if len(membres) > 1 else "")
                    + (f", image renommée « {renommer} »" if renommer else ""))
        for ident in sans_image:
            journal(f"{ident}  toile sans image : mise de côté")
        for ecart in rapport["ecarts"]:
            journal(f"⚠️  {ecart}")
        if a_blanc or rapport["ecarts"]:
            if rapport["ecarts"]:
                journal("⚠️  des nœuds changeraient d'état : rien n'est changé")
            return rapport

        a_remplacer = {image: membres for image, membres in groupes.items()
                       if not (len(membres) == 1 and membres[0][0] == image)}
        for image, membres in a_remplacer.items():
            if donnees.existe(image) and image not in {ident for ident, _ in membres}:
                raise RuntimeError(f"une autre toile occupe déjà l'identifiant de l'image {image}")
        anciennes = donnees.racine / DOSSIER_ANCIENNES
        anciennes.mkdir(exist_ok=True)
        for image, membres in a_remplacer.items():
            for ident, _ in membres:
                os.replace(donnees.dossier_toile(ident), anciennes / ident)
            os.replace(preparation / image, donnees.dossier_toile(image))
            groupe = next(g for g in rapport["groupes"] if g["image"] == image)
            if groupe["renommer"]:
                donnees.bibliotheque.renommer(image, groupe["renommer"])
        for ident in sans_image:
            os.replace(donnees.dossier_toile(ident), anciennes / ident)
        rapport["fait"] = True
        journal(f"fait : {len(rapport['groupes'])} toile(s) d'image ; anciens dossiers dans {anciennes}")
        return rapport
    finally:
        shutil.rmtree(preparation, ignore_errors=True)
