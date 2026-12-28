"""Nœuds G'MIC : un type de nœud par filtre de la bibliothèque standard.

Les filtres s'exécutent avec la bibliothèque standard intégrée à gmic-py,
de la même version que son moteur : celle de G'MIC plus les filtres de la
communauté (fichier `update<version>.gmic`). Le catalogue des filtres
(`catalogue_gmic.json`, à côté de ce module) est produit par la commande
`parse_gui` de G'MIC, qui décrit chaque filtre et ses paramètres comme le
greffon G'MIC de GIMP, d'après les lignes `#@gui` de cette bibliothèque.
Le catalogue est versionné avec le code ; après une mise à jour de gmic-py :

    uv run cli.py catalogue-gmic

Chaque filtre s'applique à chaque calque séparément (en parallèle), sauf les
filtres prévus pour plusieurs calques à la fois, qui reçoivent toute la liste :
ceux dont la ligne `#@gui` le dit (mode d'entrée), et ceux qui échouent sur
une image seule mais marchent avec deux ou trois (`calques_min` du
catalogue : dans le greffon de GIMP, c'est l'utilisateur qui leur donne
plusieurs calques).
"""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import img_process as ip
from moteur.noeuds.outils import executer_en_parallele, executer_gmic, q, versions_gmic
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer, nom_sur

FICHIER_CATALOGUE = Path(__file__).with_name("catalogue_gmic.json")
# Modes d'entrée du greffon G'MIC qui donnent plusieurs calques au filtre
# (* : tous, + : actif et dessous, - : actif et dessus, v / i : visibles / invisibles)
MODES_MULTI_CALQUES = set("*+-vViI")
CATEGORIES_EXCLUES = {"About", "Deprecated"}
# Dossiers du menu principal de G'MIC (et sous-dossiers de « Silhouettes ») ;
# les autres catégories sont celles des auteurs de filtres de la communauté
# (menu « Testing » du greffon de GIMP).
CATEGORIES_PRINCIPALES = {
    "Arrays & Tiles", "Artistic", "Black & White", "Colors", "Contours", "Deformations", "Degradations",
    "Details", "Frames", "Frequencies", "Layers", "Lights & Shadows", "Patterns", "Rendering", "Repair",
    "Sequences", "Various", "Misc", "Nature", "Others",
}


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
    version = 2
    categorie = "G'MIC"
    parallelisme = "openmp"
    entrees = (Port("images", "images", "calques"),)
    sorties = (Port("images", "images", "calques"),)

    def __init__(self, filtre):
        self.commande_gmic = filtre["commande"]
        self.id = f"gmic:{filtre['commande']}"
        self.titre = filtre["nom"]
        groupe = "G'MIC" if filtre["categorie"] in CATEGORIES_PRINCIPALES else "G'MIC communauté"
        self.categorie = f"{groupe} · {filtre['categorie']}"
        self.description = filtre.get("description", "")
        self.calques_min = int(filtre.get("calques_min") or 1)
        self.multi_calques = bool(set(filtre.get("mode_entree") or "") & MODES_MULTI_CALQUES) or self.calques_min > 1
        if filtre.get("calques_min"):
            self.description = (f"{self.description} " if self.description else "") + (
                f"Prend au moins {self.calques_min} images, dans l'ordre des flèches de son entrée.")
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


def _variables(calque):
    """Métadonnées d'un calque en variables G'MIC, pour la commande libre."""
    meta = calque["meta"]
    variables = {"calque": calque["nom"]}
    for cle in ("niveau", "reference", "agrandissement", "largeur_source_px", "hauteur_source_px"):
        if isinstance(meta.get(cle), (int, float)) and not isinstance(meta.get(cle), bool):
            variables[cle] = meta[cle]
    encre = meta.get("encre") or {}
    if re.match(r"^[A-Za-z0-9_-]+$", encre.get("nom", "")):
        variables["encre"] = encre["nom"]
        variables["encre_hex"] = encre.get("hex", "#000000").lstrip("#")
    return " ".join(f"{cle}={valeur}" for cle, valeur in variables.items())


