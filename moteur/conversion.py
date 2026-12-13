"""Conversion des travaux de l'ancienne interface en toiles.

Un travail (`travaux/<id>/` : `entree.png`, `etat.json` avec le mode et les
paramètres, dossiers d'étapes) devient une toile du modèle de son mode, avec
les mêmes réglages : son image entre dans la bibliothèque, et le G-code et
l'aperçu déjà produits sont copiés tels quels dans `ancien/` (ils ont
peut-être déjà été tracés ; la déformation CMJN était aléatoire avant la
graine, un nouveau calcul ne les redonnerait pas exactement).

Les travaux en mode couleurs faits avant la normalisation (aucun réglage
`norm_*`) reçoivent une amplitude de 0 : leur dessin n'était pas normalisé.
La correspondance travail → toile est gardée dans `conversions.json` : une
seconde conversion ne refait pas les travaux déjà convertis.
"""

import json
import shutil
from pathlib import Path

from moteur import toile as mt

# Anciennes valeurs par défaut (cli.py, avant la toile), pour les paramètres
# absents d'un travail
DEFAUTS_CMJN = {
    "norm_amplitude": 4.32, "norm_rayon": 11, "norm_lissage": 8.68, "decouper_nombre": 5,
    "graver_rayon": 0.48, "redimensionner_facteur_echelle": 1.0, "redimensionner_taille_nettoyage": 5.0,
}
DEFAUTS_COULEURS = {
    "couleurs_nombre": 5, "couleurs_lissage": 2.0, "couleurs_palette": [], "couleurs_agrandissement": 1.0,
    "norm_amplitude": 4.32, "norm_rayon": 11, "norm_lissage": 8.68,
    "graver_rayon": 0.48, "graver_densite": 50.0, "graver_coherence": 18.0, "graver_seuil": 40.0,
    "graver_aire_min": 5, "tramer_luminosite": -7.8, "tramer_contraste": 100.0, "tramer_gamma": -9.4,
    "redimensionner_facteur_echelle": 1.0, "redimensionner_taille_nettoyage": 1.0,
}
DEFAUTS_COMMUNS = {
    "redimensionner_taille_approximation": 0.5, "previsualiser_dpi": 150, "previsualiser_marge_mm": 10.0,
    "previsualiser_epaisseur_trait_mm": 0.5, "previsualiser_afficher_deplacements": False,
}
# Ancien paramètre → (nœud du modèle, réglage)
CORRESPONDANCE = {
    "cmjn": {
        "norm_amplitude": ("cmjn", "amplitude"), "norm_rayon": ("cmjn", "rayon"), "norm_lissage": ("cmjn", "lissage"),
        "decouper_nombre": ("niveaux", "nombre"), "graver_rayon": ("gravure", "radius"),
    },
    "couleurs": {
        "couleurs_palette": ("separation", "palette"), "couleurs_nombre": ("separation", "nombre"),
        "couleurs_lissage": ("separation", "lissage"), "couleurs_agrandissement": ("separation", "agrandissement"),
        "norm_amplitude": ("normalisation", "amplitude"), "norm_rayon": ("normalisation", "rayon"),
        "norm_lissage": ("normalisation", "lissage"),
        "graver_rayon": ("gravure", "radius"), "graver_densite": ("gravure", "density"),
        "graver_coherence": ("gravure", "coherence"), "graver_seuil": ("gravure", "threshold"),
        "graver_aire_min": ("gravure", "minimal_area"),
        "tramer_luminosite": ("tramage", "brightness"), "tramer_contraste": ("tramage", "contrast"),
        "tramer_gamma": ("tramage", "gamma"),
    },
}
COMMUNS = {
    "redimensionner_facteur_echelle": ("gcode", "taille_valeur"),
    "redimensionner_taille_nettoyage": ("gcode", "nettoyage"),
    "redimensionner_taille_approximation": ("gcode", "approximation"),
    "previsualiser_dpi": ("rendu", "dpi"), "previsualiser_marge_mm": ("rendu", "marge_mm"),
    "previsualiser_epaisseur_trait_mm": ("rendu", "epaisseur_trait_mm"),
    "previsualiser_afficher_deplacements": ("rendu", "afficher_deplacements"),
}

# Sans équivalent depuis le G-code « prêt » du traceur n°5 : la page du
# traceur choisit les hauteurs du stylo, et le Y est toujours retourné
OBSOLETES = {"gcode_hauteur_deplacement", "gcode_hauteur_ecriture", "gcode_inverser_y"}


def reglages_du_travail(etat):
    """(modèle, {nœud: {réglage: valeur}}, avertissements) d'un travail."""
    mode = etat.get("mode") or "cmjn"
    if mode not in CORRESPONDANCE:
        raise ValueError(f"mode inconnu : {mode}")
    parametres = dict(etat.get("parametres") or {})
    avertissements = []
    if mode == "couleurs" and "norm_amplitude" not in parametres:
        parametres["norm_amplitude"] = 0
        avertissements.append("fait avant la normalisation : amplitude 0")
    defauts = {**DEFAUTS_COMMUNS, **(DEFAUTS_CMJN if mode == "cmjn" else DEFAUTS_COULEURS)}
    correspondance = {**CORRESPONDANCE[mode], **COMMUNS}
    reglages = {"image": {"cote_max": 0}, "gcode": {"taille_mode": "mm_par_px"}}
    for ancien, (noeud, cle) in correspondance.items():
        valeur = parametres.get(ancien, defauts.get(ancien))
        if valeur is not None:
            reglages.setdefault(noeud, {})[cle] = valeur
    inconnus = sorted(set(parametres) - set(correspondance) - OBSOLETES)
    if inconnus:
        avertissements.append(f"paramètres ignorés : {', '.join(inconnus)}")
    return mode, reglages, avertissements


