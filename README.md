# img2svg2gcode

Une **toile à nœuds**, dans le navigateur, qui transforme des images et des **objets 3D** (STL, OBJ, glTF, texturés ou non) en **G-code** pour un traceur à stylos (plotter, AxiDraw, petite CNC…). On y compose librement des filtres G'MIC, la vectorisation, le G-code et des outils d'image Venice, reliés par des flèches, comme sur un tableau Excalidraw.

Chaque image a **sa toile** : elle s'ouvre avec la seule image, et l'on y ajoute des **branches**, chacune tirée d'un modèle. Deux modèles reprennent les pipelines d'origine :

- **CMJN** : une gravure tramée en quatre encres (cyan, magenta, jaune, noir) ;
- **Couleurs** : des aplats d'une **palette de stylos**, trouvée automatiquement ou imposée.

Trois autres partent de la 3D : **Traits 3D** (un fichier STL, OBJ ou glTF, qui a sa toile lui aussi, dessiné au trait), **Couleurs et traits 3D** (l'image de l'objet, sa texture ou ses couleurs, en aplats d'un stylo chacun, et ses arêtes au trait par-dessus) et **Relief en traits** (le relief d'une image, en lignes parallèles). Les siens se définissent en sélectionnant des nœuds.

---

## 🎨 Principe

Une toile est un graphe de **nœuds** (une action et ses réglages) reliés par des **flèches**. Une flèche transporte une **liste de calques** : des images accompagnées de métadonnées (l'encre qui les tracera, le niveau de découpage, la luminosité de référence d'une couleur…). Un nœud de filtre s'applique à chaque calque reçu : une seule chaîne traite les quatre encres CMJN ou toutes les couleurs d'une palette.

Pour traiter une couleur à part, on branche une de ses sorties : la séparation en couleurs a une sortie par couleur (*couleur 1*, *couleur 2*…), la séparation CMJN une par encre, et le nœud **Choisir des calques** garde certains calques d'une liste par leur rang (« 2, 4-5 »). Les branches se rejoignent sur une entrée qui accepte plusieurs flèches, dans l'ordre choisi : le nœud G-code produit toujours un fichier par encre.

**Retouche à la main.** Le nœud du même nom a un bouton « Retoucher… » qui ouvre l'image reçue (les nœuds d'avant doivent être calculés). Outils : gomme et « restaurer » (pinceaux), lasso pour effacer ou rendre une zone entourée, « ne garder que » (tout est effacé sauf les zones entourées). Après une séparation, la retouche vise toutes les couches ou une seule, montrée par-dessus les autres pâlies. Molette ou deux doigts : zoom ; clic droit, espace ou « Déplacer » : déplacer ; [ et ] : taille de la gomme. Chaque coup de gomme s'annule comme le reste de la toile. Les retouches sont rangées dans les réglages du nœud, en proportion de l'image : elles suivent un changement de résolution en amont, pas un changement de cadrage. Ce qui est effacé devient blanc (transparent si l'image l'est) ; « adoucir les bords » floute la limite.

