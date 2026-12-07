"""Non-régression : chaque cas de référence redonne exactement les fichiers
enregistrés dans `tests/reference/empreintes.json` (voir `tests/reference/cas.py`),
avec l'ancien pipeline comme avec le moteur de la toile.

C'est le contrat du moteur de la toile : il reproduit ces fichiers octet
pour octet, à chaque étape. Ce test vérifie aussi que les pipelines sont
déterministes, la déformation CMJN comprise.
"""

import pytest

from tests.reference import cas


def _comparer(attendu, obtenu):
    manquants = sorted(f for f in attendu if obtenu.get(f) is None)
    en_trop = sorted(set(obtenu) - set(attendu))
    differents = sorted(f for f in attendu if obtenu.get(f) is not None and attendu[f] != obtenu[f])
    assert not (manquants or en_trop or differents), (
        f"manquants : {manquants[:10]}\nen trop : {en_trop[:10]}\ndifférents : {differents[:10]}")


@pytest.mark.parametrize("nom", list(cas.CAS))
def test_ancien_pipeline_identique_a_la_reference(nom, tmp_path):
    _comparer(cas.lire_empreintes()[nom], cas.executer_cas(nom, tmp_path))


@pytest.mark.parametrize("nom", list(cas.CAS_TOILE))
def test_toile_identique_a_la_reference(nom, tmp_path):
    attendu = {f: e for f, e in cas.lire_empreintes()[nom].items() if not f.endswith(cas.EXTENSIONS_INTERNES)}
    _comparer(attendu, cas.executer_cas_toile(nom, tmp_path))


def test_y_inverse_ne_change_que_le_gcode():
    """Le cas « Y inversé » ne diffère du cas par défaut qu'à l'étape 7 :
    les étapes précédentes, déformation comprise, sont identiques, et
    l'aperçu redresse le Y inversé."""
    empreintes = cas.lire_empreintes()
    defaut, inverse = empreintes["cmjn_defaut"], empreintes["cmjn_y_inverse"]
    assert set(defaut) == set(inverse)
    assert {f.split("/")[0] for f in defaut if defaut[f] != inverse[f]} == {"7-gcode"}
