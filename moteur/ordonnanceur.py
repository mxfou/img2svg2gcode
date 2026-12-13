"""
Ordonnanceur des calculs : quels nœuds d'un plan lancer, sur quelle machine
et avec combien de cœurs, pour que les branches indépendantes d'une toile
avancent en même temps.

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


def placer(libres, vitesses, demandes):
    """Machine et cœurs de chaque nœud prêt : {nœud: (machine, cœurs)}.
    `libres` : {machine: cœurs libres} ; `vitesses` : {machine: vitesse} ;
    `demandes` : [(nœud, cœurs utiles, machine préférée ou None)], dans
    l'ordre du plan. Un cœur chacun d'abord, sur la machine la plus rapide
    qui en a un de libre ; entre machines aussi rapides, celle qui a déjà ses
    entrées (préférée) : copier quelques Mo sur le réseau local coûte moins
    que de calculer plus lentement. Puis le reste de sa machine aux nœuds qui
    savent l'occuper. Les nœuds absents du résultat attendent."""
    libres, places = dict(libres), {}
    for noeud, _, preferee in demandes:
        candidates = [m for m, n in libres.items() if n > 0]
        if not candidates:
            break
        machine = max(candidates, key=lambda m: (vitesses.get(m, 1.0), m == preferee, libres[m]))
        places[noeud] = [machine, 1]
        libres[machine] -= 1
    for noeud, demande, _ in demandes:
        if noeud in places:
            machine, part = places[noeud]
            en_plus = max(0, min(libres[machine], demande - part))
            places[noeud][1] += en_plus
            libres[machine] -= en_plus
    return {n: tuple(p) for n, p in places.items()}


def repartir(libres, demandes):
    """Cœurs donnés à chaque nœud prêt d'une seule machine (`demandes` :
    cœurs utiles de chacun, dans l'ordre du plan) ; 0 : le nœud attend."""
    places = placer({"": libres}, {}, [(i, d, None) for i, d in enumerate(demandes)])
    return [places.get(i, ("", 0))[1] for i in range(len(demandes))]


def parents_dans_le_plan(toile, plan):
    """{nœud du plan: nœuds du plan dont il lit les résultats}."""
    dans_le_plan = set(plan)
    return {n: {lien["noeud"] for liens in (toile["noeuds"][n].get("entrees") or {}).values() for lien in liens}
            & dans_le_plan for n in plan}
