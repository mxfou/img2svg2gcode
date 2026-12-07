"""Moteur de la toile à nœuds d'img2svg2gcode.

Une *toile* est un graphe de nœuds : chaque nœud est une action (filtre
G'MIC, vectorisation, G-code…) avec ses réglages, et reçoit sur ses entrées
les calques produits par d'autres nœuds.

- `registre` : types de nœuds, de leurs entrées, sorties et réglages ;
- `toile` : format d'une toile, validation, ordre d'exécution, modèles ;
- `resultats` : rangement des résultats de chaque nœud sur le disque ;
- `execution` : empreintes, états des nœuds, plan et exécution ;
- `bibliotheque` : images communes à toutes les toiles ;
- `noeuds` : les types de nœuds eux-mêmes.
"""
