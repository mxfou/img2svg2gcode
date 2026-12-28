"""Outils communs aux nœuds : exécution parallèle, versions pour les empreintes."""

import contextlib
import ctypes
import os
from concurrent.futures import ProcessPoolExecutor

import img_process as ip
from moteur.execution import versions


def q(chemin):
    """Chemin entre guillemets pour une commande G'MIC."""
    return ip._gmic_chemin(chemin)


def versions_gmic():
    """Version de gmic-py, qui fixe celle du moteur G'MIC et de sa bibliothèque
    standard intégrée : une mise à jour rend périmés les résultats G'MIC."""
    return {**versions("gmic"), "bibliotheque": "integree"}


def fils_openmp(processus):
    """Fils OpenMP de chaque processus de calcul quand `processus` se
    partagent les cœurs alloués au nœud ; None sans allocation (G'MIC prend
    alors tous les cœurs de la machine)."""
    if not os.environ.get(ip.ENV_COEURS):
        return None
    return max(1, ip.coeurs_alloues() // max(1, processus))


def _libgomp():
    """Bibliothèque OpenMP chargée dans ce processus (celle du système, ou
    celle intégrée au module gmic sous un autre nom), ou None."""
    with contextlib.suppress(OSError), open("/proc/self/maps", encoding="utf-8") as cartes:
        for ligne in cartes:
            champs = ligne.split()
            if len(champs) >= 6 and os.path.basename(champs[-1]).startswith("libgomp"):
                return champs[-1]
    return None


def limiter_openmp(fils):
    """Initialiseur des processus de calcul : `fils` fils OpenMP pour G'MIC.
    G'MIC prend sinon tous les cœurs à sa création, sauf si OMP_NUM_THREADS
    existe ; la bibliothèque OpenMP, déjà chargée, est réglée directement."""
    if fils is None:
        return
    os.environ["OMP_NUM_THREADS"] = str(fils)
    chemin = _libgomp()
    if chemin:
        with contextlib.suppress(OSError, AttributeError):
            ctypes.CDLL(chemin).omp_set_num_threads(fils)


def _travailleur_gmic(fils):
    limiter_openmp(fils)
    ip._init_gmic_worker()


def executer_gmic(taches, libelle):
    """Exécute des commandes G'MIC complètes (lecture et écriture comprises)
    en parallèle, une instance G'MIC par processus. `taches` : liste de
    (commande, message affiché à la fin)."""
    if not taches:
        return
    processus = ip._nb_workers(len(taches))
    print(f"{libelle} : {len(taches)} fichiers sur {processus} processus")
    with ProcessPoolExecutor(max_workers=processus, initializer=_travailleur_gmic,
                             initargs=(fils_openmp(processus),)) as pool:
        for _ in pool.map(ip._gmic_run_task, taches):
            pass


def executer_en_parallele(fonction, taches):
    """`fonction` appliquée à chaque tâche dans un pool de processus ;
    résultats dans l'ordre des tâches."""
    if not taches:
        return []
    processus = ip._nb_workers(len(taches))
    with ProcessPoolExecutor(max_workers=processus, initializer=limiter_openmp,
                             initargs=(fils_openmp(processus),)) as pool:
        return list(pool.map(fonction, taches))


def encre(calque):
    """Nom de l'encre d'un calque (à défaut, le nom du calque)."""
    return (calque["meta"].get("encre") or {}).get("nom") or calque["nom"]


def palette_recue(ctx, port="palette"):
    """Couleurs [{hex, stylo}] de la palette branchée sur `port`, ou None si
    rien n'y est branché."""
    calques = ctx.entrees.get(port) or []
    if not calques:
        return None
    return [{"hex": c["hex"], "stylo": c.get("stylo", "")} for c in calques[0]["meta"].get("couleurs") or []]


def meta_encre(nom, hexa, stylos):
    """Métadonnée `encre` d'un calque : avec le nom du stylo de cette couleur
    s'il y en a un (`stylos` : {hex: nom})."""
    meta = {"nom": nom, "hex": hexa}
    if stylos.get(hexa):
        meta["stylo"] = stylos[hexa]
    return meta
