"""Nœuds G'MIC : un type de nœud par filtre de la bibliothèque standard.

Le catalogue des filtres (`catalogue_gmic.json`, à côté de ce module) est
produit par la commande `parse_gui` de la bibliothèque standard elle-même,
qui décrit chaque filtre et ses paramètres comme le greffon G'MIC de GIMP.
Il est versionné avec le code et régénéré quand `gmic_stdlib.gmic` change :

    uv run cli.py catalogue-gmic

Chaque filtre s'applique à chaque calque séparément (en parallèle), sauf les
filtres prévus pour plusieurs calques à la fois, qui reçoivent toute la liste.
"""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import img_process as ip
from moteur.noeuds.outils import executer_gmic, q, versions_gmic
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer

FICHIER_CATALOGUE = Path(__file__).with_name("catalogue_gmic.json")
# Modes d'entrée du greffon G'MIC qui donnent plusieurs calques au filtre
# (* : tous, + : actif et dessous, - : actif et dessus, v / i : visibles / invisibles)
MODES_MULTI_CALQUES = set("*+-vViI")
CATEGORIES_EXCLUES = {"About"}


def _slug(nom):
    texte = re.sub(r"<[^>]+>", "", nom).lower()
    texte = re.sub(r"[^a-z0-9]+", "_", texte).strip("_")
    return texte or "parametre"


def _formater(valeur):
    """Nombre pour une commande G'MIC : entier sans décimale, réel exact."""
    if isinstance(valeur, bool):
        return "1" if valeur else "0"
    if isinstance(valeur, int):
        return str(valeur)
    return repr(float(valeur))


