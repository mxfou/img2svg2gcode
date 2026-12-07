"""Outils communs aux nœuds : exécution parallèle, versions pour les empreintes."""

import hashlib
from concurrent.futures import ProcessPoolExecutor

import img_process as ip
from moteur.execution import versions

_STDLIB = {}


def q(chemin):
    """Chemin entre guillemets pour une commande G'MIC."""
    return ip._gmic_chemin(chemin)


def versions_gmic():
    """Version de G'MIC et empreinte de la bibliothèque standard chargée :
    une mise à jour de l'une ou de l'autre rend périmés les résultats G'MIC."""
    if not _STDLIB:
        with open(ip._GMIC_STDLIB_PATH, "rb") as f:
            _STDLIB["sha256"] = hashlib.sha256(f.read()).hexdigest()[:16]
    return {**versions("gmic"), "stdlib": _STDLIB["sha256"]}


def executer_gmic(taches, libelle):
    """Exécute des commandes G'MIC complètes (lecture et écriture comprises)
    en parallèle, une instance G'MIC avec la bibliothèque standard par
    processus. `taches` : liste de (commande, message affiché à la fin)."""
    if not taches:
        return
    print(f"{libelle} : {len(taches)} fichiers sur {ip._nb_workers(len(taches))} processus")
    with ProcessPoolExecutor(max_workers=ip._nb_workers(len(taches)),
                             initializer=ip._init_gmic_worker) as pool:
        for _ in pool.map(ip._gmic_run_task, taches):
            pass


def executer_en_parallele(fonction, taches):
    """`fonction` appliquée à chaque tâche dans un pool de processus ;
    résultats dans l'ordre des tâches."""
    if not taches:
        return []
    with ProcessPoolExecutor(max_workers=ip._nb_workers(len(taches))) as pool:
        return list(pool.map(fonction, taches))


def encre(calque):
    """Nom de l'encre d'un calque (à défaut, le nom du calque)."""
    return (calque["meta"].get("encre") or {}).get("nom") or calque["nom"]
