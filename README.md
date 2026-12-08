# bitmap2vector2gcode

Pipeline Python qui transforme une **image bitmap** (photo, JPG/PNG/BMP) en **G-code multicouches CMJN** prêt à être envoyé à un traceur (plotter à stylos, AxiDraw, machine CNC à faible profondeur, etc.).

Le résultat est une reproduction artistique de l'image sous forme de **gravure tramée** en quatre couleurs (cyan, magenta, jaune, noir).

Un second mode, **couleurs**, sépare l'image en aplats d'une **palette de stylos** quelconque (trouvée automatiquement ou imposée) au lieu de CMJN : voir la section *Mode couleurs* plus bas.

---

## 🎨 Principe général

L'image source est traitée en **8 étapes successives**, chacune produisant un sous-dossier numéroté dans le dossier de destination :

```
image source
    │
    ▼
1-cmyk      → séparation des canaux CMJN + négatif + normalisation locale
    │
    ▼
2-cut       → découpage de chaque canal en N niveaux d'intensité
    │
    ▼
3-engrave   → application du filtre "gravure" (hachures simulées)
    │
    ▼
4-deform    → déformation légère + tramage (dithering noir/blanc)
    │
    ▼
5-vector    → vectorisation par autotrace avec extraction des lignes médianes
    │
    ▼
6-resize    → mise à l'échelle, nettoyage, regroupement par couleur,
              optimisation du parcours machine (k-d tree),
              linéarisation des courbes de Bézier
    │
    ▼
7-gcode     → génération du G-code final (un fichier par couleur)
    │
    ▼
8-preview   → prévisualisation PNG du résultat (une image par couleur
              + une composition CMJN finale)
```

À la sortie : **4 fichiers G-code** (`black.gcode`, `cyan.gcode`, `magenta.gcode`, `yellow.gcode`), un par stylo, ainsi qu'un **aperçu visuel** du résultat avant tracé.

En mode couleurs, le pipeline compte aussi 8 étapes (de la 3 à la 8, mêmes numéros de dossiers qu'en CMJN) :

```
1-couleurs  → palette (k-means ou imposée) + papier, aplats, carte de densité par couleur
2-normalize → normalisation locale de chaque couleur (fx_normalize_local)
3-engrave   → gravure de chaque couleur (fx_engrave)
4-dither    → tramage noir et blanc (fx_ditheredbw, sans déformation)
5-vector    → vectorisation par autotrace (lignes médianes)
6-resize    → comme en CMJN
7-gcode     → un fichier par stylo : couleur1_382e4e.gcode, couleur2_63634d.gcode…
8-preview   → aperçu de chaque couleur + composition
```

---

## 📦 Dépendances

### Système

UV -> https://docs.astral.sh/uv/getting-started/installation/

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Python

```bash
uv sync
```

| Paquet | Rôle |
|---|---|
| `numpy` | calcul matriciel, support k-d tree |
| `pillow` | lecture des images (PIL) |
| `scipy` | k-d tree (`scipy.spatial.cKDTree`) pour l'optimisation du parcours |
| `guizero` | interface graphique simple |
| `starlette`, `uvicorn` | interface web |
| `svgpathtools` | lecture des SVG d'AutoTrace, longueurs et points des courbes de Bézier |
| `gmic-py` | binding Python de G'MIC pour les filtres image |
| `autotrace` | binding Python d'AutoTrace pour la vectorisation |

Tkinter, utilisé par `guizero`, est fourni par l'interpréteur Python installé par uv.

Sur Raspberry Pi (aarch64), `pyautotrace` n'a pas de wheel précompilée : `uv sync` le compile depuis les sources (quelques dizaines de secondes).

---

## 🚀 Utilisation

### Utilisation en ligne de commande

```bash
uv run cli.py --help
uv run cli.py tout -e photo.jpg -s ./resultat --largeur-mm 200                    # mode CMJN
uv run cli.py tout --mode couleurs -e photo.jpg -s ./resultat --largeur-mm 200    # palette automatique
uv run cli.py separer --mode couleurs -e photo.jpg -s ./resultat \
    --couleurs-palette "#1e1814,#806143,#0279c4,#3e4108"                         # palette imposée
uv run cli.py normaliser --mode couleurs -s ./resultat --norm-amplitude 1.5       # étape 2 seule (0 : sans)
```
### Lancement de l'interface graphique

```bash
uv run main.py
```

L'interface graphique s'ouvre avec **un panneau par étape** du pipeline. Le calcul tourne dans un processus séparé : la fenêtre reste utilisable, les boutons *exécute* sont grisés pendant le traitement et une ligne de statut indique l'étape en cours, puis *terminé* ou *échec* (le détail s'affiche dans le terminal).

