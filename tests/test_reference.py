"""Non-régression : chaque cas de référence redonne exactement les fichiers
enregistrés dans `tests/reference/empreintes.json` (voir `tests/reference/cas.py`).

C'est le contrat du futur moteur de la toile : il devra reproduire ces
fichiers octet pour octet. Ce test vérifie aussi que les pipelines sont
déterministes, la déformation CMJN comprise.
"""

import pytest

from tests.reference import cas


@pytest.mark.parametrize("nom", list(cas.CAS))
def test_fichiers_identiques_a_la_reference(nom, tmp_path):
    attendu = cas.lire_empreintes()[nom]
    obtenu = cas.executer_cas(nom, tmp_path)
    manquants = sorted(set(attendu) - set(obtenu))
    en_trop = sorted(set(obtenu) - set(attendu))
    differents = sorted(f for f in set(attendu) & set(obtenu) if attendu[f] != obtenu[f])
    assert not (manquants or en_trop or differents), (
        f"manquants : {manquants[:10]}\nen trop : {en_trop[:10]}\ndifférents : {differents[:10]}")


def test_y_inverse_ne_change_que_le_gcode_et_l_apercu():
    """Le cas « Y inversé » ne diffère du cas par défaut qu'aux étapes 7 et 8 :
    les étapes précédentes, déformation comprise, sont identiques."""
    empreintes = cas.lire_empreintes()
    defaut, inverse = empreintes["cmjn_defaut"], empreintes["cmjn_y_inverse"]
    assert set(defaut) == set(inverse)
    differents = {f.split("/")[0] for f in defaut if defaut[f] != inverse[f]}
    assert differents == {"7-gcode"}  # l'aperçu redresse le Y inversé : il est identique