**Détourage par marques et colorisation par taches.** Les filtres interactifs « Extract Foreground » et « Colorize » de G'MIC, dont la fenêtre ne peut pas s'ouvrir ici (G'MIC tourne sans écran sur les machines de calcul). Les marques se peignent dans une fenêtre de la page, comme la retouche (mêmes gestes, même Annuler), qui montre l'aperçu du résultat à chaque geste : la même propagation que G'MIC (`watershed`), calculée dans le navigateur sur l'image réduite à 1024 px. Le nœud refait ensuite le calcul de G'MIC à pleine résolution. **Détourer…** : quelques traits « garder » sur le sujet et « enlever » sur le fond (ou des zones entourées au lasso) ; le bord exact suit les contours de l'image. Ce qui est enlevé devient transparent ou blanc ; le masque est aussi une sortie. **Colorier…** : des taches de couleur sur un dessin au trait (ou une photo en noir et blanc) s'étendent jusqu'aux traits ; une pipette reprend une couleur de l'aperçu. Le nœud donne l'image colorisée, ses aplats et une zone par couleur, nommée comme une encre, prête pour le remplissage et le G-code de son stylo.

**Palette et noms des stylos.** Un nœud **Palette** donne une liste de couleurs (12 au plus), chacune avec le nom du stylo qui la trace (facultatif : « feutre rouge », « Bic vert »). Elle se compose à la main (sélecteur, pipette sur l'image branchée) ou, vide, se tire de l'image branchée comme le fait la séparation automatique (k-means en Lab ; le papier blanc, les couleurs presque blanches et le transparent d'une image détourée mis à part ; « figer la palette trouvée » la recopie pour la retoucher). Branchée sur la **Séparation en couleurs**, elle remplace sa palette et son nombre de couleurs (grisés dans l'inspecteur) : une sortie par couleur de la palette ; sur la **Colorisation**, ses couleurs sont proposées en tête du nuancier de « Colorier… ». Le nom du stylo suit les calques de sa couleur jusqu'au **G-code**, qui l'écrit dans son en-tête (`; stylo: feutre rouge`) : la page du traceur le propose et compte la longueur écrite par stylo (usure). **Mes palettes** (bouton du nœud) garde des palettes pour toutes les toiles : en charger une recopie ses couleurs dans le nœud (une palette retouchée plus tard ne change pas les toiles qui l'ont chargée).

Les entrées et sorties sont typées (images, luminosité 16 bits, tracés SVG, G-code) : on ne peut brancher que des données compatibles.

Une image transparente (un détourage de Venice…) arrive dans les nœuds de calcul posée sur du blanc, le papier : ce qui reste sous la transparence n'est ni filtré ni tracé. Les nœuds Venice la reçoivent telle quelle, comme l'entrée « détourages » d'Arrière-plan, qui s'en sert de masque.

### Les nœuds

| Catégorie | Nœuds |
|---|---|
| Entrées | **Image** : une image de la bibliothèque, redressée (EXIF), posée sur du blanc si elle est transparente, réduite si elle est grande |
| 3D | **Objet 3D** (un fichier STL, OBJ ou glTF, et ses textures ; voir plus bas), **Relief 3D** (une image en relief, la hauteur selon la luminosité), **3D en traits** (arêtes vives et contours, tranches à densité réglable, fil de fer, ombres en hachures ; traits cachés retirés et donnés à part ; fenêtre « Orienter… »), **Image d'un objet 3D** (l'objet vu sous un angle, avec sa texture ou ses couleurs, éclairé ou non ; sa profondeur et son masque), **Vue 3D** (une vue, et sa lumière, partagée par plusieurs nœuds 3D qui restent superposés) |
| Séparation | **Séparation CMJN** (+ normalisation locale), **Niveaux** (découpage par intensité), **Déformation et tramage**, **Séparation en couleurs** (palette k-means ou imposée), **Palette** (des couleurs nommées par leur stylo, à la main ou tirées d'une image ; voir plus haut), **Normalisation par couleur**, **Colorisation par taches** (un dessin au trait colorié à partir de quelques taches, une zone par couleur ; voir plus haut) |
| Calques | **Choisir des calques**, **Fusionner des calques** (regrouper des couleurs en moins de stylos), **Agrandir (sans IA)** (bords lisses, gratuit), **Recaler sur une image** (même scène, autre cadrage : échelle et décalage trouvés par les bords, recadrée au cadre de la référence), **Arrière-plan d'un détourage** (l'original sans le sujet détouré par Venice, blanc à sa place, et le masque du sujet), **Seuil** (noir et blanc pur, avant la vectorisation d'un dessin au trait), **Retouche à la main** (une gomme passée dans une fenêtre, à la souris ou au doigt : ce qui est effacé devient du papier ; voir plus haut), **Détourage par marques** (le sujet détouré à partir de quelques traits « garder » et « enlever », gratuit ; voir plus haut) |
| Tracé | **Vectorisation** (AutoTrace, lignes médianes : précision, lissage, angles, lignes droites), **Contours** (Potrace, bord des zones noires), **Remplissage** (lignes, hachures, courbes de niveau ou lignes de pente dans les zones, selon la luminosité), **Taille du dessin** (une taille pour le G-code et le Remplissage), **G-code** (taille du dessin, nettoyage, parcours optimisé, place sur la feuille : G-code « prêt » pour le traceur), **Rendu du G-code** (aperçu de chaque encre et superposition ; couleur et largeur du trait réglables pour chaque G-code reçu ; dessin SVG en mm, un calque par G-code) |
| Venice | **Générer**, **Modifier** (avec images de référence), **Agrandir**, **Détourer** : appels payants, voir plus bas |
| G'MIC | **les 1 137 filtres** du greffon G'MIC (ceux de GIMP, filtres de la communauté compris), dont une quarantaine qui **composent plusieurs images** (voir [G'MIC](#gmic)), et une **commande G'MIC libre** |

### Une image, une toile, des branches

L'accueil montre les images qui ont une toile (la vignette est toujours l'image de départ), puis, repliées, les autres images de la bibliothèque. Envoyer une image, ou en toucher une, ouvre sa toile : au départ son seul nœud **Image**, qu'on ne peut ni supprimer ni changer d'image ; le nom de la toile est celui de l'image (renommer l'une renomme l'autre). Une image déjà dans la bibliothèque n'y est pas ajoutée une seconde fois : on retrouve sa toile. Supprimer une image supprime sa toile et ses résultats.

**＋ Branche** ajoute les nœuds d'un modèle, branchés sur le nœud sélectionné (par exemple une vectorisation, pour essayer un autre G-code), sinon sur le nœud de départ ; seuls les modèles qui reçoivent ce qu'il produit sont proposés. La branche arrive sous les précédentes, dans un **cadre** à son nom (« CMJN », « CMJN 2 »…) : déplacer le cadre déplace la branche, et son titre entre dans le nom des fichiers G-code.

### Les modèles

```
CMJN :     Image → Séparation CMJN → Niveaux → Gravure (fx_engrave) → Déformation et tramage
                 → Vectorisation → G-code → Rendu
Couleurs : Image → Séparation en couleurs → Normalisation par couleur → Gravure (fx_engrave)
                 → Tramage (fx_ditheredbw) → Vectorisation → G-code → Rendu
```

**Mes modèles** : sélectionner des nœuds (ou un cadre), puis « Enregistrer comme modèle… » (menu, ou panneau de la sélection) garde ces nœuds, leurs réglages, les flèches entre eux et les notes choisies, sans les résultats ni l'image de la toile. Les flèches qui arrivent de l'extérieur (de l'image, ou d'un nœud pour une branche partielle) deviennent l'**entrée** du modèle : elles doivent toutes venir d'une même sortie. « ＋ Branche » propose ensuite le modèle à côté de CMJN et Couleurs, sur toutes les toiles. Ce qui dépend de l'image d'origine reste à revoir : les couleurs trouvées par la séparation automatique (et donc les regroupements et les styles du Rendu, rangés sous leur nom), et les nœuds Venice sont à relancer (payants). Même nom : le modèle est remplacé après confirmation ; renommer et supprimer depuis la fenêtre de « ＋ Branche ».

Entre deux nœuds, les images passent par des PNG 8 ou 16 bits, comme dans GIMP : les modèles gardent les frontières des étapes d'origine, ce qui leur fait produire exactement les mêmes fichiers que l'ancien pipeline.

**Séparation CMJN** : amplitude (4,32), rayon (11 px) et lissage moyen (8,68) de `fx_normalize_local`. **Niveaux** : nombre de couches par encre (5). **Gravure** : épaisseur des traits (0,48), densité, cohérence, seuil, aire minimale… (tous les réglages de `fx_engrave`).

**Séparation en couleurs** : chaque pixel va à la couleur la plus proche (distance Lab, illuminant D65) ou au **papier**, jamais tracé. Réglages : palette (`#rrggbb`, 12 au plus ; vide = automatique), nombre de couleurs (5), lissage avant séparation (2 px), agrandissement (×1 à ×3). La gravure espace ses hachures d'un nombre fixe de pixels : agrandie ×2, une petite image donne environ deux fois plus de traits, plus fins, pour un dessin de même taille (calcul environ 4 fois plus long ; image agrandie plafonnée à 25 Mpx). Dans sa zone, la densité d'une couleur vaut `(100 - L) / (100 - L_ref)`, où `L_ref` est la luminosité des 2 % de pixels les plus foncés de la zone. Le panneau du nœud permet de reprendre la palette trouvée pour l'ajuster à ses stylos. Un nœud **Palette** branché sur son entrée *palette* remplace la palette et le nombre de couleurs, avec le nom de chaque stylo.

**Normalisation par couleur** : `fx_normalize_local` sur la densité de chaque couleur calculée sur toute l'image, la zone de la couleur appliquée ensuite (le papier reste blanc). Amplitude 0 : pas de normalisation. Rayon et lissages suivent l'agrandissement.

**G-code** : la taille du dessin se donne par sa largeur ou sa hauteur en mm, ou en mm par pixel de l'image d'origine. Longueur minimale des traits (1 mm ; les traits plus courts sont supprimés), longueur des segments d'approximation des courbes (0,5 mm), jonction des traits proches (0,5 mm : quand le trait suivant commence à moins de 0,5 mm de la fin du précédent, le stylo reste posé et trace un petit pont droit au lieu de se lever ; cela supprime environ un tiers des levées sur les dessins essayés ; à garder sous la largeur du trait du stylo, 0 pour ne jamais joindre). Branché sur son entrée *taille*, un nœud **Taille du dessin** remplace ses réglages de taille (grisés dans l'inspecteur). Un fichier par encre, **« prêt » pour le traceur** : la page du traceur le charge tel quel, sans le préparer, et n'y règle plus que la hauteur du stylo et la vitesse, en direct (voir `moteur/traceur.py`) :

- **place** : la feuille (A3 par défaut, A4 ou A5, portrait ou paysage) est calée au coin avant gauche du traceur ; le dessin part du coin bas gauche de la feuille, à la **marge** choisie (0 mm par défaut). Un dessin qui dépasse de la feuille est refusé ;
- **repère du traceur** : millimètres, coordonnées absolues, origine au coin avant gauche, Y vers le fond (le Y du SVG est retourné), tout dans la zone de 418 × 472 mm (un arrondi qui en sort est ramené sur le bord) ;
- **stylo** : deux hauteurs seulement, levé (+3) et posé (−3), que la page remplace par celles du stylo du jour ; poser en `G1 Z-3 F2200`, l'**avance d'écriture** (3500 mm/min par défaut, au plus 12000) sur le premier segment de chaque trait, lever et déplacements à vide en `G0` ; à la fin, le parc (`G0 X2 Y470`) et `M2` ;
- **en-tête** : `; traceur5: 1`, le nom du stylo s'il est donné (nœud Palette), la couleur et le **bilan** (commandes, longueurs écrite et à vide, posers du stylo, durée estimée, cadre de ce qui est écrit), calculé comme le fait la page du traceur.

Les G-code se téléchargent un par un ou en zip sous le nom `<dessin>_<branche>_<couleur>_<vitesse>.gcode` (la toile pour dessin, le cadre du nœud G-code pour branche, par exemple `pont_CMJN_00aeef_3500.gcode` ; sans cadre, pas de branche ; deux nœuds G-code dans la même branche : son identifiant en plus), avec `; source: <toile>` dans l'en-tête. Le bouton **Envoyer au traceur** les dépose directement dans la page du traceur (groupe « G-code prêts pour le traceur ») : son adresse se donne au serveur par `IMG2SVG2GCODE_TRACEUR` (`http://<hôte>:<port>`), et le bouton n'apparaît que si elle l'est.

**Remplissage** : remplit les zones fermées d'un tracé (la sortie de *Contours*, règle pair-impair : un trou reste vide) de **lignes**, de **hachures** (deux directions), de **courbes de niveau** de la luminosité ou de **lignes de pente** (perpendiculaires aux courbes de niveau : elles suivent les volumes, régulièrement espacées, plus serrées dans le sombre ; là où la luminosité ne varie presque pas, elles prennent l'orientation choisie). L'image branchée sur l'entrée *luminosité* (la photo, la carte d'une couleur…) est mise à la taille des zones ; plus elle est sombre, plus le remplissage est serré : **par zone** (un espacement par zone, entre celui du noir et celui du clair, d'après sa luminosité moyenne) ou **par paliers** (comme une gravure : chaque palier plus sombre ajoute des lignes entre les précédentes, ou l'autre direction des hachures). Au-dessus d'une luminosité choisie, rien n'est tracé ; le contour des zones est tracé ou non. L'entrée *taille* (le nœud Taille du dessin, branché aussi sur le G-code) donne les espacements en mm. Les courbes de niveau, les lignes de pente et les contours sont écrits en morceaux droits d'au moins 1,05 mm : le nettoyage du G-code doit rester à 1 mm ou moins.

**Convention de coordonnées** : le Y du G-code monte vers le fond du traceur, à l'inverse du SVG ; le rendu le sait (`; traceur5:` en tête du fichier) et montre toujours le dessin à l'endroit.

**Rendu** : un PNG par encre et la superposition (`compose.png`), d'après le G-code lui-même. Réglages : dpi (150), marge (10 mm), largeur du trait (0,5 mm), déplacements à vide en pointillés (pour juger l'optimisation du parcours). Il écrit aussi `dessin.svg`, à télécharger : le dessin à sa taille réelle en mm, marge comprise, avec un calque Inkscape par G-code reçu, dans l'ordre, fait d'un seul tracé de sa couleur et de sa largeur (sans les déplacements à vide).

### Exécution et cache

Pas d'aperçu en direct : on lance **Tout exécuter** (tous les nœuds terminaux), ou **Exécuter jusqu'ici** sur un nœud, qui recalcule d'abord ce dont il dépend.

Chaque nœud a une **empreinte** : son type et sa version, ses réglages, les empreintes de ses entrées (dans l'ordre) et les versions des bibliothèques (G'MIC, AutoTrace…). Un résultat n'est recalculé que si l'empreinte a changé : modifier la gravure ne recalcule que la gravure et ce qui suit. États d'un nœud : *à jour*, *périmé* (réglages ou entrées changés), *jamais calculé*, *incomplet* (une entrée n'est pas branchée).

Les calculs passent par une file d'attente et s'exécutent un par un. Dans un calcul, les nœuds qui ne dépendent pas les uns des autres tournent **en même temps** : chaque nœud prêt reçoit au moins un cœur, puis les cœurs restants vont à ceux qui savent les occuper (un processus par calque, et pour G'MIC plusieurs cœurs par filtre). Sur une toile de 37 nœuds en 8 branches, le calcul passe de 145 à 44 s, avec les mêmes fichiers. `IMG2SVG2GCODE_COEURS` limite les cœurs donnés aux calculs (par défaut tous ; 1 : un nœud à la fois). Dans le journal, chaque ligne d'un nœud commence par `[nœud]`. Chaque nœud tourne dans son propre processus, que l'on peut annuler ; après un échec, plus rien ne démarre, et les nœuds déjà lancés finissent. Ces processus sont des copies d'un **lanceur** qui a chargé le moteur (numpy, scipy, G'MIC, AutoTrace…) une fois pour toutes : un nœud démarre en quelques millisecondes au lieu d'environ 1,5 s, soit 30 % de temps en moins sur une toile de 37 nœuds. Le lanceur garde environ 130 Mo de mémoire après le premier calcul ; `IMG2SVG2GCODE_LANCEUR=0` revient à un nouveau Python par nœud. Un arrêt brutal ne laisse jamais de résultat partiel. On garde le résultat courant de chaque nœud et ses 3 précédents.

Les calculs sont **déterministes** : mêmes réglages, mêmes fichiers octet pour octet. La déformation du mode CMJN part d'une graine dérivée du nom de chaque calque ; les filtres G'MIC aléatoires ont un réglage *graine*.

### Plusieurs machines

D'autres machines du réseau peuvent prêter leurs cœurs : le serveur leur envoie des nœuds par ssh. Leur liste va dans `~/.config/img2svg2gcode/machines.toml` (hors du dépôt ; voir `moteur/machines.py` pour tous les réglages) :

```toml
[[machine]]
nom = "serveur"
locale = true          # le serveur calcule aussi (sinon : seulement les autres)

[[machine]]
nom = "pc"
ssh = "pc-du-salon"    # hôte ssh, clé sans mot de passe
poste = "~/img2svg2gcode-calcul"
vitesse = 2            # les nœuds vont d'abord aux machines rapides
```

- Le serveur installe lui-même le **poste de calcul** de chaque machine : copie de son code (même version), environnement Python par uv (il faut `uv` et `rsync` sur la machine), puis un lanceur qui garde la connexion ssh ouverte. Après un déploiement, les postes se mettent à jour d'eux-mêmes.
- Toutes les 30 s, il relève les cœurs libres de chaque machine : ses cœurs, moins `reserve` (1 par défaut, laissé à qui l'utilise), moins ce qu'elle fait d'autre.
- Pour chaque nœud envoyé, il copie ses entrées sur la machine (rsync), et rapatrie son résultat. Le journal et l'annulation passent par la connexion.
- Une machine qui s'éteint en plein calcul : son nœud repart ailleurs. Sans machine libre, le calcul attend.
- Les résultats d'une machine x86 et d'un Raspberry Pi ont la même empreinte ; les fichiers G'MIC sont identiques, ceux d'AutoTrace diffèrent dans les derniers chiffres des coordonnées (rendu identique à 0,01 % des pixels près).

### La toile, à la souris comme au doigt

- glisser le fond : déplacer la vue ; molette ou pincement : zoomer ;
- double-clic ou double-toucher le fond : ajouter un nœud (recherche dans tout le catalogue) ;
- toucher une sortie puis une entrée (ou glisser de l'une à l'autre) : brancher une flèche ; lâcher sur le fond : ajouter un nœud déjà branché ;
- appui long ou clic droit : menu (exécuter, dupliquer, copier…) ;
- notes de texte et cadres de regroupement ; sélection multiple, copier-coller, annuler et rétablir.

Les réglages, les entrées (et leur ordre) et les résultats du nœud sélectionné s'affichent dans un panneau à droite, ou en bas sur téléphone. La toile s'enregistre d'elle-même ; si un autre appareil l'a modifiée entre-temps, la page propose de recharger la toile ou de la remplacer par sa version.

### Objets 3D en traits

Un fichier **STL** (binaire ou ASCII), **OBJ**, **GLB** ou **glTF** se dépose sur l'accueil comme une image (256 Mo par envoi et 2 millions de triangles au plus) : il rejoint les **objets 3D**, communs à toutes les toiles, et sa **toile** s'ouvre, partie de son nœud **Objet 3D** (protégé comme le nœud Image ; renommer la toile renomme l'objet). Ses sommets sont soudés, et l'axe choisi monte (Z pour la CAO et les STL, Y pour les OBJ et les glTF). Un objet texturé (un scan, un modèle peint) vient avec ses **textures** : un OBJ avec son `.mtl` et ses images, déposés ensemble ou dans un `.zip` ; un `.gltf` avec son `.bin` et ses images ; un `.glb` les contient. S'il en manque, la page le dit, et le nœud Objet 3D les ajoute ensuite (« Ajouter la texture… » : le `.mtl`, les images ou un `.zip` ; une image seule, sans `.mtl`, habille tout l'objet). Les couleurs des matériaux et celles des sommets (`v x y z r g b`, `COLOR_0`) sont lues aussi ; un glTF compressé (Draco, meshopt) est refusé. **Relief 3D** fait d'une image une grille de points dont la hauteur suit la luminosité. Les deux s'enchaînent sur **3D en traits**, qui écrit de vrais segments (pas une image à revectoriser) :

- **vue** : tourner, incliner, pencher, perspective (angle de champ ; 0 : vue parallèle, comme un dessin technique) ; le cadrage est automatique. La fenêtre **« Orienter… »** montre le fil de fer de l'objet, qu'on fait rouler au doigt ou à la souris dans tous les sens, comme une boule (Maj : dix fois plus fin ; « garder l'objet droit » : tourner de côté et incliner seulement ; deux doigts : pencher, zoomer ; vues toutes faites : face, côté, dessus, trois quarts) ; « Appliquer » écrit la vue dans les réglages (Ctrl+Z la remet) ;
- **traits** : arêtes vives (angle minimal réglable) et contours, comme un dessin technique ; **tranches** parallèles posées sur la surface, à **densité réglable** (lignes, colonnes, grille, courbes de niveau, ou les trois à la fois ; sur un relief, l'effet « Unknown Pleasures ») ; fil de fer (toutes les arêtes) ; ou contour seul ;
- **ombres en hachures** : selon une lumière réglable, chaque palier plus sombre ajoute des hachures croisées ; sur le même stylo que les traits, ou sur un stylo à part ;
- **traits cachés** retirés, et donnés sur la sortie *traits cachés* (pour un autre stylo, plus clair, ou rien).

Les traits cachés se calculent avec un tampon de profondeur exact (en numpy : l'`object3d` de G'MIC, essayé d'abord, met devant à tort de grands triangles en lame, fréquents dans les fichiers de CAO), puis chaque trait est lu tous les 0,5 px. Les segments bout à bout sont réunis en polylignes, écrites en morceaux d'au moins 1,05 mm : branchée sur l'entrée *taille*, la **Taille du dessin** du G-code donne les millimètres (sans elle, 200 mm de large sont supposés), et le nettoyage du G-code ne perd rien. Si le G-code trace plus petit que prévu (la Taille du dessin branchée sur l'un des deux nœuds seulement) ou que son nettoyage dépasse les morceaux, il prévient : une partie des traits serait perdue. Il en va de même pour le Remplissage. Sur le Raspberry Pi, une pièce de CAO de 600 triangles se dessine en une demi-seconde, un STL de 220 000 triangles (11 Mo) en 6 s, lecture comprise ; un dessin de plus de 400 000 segments est refusé (moins de tranches, ou un autre style).

### Image d'un objet 3D

Le nœud **Image d'un objet 3D** donne l'objet vu sous un angle, en image (elle va dans tout ce qui prend une image : Couleurs, CMJN, Palette, G'MIC, AutoTrace…) :

- **rendu** : couleurs éclairées (la texture, ou la couleur des matériaux, et une lumière réglable, plus une lumière ambiante), couleurs seules (la texture telle quelle, pour un scan qui porte déjà ses ombres), ou gris éclairé (la forme seule, pour un STL) ;
- la **vue** de 3D en traits, avec la fenêtre « Orienter… », et le même cadrage : avec la même vue, l'image tombe exactement sous les traits ;
- fond blanc, noir ou transparent, bords adoucis (2 × 2 points par pixel, réglable) ;
- deux sorties de plus : la **profondeur** (le plus proche en blanc : pour un Relief 3D vu de la caméra, ou un filtre) et le **masque** de l'objet.

**Vue partagée** : un nœud **Vue 3D** branché sur plusieurs nœuds 3D en traits et Image d'un objet 3D remplace leurs réglages de vue (grisés, comme la taille du G-code par la Taille du dessin) et, s'il la partage, leur lumière : les ombres hachurées tombent sur les ombres de l'image. La vue changée dans le nœud ou dans « Orienter… » de n'importe lequel d'entre eux les change tous, qui restent superposés. « Orienter… » propose de « partager la vue avec » les autres nœuds du même objet : il crée la Vue 3D et la branche ; le modèle « Couleurs et traits 3D » en a une d'emblée.

La texture est lue au point qui tombe sous chaque pixel, la perspective prise en compte, et réduite d'abord si elle est bien plus fine que l'image (une texture de scan de 8192 px sur une image de 2000 px scintillerait). Sur le Raspberry Pi, un scan de 240 000 triangles et deux textures de 4096 px donne une image de 2000 px en 17 s.

### La bibliothèque d'images

Toutes les toiles partagent une bibliothèque : on y envoie des images (glisser-déposer, sélection ou collage), et les images produites par Venice y entrent d'elles-mêmes. Une image qui sert dans une autre toile (référence d'un nœud Venice, par exemple) ne peut pas être supprimée.

**Coller une image** (Ctrl+V) : une capture d'écran, une image copiée d'une page ou d'un logiciel, ou un fichier copié.
- Sur l'accueil, elle ouvre sa toile, comme un fichier déposé.
- Sur une toile, elle va dans le nœud Image sélectionné, sinon dans un nouveau nœud Image (l'image de départ de la toile ne change pas). Sans image dans le presse-papiers, Ctrl+V colle les nœuds copiés, comme avant.
- Dans les réglages d'un nœud Image et dans la fenêtre « Choisir une image », une zone de collage sert au doigt : appui long, puis « Coller ».

Une image copiée sans nom (« image.png ») prend un nom daté : « image collée le 29 déc. 2026 à 15:32 ». La page, servie en HTTP simple, ne peut pas lire le presse-papiers d'elle-même : seul le geste de coller lui donne l'image.

---

## 💸 Nœuds Venice (payants)

Les nœuds **Générer**, **Modifier**, **Agrandir** et **Détourer** appellent l'API d'images de [Venice](https://venice.ai), qui est payante. Les réglages proposés suivent le catalogue des modèles de Venice : formats, résolutions, qualités, nombre d'images de référence et coût estimé de chaque modèle.

- **Confirmation** : avant tout appel payant, la page affiche le coût estimé de chaque nœud, la dépense du jour et le quota Venice restant. Rien ne part sans confirmation, et le calcul s'arrête avant un appel qui dépasserait le montant confirmé (plus d'images à traiter que prévu, par exemple).
- **Crédit restant** : en haut de l'accueil, et dans le panneau de la toile quand rien n'est sélectionné, avec la dépense du jour. Il se compose des DIEM du jour (1 DIEM = 1 $, renouvelés chaque jour à l'heure indiquée) et du crédit payant en dollars, qui ne se renouvelle pas.
- **Jamais de relance d'elle-même** : quand ses réglages ou ses entrées changent, un nœud payant garde son dernier résultat (*entrées modifiées*) et les nœuds suivants continuent de s'en servir. Il ne repart que si on le relance soi-même.
- **Plafonds** : `IMG2SVG2GCODE_PLAFOND_JOUR` limite la dépense du jour (2 $ par défaut ; négatif : sans plafond), d'après le relevé local `depenses.jsonl` ; `IMG2SVG2GCODE_RESERVE_DIEM` garde une réserve sur le quota Venice du jour (0,5 DIEM par défaut).
- Chaque image reçue entre d'abord dans la **bibliothèque** : payée, elle est gardée même si la suite échoue ou si l'on annule.
- La **clé d'API** se dépose dans `~/.config/img2svg2gcode/venice.env` (la clé seule, `chmod 600`), ou se donne par `VENICE_API_KEY` / `VENICE_API_KEY_FILE`. Seul le serveur la lit : les nœuds payants s'exécutent dans le serveur, et les processus de calcul ne la voient jamais. Elle ne doit jamais être commitée.
- Un calcul fait uniquement d'appels Venice passe par une seconde file d'attente : il n'attend pas la fin d'une longue gravure.
- **Créer une image avec Venice** (accueil) : le formulaire du nœud Générer, dans une fenêtre ; les images reçues entrent dans la bibliothèque, et chacune ouvre sa toile. Il s'appuie sur une toile cachée (`generation`), exécutée comme les autres (mêmes confirmations et plafonds).

---

## 📦 Installation

[uv](https://docs.astral.sh/uv/getting-started/installation/) installe Python et les dépendances :

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
```

| Paquet | Rôle |
|---|---|
| `gmic` (gmic-py) | filtres G'MIC, avec la bibliothèque standard et les filtres de la communauté intégrés |
| `pyautotrace` | vectorisation AutoTrace |
| `potracer` | contours Potrace (en Python pur) |
| `contourpy` | courbes de niveau du Remplissage |
| `numpy`, `pillow`, `scipy` | images, calcul, k-d tree du parcours machine |
| `svgpathtools` | lecture des SVG d'AutoTrace et de Potrace, courbes de Bézier |
| `starlette`, `uvicorn` | serveur web |
| `requests` | API Venice |

Sur Raspberry Pi (aarch64), `pyautotrace` n'a pas de wheel précompilée : `uv sync` le compile (quelques dizaines de secondes). `gmic` vient de `roues/` : le module gmic-py officiel compilé avec OpenMP (voir [G'MIC](#gmic)). Sur x86_64, il contient ses bibliothèques ; sur ARM, il utilise celles du système :

```bash
sudo apt install libgomp1 libpng16-16 libjpeg62-turbo libtiff6 libfftw3-double3 libx11-6
```

---

## 🚀 Utilisation

### Interface web

```bash
uv run web.py                                       # http://127.0.0.1:8765
uv run web.py --hote "$(tailscale ip -4)"           # ouverte au tailnet
uv run web.py --port 8766 --donnees /tmp/essai      # autre port, autres données
```

Les **données** (toiles, bibliothèque, objets 3D, modèles et palettes enregistrés, relevé des dépenses Venice) sont rangées dans `~/.local/share/img2svg2gcode`, hors du dépôt : un `git clean` ne peut pas effacer des images payées. `--donnees` ou `IMG2SVG2GCODE_DONNEES` en choisissent un autre.

Après une mise à jour du serveur, une page restée ouverte le détecte et se recharge d'elle-même.

### Sécurité

- Le serveur n'accepte que les connexions du **tailnet** Tailscale (et de la machine elle-même s'il écoute en local). Il n'y a **pas d'authentification** : c'est le tailnet qui en tient lieu.
- Il n'accepte que les noms d'hôte attendus : son adresse d'écoute, `localhost`, les noms MagicDNS de la machine (lus auprès de Tailscale au démarrage) et ceux de `--hotes` / `IMG2SVG2GCODE_HOTES`.
- Toute requête qui modifie quelque chose doit porter l'en-tête `X-Atelier: 1`, qu'une page d'un autre site ne peut pas envoyer, et un corps JSON.
- ⚠️ La **commande G'MIC libre** exécute n'importe quelle commande G'MIC, qui peut lire et écrire des fichiers et lancer des programmes : quiconque atteint le serveur peut exécuter du code sur la machine. **Ne jamais l'exposer hors du tailnet** (pas de `tailscale funnel` sans authentification).

### Service permanent sur le Raspberry Pi

L'interface tourne en continu comme service utilisateur systemd (`img2svg2gcode-web.service`) : elle démarre au boot sans session ouverte, redémarre après un plantage et écoute sur l'IP Tailscale, port 8765. Les calculs tournent en priorité basse (`Nice=10`) pour garder le Pi réactif.

Le service tourne depuis un **clone séparé** du dépôt, `~/services/img2svg2gcode` : seul le code commité sur `main` est en service. L'installation est décrite en tête du fichier `img2svg2gcode-web.service`. Au quotidien :

```bash
cd ~/services/img2svg2gcode && git pull && uv sync --frozen && systemctl --user restart img2svg2gcode-web
systemctl --user status img2svg2gcode-web
journalctl --user-unit img2svg2gcode-web -f
```

Un redémarrage coupe le calcul en cours, qui apparaît alors comme *interrompu*. Une instance de développement peut tourner en même temps sur un autre port (`--port 8766`) avec ses propres données (`--donnees`).

### Ligne de commande

```bash
uv run cli.py creer -m couleurs -e photo.jpg -r separation.nombre=4 -r gcode.taille_valeur=250  # une branche
uv run cli.py executer <toile>                  # tous les nœuds terminaux
uv run cli.py executer <toile> --noeud gravure  # un nœud et ce dont il dépend
uv run cli.py --help
```

`creer` ajoute une branche du modèle à la toile de l'image (créée au besoin) : elles s'ouvrent aussi dans la page. Les nœuds payants ne s'exécutent que depuis la page, qui fait confirmer leur coût.

### Anciens travaux

L'ancienne interface rangeait chaque image dans un dossier `travaux/<id>/` (image, paramètres, étapes `1-cmyk` à `8-preview`). `cli.py convertir` en fait des toiles du modèle de leur mode, avec les mêmes réglages :

```bash
uv run cli.py convertir --travaux ~/services/img2svg2gcode/travaux --a-blanc   # rapport seul
uv run cli.py convertir --travaux ~/services/img2svg2gcode/travaux
```

Leur image entre dans la bibliothèque (deux travaux de la même image : deux branches de sa toile), et leur G-code et leur aperçu déjà produits sont copiés tels quels (*anciens résultats* dans le panneau de la toile). Les travaux en mode couleurs faits avant la normalisation reçoivent une amplitude de 0, comme à l'époque. Une seconde conversion ne refait pas les travaux déjà convertis (`conversions.json`). Le dossier `travaux/` n'est pas modifié.

### Une toile par image (fusion)

Avant les branches, une image pouvait avoir plusieurs toiles. `cli.py fusionner` en fait une seule toile par image, d'identifiant celui de l'image :

```bash
uv run cli.py fusionner --a-blanc   # rapport seul (préparé puis effacé)
uv run cli.py fusionner
```

Chaque ancienne toile devient une branche (un cadre à son nom, ou « branche du JJ/MM HH:MM »), placée sous la précédente ; leurs nœuds Image de l'image deviennent le nœud `image`. Les résultats sont repris par liens physiques (les empreintes ne dépendent pas des identifiants des nœuds) : rien n'est recalculé, et les images Venice payées restent. Avant de remplacer quoi que ce soit, chaque nœud est vérifié : un résultat à jour doit le rester, un résultat payé ne doit pas changer ; sinon rien n'est fait. Les anciens dossiers sont gardés dans `toiles-avant-fusion/`, et une toile sans image y est mise de côté. Arrêter le serveur pendant la fusion.

---

## 🔬 Détails techniques

### Optimisation du parcours machine (k-d tree)

L'algorithme naïf du plus proche voisin est en O(n²), impraticable pour de grandes images. Le nœud G-code utilise `scipy.spatial.cKDTree` :

- **indexation des 2n extrémités** (début et fin) de chaque segment ;
- **table de correspondance** pour retrouver le segment et l'extrémité de chaque point ;
- **suppression paresseuse** d'un segment consommé (tableau `disponible[]`) ;
- **reconstruction** de l'arbre dès que la moitié des segments encore disponibles a été consommée : il ne contient jamais plus de 50 % de « fantômes ».

Complexité finale : **O(n log n)**.

### Performances

Sur Raspberry Pi 5 (4 cœurs, réglages par défaut), un modèle CMJN complet prend de 33 à 62 s sur les images de `exemples/` (environ 1 Mpx), dont la moitié pour la gravure G'MIC. Les filtres travaillent pixel par pixel : une photo de téléphone de 12,5 Mpx (3072 × 4080) a pris 19 minutes, dont 15 pour la gravure. Le nœud Image réduit donc les grandes images (côté le plus long à 2000 px par défaut ; 0 : taille d'origine). Cette réduction change aussi le rendu : l'espacement des hachures est fixé en pixels.

Les filtres G'MIC et AutoTrace traitent les calques en parallèle (un processus par calque, jusqu'au nombre de cœurs), avec une seule instance G'MIC par processus. Chaque filtre G'MIC utilise en plus plusieurs cœurs (OpenMP) : « engrave » sur une seule image va 2,25 fois plus vite sur les 4 cœurs d'un Raspberry Pi 5, 3,5 fois plus vite sur un Ryzen à 8 fils. Le SVG et le G-code sont écrits et relus directement (sans bibliothèque générique), avec le même formatage des nombres que `gscrib`.

### G'MIC

G'MIC s'exécute avec la bibliothèque standard intégrée à gmic-py (3.6.3), filtres de la communauté compris : moteur et filtres ont toujours la même version. Le catalogue des filtres (`moteur/noeuds/catalogue_gmic.json`) est produit par la commande `parse_gui` de G'MIC, qui décrit chaque filtre comme le greffon de GIMP ; chaque filtre y est essayé une fois avec ses réglages par défaut. Un filtre qui échoue sur une image seule est réessayé avec deux, puis trois images : beaucoup de filtres de fusion ne déclarent pas qu'ils en prennent plusieurs (dans GIMP, l'utilisateur choisit les calques). Ceux qui échouent encore sont écartés (filtres interactifs, filtres qui téléchargent…). Une valeur par défaut hors de ses bornes est ramenée dedans, comme le fait le greffon de GIMP. Deux filtres interactifs ont leur nœud, qui se peint dans la page : Extract Foreground (**Détourage par marques**) et Colorize (**Colorisation par taches**). Après une mise à jour de gmic-py : `uv run cli.py catalogue-gmic`.

**Composer plusieurs images.** Les filtres à plusieurs calques reçoivent toute la liste de leur entrée, dans l'ordre des flèches (↑ ↓ dans l'inspecteur) : pour composer deux images, ajouter un second nœud Image (une autre image de la bibliothèque) et brancher les deux. Fusion : Blend [Standard] (modes de fusion), [Seamless] (incrustation sans couture), [Edges], [Average All], [Median], [Fade], [Multiscale], Spatial Blend Multi-Layers, Half & Half. Assemblage : Montage, Layers to Tiles, Pack, Pack Sprites. Couleurs d'une image sur l'autre : Transfer Colors [Histogram], [PCA], [Variational] et [Curves], Apply External CLUT, CLUT from After - Before Layers. Style d'une image sur l'autre : Stylize. Passage d'une image à l'autre (une dizaine d'images intermédiaires) : Morph Layers, Spatial Transition, Fade Layers. Fusion d'expositions : Exfusion3 (trois images). La plupart acceptent des tailles différentes ; sinon, Recaler sur une image ou Agrandir les égalisent. Certains rendent aussi l'image de référence : Choisir des calques garde celle qu'on veut. La commande G'MIC libre reçoit elle aussi toute la liste.

Le module gmic-py officiel est compilé sans OpenMP : chaque filtre n'y utilise qu'un cœur. Le projet utilise à sa place la même version compilée avec OpenMP par `roues/construire_gmic.py` (source officielle vérifiée, bibliothèque standard reprise à l'identique du module officiel) : `roues/gmic-…-linux_aarch64.whl` compilé sur un Raspberry Pi (il faut g++, cmake, ninja et `libpng-dev zlib1g-dev libjpeg-dev libtiff-dev libfftw3-dev libx11-dev`), et `roues/gmic-…-manylinux_2_34_x86_64.whl` compilé avec `--manylinux` dans le conteneur des modules officiels (podman), selon leur recette. Les fichiers produits sont identiques octet pour octet. G'MIC avec OpenMP bloque les processus créés par copie (fork) d'un processus où il a déjà tourné : il ne tourne donc que dans les processus de calcul, jamais dans celui d'un nœud ni dans celui des tests (une garde de `tests/conftest.py` y veille).

---

## 🧰 Code

```
.
├── web.py              ← serveur : API, files d'attente des calculs, sécurité
├── web/                ← page : toile, panneaux, bibliothèque (JavaScript sans dépendance ni compilation)
├── cli.py              ← ligne de commande
├── moteur/             ← toiles, empreintes, exécution, résultats, bibliothèque, objets 3D (maillages), conversion
│   ├── noeuds/         ← types de nœuds (sources, séparations, calques, tracé, 3D, G'MIC, Venice)
│   └── venice/         ← client Venice, catalogue des modèles, garde-fous de dépense
├── modeles/            ← modèles de branche (CMJN, couleurs, traits 3D, couleurs et traits 3D, relief)
├── img_process.py      ← algorithmes : séparations, G'MIC, AutoTrace, G-code, rendu
└── tests/              ← tests pytest
```

### Tests

```bash
uv run pytest
```

- `tests/reference/` : empreintes de chaque fichier produit par les modèles sur sept cas (CMJN, couleurs, palette imposée, ×2, sans normalisation, Y inversé…), le contrat de non-régression du moteur. Après une mise à jour volontaire des bibliothèques : `uv run python -m tests.reference.cas`.
- Un test vérifie que le code d'un type de nœud ne change pas sans que sa version soit montée (sinon d'anciens résultats seraient réutilisés en silence). Après avoir monté une version : `uv run cli.py versions-noeuds`.
- Venice est toujours remplacé par un faux client dans les tests : aucun appel réel.
- Le dépôt est public : un test vérifie qu'aucun fichier suivi par git ne contient d'adresse du tailnet ni de clé.

---

## 🖨️ Conseils d'impression

- **Calibrer le Z** soigneusement : la hauteur d'écriture varie selon le stylo. Un test avec un cercle simple est recommandé.
- **Ordre des couleurs** : tracer dans l'ordre **jaune → magenta → cyan → noir** donne en général le meilleur résultat (les pigments les plus opaques en dernier).
- **Longueur minimale des traits** : trop basse, beaucoup de petits traits et de travail machine ; trop haute, perte de détails.
- **Regarder le rendu** avant d'envoyer le G-code : la superposition, puis chaque encre seule pour repérer d'éventuels artefacts.
- **Juger l'optimisation du parcours** avec *afficher les déplacements à vide* : un dessin bien optimisé présente peu de longues lignes pointillées.

---

## 📝 Licence

GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007

---

## 🤝 Crédits

- **G'MIC** : [gmic-py](https://gmic-py.readthedocs.io/en/latest/) - <https://gmic.eu> - <https://doi.org/10.21105/joss.06618>
- **AutoTrace** : [AutoTrace pour Python](https://github.com/lemonyte/pyautotrace)
- **Potrace** : [potracer, Potrace en Python](https://github.com/tatarize/potrace) - <https://potrace.sourceforge.net>
- **svgpathtools** : [outils pour les SVG et les courbes de Bézier](https://github.com/mathandy/svgpathtools)
- **Venice** : [API d'images](https://docs.venice.ai)