class FiltreGmic(TypeNoeud):
    """Type de nœud d'un filtre du catalogue G'MIC."""
    categorie = "G'MIC"
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)

    def __init__(self, filtre):
        self.commande_gmic = filtre["commande"]
        self.id = f"gmic:{filtre['commande']}"
        self.titre = filtre["nom"]
        self.categorie = f"G'MIC · {filtre['categorie']}"
        self.description = filtre.get("description", "")
        self.multi_calques = bool(set(filtre.get("mode_entree") or "") & MODES_MULTI_CALQUES)
        self._arguments = []  # (clé du réglage ou None, valeur fixe, type)
        reglages, cles = [], set()
        for p in filtre["parametres"]:
            fixe = p["type"] in ("value", "button", "file", "folder") or not p.get("visible", True)
            if fixe:
                self._arguments.append((None, self._valeur_fixe(p), p["type"]))
                continue
            cle = _slug(p["nom"])
            base, k = cle, 2
            while cle in cles or cle == "graine":
                cle, k = f"{base}_{k}", k + 1
            cles.add(cle)
            reglages.append(self._reglage(cle, p))
            self._arguments.append((cle, None, p["type"]))
        reglages.append(Reglage("graine", "graine (filtres aléatoires)", "entier", 0, 0, 999999, 1))
        self.reglages = tuple(reglages)

    @staticmethod
    def _valeur_fixe(p):
        if p["type"] == "value":
            return p.get("valeur", "0")
        if p["type"] == "button":
            return "0"
        if p["type"] in ("file", "folder", "text"):
            return f'"{p.get("defaut", "")}"'
        if p["type"] == "point":
            return ",".join(_formater(v) for v in p["defaut"])
        if p["type"] == "color":
            return ",".join(str(v) for v in p["defaut"])
        if p["type"] == "bool":
            return "1" if p["defaut"] else "0"
        return _formater(p["defaut"])

    @staticmethod
    def _reglage(cle, p):
        libelle = re.sub(r"<[^>]+>", "", p["nom"])
        t = p["type"]
        if t in ("float", "int"):
            return Reglage(cle, libelle, "reel" if t == "float" else "entier", p["defaut"], p["min"], p["max"],
                           None if t == "float" else 1)
        if t == "bool":
            return Reglage(cle, libelle, "booleen", bool(p["defaut"]))
        if t == "choice":
            return Reglage(cle, libelle, "choix", p["defaut"], choix=tuple(p["choix"]))
        if t == "color":
            return Reglage(cle, libelle, "couleur", list(p["defaut"]), alpha=len(p["defaut"]) == 4)
        if t == "point":
            return Reglage(cle, libelle, "point", list(p["defaut"]))
        if t == "text":
            return Reglage(cle, libelle, "texte", p["defaut"])
        raise ValueError(f"type de paramètre non pris en charge : {t}")

    def commande(self, reglages):
        """Commande G'MIC du filtre avec ses arguments (sans lecture ni écriture)."""
        arguments = []
        for cle, fixe, t in self._arguments:
            if cle is None:
                arguments.append(fixe)
                continue
            valeur = reglages[cle]
            if t in ("color", "point"):
                arguments.append(",".join(_formater(v) for v in valeur))
            elif t == "text":
                arguments.append(f'"{valeur}"')
            else:
                arguments.append(_formater(valeur))
        return f"{self.commande_gmic} {','.join(arguments)}" if arguments else self.commande_gmic

    def empreinte_extra(self, reglages, env):
        return {"commande": self.commande(reglages), "multi_calques": self.multi_calques, **versions_gmic()}

    def executer(self, ctx):
        calques = ctx.entrees["images"]
        commande = self.commande(ctx.reglages)
        graine = ctx.reglages["graine"]
        # Chaque tâche écrit dans son propre sous-dossier : un filtre peut
        # produire plusieurs images (fichiers _000000, _000001…) ou aucune.
        if self.multi_calques:
            groupes = [("liste", calques)]
        else:
            groupes = [(c["nom"], [c]) for c in calques]
        taches = []
        for k, (nom, membres) in enumerate(groupes):
            sous_dossier = ctx.dossier / f".t{k}"
            sous_dossier.mkdir()
            lecture = " ".join(f"input {q(c['chemin'])}" for c in membres)
            taches.append((f"{lecture} srand {ip.graine_calque(graine, nom)} {commande} "
                           f"output {q(sous_dossier / 'sortie.png')}", f"{self.titre} : {nom}"))
        executer_gmic(taches, self.titre)
        for k, (nom, membres) in enumerate(groupes):
            sous_dossier = ctx.dossier / f".t{k}"
            fichiers = sorted(sous_dossier.iterdir())
            if not fichiers:
                ctx.avertir(f"{nom} : le filtre n'a produit aucune image")
            elif len(fichiers) == len(membres):
                # une image par calque reçu : chacune garde son calque d'origine
                for calque, fichier in zip(membres, fichiers):
                    os.replace(fichier, ctx.chemin(f"{calque['nom']}.png"))
                    ctx.ajouter("images", f"{calque['nom']}.png", calque["nom"], calque["meta"])
            else:
                meta = membres[0]["meta"] if len(membres) == 1 else {}
                for j, fichier in enumerate(fichiers, 1):
                    nom_sortie = f"{nom}_{j}"
                    os.replace(fichier, ctx.chemin(f"{nom_sortie}.png"))
                    ctx.ajouter("images", f"{nom_sortie}.png", nom_sortie, meta)
            shutil.rmtree(sous_dossier, ignore_errors=True)


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
def charger_catalogue():
    """Enregistre un type de nœud par filtre du catalogue ; retourne le nombre."""
    if not FICHIER_CATALOGUE.is_file():
        return 0
    catalogue = json.loads(FICHIER_CATALOGUE.read_text(encoding="utf-8"))
    for filtre in catalogue["filtres"]:
        enregistrer(FiltreGmic(filtre))
    return len(catalogue["filtres"])


def _texte_brut(html):
    texte = re.sub(r"<[^>]+>", "", html or "")
    texte = re.sub(r"\s+", " ", texte).strip()
    return re.sub(r"^Description\s*:\s*", "", texte)


