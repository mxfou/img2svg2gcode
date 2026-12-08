"""Non-régression : chaque cas de référence redonne exactement les fichiers
enregistrés dans `tests/reference/empreintes.json` (voir `tests/reference/cas.py`),
nœud par nœud et octet pour octet. Ce test vérifie aussi que les calculs
sont déterministes, la déformation CMJN comprise.
"""

import pytest

from tests.reference import cas


@pytest.mark.parametrize("nom", list(cas.CAS))
def test_toile_identique_a_la_reference(nom, tmp_path):
    attendu, obtenu = cas.lire_empreintes()[nom], cas.executer_cas(nom, tmp_path)
    manquants = sorted(set(attendu) - set(obtenu))
    en_trop = sorted(set(obtenu) - set(attendu))
    differents = sorted(f for f in attendu if f in obtenu and attendu[f] != obtenu[f])
    assert not (manquants or en_trop or differents), (
        f"manquants : {manquants[:10]}\nen trop : {en_trop[:10]}\ndifférents : {differents[:10]}")


def test_y_inverse_ne_change_que_le_gcode():
    """Le cas « Y inversé » ne diffère du cas par défaut que par ses fichiers
    G-code : les nœuds précédents, déformation comprise, sont identiques, et
    le rendu redresse le Y inversé."""
    empreintes = cas.lire_empreintes()
    defaut, inverse = empreintes["cmjn_defaut"], empreintes["cmjn_y_inverse"]
    assert set(defaut) == set(inverse)
    differents = {f for f in defaut if defaut[f] != inverse[f]}
    assert differents and all(f.startswith("gcode/") and f.endswith(".gcode") for f in differents)
