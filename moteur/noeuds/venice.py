"""Nœuds Venice : générer, modifier, agrandir et détourer des images (appels
payants ; garde-fous dans `moteur.venice`, confirmation dans `moteur.execution`).

Ils s'exécutent dans le serveur, jamais dans les sous-processus de calcul
(qui ne voient pas la clé), seulement après confirmation de leur coût, et ne
sont jamais relancés d'eux-mêmes. Chaque image reçue entre d'abord dans la
bibliothèque : payée, elle est gardée même si la suite échoue.

`preparer(réglages, comptes, venice)` vérifie les réglages auprès du
catalogue des modèles et calcule le coût ; `comptes` donne le nombre de
calques reçus sur chaque entrée (un appel par calque).
"""

import base64

from moteur.registre import Port, Reglage, TypeNoeud, enregistrer
from moteur.venice.catalogue import FORMATS_SORTIE, PRIX_DETOURER, TAILLES_PIXEL
from moteur.venice.client import CleManquante

TAILLE_MAX_ENVOI = 25 * 1024 * 1024   # limite de Venice pour une image envoyée
TAILLE_MAX_LOT = 22 * 1024 * 1024     # plusieurs images : requête JSON < 32 Mio (base64 : +1/3)


def _modele(venice, genre, ident):
    try:
        ident = ident or venice.catalogue.id_defaut(genre)
        modele = venice.catalogue.modele(genre, ident) if ident else None
    except CleManquante as exc:
        raise ValueError(str(exc)) from None
    except Exception:  # noqa: BLE001 — catalogue jamais chargé et Venice injoignable
        raise ValueError("catalogue Venice indisponible, réessaie dans un instant") from None
    if modele is None:
        raise ValueError(f"modèle Venice inconnu : {ident}")
    return modele


def _consigne(texte, modele):
    texte = (texte or "").strip()
    if not texte:
        raise ValueError("écris une consigne")
    if len(texte) > modele.limite_consigne:
        raise ValueError(f"consigne trop longue pour {modele.nom} ({len(texte)} / {modele.limite_consigne} caractères)")
    return texte


def _resolution(modele, resolution):
    if modele.famille != "tier":
        return ""
    resolution = resolution or modele.resolution_defaut or modele.resolutions[0]
    if resolution not in modele.resolutions:
        raise ValueError(f"résolution non proposée par {modele.nom} : {resolution}")
    return resolution


def _lire(calque):
    with open(calque["chemin"], "rb") as f:
        octets = f.read(TAILLE_MAX_ENVOI + 1)
    if len(octets) > TAILLE_MAX_ENVOI:
        raise ValueError(f"{calque['nom']} : image trop lourde pour Venice (25 Mo au plus)")
    return octets


class NoeudVenice(TypeNoeud):
    payant = True
    categorie = "Venice"

    def preparer(self, reglages, comptes, venice):
        """{"cout": dollars, "detail": texte, ...paramètres de l'appel}."""
        raise NotImplementedError

    def executer(self, ctx):
        venice = getattr(ctx.env, "venice", None)
        if venice is None:
            raise ValueError("Venice n'est pas disponible ici : un nœud payant s'exécute depuis la page")
        prep = self.preparer(ctx.reglages, {port: len(c) for port, c in ctx.entrees.items()}, venice)
        plafond = (ctx.confirmation or {}).get("plafond")
        if plafond is None or prep["cout"] > plafond + 1e-9:
            raise ValueError(f"coût estimé {prep['cout']:.2f} $, au-dessus du plafond confirmé "
                             f"({plafond or 0:.2f} $) : relance le calcul pour confirmer de nouveau")
        ctx.infos["cout_estime"] = round(prep["cout"], 4)
        self.appeler(ctx, venice, prep)

    def payer(self, ctx, venice, cout, appel, details):
        return venice.payer(cout, appel, {"noeud": ctx.noeud, "type": self.id, **details})

    def nom_bibliotheque(self, ctx, nom, details):
        """Nom de l'image dans la bibliothèque : ce qui permet de la retrouver."""
        consigne = " ".join((details.get("consigne") or "").split())[:60]
        if self.id == "venice_generer":
            return consigne or nom
        if self.id == "venice_modifier":
            return f"{nom} : {consigne}"
        if self.id == "venice_agrandir":
            return f"{nom} agrandie ×{ctx.reglages['facteur']}"
        return f"{nom} détourée"

    def garder(self, ctx, octets, nom, meta, details):
        """Image reçue : dans la bibliothèque d'abord, puis dans le résultat du nœud."""
        try:
            fiche = ctx.env.bibliotheque.ajouter(octets, {"nom": self.nom_bibliotheque(ctx, nom, details),
                                                          "origine": f"Venice · {self.titre}", **details})
        except ValueError:
            raise ValueError("Venice a renvoyé autre chose qu'une image") from None
        chemin, _ = ctx.env.bibliotheque.chemin_image(fiche["id"])
        fichier = f"{nom}.{fiche['ext']}"
        (ctx.dossier / fichier).write_bytes(chemin.read_bytes())
        ctx.ajouter("images", fichier, nom, meta)
        ctx.infos.setdefault("bibliotheque", []).append(fiche["id"])
        ctx.journal(f"   {nom} : gardée dans la bibliothèque ({fiche['id']})")