def _commande_sur_liste(args):
    """Worker : commande G'MIC sur toute la liste, chaque image nommée d'après
    son calque. Écrit les images obtenues (0000.png…) et retourne leurs noms."""
    import gmic
    calques, commande, graine, dossier = args
    g = gmic.Gmic()
    images, noms = gmic.ImageList(), gmic.StringList()
    for chemin, nom in calques:
        g.run(f"input {q(chemin)} name[-1] {nom}", images, noms)
    g.run(f"srand {graine} {commande}", images, noms)
    sortis = list(noms)
    for k in range(len(sortis)):
        g.run(f"output[{k}] {q(os.path.join(dossier, f'{k:04d}.png'))}", images, noms)
    return sortis


class CommandeLibre(TypeNoeud):
    id = "gmic_libre"
    parallelisme = "openmp"
    version = 2
    titre = "Commande G'MIC libre"
    categorie = "G'MIC"
    description = ("N'importe quelle commande G'MIC, appliquée à toute la liste des calques (chaque image "
                   "porte le nom de son calque), ou à chaque calque séparément avec ses métadonnées en "
                   "variables ($niveau, $encre, $calque…). Attention : une commande G'MIC peut lire et "
                   "écrire des fichiers et lancer des programmes sur le serveur.")
    entrees = (Port("images", "images", "calques", optionnel=True),)
    sorties = (Port("images", "images", "calques"),)
    reglages = (
        Reglage("commande", "commande G'MIC", "commande", "blur 2"),
        Reglage("chaque_calque", "appliquer à chaque calque séparément", "booleen", False),
        Reglage("graine", "graine (commandes aléatoires)", "entier", 0, 0, 999999, 1),
    )
    fonctions = (_variables, _commande_sur_liste)

    def empreinte_extra(self, reglages, env):
        return versions_gmic()

    def executer(self, ctx):
        r = ctx.reglages
        calques = ctx.entrees["images"]
        if r["chaque_calque"]:
            taches = []
            for k, calque in enumerate(calques):
                sous_dossier = ctx.dossier / f".t{k}"
                sous_dossier.mkdir()
                taches.append((f"input {q(calque['chemin'])} {_variables(calque)} "
                               f"srand {ip.graine_calque(r['graine'], calque['nom'])} {r['commande']} "
                               f"output {q(sous_dossier / 'sortie.png')}", f"commande : {calque['nom']}"))
            executer_gmic(taches, self.titre)
            for k, calque in enumerate(calques):
                sous_dossier = ctx.dossier / f".t{k}"
                fichiers = sorted(sous_dossier.iterdir())
                for j, fichier in enumerate(fichiers, 1):
                    nom = calque["nom"] if len(fichiers) == 1 else f"{calque['nom']}_{j}"
                    os.replace(fichier, ctx.chemin(f"{nom}.png"))
                    ctx.ajouter("images", f"{nom}.png", nom, calque["meta"])
                if not fichiers:
                    ctx.avertir(f"{calque['nom']} : la commande n'a produit aucune image")
                shutil.rmtree(sous_dossier, ignore_errors=True)
            return
        sous_dossier = ctx.dossier / ".liste"
        sous_dossier.mkdir()
        noms = executer_en_parallele(_commande_sur_liste, [(
            [(c["chemin"], c["nom"]) for c in calques], r["commande"],
            ip.graine_calque(r["graine"], "liste"), str(sous_dossier))])[0]
        restants = {c["nom"]: c for c in calques}
        utilises = set()
        for k, nom_gmic in enumerate(noms):
            calque = restants.pop(nom_gmic, None)
            nom = calque["nom"] if calque else nom_sur(nom_gmic if nom_gmic != "[unnamed]" else f"image_{k + 1}")
            base, j = nom, 2
            while nom in utilises:
                nom, j = f"{base}_{j}", j + 1
            utilises.add(nom)
            os.replace(sous_dossier / f"{k:04d}.png", ctx.chemin(f"{nom}.png"))
            ctx.ajouter("images", f"{nom}.png", nom, calque["meta"] if calque else {})
        shutil.rmtree(sous_dossier, ignore_errors=True)
        if not noms:
            ctx.avertir("la commande n'a produit aucune image")