### Interface web

```bash
uv run web.py                      # http://127.0.0.1:8765
uv run web.py --port 9000 --dossier-travaux ~/travaux
```

Même couverture que l'interface graphique, depuis un navigateur (ordinateur ou téléphone) :

- envoi d'une image par glisser-déposer ou sélection, avec réduction optionnelle des grandes images (côté le plus long à 1000, 1500, 2000 ou 3000 px, 2000 par défaut) ;
- choix du mode à l'envoi, par deux cartes illustrées : CMJN ou couleurs (palette de stylos, modifiable couleur par couleur) ;
- tous les paramètres, étape par étape, avec la taille du dessin (largeur, hauteur et facteur synchronisés) et les options de l'aperçu ;
- pipeline complet ou une seule étape, avec le journal et la progression en direct, et un bouton pour annuler ;
- aperçu des couleurs superposées, images intermédiaires de chaque étape, téléchargement du G-code en zip ;
- historique des travaux.

**Pourquoi réduire ?** Les étapes 1 à 5 travaillent pixel par pixel : sur le Raspberry Pi 5, une photo de téléphone de 12,5 Mpx (3072 × 4080) a pris 19 minutes, dont 15 pour la gravure, contre moins de 2 minutes pour une image de 1 Mpx. Mais la réduction change aussi le rendu : l'espacement des hachures de la gravure est fixé en pixels, donc à taille de dessin égale (en mm), une image plus petite donne des traits plus espacés.