def _parametre(p):
    """Paramètre du catalogue G'MIC simplifié ; ValueError s'il n'est pas pris en charge."""
    t = p["type"]
    propre = {"type": t, "nom": p.get("name", ""), "pos": int(p["pos"])}
    if p.get("visibility") == "0":
        propre["visible"] = False
    if t in ("float", "int"):  # float() refuse les bornes données par une expression
        convertir = float if t == "float" else (lambda v: int(float(v)))
        propre.update(defaut=convertir(p["default"]), min=convertir(p["min"]), max=convertir(p["max"]))
    elif t == "bool":
        propre["defaut"] = p.get("default", "0") not in ("0", "", "false")
    elif t == "choice":
        choix = [c for _, c in sorted(p["choices"].items(), key=lambda kv: int(kv[0]))]
        propre.update(defaut=int(p.get("default") or 0), choix=choix)
    elif t == "color":
        propre["defaut"] = [int(float(v)) for v in p["default"].split(",")]
    elif t == "point":
        propre["defaut"] = [float(v) for v in p["position"].split(",")[:2]]
    elif t in ("text", "file", "folder"):
        defaut = p.get("default", "")
        if re.search(r'["$\\{}\x00-\x1f]', defaut):
            raise ValueError("texte par défaut non pris en charge")
        propre["defaut"] = defaut
    elif t == "value":
        propre["valeur"] = p["value"]
    elif t != "button":
        raise ValueError(f"type {t}")
    return propre


def generer_catalogue():
    """Analyse la bibliothèque standard avec `parse_gui json` (~40 s) et écrit
    le catalogue. Les filtres impossibles à décrire sont listés dans `exclus`."""
    import gmic
    import numpy as np

    stdlib = Path(ip._GMIC_STDLIB_PATH)
    g = gmic.Gmic()
    images = gmic.ImageList()
    g.run(f'it {q(stdlib)} parse_gui json,"*"', images, gmic.StringList())
    analyse = json.loads(bytes(np.rint(images[0].to_numpy().flatten()).astype("uint8")).decode("utf-8"))
    # Le mode d'entrée (plusieurs calques ?) n'est pas dans le JSON : on le lit
    # dans les lignes « #@gui Nom : commande, aperçu : mode ».
    modes = {}
    for ligne in stdlib.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^#@gui [^:]+:\s*([a-z_0-9]+)\s*,[^:]*:\s*([*+\-.vViIx])\s*$", ligne)
        if m:
            modes[m.group(1)] = m.group(2)
    filtres, exclus = [], {}
    for categorie in analyse["categories"]:
        if categorie["name"] in CATEGORIES_EXCLUES:
            continue
        for f in categorie["filters"]:
            commande = f.get("command", "")
            if not re.match(r"^[a-z_][a-z_0-9]*$", commande) or commande == "_none_":
                continue
            notes = [p.get("text", "") for p in f.get("parameters", []) if p["type"] == "note"]
            try:
                parametres = [_parametre(p) for p in f.get("parameters", []) if "pos" in p]
            except (ValueError, KeyError) as e:
                exclus[commande] = f"paramètre non pris en charge ({e})"
                continue
            # « pos » numérote les arguments : une couleur en occupe 3 ou 4, un point 2
            attendu = 1
            for parametre in parametres:
                if parametre["pos"] != attendu:
                    break
                if parametre["type"] == "color":
                    attendu += len(parametre["defaut"])
                else:
                    attendu += 2 if parametre["type"] == "point" else 1
            else:
                attendu = None
            if attendu is not None:
                exclus[commande] = "arguments mal numérotés"
                continue
            filtres.append({"commande": commande, "nom": f["name"], "categorie": categorie["name"],
                            "mode_entree": modes.get(commande), "description": _texte_brut(notes[0])[:400]
                            if notes else "", "parametres": parametres})
    # Un filtre peut apparaître dans plusieurs catégories : on garde la première
    vus, uniques = set(), []
    for filtre in filtres:
        if filtre["commande"] not in vus:
            vus.add(filtre["commande"])
            uniques.append(filtre)
    catalogue = {"stdlib_sha256": hashlib.sha256(stdlib.read_bytes()).hexdigest(),
                 "gmic": analyse.get("gmic_version"), "filtres": uniques, "exclus": exclus}
    FICHIER_CATALOGUE.write_text(json.dumps(catalogue, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    return catalogue


charger_catalogue()