def _plus_recent(dossier, motif):
    """Sous-dossier d'étape le plus récemment écrit qui contient des fichiers
    `motif` (un travail peut garder les dossiers de deux versions)."""
    candidats = []
    for sous in dossier.iterdir():
        if sous.is_dir() and sous.name[:1].isdigit():
            fichiers = sorted(sous.glob(motif))
            if fichiers:
                candidats.append((max(f.stat().st_mtime for f in fichiers), fichiers))
    return max(candidats)[1] if candidats else []


def anciens_resultats(dossier):
    """G-code et superposition (compose.png) produits par l'ancien pipeline."""
    return _plus_recent(dossier, "*.gcode") + _plus_recent(dossier, "compose.png")


def convertir(dossier_travaux, donnees, a_blanc=False, refaire=False, journal=print):
    """Convertit chaque travail de `dossier_travaux` ; retourne le rapport
    (une entrée par travail : nom, mode, toile, avertissements, erreur)."""
    fichier_conversions = donnees.racine / "conversions.json"
    conversions = json.loads(fichier_conversions.read_text()) if fichier_conversions.is_file() else {}
    rapport = []
    for dossier in sorted(Path(dossier_travaux).iterdir()):
        if not (dossier / "etat.json").is_file():
            continue
        entree = {"travail": dossier.name}
        rapport.append(entree)
        try:
            etat = json.loads((dossier / "etat.json").read_text(encoding="utf-8"))
            entree.update(nom=etat.get("nom", ""), mode=etat.get("mode") or "cmjn")
            if dossier.name in conversions and donnees.existe(conversions[dossier.name]) and not refaire:
                entree.update(toile=conversions[dossier.name], deja=True)
                continue
            if not (dossier / "entree.png").is_file():
                raise ValueError("image d'entrée absente")
            modele, reglages, avertissements = reglages_du_travail(etat)
            anciens = anciens_resultats(dossier)
            entree.update(avertissements=avertissements, ancien=[f.name for f in anciens])
            # validation des réglages avant toute écriture
            mt.instancier_modele(modele, "", entree["nom"][:120], reglages)
            if a_blanc:
                continue
            fiche = donnees.bibliotheque.ajouter_fichier(
                dossier / "entree.png", {"nom": entree["nom"] or "entree.png", "origine": f"travail {dossier.name}"})
            ident = fiche["id"]
            if donnees.existe(ident):  # même image qu'un autre travail : une branche de plus sur sa toile
                titre, branche = mt.branche_integree(modele)
                reglages_branche = {n: r for n, r in reglages.items() if n != mt.NOEUD_IMAGE}
                toile = mt.ajouter_branche(donnees.lire(ident), branche, mt.NOEUD_IMAGE,
                                           entree["nom"][:60] or titre, reglages_branche)[0]
                donnees.enregistrer(ident, toile)
            else:
                toile = mt.instancier_modele(modele, ident, entree["nom"][:120], reglages)
                if isinstance(etat.get("cree"), str):
                    toile["cree"] = etat["cree"]
                donnees.creer(toile, ident)
            if anciens or (dossier / "parametres.json").is_file():
                ancien = donnees.dossier_toile(ident) / "ancien"
                ancien.mkdir(exist_ok=True)
                prefixe = f"{dossier.name}_" if any(ancien.iterdir()) else ""
                for f in anciens:
                    shutil.copy2(f, ancien / f"{prefixe}{f.name}")
                if (dossier / "parametres.json").is_file():
                    shutil.copy2(dossier / "parametres.json", ancien / f"{prefixe}parametres.json")
            conversions[dossier.name] = ident
            fichier_conversions.write_text(json.dumps(conversions, indent=1) + "\n")
            entree["toile"] = ident
        except (ValueError, OSError) as e:
            entree["erreur"] = str(e)
        finally:
            journal(_ligne(entree, a_blanc))
    return rapport


def _ligne(entree, a_blanc):
    debut = f"{entree['travail']}  {entree.get('mode', '?'):8} {entree.get('nom', '')[:40]:40}"
    if entree.get("erreur"):
        return f"{debut} ⚠️  {entree['erreur']}"
    if entree.get("deja"):
        return f"{debut} déjà converti → {entree['toile']}"
    details = "; ".join(entree.get("avertissements", []))
    ancien = f"{len(entree.get('ancien', []))} fichiers d'avant"
    cible = "(à blanc)" if a_blanc else f"→ {entree['toile']}"
    return f"{debut} {cible}  {ancien}{'  — ' + details if details else ''}"