class Generer(NoeudVenice):
    id = "venice_generer"
    titre = "Générer une image (Venice)"
    description = ("Crée une à quatre images à partir d'une consigne, avec un modèle de génération "
                   "Venice. Appel payant : le coût est confirmé avant chaque lancement.")
    sorties = (Port("images", "images", "images"),)
    reglages = (
        Reglage("modele", "modèle", "identifiant", "", aide="vide : celui que Venice propose par défaut"),
        Reglage("consigne", "consigne", "consigne", ""),
        Reglage("taille", "format", "identifiant", ""),
        Reglage("resolution", "résolution", "identifiant", ""),
        Reglage("qualite", "qualité", "identifiant", ""),
        Reglage("style", "style", "texte", ""),
        Reglage("negatif", "à éviter (consigne négative)", "consigne", ""),
        Reglage("variantes", "nombre d'images", "entier", 1, 1, 4, 1),
        Reglage("graine", "graine (0 : au hasard)", "entier", 0, 0, 999_999_999, 1),
        Reglage("transparent", "fond transparent", "booleen", False),
    )

    def preparer(self, r, comptes, venice):
        m = _modele(venice, "image", r["modele"])
        consigne = _consigne(r["consigne"], m)
        if m.famille == "pixel":
            taille = r["taille"] or TAILLES_PIXEL[0]
            if taille not in TAILLES_PIXEL:
                raise ValueError(f"taille non proposée : {taille}")
            largeur, _, hauteur = taille.partition("x")
            dimensions = {"width": int(largeur), "height": int(hauteur)}
        else:
            taille = r["taille"] or m.ratio_defaut or (m.ratios[0] if m.ratios else "")
            if taille not in m.ratios:
                raise ValueError(f"format non proposé par {m.nom} : {taille}")
            dimensions = {"aspect_ratio": taille}
        resolution = _resolution(m, r["resolution"])
        if resolution:
            dimensions["resolution"] = resolution
        qualite = ""
        if m.qualites:
            qualite = r["qualite"] or m.qualite_defaut or m.qualites[0]
            if qualite not in m.qualites:
                raise ValueError(f"qualité non proposée par {m.nom} : {qualite}")
        if r["style"] and r["style"] not in venice.catalogue.styles():
            raise ValueError(f"style inconnu : {r['style']}")
        if r["transparent"] and not m.transparent:
            raise ValueError(f"{m.nom} ne sait pas rendre un fond transparent")
        n = r["variantes"]
        return {
            "cout": m.prix(resolution=resolution or None, qualite=qualite or None) * n,
            "detail": f"{m.nom}, {n} image{'s' if n > 1 else ''}",
            "modele": m.id, "consigne": consigne,
            "params": dict(prompt=consigne, model=m.id, steps=m.pas_defaut or 20, style=r["style"] or None,
                           negative_prompt=r["negatif"].strip(), safe_mode=False, variants=n,
                           seed=r["graine"] or None, image_format="png" if r["transparent"] else None,
                           quality=qualite or None, transparent_background=r["transparent"], **dimensions),
        }

    def appeler(self, ctx, venice, prep):
        images = self.payer(ctx, venice, prep["cout"], lambda c: c.generate_images(**prep["params"]),
                            {"modele": prep["modele"]})
        if not images:
            raise ValueError("Venice n'a renvoyé aucune image (filtrée par le fournisseur ?)")
        for k, octets in enumerate(images, 1):
            self.garder(ctx, octets, "image" if len(images) == 1 else f"image_{k}", {},
                        {"modele": prep["modele"], "consigne": prep["consigne"],
                         "cout_estime": round(prep["cout"] / len(images), 4)})


