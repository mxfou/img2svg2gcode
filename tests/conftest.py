"""Garde commune aux tests : G'MIC ne tourne jamais dans le processus des
tests. Compilé avec OpenMP, il bloquerait ensuite les processus de calcul
créés par copie (fork) de ce processus, et la suite resterait figée. Un test
qui a besoin de G'MIC directement passe par `dans_un_processus`."""

import os
from concurrent.futures import ProcessPoolExecutor

import pytest


def dans_un_processus(fonction, *args, **kwargs):
    """`fonction(*args, **kwargs)` exécutée dans un processus à part."""
    with ProcessPoolExecutor(1) as pool:
        return pool.submit(fonction, *args, **kwargs).result()


@pytest.fixture(autouse=True)
def gmic_hors_du_processus_des_tests(monkeypatch):
    import gmic
    principal, instances = os.getpid(), []
    origine = gmic.Gmic

    def espion(*args, **kwargs):
        if os.getpid() == principal:  # dans un processus de calcul, rien à signaler
            instances.append(principal)
        return origine(*args, **kwargs)
    monkeypatch.setattr(gmic, "Gmic", espion)
    yield
    assert not instances, ("G'MIC a tourné dans le processus des tests : passer par "
                           "tests.conftest.dans_un_processus")