enregistrer(CommandeLibre())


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
        bas, haut = sorted((convertir(p["min"]), convertir(p["max"])))
        # une valeur par défaut hors des bornes (« float(-10,0,10) ») est
        # ramenée dedans, comme le fait le greffon de GIMP : sinon le réglage
        # serait refusé au premier enregistrement de la toile
        propre.update(defaut=min(max(convertir(p["default"]), bas), haut), min=bas, max=haut)
    elif t == "bool":
        propre["defaut"] = p.get("default", "0") not in ("0", "", "false")
    elif t == "choice":
        choix = [c for _, c in sorted(p["choices"].items(), key=lambda kv: int(kv[0]))]
        defaut = int(p.get("default") or 0)
        # un choix par défaut hors de la liste (« choice("444","442") » : G'MIC
        # lit 444 comme le rang du choix par défaut) devient le premier
        propre.update(defaut=defaut if 0 <= defaut < len(choix) else 0, choix=choix)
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


# Essai d'un filtre dans un processus à part (un filtre peut planter ou boucler)
_ESSAI = """
import sys, gmic
gmic.Gmic().run(sys.argv[1])
"""


def tester_filtres(filtres, delai=120):
    """Lance chaque filtre avec ses réglages par défaut sur un recadrage de
    64 × 64 px de l'exemple du pont (deux copies pour un filtre à plusieurs
    calques). Un filtre qui échoue est réessayé avec deux images différentes,
    puis trois (d'autres morceaux de l'exemple) : beaucoup de filtres de
    fusion ne déclarent pas qu'ils en prennent plusieurs. Retourne ({commande: raison} des échecs
    (erreur, aucune image produite, plus de `delai` secondes), {commande:
    nombre d'images} des filtres qui ne marchent qu'avec plusieurs)."""
    import subprocess
    import sys
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    racine = Path(ip.__file__).resolve().parent
    echecs, plusieurs = {}, {}
    with tempfile.TemporaryDirectory() as temporaire:
        images = [Path(temporaire) / nom for nom in ("essai.png", "essai2.png", "essai3.png")]
        with Image.open(racine / "exemples" / "pont.png") as img:
            img = img.convert("RGB")
            img.crop((300, 150, 364, 214)).save(images[0])
            # deux autres images de même taille, différentes de la première
            img.crop((100, 100, 164, 164)).save(images[1])
            img.crop((300, 150, 364, 214)).transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(images[2])

        def lancer(filtre, type_noeud, entree, nom):
            sortie = Path(temporaire) / nom
            sortie.mkdir()
            lecture = " ".join(f"input {q(image)}" for image in entree)
            commande = (f"{lecture} srand 0 {type_noeud.commande(type_noeud.reglages_par_defaut())} "
                        f"output {q(sortie / 'sortie.png')}")
            try:
                fin = subprocess.run([sys.executable, "-c", _ESSAI, commande],
                                     capture_output=True, text=True, timeout=delai, cwd=sortie)
            except subprocess.TimeoutExpired:
                return f"plus de {delai} s avec les réglages par défaut", True
            if fin.returncode != 0:
                derniere = (fin.stderr.strip().splitlines() or ["?"])[-1]
                derniere = derniere.replace(temporaire, "…").replace(str(Path.home()), "~")[:200]
                return f"échec avec les réglages par défaut : {derniere}", False
            if not any(sortie.iterdir()):
                return "aucune image produite", False
            return None, False

        def essayer(filtre):
            type_noeud = FiltreGmic(filtre)
            premier = 2 if type_noeud.multi_calques else 1
            raison, trop_long = lancer(filtre, type_noeud, images[:1] * premier, filtre["commande"])
            if raison is None or trop_long:
                return filtre["commande"], raison, None
            for n in range(premier + (premier == 1), len(images) + 1):  # il lui faut d'autres images
                if lancer(filtre, type_noeud, images[:n], f"{filtre['commande']}-{n}") == (None, False):
                    return filtre["commande"], None, n
            return filtre["commande"], raison, None

        with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
            for k, (commande, raison, n) in enumerate(pool.map(essayer, filtres), 1):
                if raison:
                    echecs[commande] = raison
                if n:
                    plusieurs[commande] = n
                if k % 50 == 0 or k == len(filtres):
                    print(f"  {k}/{len(filtres)} filtres essayés, {len(echecs)} échecs, "
                          f"{len(plusieurs)} à plusieurs images")
    return echecs, plusieurs