Après une mise à jour du serveur, une page restée ouverte le détecte (empreinte des fichiers de `web/`, vérifiée à chaque navigation, au retour sur l'onglet et avant chaque envoi) et se recharge d'elle-même ; si des réglages modifiés n'ont pas encore été lancés, elle affiche un message au lieu de les perdre.

Chaque image envoyée crée un *travail* : un dossier dans `travaux/` (ignoré par git) qui contient l'image, les paramètres (`parametres.json`), le journal et les sous-dossiers `1-cmyk` à `8-preview` (`1-couleurs` à `8-preview` en mode couleurs). Les calculs passent par une file d'attente et s'exécutent un par un, chacun dans un processus qui lance `cli.py`.

#### Accès depuis le tailnet (Tailscale)

Par défaut, le serveur n'écoute que sur `127.0.0.1`. Deux façons de l'ouvrir aux appareils du tailnet :

- **directement**, en écoutant sur l'IP Tailscale de la machine (en HTTP ; le trafic du tailnet est de toute façon chiffré) :

  ```bash
  uv run web.py --hote "$(tailscale ip -4)"    # http://<machine>.<tailnet>.ts.net:8765
  ```

- **avec `tailscale serve`**, en HTTPS. Pour ne pas entrer en conflit avec d'autres projets servis sur le port 443 de la même machine, on lui donne un port à lui (8443 est aussi accepté par `tailscale funnel`) :

  ```bash
  tailscale serve --bg --https=8443 8765      # https://<machine>.<tailnet>.ts.net:8443
  tailscale serve status
  tailscale serve --https=8443 off            # arrête ce partage seulement
  ```

  Éviter `tailscale serve reset`, qui efface aussi les configurations des autres projets.

Il n'y a **pas d'authentification** : c'est le tailnet qui en tient lieu. Avant de l'exposer publiquement avec `tailscale funnel`, il faudra ajouter un mot de passe.

#### Service permanent sur le Raspberry Pi

Sur le Pi, l'interface tourne en continu comme service utilisateur systemd (`img2svg2gcode-web.service`) : elle démarre au boot, sans session ouverte, redémarre après un plantage et écoute sur l'IP Tailscale (`http://<machine>.<tailnet>.ts.net:8765`). Les calculs tournent en priorité basse (`Nice=10`) pour que le reste du Pi reste réactif.

Le service tourne depuis un **clone séparé** du dépôt, `~/services/img2svg2gcode`, et pas depuis le dépôt de développement : comme chaque calcul relance `cli.py`, une modification en cours y serait sinon prise en compte immédiatement. Seul le code commité sur `main` est en service. Les travaux sont rangés dans `~/services/img2svg2gcode/travaux/`.

L'installation est décrite en tête du fichier `img2svg2gcode-web.service`. Au quotidien :

```bash
git -C ~/services/img2svg2gcode pull && systemctl --user restart img2svg2gcode-web   # mettre en service les derniers commits
systemctl --user status img2svg2gcode-web
journalctl --user-unit img2svg2gcode-web -f
```

Un redémarrage coupe le calcul en cours, qui apparaît alors comme *interrompu*. Les pages ouvertes se rechargent d'elles-mêmes si `web/` a changé.

Une instance de développement (`uv run web.py`, sur `127.0.0.1`) peut tourner en même temps que le service. Pour l'ouvrir aussi au tailnet, il faut lui donner un autre port : `--hote "$(tailscale ip -4)" --port 8766`.

### Tests

```bash
uv run pytest
```

### Procédure recommandée

1. **Fichiers (E/S)**
   - Cliquer sur *choisir le fichier* pour sélectionner l'image source.
   - Cliquer sur *choisir le dossier* pour sélectionner le dossier de destination (où seront créés les sous-dossiers `1-cmyk` à `8-preview`).

2. **Régler les paramètres** de chaque étape (ou laisser les valeurs par défaut).
   - Le bouton *paramètres … par défaut* d'une étape réinitialise uniquement les curseurs concernés.
   - Le bouton *tous les paramètres par défaut* réinitialise tout.

3. **Choisir la taille finale du dessin** dans le panneau *redimensionner* :
   - Soit en saisissant *largeur* (mm),
   - Soit en saisissant *hauteur* (mm),
   - Soit en saisissant directement le *facteur d'échelle*.
   - Les trois champs se synchronisent automatiquement.

4. **Exécuter le pipeline** :
   - *exécute tout* lance l'ensemble des 8 étapes d'un coup.
   - Chaque panneau a aussi son propre bouton *exécute* pour ne relancer qu'une étape (utile pour itérer sur un paramètre).

5. **Vérifier la prévisualisation** dans `8-preview/compose.png` avant d'envoyer le G-code à la machine.

---

## ⚙️ Description des étapes et paramètres

### 1. Normalisation CMJN
Sépare l'image en 4 canaux et applique le filtre G'MIC `fx_normalize_local`.

| Paramètre | Description | Défaut |
|---|---|---|
| amplitude | force de la normalisation locale | 4.32 |
| rayon | rayon en pixels de la normalisation | 11 |
| lissage moyen | lissage de la composante moyenne | 8.68 |

### 2. Découpage par intensité
Crée plusieurs versions décalées de chaque canal, simulant des couches d'intensité.

| Paramètre | Description | Défaut |
|---|---|---|
| nombre d'images par couleur | nombre de couches générées par canal | 5 |

### 3. Gravure
Filtre G'MIC `fx_engrave` qui transforme les zones sombres en hachures.

| Paramètre | Description | Défaut |
|---|---|---|
| épaisseur des traits | rayon du burin simulé | 0.48 |

### 4. Déformation + dithering
Applique une légère déformation puis un tramage noir/blanc pour binariser. Pas de paramètre exposé.

### 5. Vectorisation
AutoTrace en mode `centerline` : extrait les **lignes médianes** des traits binarisés (idéal pour un tracé au stylo plutôt qu'un remplissage). Pas de paramètre exposé.

### 6. Redimensionnement, nettoyage, optimisation

| Paramètre | Description | Défaut |
|---|---|---|
| largeur / hauteur (mm) | taille finale du dessin physique | — |
| facteur d'échelle | équivalent en multiplicateur | — |
| longueur min des traits (mm) | les segments plus courts sont supprimés | 5 |
| longueur des segments d'approximation (mm) | finesse de la linéarisation des courbes de Bézier | 0.5 |

C'est l'étape la plus calculatoire. Elle **regroupe** tous les SVG d'une même couleur, **nettoie** les segments parasites trop courts, **optimise l'ordre de tracé** par recherche du plus proche voisin (avec un **k-d tree** pour rester rapide même sur >100 000 segments), et **linéarise** les courbes de Bézier en suite de petits segments droits.

Trois fichiers annexes sont générés à côté de chaque SVG :
- `.sens` : sens de parcours de chaque segment (start→end ou end→start)
- `.meme` : `True` si le segment précédent finit exactement où celui-ci commence
- `.meme2` : version étendue après linéarisation des courbes

Ces fichiers sont utilisés par l'étape 7 pour décider quand lever l'outil.

### 7. Génération du G-code

| Paramètre | Description | Défaut |
|---|---|---|
| hauteur de déplacement à vide (mm) | Z lorsque l'outil se déplace sans tracer | 2 |
| hauteur d'écriture (mm) | Z lorsque l'outil trace | -2 |
| inverser l'axe Y (`--inverser-y`) | Y vers le haut, origine en bas à gauche (convention CNC) | non |

Le G-code utilise des coordonnées **absolues** en **millimètres**. À la fin du tracé, l'outil remonte à Z=5 et retourne à l'origine (0, 0).

### 8. Prévisualisation

Génère une **image PNG** par couleur ainsi qu'une **composition CMJN finale** simulant le rendu de la machine. Ne nécessite aucun paramètre obligatoire mais accepte plusieurs options de qualité.

| Paramètre | Description | Défaut |
|---|---|---|
| `dpi` | résolution de l'image de sortie | 150 |
| `marge_mm` | marge blanche autour du dessin (mm) | 10 |
| `epaisseur_trait_mm` | largeur du trait du stylo (mm), convertie selon le dpi | 0.5 |
| `fond` | couleur de fond (`"white"`, `"black"`, hex…) | "white" |
| `afficher_deplacements` | dessine les déplacements à vide en pointillés gris | False |

Cette étape est implémentée par **lecture directe du G-code** : elle parse les commandes `G0`/`G1` et reconstitue la trajectoire en distinguant les mouvements en écriture (Z ≤ 0) des déplacements à vide (Z > 0).

L'option `afficher_deplacements` est particulièrement utile pour **vérifier visuellement la qualité de l'optimisation** du parcours machine (étape 6) : moins il y a de pointillés, plus l'optimisation est efficace.

#### Convention de coordonnées

Par défaut, le G-code garde la convention SVG utilisée tout au long du pipeline (origine en haut à gauche, Y vers le bas). Si votre machine attend la convention CNC classique (Y vers le haut), le dessin sortirait **retourné verticalement** : activez alors l'option d'inversion (`--inverser-y` en ligne de commande, `"gcode_inverser_y": true` dans un fichier de config, ou la case à cocher du panneau G-code). Chaque Y devient `hauteur - Y` et le fichier commence par le commentaire `; axe Y inverse : origine en bas a gauche (convention CNC)`.

La prévisualisation détecte ce commentaire et affiche toujours le dessin à l'endroit.

---

## 🖍️ Mode couleurs (palette de stylos)

Au lieu des 4 encres CMJN, l'image est séparée en **aplats** d'une palette : chaque pixel va à la couleur la plus proche (distance dans l'espace Lab, illuminant D65), ou au **papier** (blanc, jamais tracé). Pas de découpage par intensité : chaque couleur est gravée une seule fois.

### 1. Séparation en couleurs

| Paramètre | Description | Défaut |
|---|---|---|
| palette | couleurs des stylos (`#rrggbb`, 12 au plus) ; vide = palette automatique | vide |
| nombre de couleurs | taille de la palette automatique (k-means, `colormap` de G'MIC) | 5 |
| lissage avant séparation | écart type (px) du lissage bilatéral, qui évite les petits îlots de couleur | 2 |
| agrandissement | agrandit l'image (×1 à ×3, interpolation de Lanczos de G'MIC) avant la séparation | 1 |

**Agrandissement.** La gravure espace ses hachures d'un nombre fixe de pixels : une petite image étirée sur un grand dessin donne peu de traits. Agrandie ×2, elle en donne environ deux fois plus, plus fins (sur un pont de 783 px dessiné sur 290 mm : 42 m de tracé au lieu de 25). La taille du dessin en mm ne change pas : l'étape de redimensionnement compense l'agrandissement, noté dans `palette.json`. En contrepartie, les étapes 2 à 5 prennent environ 4 fois plus de temps à ×2, et l'image agrandie est plafonnée à 25 Mpx. Lanczos suffit : le réseau de neurones de G'MIC (`scale2x_cnn`) donne une image agrandie plus nette, mais le même tracé final après la gravure, pour plusieurs minutes de calcul au lieu d'une seconde.

Dans l'interface web, *reprendre la palette trouvée* copie la palette de la dernière séparation : on peut alors ajuster chaque couleur à ses stylos et relancer.

Dans sa zone, la densité d'une couleur vaut `(100 - L) / (100 - L_ref)`, bornée à [0, 1], où `L_ref` est la luminosité des 2 % de pixels les plus foncés de la zone : un pixel blanc ne reçoit pas d'encre, les plus foncés en reçoivent le maximum. Le dossier contient aussi `aplats.png` (l'image en aplats de la palette), `luminosite.png` (la luminosité L, en 16 bits, pour l'étape suivante) et `palette.json` (couleurs, part de l'image et `L_ref` de chacune).

### 2. Normalisation locale

`fx_normalize_local`, avec les réglages de l'étape 1 du mode CMJN : amplitude (4,32), rayon (11 px) et lissage moyen (8,68). Il étire le contraste de chaque voisinage, ce qui fait ressortir les détails là où la densité varie peu. **Amplitude 0 : pas de normalisation**, les cartes de la séparation passent telles quelles.

Le filtre travaille sur la densité de la couleur calculée sur toute l'image, `(100 - L) / (100 - L_ref)`, comme sur un canal CMJN ; la zone de la couleur est appliquée ensuite, et le papier reste blanc. Appliqué à la carte de la séparation, où chaque zone est entourée de papier blanc, il étirait tout le voisinage des bords jusqu'au noir : un tiers à la moitié de chaque zone saturée, que la gravure laisse vide (elle supprime les zones plates). Il en reste un peu dans les zones très foncées : sur le pont, l'intérieur de l'arche noire de gauche n'est plus hachuré, dès l'amplitude 1,5.

Rayon et lissages sont en pixels de l'image d'origine : avec l'agrandissement, ils sont multipliés d'autant (×2 : rayon de 22 px), pour garder le même effet sur le dessin.

### 3. Gravure

`fx_engrave`, comme l'étape 3 du mode CMJN, avec plus de réglages : épaisseur des traits (0,48), densité des hachures (50), cohérence (18 : à quel point les traits suivent les formes), seuil de hachurage (40 %) et aire minimale des traits (5).

### 4. Tramage

`fx_ditheredbw` seul (sans le `deform` du mode CMJN) : luminosité (-7,8 %), contraste (100 %) et gamma (-9,4 %). Avec un contraste de 100 %, le tramage revient à un seuil que la luminosité déplace.

### 5 à 8. Vectorisation, redimensionnement, G-code, prévisualisation

Identiques aux mêmes étapes du mode CMJN, à une différence près : la **longueur minimale des traits** vaut **1 mm** par défaut (et peut descendre à 0). Le nettoyage porte sur chaque segment produit par AutoTrace, qui découpe ses traits en morceaux d'environ 2 mm : à 5 mm, environ 90 % du dessin disparaissait.

Chaque fichier porte sa couleur dans son nom, `couleur<n>_<rrggbb>` (par exemple `couleur2_63634d.gcode` : stylo n° 2, couleur `#63634d`), de la séparation jusqu'au G-code ; la prévisualisation y lit la couleur de chaque tracé.

---

## 🔬 Détails techniques

### Optimisation du parcours machine (k-d tree)

L'algorithme naïf du plus proche voisin est en O(n²) → impraticable pour de grandes images.

Le code utilise `scipy.spatial.cKDTree` avec :
- **indexation des 2n extrémités** (start + end) de chaque segment ;
- **table de correspondance** pour retrouver à quel segment et à quelle extrémité correspond chaque point ;
- **suppression paresseuse** d'un segment consommé (tableau `disponible[]`) ;
- **reconstruction** du k-d tree dès que la moitié des segments encore disponibles a été consommée : l'arbre ne contient jamais plus de 50 % de "fantômes", ce qui borne le nombre de voisins à examiner.

Complexité finale : **O(n log n)**.

### Performance du pipeline

Mesures sur Raspberry Pi 5 (4 cœurs, paramètres par défaut), sur les 4 images d'exemple (partie gauche des PNG de `exemples/`) :

| étape | dessin 746×746 | montagne 991×628 | pigeon 1058×792 | pont 991×494 |
|---|---|---|---|---|
| 1 à 5 (G'MIC, AutoTrace) | 30.2 s | 31.8 s | 45.0 s | 23.9 s |
| 6 (resize + k-d tree) | 2.9 s | 4.4 s | 6.3 s | 3.3 s |
| 7 (gcode) | 1.3 s | 1.6 s | 2.5 s | 1.3 s |
| 8 (preview) | 6.1 s | 5.6 s | 8.1 s | 5.0 s |
| **total** | **41 s** | **43 s** | **62 s** | **33 s** |

Soit 2,4 à 2,8 fois plus rapide qu'avant les optimisations ci-dessous (99, 114, 171 et 95 s). La gravure G'MIC (étape 3) représente maintenant la moitié du temps : chaque process G'MIC n'utilise qu'un cœur et l'étape est déjà répartie sur tous les cœurs.

**1. Entrées/sorties écrites à la main plutôt que par des bibliothèques génériques.** Le profilage montrait que les étapes 6 et 7 passaient l'essentiel de leur temps à formater et relire des fichiers, pas à calculer :
- étape 6 : `svgpathtools.wsvg` construisait un DOM de ~230 000 `<path>` puis relisait le fichier avec minidom pour l'indenter (> 90 % du temps de l'étape). `_ecrire_svg_segments()` écrit le même fichier octet pour octet, directement ;
- étape 7 : relecture du SVG par svgpathtools/minidom (~50 %) et génération par `gscrib` (~50 %, même avec son type-checking désactivé). Le SVG de l'étape 6 est relu par une expression régulière et le G-code est écrit directement, avec exactement le même formatage des nombres que gscrib (même fichier octet pour octet) ;
- étape 8 : lecture des G-code dans les workers, polylignes plutôt qu'un appel de dessin par segment, composition par `ImageChops.multiply`.

**2. Parallélisation par `ProcessPoolExecutor`.** Les étapes 2 à 8 sont parallélisables :

| Étape | Granularité parallèle | Workers |
|---|---|---|
| 2, 3, 4 (G'MIC) | 1 tâche par fichier | jusqu'à `cpu_count()` |
| 5 (AutoTrace) | 1 tâche par fichier | jusqu'à `cpu_count()` |
| 6 (resize + k-d tree) | 1 tâche par couleur | 4 max |
| 7 (gcode) | 1 tâche par couleur | 4 max |
| 8 (preview) | lecture puis rendu parallèles par couleur, composition séquentielle | 4 max |

Pour les étapes G'MIC, un `initializer=` crée **une seule instance G'MIC** (avec sa bibliothèque standard intégrée) par worker process, qui est ensuite réutilisée pour toutes ses tâches.

### Reproductibilité

Les deux pipelines sont **déterministes** : deux exécutions avec les mêmes réglages donnent des fichiers identiques, octet pour octet. La seule étape aléatoire, la déformation G'MIC `deform` du mode CMJN (étape 4), part d'une graine (`srand`) dérivée du nom de chaque calque (`cyan_34`…) : chaque calque garde sa propre déformation, mais elle est la même d'une exécution à l'autre. Les empreintes de référence de `tests/reference/` vérifient que ces fichiers ne changent pas.

### Format des fichiers de sortie

Pour chaque couleur :
```
6-resize/
    black.svg       ← SVG final (segments uniquement, dans l'ordre optimisé)
    black.sens      ← liste de booléens (sens de parcours par segment)
    black.meme      ← liste de booléens (continuité avec segment précédent)
    black.meme2     ← idem, après linéarisation des Bézier
    cyan.svg
    …

7-gcode/
    black.gcode
    cyan.gcode
    magenta.gcode
    yellow.gcode

8-preview/
    black.png       ← rendu du noir seul
    cyan.png        ← rendu du cyan seul
    magenta.png     ← rendu du magenta seul
    yellow.png      ← rendu du jaune seul
    compose.png     ← composition CMJN finale (aperçu réaliste)
```

---

## 🧰 Architecture du code

```
.
├── img_process.py    ← logique du pipeline (8 étapes en CMJN, 7 en mode couleurs)
├── main.py           ← interface graphique (guizero)
├── web.py            ← interface web : serveur Starlette (API + file d'exécution)
├── web/              ← interface web : page HTML/CSS/JS, sans dépendance
├── cli.py            ← ligne de commande
├── tests/            ← tests pytest (uv run pytest)
└── README.md         ← ce fichier
```

---

## 🖨️ Conseils d'impression

- **Calibrer le Z** soigneusement : la hauteur d'écriture varie selon le stylo. Un test avec un cercle simple est recommandé.
- **Ordre des couleurs** : tracer dans l'ordre **jaune → magenta → cyan → noir** donne en général le meilleur résultat (les pigments les plus opaques en dernier).
- **Adapter `longueur min des traits`** : trop bas → plus long, beaucoup de travail machine; trop haut → perte de détails.
- **Utiliser la prévisualisation** : avant d'envoyer le G-code à la machine, ouvrez `8-preview/compose.png` pour vérifier le rendu et `8-preview/<couleur>.png` pour repérer d'éventuels artefacts couche par couche.
- **Vérifier l'efficacité de l'optimisation** : lancez la prévisualisation avec `--afficher-deplacements` pour visualiser les trajets à vide ; un dessin bien optimisé doit présenter peu de longues lignes pointillées.

---

## 📝 Licence

GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007

---

## 🤝 Crédits

- **G'MIC** : [Traitement d'images](https://gmic-py.readthedocs.io/en/latest/) - <https://gmic.eu> - <https://doi.org/10.21105/joss.06618>
- **AutoTrace** : [AutoTrace pour Python](https://github.com/lemonyte/pyautotrace)
- **svgpathtools** : [Outils pour manipuler les objets SVG, courbes de Bézier...](https://github.com/mathandy/svgpathtools)
- **guizero** : [Interface graphiques faciles et rapides](https://lawsie.github.io/guizero/)

---

*Pipeline développé pour la reproduction artistique d'images photographiques au traceur en quadrichromie.*