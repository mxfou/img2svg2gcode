"""Vérification des versions des types de nœuds.

Les résultats déjà calculés sont réutilisés tant que l'empreinte d'un nœud
ne change pas, et la version de son type en fait partie. Si le code d'un
type (ou des fonctions d'img_process qu'il utilise) change sans que sa
version soit montée, des résultats calculés par l'ancien code seraient
réutilisés en silence. `versions_noeuds.json` garde, pour chaque type, sa
version et l'empreinte de son code ; un test les compare au code actuel.

Après avoir monté la version d'un type modifié :

    uv run cli.py versions-noeuds
"""

import hashlib
import inspect
import json
from pathlib import Path

from moteur import registre

FICHIER = Path(__file__).with_name("versions_noeuds.json")


def _cle(type_noeud):
    # Tous les filtres G'MIC partagent le même code : une seule entrée
    return "gmic:*" if type_noeud.id.startswith("gmic:") else type_noeud.id


def actuelles():
    """{type: {"version": n, "code": empreinte du code}} pour le code actuel."""
    versions = {}
    for type_noeud in registre.types().values():
        cle = _cle(type_noeud)
        if cle in versions:
            continue
        sources = [inspect.getsource(type(type_noeud))]
        sources += [inspect.getsource(f) for f in type_noeud.fonctions]
        code = hashlib.sha256("\n".join(sources).encode("utf-8")).hexdigest()[:16]
        versions[cle] = {"version": type_noeud.version, "code": code}
    return dict(sorted(versions.items()))


def ecrire():
    FICHIER.write_text(json.dumps(actuelles(), indent=1) + "\n", encoding="utf-8")


def problemes():
    """Messages pour chaque type dont le code a changé depuis l'enregistrement."""
    enregistrees = json.loads(FICHIER.read_text(encoding="utf-8")) if FICHIER.is_file() else {}
    messages = []
    for cle, actuelle in actuelles().items():
        ancienne = enregistrees.get(cle)
        if ancienne == actuelle:
            continue
        if ancienne and ancienne["version"] == actuelle["version"]:
            messages.append(f"{cle} : le code a changé sans que la version ({actuelle['version']}) soit montée")
        else:
            messages.append(f"{cle} : version ou code nouveaux, à enregistrer (uv run cli.py versions-noeuds)")
    for cle in sorted(set(enregistrees) - set(actuelles())):
        messages.append(f"{cle} : type disparu, à retirer (uv run cli.py versions-noeuds)")
    return messages
