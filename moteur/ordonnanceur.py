"""
Ordonnanceur des calculs : quels nœuds d'un plan lancer, et avec combien de
cœurs, pour que les branches indépendantes d'une toile avancent en même temps.

Un nœud est prêt quand tous ses parents du plan ont fini. Les cœurs libres
vont aux nœuds prêts, dans l'ordre du plan : d'abord un chacun, puis le reste
à ceux qui savent en occuper plus (voir `TypeNoeud.parallelisme`). Plusieurs
nœuds sur un cœur chacun avancent plus vite qu'un seul sur plusieurs : sur le
Raspberry Pi 5, « engrave » ne va que 2,25 fois plus vite sur 4 cœurs que sur
un. Les appels payants (Venice) n'occupent aucun cœur.
"""


def coeurs_utiles(type_noeud, calques, total):
    """Cœurs que le nœud saurait occuper parmi `total`, pour `calques` calques
    reçus ; 0 pour un appel payant, qui tourne dans le serveur."""
    if type_noeud.payant:
        return 0
    if type_noeud.parallelisme == "openmp":
        return total
    if type_noeud.parallelisme == "calques":
        return max(1, min(total, calques))
    return 1


def repartir(libres, demandes):
    """Cœurs donnés à chaque nœud prêt (`demandes` : cœurs utiles de chacun,
    dans l'ordre du plan) parmi `libres` ; 0 : le nœud attend."""
    parts = [0] * len(demandes)
    for i in range(len(demandes)):
        if libres == 0:
            break
        parts[i], libres = 1, libres - 1
    for i, demande in enumerate(demandes):
        if parts[i] and libres:
            en_plus = min(libres, demande - parts[i])
            parts[i], libres = parts[i] + en_plus, libres - en_plus
    return parts


def parents_dans_le_plan(toile, plan):
    """{nœud du plan: nœuds du plan dont il lit les résultats}."""
    dans_le_plan = set(plan)
    return {n: {lien["noeud"] for liens in (toile["noeuds"][n].get("entrees") or {}).values() for lien in liens}
            & dans_le_plan for n in plan}