class Modifier(NoeudVenice):
    id = "venice_modifier"
    titre = "Modifier une image (Venice)"
    description = ("Modifie chaque image reçue selon une consigne, avec un modèle d'édition Venice ; "
                   "les images de référence (facultatives) guident la modification. Appel payant : "
                   "un appel par image à modifier, coût confirmé avant chaque lancement.")
    entrees = (Port("base", "images", "images à modifier"),
               Port("references", "images", "références", optionnel=True))
    sorties = (Port("images", "images", "images"),)
    reglages = (
        Reglage("modele", "modèle", "identifiant", "", aide="vide : celui que Venice propose par défaut"),
        Reglage("consigne", "consigne", "consigne", ""),
        Reglage("ratio", "format (vide : celui de l'image)", "identifiant", ""),
        Reglage("resolution", "résolution", "identifiant", ""),
        Reglage("format", "format du fichier", "option", "png", choix=tuple((f, f.upper()) for f in FORMATS_SORTIE)),
        Reglage("transparent", "fond transparent", "booleen", False),
    )

    def preparer(self, r, comptes, venice):
        m = _modele(venice, "inpaint", r["modele"])
        consigne = _consigne(r["consigne"], m)
        if r["ratio"] and r["ratio"] not in m.ratios:
            raise ValueError(f"format non proposé par {m.nom} : {r['ratio']}")
        resolution = _resolution(m, r["resolution"])
        if r["transparent"]:
            if not m.transparent:
                raise ValueError(f"{m.nom} ne sait pas rendre un fond transparent")
            if r["format"] == "jpeg":
                raise ValueError("le fond transparent demande une sortie PNG ou WEBP")
        references, bases = comptes.get("references", 0), comptes.get("base", 1)
        if 1 + references > m.max_images:
            raise ValueError(f"{m.nom} n'accepte pas d'image de référence" if m.max_images == 1 else
                             f"{m.nom} accepte {m.max_images - 1} références au plus")
        par_image = m.prix(resolution=resolution or None, images=1 + references)
        return {
            "cout": par_image * bases, "par_image": par_image, "modele": m.id, "consigne": consigne,
            "detail": f"{m.nom}, {bases} image{'s' if bases > 1 else ''}"
                      + (f" et {references} référence{'s' if references > 1 else ''}" if references else ""),
            # sans format choisi, Venice garde celui de l'image ; un modèle à
            # résolutions exige alors « auto »
            "params": dict(prompt=consigne, model=m.id, safe_mode=False,
                           aspect_ratio=r["ratio"] or ("auto" if m.famille == "tier" else None),
                           resolution=resolution or None, output_format=r["format"],
                           transparent_background=r["transparent"]),
        }

    def appeler(self, ctx, venice, prep):
        references = [_lire(c) for c in ctx.entrees["references"]]
        for calque in ctx.entrees["base"]:
            lot = [_lire(calque)] + references
            if len(lot) > 1 and sum(map(len, lot)) > TAILLE_MAX_LOT:
                raise ValueError("images trop lourdes ensemble pour Venice (22 Mo au plus)")
            b64 = [base64.b64encode(o).decode("ascii") for o in lot]
            if len(lot) == 1:
                appel = lambda c, b64=b64: c.edit_image(image_url=b64[0], **prep["params"])  # noqa: E731
            else:
                appel = lambda c, b64=b64: c.multi_edit_image(images=b64, **prep["params"])  # noqa: E731
            octets = self.payer(ctx, venice, prep["par_image"], appel, {"modele": prep["modele"]})
            self.garder(ctx, octets, calque["nom"], calque["meta"],
                        {"modele": prep["modele"], "consigne": prep["consigne"],
                         "cout_estime": round(prep["par_image"], 4)})


class Agrandir(NoeudVenice):
    id = "venice_agrandir"
    titre = "Agrandir (Venice)"
    description = ("Agrandit chaque image reçue ×2 ou ×4 avec l'agrandisseur de Venice, qui invente "
                   "des détails plausibles. Appel payant : un appel par image, coût confirmé avant "
                   "chaque lancement.")
    entrees = (Port("images", "images", "images"),)
    sorties = (Port("images", "images", "images"),)
    reglages = (
        Reglage("facteur", "agrandissement", "option", 2, choix=((2, "×2"), (4, "×4"))),
        Reglage("creativite", "créativité (détails inventés)", "reel", 0.01, 0, 0.02, 0.001),
    )

    def preparer(self, r, comptes, venice):
        try:
            prix = venice.catalogue.prix_agrandir()[r["facteur"]]
        except CleManquante as exc:
            raise ValueError(str(exc)) from None
        n = comptes.get("images", 1)
        return {"cout": prix * n, "par_image": prix,
                "detail": f"×{r['facteur']}, {n} image{'s' if n > 1 else ''}"}

    def appeler(self, ctx, venice, prep):
        r = ctx.reglages
        for calque in ctx.entrees["images"]:
            octets = _lire(calque)
            resultat = self.payer(ctx, venice, prep["par_image"], lambda c, o=octets: c.upscale_image(
                o, scale=r["facteur"], creativity=r["creativite"]), {"facteur": r["facteur"]})
            self.garder(ctx, resultat, calque["nom"], calque["meta"], {"cout_estime": round(prep["par_image"], 4)})


class Detourer(NoeudVenice):
    id = "venice_detourer"
    titre = "Détourer (Venice)"
    description = ("Retire le fond de chaque image reçue (PNG transparent) avec Venice. Appel payant : "
                   "un appel par image, coût confirmé avant chaque lancement.")
    entrees = (Port("images", "images", "images"),)
    sorties = (Port("images", "images", "images"),)

    def preparer(self, r, comptes, venice):
        n = comptes.get("images", 1)
        return {"cout": PRIX_DETOURER * n, "detail": f"{n} image{'s' if n > 1 else ''}"}

    def appeler(self, ctx, venice, prep):
        for calque in ctx.entrees["images"]:
            octets = _lire(calque)
            resultat = self.payer(ctx, venice, PRIX_DETOURER, lambda c, o=octets: c.remove_background_bytes(o), {})
            self.garder(ctx, resultat, calque["nom"], calque["meta"], {"cout_estime": PRIX_DETOURER})


for _type in (Generer(), Modifier(), Agrandir(), Detourer()):
    enregistrer(_type)
