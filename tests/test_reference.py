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


def test_place_sur_la_feuille_ne_change_que_le_gcode():
    """Le cas « A4 paysage, marge, autre vitesse » ne diffère du cas par
    défaut que par son G-code et son rendu : les nœuds précédents, déformation
    comprise, sont identiques. (Sans marge, les points d'AutoTrace qui
    dépassent un peu du cadre sont ramenés sur le bord de la zone : le rendu
    change aussi d'un rien.)"""
    empreintes = cas.lire_empreintes()
    defaut, place = empreintes["cmjn_defaut"], empreintes["cmjn_a4_paysage_marge"]
    assert set(defaut) == set(place)
    differents = {f for f in defaut if defaut[f] != place[f]}
    assert {f for f in differents if f.endswith(".gcode")} == {f for f in defaut if f.startswith("gcode/")
                                                               and f.endswith(".gcode")}
    assert all(f.startswith(("gcode/", "rendu/")) for f in differents)