def version_gmic():
    """Version du moteur G'MIC de gmic-py (3.6.3 pour gmic-py 3.6.3.post1)."""
    import gmic
    return gmic.__version__


def stdlib_integree():
    """Texte de la bibliothèque standard intégrée à gmic-py, celle que le
    moteur exécute (bibliothèque de G'MIC et filtres de la communauté).
    gmic-py ne la donne pas et le serveur de G'MIC ne garde pas les anciennes
    versions : on la lit dans son module compilé, où G'MIC la range au format
    `serialize` de CImg (« 1 uint8 little_endian », dimensions, taille, puis
    un flux zlib)."""
    import importlib.util
    import zlib
    module = Path(importlib.util.find_spec("gmic").origin)
    donnees = module.read_bytes()
    for m in re.finditer(rb"1 uint8 little_endian\n1 (\d+) 1 1 #(\d+)\n", donnees):
        try:
            texte = zlib.decompress(donnees[m.end():m.end() + int(m.group(2))])
        except zlib.error:
            continue
        if texte.startswith(b"#@gmic"):
            return texte.rstrip(b"\0")
    raise RuntimeError(f"bibliothèque G'MIC introuvable dans {module}")


def _categorie_traduite(nom):
    """Catégorie d'une traduction (japonaise) de filtres déjà présents."""
    return any(ord(c) >= 0x2E80 for c in nom)


def generer_catalogue(stdlib=None, tester=True):
    """Analyse la bibliothèque standard (`stdlib`, par défaut celle intégrée à
    gmic-py) avec `parse_gui json` (~2 min), essaie chaque filtre avec la
    bibliothèque intégrée (`tester_filtres`, une demi-heure) et écrit le
    catalogue. Les filtres impossibles à décrire ou qui échouent sont listés
    dans `exclus`."""
    import tempfile

    if stdlib is None:
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / f"update{version_gmic().replace('.', '')}.gmic"
            chemin.write_bytes(stdlib_integree())
            return generer_catalogue(chemin, tester)
    import gmic
    import numpy as np

    stdlib = Path(stdlib)
    g = gmic.Gmic()
    images = gmic.ImageList()
    g.run(f'it {q(stdlib)} parse_gui json,"*"', images, gmic.StringList())
    analyse = json.loads(bytes(np.rint(images[0].to_numpy().flatten()).astype("uint8")).decode("utf-8"))
    # Le mode d'entrée (plusieurs calques ?) n'est pas dans le JSON : on le lit
    # dans les lignes « #@gui Nom : commande, aperçu : mode ».
    modes = {}
    for ligne in stdlib.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^#@gui [^:]+:\s*([A-Za-z_0-9]+)\s*,[^:]*:\s*([*+\-.vViIx])\s*$", ligne)
        if m:
            modes[m.group(1)] = m.group(2)
    filtres, exclus = [], {}
    for categorie in analyse["categories"]:
        if categorie["name"] in CATEGORIES_EXCLUES or _categorie_traduite(categorie["name"]):
            continue
        for f in categorie["filters"]:
            commande = f.get("command", "")
            if not re.match(r"^[A-Za-z_][A-Za-z_0-9]*$", commande) or commande == "_none_":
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
    if tester:
        echecs, plusieurs = tester_filtres(uniques)
        exclus.update(echecs)
        uniques = [f for f in uniques if f["commande"] not in echecs]
        for filtre in uniques:
            if filtre["commande"] in plusieurs:
                filtre["calques_min"] = plusieurs[filtre["commande"]]
    catalogue = {"stdlib_sha256": hashlib.sha256(stdlib.read_bytes()).hexdigest(),
                 "gmic": version_gmic(), "filtres": uniques, "exclus": dict(sorted(exclus.items()))}
    FICHIER_CATALOGUE.write_text(json.dumps(catalogue, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    return catalogue


charger_catalogue()
