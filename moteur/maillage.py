"""Maillages 3D : lecture des fichiers STL (binaires ou ASCII), OBJ (et leurs
matériaux .mtl) et glTF (.glb, .gltf), soudure des sommets, arêtes, caméra et
aperçus.

Un maillage est un couple (sommets (n, 3) float64, triangles (m, 3) int32),
axe Z vers le haut. Tout est fait avec numpy : aucune dépendance de plus.

Un objet texturé a en plus, par triangle, ses trois coins dans la texture
(`triangles_uv`, indices dans `uv` : (s, t) de 0 à 1, t vers le bas comme
les lignes d'une image) et son matériau (`materiau`, indice dans la liste
des matériaux : couleur et nom du fichier de texture) ; et parfois une
couleur par sommet. Les couleurs sont en sRGB, de 0 à 1.

Caméra (la même formule dans la page, web/js/orienter.js) : le maillage est
centré et ramené dans une sphère de rayon 1, puis tourné de l'azimut autour
de Z, incliné de l'élévation autour de X, et tourné du roulis autour de
l'axe de la vue (Y) : R = Ry(roulis) · Rx(élévation) · Rz(azimut). Après
rotation, X va vers la droite, Y s'éloigne de l'œil et Z monte ; à l'écran,
x = X et y = −Z (vers le bas). Avec une perspective (angle de champ φ),
l'œil est à la distance d = 1 / sin(φ / 2) du centre et x, y sont
multipliés par d / (d + Y).
"""

import base64
import json
import math
import re
import struct
import urllib.parse
from pathlib import Path

import numpy as np

TRIANGLES_MAX = 2_000_000
SOUDURE = 1e-7            # sommets confondus à moins de SOUDURE × diagonale de la boîte
SEGMENTS_APERCU = 40_000  # au plus, dans apercu3d.bin (fenêtre « Orienter… »)
SEGMENTS_VIGNETTE = 8_000  # au plus, dans l'aperçu SVG d'un objet (accueil, choix d'un objet)
MAGIQUE_APERCU = b"A3D1"
AXES_HAUT = ("z", "y", "x")
EXTENSIONS_IMAGES = ("jpg", "jpeg", "png", "webp", "bmp", "tga", "tif", "tiff")
GRIS = (0.8, 0.8, 0.8)  # couleur d'un objet sans couleur ni texture


class Annexes:
    """Fichiers qui accompagnent un objet (.mtl, images de texture, .bin d'un
    glTF), retrouvés par leur nom sans tenir compte du dossier ni de la
    casse : `fichiers` ({nom: octets}) et ceux du dossier `dossier`."""

    def __init__(self, fichiers=None, dossier=None):
        self._fichiers = {}
        for nom, contenu in (fichiers or {}).items():
            self._fichiers[nom_annexe(nom).lower()] = (nom_annexe(nom), contenu)
        if dossier is not None and Path(dossier).is_dir():
            for chemin in sorted(Path(dossier).iterdir()):
                if chemin.is_file() and not chemin.name.startswith("."):
                    self._fichiers.setdefault(chemin.name.lower(), (chemin.name, chemin))

    def noms(self):
        return sorted(nom for nom, _ in self._fichiers.values())

    def nom(self, reference):
        """Nom du fichier qui répond à `reference`, ou None."""
        trouve = self._fichiers.get(nom_annexe(reference).lower())
        return trouve[0] if trouve else None

    def lire(self, reference):
        trouve = self._fichiers.get(nom_annexe(reference).lower())
        if trouve is None:
            return None
        return trouve[1].read_bytes() if isinstance(trouve[1], Path) else trouve[1]


def nom_annexe(nom):
    """Nom sûr (sans dossier) d'un fichier annexe, ou d'une référence vers lui
    dans un .mtl ou un glTF (« textures\\Bois 01.JPG » → « Bois 01.JPG »)."""
    nom = str(nom).replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"[^\w .,()+-]", "_", nom).strip(" .")[:120]


def extension(nom):
    return nom.rsplit(".", 1)[-1].lower() if "." in nom else ""


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def lire(donnees, nom=""):
    """(sommets, triangles, format) d'un fichier STL, OBJ ou glTF, sommets
    soudés. `ValueError` (message clair) s'il est illisible, vide ou trop gros."""
    objet = lire_complet(donnees, nom)
    return objet["sommets"], objet["triangles"], objet["format"]


def format_du_fichier(donnees, nom=""):
    ext = extension(nom)
    if donnees[:4] == b"glTF" or ext == "glb":
        return "glb"
    if ext == "gltf":
        return "gltf"
    if ext == "obj" or (ext != "stl" and _ressemble_a_obj(donnees)):
        return "obj"
    return "stl"


def lire_complet(donnees, nom="", annexes=None):
    """Tout ce qu'on sait lire d'un fichier STL, OBJ (avec ses .mtl et ses
    textures, trouvés dans `annexes`) ou glTF : dictionnaire `sommets`,
    `triangles` (soudés), `format`, et pour un objet texturé ou coloré `uv`,
    `triangles_uv` (-1 : coin sans coordonnées de texture), `materiau`,
    `materiaux` ([{nom, couleur (sRGB) ou None, texture (nom du fichier) ou
    None, teinte : couleur qui multiplie la texture (glTF) ou None}]), `couleurs` (par sommet, ou None) ; `images` : textures
    intégrées au fichier ({nom: octets}, glTF) ; `manquants` : fichiers
    annexes nommés par l'objet mais absents."""
    annexes = annexes or Annexes()
    format_ = format_du_fichier(donnees, nom)
    if format_ in ("glb", "gltf"):
        brut = _lire_gltf(donnees, annexes)
    elif format_ == "obj":
        brut = _materiaux_obj(_lire_obj(donnees), annexes)
    else:
        faces = _lire_stl(donnees)
        brut = {"points": faces.reshape(-1, 3), "triangles": np.arange(len(faces) * 3, dtype=np.int64).reshape(-1, 3)}
    points, triangles = brut["points"], brut["triangles"]
    if not len(triangles):
        raise ValueError("fichier sans triangle")
    if len(triangles) > TRIANGLES_MAX:
        raise ValueError(f"{len(triangles)} triangles : {TRIANGLES_MAX:,} au plus".replace(",", " "))
    if not np.isfinite(points).all():
        raise ValueError("coordonnées invalides (infinies ou non numériques)")
    sommets, triangles, gardes, vers = souder(points, triangles, details=True)
    if not len(triangles):
        raise ValueError("aucun triangle d'aire non nulle")
    objet = {"sommets": sommets, "triangles": triangles, "format": format_, "uv": None, "triangles_uv": None,
             "materiau": None, "materiaux": brut.get("materiaux") or [], "couleurs": None,
             "images": brut.get("images") or {}, "manquants": brut.get("manquants") or []}
    if brut.get("uv") is not None and (brut["triangles_uv"][gardes] >= 0).any():
        objet["uv"] = brut["uv"].astype(np.float32)
        objet["triangles_uv"] = brut["triangles_uv"][gardes].astype(np.int32)
    if brut.get("materiau") is not None:
        objet["materiau"] = brut["materiau"][gardes].astype(np.int32)
    if brut.get("couleurs") is not None:
        couleurs = np.full((len(sommets), 3), np.nan, np.float32)
        connus = vers >= 0
        couleurs[vers[connus]] = brut["couleurs"][connus]
        objet["couleurs"] = np.nan_to_num(couleurs, nan=1.0)
    return objet


def _ressemble_a_obj(donnees):
    tete = donnees[:4096]
    return not tete.lstrip().startswith(b"solid") and re.search(rb"(?m)^\s*v\s", tete) is not None


def _lire_stl(donnees):
    """Faces (m, 3, 3) d'un STL. Binaire si la taille vaut 84 + 50 m (même
    si l'en-tête commence par « solid », ce que font des logiciels), sinon
    ASCII."""
    if len(donnees) >= 84:
        compte = struct.unpack_from("<I", donnees, 80)[0]
        if 84 + 50 * compte == len(donnees):
            if compte > TRIANGLES_MAX:
                raise ValueError(f"{compte} triangles : {TRIANGLES_MAX:,} au plus".replace(",", " "))
            enregistrement = np.dtype([("normale", "<f4", 3), ("sommets", "<f4", (3, 3)), ("attribut", "<u2")])
            return np.frombuffer(donnees, dtype=enregistrement, count=compte, offset=84)["sommets"].astype(np.float64)
    texte = donnees.decode("latin-1")
    if not texte.lstrip().startswith("solid"):
        raise ValueError("ce n'est ni un STL (binaire ou ASCII) ni un OBJ")
    nombres = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", texte)
    if not nombres or len(nombres) % 3:
        raise ValueError("STL ASCII illisible : il faut trois sommets par facette")
    try:
        points = np.array(nombres, dtype=np.float64)
    except ValueError:
        raise ValueError("STL ASCII illisible : coordonnée non numérique") from None
    return points.reshape(-1, 3, 3)


def _lire_obj(donnees):
    """Un OBJ : lignes `v` (et leur couleur `v x y z r g b`), `vt`, `f`
    (formes `a`, `a/b`, `a//c`, `a/b/c`, indices négatifs comptés depuis la
    fin ; faces à n côtés découpées en éventail), `usemtl` et `mtllib` ; les
    normales sont ignorées. Retourne {points, triangles, uv, triangles_uv,
    materiau, noms_materiaux, mtllib, couleurs}."""
    points, couleurs, coords, faces, coins, materiaux = [], [], [], [], [], []
    noms, mtllib, courant = {}, [], -1
    for ligne in donnees.decode("utf-8", errors="replace").splitlines():
        champs = ligne.split()
        if not champs:
            continue
        tete = champs[0]
        if tete == "v":
            if len(champs) < 4:
                raise ValueError(f"OBJ : sommet incomplet ({ligne[:40]!r})")
            points.append(champs[1:4])
            couleurs.append(champs[4:7] if len(champs) >= 7 else None)
        elif tete == "vt":
            coords.append((champs[1:3] + ["0"])[:2] if len(champs) >= 2 else ["0", "0"])
        elif tete == "f":
            indices, textures = [], []
            for champ in champs[1:]:
                parties = champ.split("/")
                try:
                    i = int(parties[0])
                    t = int(parties[1]) if len(parties) > 1 and parties[1] else None
                except ValueError:
                    raise ValueError(f"OBJ : face illisible ({ligne[:40]!r})") from None
                i = i - 1 if i > 0 else len(points) + i
                if not 0 <= i < len(points):
                    raise ValueError(f"OBJ : face vers un sommet inconnu ({ligne[:40]!r})")
                if t is not None:
                    t = t - 1 if t > 0 else len(coords) + t
                    if not 0 <= t < len(coords):
                        t = None
                indices.append(i)
                textures.append(-1 if t is None else t)
            for k in range(1, len(indices) - 1):
                faces.append((indices[0], indices[k], indices[k + 1]))
                coins.append((textures[0], textures[k], textures[k + 1]))
                materiaux.append(courant)
            if len(faces) > TRIANGLES_MAX:
                raise ValueError(f"plus de {TRIANGLES_MAX:,} triangles".replace(",", " "))
        elif tete == "usemtl":
            nom = ligne.strip()[6:].strip()
            courant = noms.setdefault(nom, len(noms))
        elif tete == "mtllib":
            reste = ligne.strip()[6:].strip()
            mtllib += [reste] if reste.lower().endswith(".mtl") and reste.count(".mtl") == 1 else reste.split()
    if not points:
        raise ValueError("OBJ sans sommet")
    try:
        sommets = np.array(points, dtype=np.float64)
        uv = np.array(coords, dtype=np.float64).reshape(-1, 2) if coords else None
    except ValueError:
        raise ValueError("OBJ : coordonnée non numérique") from None
    colores = None
    if couleurs and all(c is not None for c in couleurs):
        try:
            colores = np.array(couleurs, dtype=np.float64)
            if colores.max(initial=0) > 1:  # 0 à 255
                colores = colores / 255
            colores = np.clip(colores, 0, 1)
        except ValueError:
            colores = None
    triangles = np.array(faces, dtype=np.int64).reshape(-1, 3)
    if uv is not None:
        uv = np.column_stack([uv[:, 0], 1 - uv[:, 1]])  # t vers le bas
    return {"points": sommets, "triangles": triangles, "uv": uv,
            "triangles_uv": np.array(coins, dtype=np.int64).reshape(-1, 3) if uv is not None else None,
            "materiau": np.array(materiaux, dtype=np.int64), "noms_materiaux": list(noms), "mtllib": mtllib,
            "couleurs": colores}


def lire_mtl(texte):
    """Matériaux d'un fichier .mtl : {nom: {"couleur": [r, g, b] (Kd) ou
    None, "texture": référence du fichier (map_Kd) ou None}}."""
    materiaux, courant = {}, None
    for ligne in texte.splitlines():
        champs = ligne.split()
        if not champs:
            continue
        tete = champs[0].lower()
        if tete == "newmtl":
            courant = materiaux.setdefault(ligne.strip()[6:].strip(), {"couleur": None, "texture": None})
        elif courant is None:
            continue
        elif tete == "kd" and len(champs) >= 4:
            try:
                courant["couleur"] = [min(1.0, max(0.0, float(v))) for v in champs[1:4]]
            except ValueError:
                pass
        elif tete == "map_kd" and len(champs) >= 2:
            courant["texture"] = _fichier_map(champs[1:])
    return materiaux


def _fichier_map(champs):
    """Nom de fichier d'une ligne `map_Kd [options] fichier` (options -o, -s,
    -t : jusqu'à trois nombres ; -mm : deux ; les autres : une valeur)."""
    i = 0
    while i < len(champs) - 1 and champs[i].startswith("-"):
        option = champs[i].lower()
        i += 1
        if option in ("-o", "-s", "-t"):
            n = 0
            while n < 3 and i < len(champs) - 1 and re.fullmatch(r"[-+]?[\d.]+(e[-+]?\d+)?", champs[i]):
                i, n = i + 1, n + 1
        else:
            i += 2 if option == "-mm" else 1
    return " ".join(champs[i:]) or None


def _materiaux_obj(obj, annexes):
    """Les matériaux d'un OBJ, d'après ses .mtl (`annexes`). Sans .mtl, une
    seule image envoyée avec l'objet habille tout l'objet."""
    manquants, definis, trouve_mtl = [], {}, False
    for reference in obj["mtllib"]:
        contenu = annexes.lire(reference)
        if contenu is None:
            manquants.append(nom_annexe(reference))
            continue
        trouve_mtl = True
        definis.update(lire_mtl(contenu.decode("utf-8", errors="replace")))
    if not obj["mtllib"]:  # pas de mtllib : un .mtl envoyé avec l'objet sert quand même
        for nom in annexes.noms():
            if extension(nom) == "mtl":
                trouve_mtl = True
                definis.update(lire_mtl(annexes.lire(nom).decode("utf-8", errors="replace")))
    noms = obj["noms_materiaux"] or [""]
    materiau = np.where(obj["materiau"] < 0, 0, obj["materiau"]) if obj["noms_materiaux"] else np.zeros(len(obj["triangles"]), np.int64)
    if obj["noms_materiaux"] and (obj["materiau"] < 0).any():  # des faces avant le premier usemtl
        noms = [""] + noms
        materiau = obj["materiau"] + 1
    materiaux = []
    for nom in noms:
        defini = definis.get(nom) or {}
        texture = None
        if defini.get("texture"):
            texture = annexes.nom(defini["texture"])
            if texture is None:
                manquants.append(nom_annexe(defini["texture"]))
        materiaux.append({"nom": nom, "couleur": defini.get("couleur"), "texture": texture})
    images = [nom for nom in annexes.noms() if extension(nom) in EXTENSIONS_IMAGES]
    if obj["uv"] is not None and not trouve_mtl and not any(m["texture"] for m in materiaux) and len(images) == 1:
        for m in materiaux:
            m["texture"] = images[0]
        manquants = []
    return {**obj, "materiau": materiau, "materiaux": materiaux, "manquants": sorted(set(manquants))}


# ---------------------------------------------------------------------------
# glTF 2.0 (.glb, ou .gltf et ses fichiers)
# ---------------------------------------------------------------------------
COMPOSANTES_GLTF = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
TAILLES_GLTF = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
COMPRESSIONS_GLTF = {"KHR_draco_mesh_compression": "Draco", "EXT_meshopt_compression": "meshopt"}
TYPES_IMAGES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


def lineaire_vers_srgb(c):
    c = np.clip(np.asarray(c, dtype=np.float64), 0, 1)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def _lire_gltf(donnees, annexes):
    """Un glTF 2.0 : les primitives en triangles de la scène, placées par la
    hiérarchie des nœuds ; coordonnées de texture (TEXCOORD), couleurs des
    sommets (COLOR_0) ; matériaux : couleur de base et sa texture."""
    binaire = None
    if donnees[:4] == b"glTF":
        version, total = struct.unpack_from("<II", donnees, 4)
        if version != 2:
            raise ValueError(f"glTF version {version} : seule la version 2 est lue")
        document, position = None, 12
        while position + 8 <= min(total, len(donnees)):
            longueur, genre = struct.unpack_from("<I4s", donnees, position)
            morceau = memoryview(donnees)[position + 8:position + 8 + longueur]
            if genre == b"JSON":
                document = json.loads(bytes(morceau))
            elif genre == b"BIN\x00" and binaire is None:
                binaire = morceau
            position += 8 + longueur + (-longueur % 4)
        if document is None:
            raise ValueError("GLB sans description JSON")
    else:
        try:
            document = json.loads(donnees.decode("utf-8"))
        except ValueError:
            raise ValueError("glTF illisible (JSON invalide)") from None
    if not isinstance(document, dict) or "asset" not in document:
        raise ValueError("ce n'est pas un glTF")
    for extension_, nom in COMPRESSIONS_GLTF.items():
        if extension_ in (document.get("extensionsRequired") or []) + (document.get("extensionsUsed") or []):
            raise ValueError(f"glTF compressé ({nom}) : réexporte-le sans compression")
    manquants = []

    def tampon(i):
        info = document["buffers"][i]
        uri = info.get("uri")
        if uri is None:
            if binaire is None:
                raise ValueError("GLB sans données binaires")
            return binaire
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        contenu = annexes.lire(urllib.parse.unquote(uri))
        if contenu is None:
            raise ValueError(f"glTF : le fichier « {nom_annexe(urllib.parse.unquote(uri))} » manque "
                             "(l'envoyer avec le .gltf, ou dans un .zip)")
        return contenu
    tampons = {}

    def vue(i):
        info = document["bufferViews"][i]
        if info["buffer"] not in tampons:
            tampons[info["buffer"]] = tampon(info["buffer"])
        debut = info.get("byteOffset", 0)
        return tampons[info["buffer"]], debut, info.get("byteLength", 0), info.get("byteStride")

    def accesseur(i):
        info = document["accessors"][i]
        if "sparse" in info:
            raise ValueError("glTF : accesseurs « sparse » non lus")
        type_ = np.dtype(COMPOSANTES_GLTF[info["componentType"]])
        n, compte = TAILLES_GLTF.get(info["type"], 0), int(info["count"])
        if not n:
            raise ValueError(f"glTF : type d'accesseur inattendu ({info['type']})")
        if "bufferView" not in info:
            return np.zeros((compte, n))
        octets, debut, longueur, pas = vue(info["bufferView"])
        debut += info.get("byteOffset", 0)
        pas = pas or type_.itemsize * n
        if compte and debut + (compte - 1) * pas + type_.itemsize * n > len(octets):
            raise ValueError("glTF : données hors de leur tampon")
        valeurs = np.ndarray((compte, n), type_, buffer=octets, offset=debut, strides=(pas, type_.itemsize)).astype(np.float64)
        if info.get("normalized") and type_.kind in "iu":
            valeurs = np.maximum(valeurs / np.iinfo(type_).max, -1.0)
        return valeurs

    # matériaux : couleur de base (facteur linéaire → sRGB) et texture
    images = {}

    def image(indice_texture):
        textures = document.get("textures") or []
        if not 0 <= indice_texture < len(textures):
            return None
        info_texture = textures[indice_texture]
        source = info_texture.get("source")
        for ext in (info_texture.get("extensions") or {}).values():
            source = ext.get("source", source) if isinstance(ext, dict) else source
        liste = document.get("images") or []
        if source is None or not 0 <= source < len(liste):
            return None
        info = liste[source]
        if "bufferView" in info:
            octets, debut, longueur, _ = vue(info["bufferView"])
            nom = f"image_{source}.{TYPES_IMAGES.get(info.get('mimeType'), 'png')}"
            images.setdefault(nom, bytes(octets[debut:debut + longueur]))
            return nom
        uri = info.get("uri") or ""
        if uri.startswith("data:"):
            type_ = uri[5:].split(";", 1)[0]
            nom = f"image_{source}.{TYPES_IMAGES.get(type_, 'png')}"
            images.setdefault(nom, base64.b64decode(uri.split(",", 1)[1]))
            return nom
        trouve = annexes.nom(urllib.parse.unquote(uri))
        if trouve is None:
            manquants.append(nom_annexe(urllib.parse.unquote(uri)))
        return trouve

    materiaux, details = [], []
    for info in document.get("materials") or []:
        pbr = info.get("pbrMetallicRoughness") or {}
        facteur = pbr.get("baseColorFactor") or [1, 1, 1, 1]
        texture = pbr.get("baseColorTexture") or {}
        nom = image(texture["index"]) if "index" in texture else None
        couleur = [round(float(v), 6) for v in lineaire_vers_srgb(facteur[:3])]
        materiaux.append({"nom": str(info.get("name") or f"matériau {len(materiaux) + 1}"), "couleur": couleur,
                          "texture": nom, "teinte": couleur if nom and couleur != [1.0, 1.0, 1.0] else None})
        transformation = (texture.get("extensions") or {}).get("KHR_texture_transform")
        details.append({"coords": int((transformation or {}).get("texCoord", texture.get("texCoord", 0))),
                        "transformation": transformation})
    defaut = len(materiaux)
    materiaux.append({"nom": "sans matériau", "couleur": [1.0, 1.0, 1.0], "texture": None})
    details.append({"coords": 0, "transformation": None})

    # la scène : nœuds racines, puis leurs enfants (matrice ou T · R · S)
    noeuds = document.get("nodes") or []
    scenes = document.get("scenes") or []
    if scenes:
        racines = scenes[document.get("scene", 0) if 0 <= document.get("scene", 0) < len(scenes) else 0].get("nodes") or []
    else:
        enfants = {e for n in noeuds for e in n.get("children") or []}
        racines = [i for i in range(len(noeuds)) if i not in enfants]
    points, triangles, uv, couleurs, materiau = [], [], [], [], []
    total, pile, vus = 0, [(i, np.eye(4)) for i in reversed(racines)], 0
    while pile:
        indice, parent = pile.pop()
        vus += 1
        if vus > 100_000 or not 0 <= indice < len(noeuds):
            raise ValueError("glTF : hiérarchie de nœuds invalide")
        noeud = noeuds[indice]
        monde = parent @ _matrice_gltf(noeud)
        pile += [(e, monde) for e in reversed(noeud.get("children") or [])]
        if "mesh" not in noeud:
            continue
        for primitive in document["meshes"][noeud["mesh"]].get("primitives") or []:
            mode = primitive.get("mode", 4)
            attributs = primitive.get("attributes") or {}
            if mode not in (4, 5, 6) or "POSITION" not in attributs:
                continue
            p = accesseur(attributs["POSITION"])[:, :3]
            p = p @ monde[:3, :3].T + monde[:3, 3]
            indices = (accesseur(primitive["indices"])[:, 0].astype(np.int64) if "indices" in primitive
                       else np.arange(len(p)))
            t = _triangles_gltf(indices, mode)
            if len(t) and (t.min() < 0 or t.max() >= len(p)):
                raise ValueError("glTF : triangle vers un sommet inconnu")
            m = primitive.get("material", defaut)
            m = m if 0 <= m < defaut else defaut
            coords = attributs.get(f"TEXCOORD_{details[m]['coords']}")
            u = accesseur(coords)[:, :2] if coords is not None else np.full((len(p), 2), np.nan)
            if coords is not None and details[m]["transformation"]:
                u = _transformer_uv(u, details[m]["transformation"])
            c = (lineaire_vers_srgb(accesseur(attributs["COLOR_0"])[:, :3]) if "COLOR_0" in attributs
                 else np.full((len(p), 3), np.nan))
            points.append(p)
            triangles.append(t + total)
            uv.append(u)
            couleurs.append(c)
            materiau.append(np.full(len(t), m, np.int64))
            total += len(p)
            if sum(len(x) for x in triangles) > TRIANGLES_MAX:
                raise ValueError(f"plus de {TRIANGLES_MAX:,} triangles".replace(",", " "))
    if not points:
        raise ValueError("glTF sans triangle")
    points, triangles = np.concatenate(points), np.concatenate(triangles)
    uv, couleurs = np.concatenate(uv), np.concatenate(couleurs)
    triangles_uv = np.where(np.isnan(uv[triangles]).any(axis=(1, 2))[:, None], -1, triangles)
    avec_couleurs = not np.isnan(couleurs).all()
    return {"points": points, "triangles": triangles, "uv": np.nan_to_num(uv) if (triangles_uv >= 0).any() else None,
            "triangles_uv": triangles_uv, "materiau": np.concatenate(materiau), "materiaux": materiaux,
            "couleurs": np.nan_to_num(couleurs, nan=1.0) if avec_couleurs else None, "images": images,
            "manquants": sorted(set(manquants))}


def _matrice_gltf(noeud):
    if "matrix" in noeud:
        return np.array(noeud["matrix"], dtype=np.float64).reshape(4, 4).T  # rangée par colonnes
    x, y, z, w = noeud.get("rotation", (0, 0, 0, 1))
    rotation = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    matrice = np.eye(4)
    matrice[:3, :3] = rotation * np.array(noeud.get("scale", (1, 1, 1)), dtype=np.float64)
    matrice[:3, 3] = noeud.get("translation", (0, 0, 0))
    return matrice


def _triangles_gltf(indices, mode):
    if mode == 4:
        return indices[:len(indices) // 3 * 3].reshape(-1, 3)
    if len(indices) < 3:
        return np.empty((0, 3), np.int64)
    k = np.arange(len(indices) - 2)
    if mode == 5:  # bande : un triangle sur deux à l'envers
        pair = k % 2 == 0
        return np.column_stack([indices[k], np.where(pair, indices[k + 1], indices[k + 2]),
                                np.where(pair, indices[k + 2], indices[k + 1])])
    return np.column_stack([np.full(len(k), indices[0]), indices[k + 1], indices[k + 2]])  # éventail


def _transformer_uv(uv, transformation):
    """KHR_texture_transform : décalage, rotation, échelle."""
    sx, sy = transformation.get("scale", (1, 1))
    r = float(transformation.get("rotation", 0))
    ox, oy = transformation.get("offset", (0, 0))
    u, v = uv[:, 0] * sx, uv[:, 1] * sy
    return np.column_stack([math.cos(r) * u + math.sin(r) * v + ox, -math.sin(r) * u + math.cos(r) * v + oy])


def souder(points, triangles, details=False):
    """Sommets confondus (à SOUDURE × diagonale près) réunis ; triangles
    dégénérés (deux sommets confondus, aire nulle) et doublons retirés.
    Retourne (sommets float64, triangles int32) ; avec `details`, aussi les
    indices des triangles gardés et, pour chaque point, son sommet (-1 :
    plus utilisé)."""
    utilises = np.unique(triangles)
    if not len(utilises):
        vide = np.empty((0, 3)), np.empty((0, 3), np.int32)
        return (*vide, np.empty(0, np.int64), np.full(len(points), -1)) if details else vide
    boite = points[utilises]
    diagonale = float(np.linalg.norm(boite.max(0) - boite.min(0))) or 1.0
    cles = np.round(points / (diagonale * SOUDURE)).astype(np.int64)
    _, premiers, inverse = np.unique(cles, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.reshape(-1)
    sommets = points[premiers]
    triangles = inverse[triangles]
    a, b, c = triangles.T
    gardes_t = np.nonzero((a != b) & (b != c) & (a != c))[0]
    triangles = triangles[gardes_t]
    aire = np.linalg.norm(np.cross(sommets[triangles[:, 1]] - sommets[triangles[:, 0]],
                                   sommets[triangles[:, 2]] - sommets[triangles[:, 0]]), axis=1)
    assez = aire > (diagonale * 1e-9) ** 2
    triangles, gardes_t = triangles[assez], gardes_t[assez]
    _, uniques = np.unique(np.sort(triangles, axis=1), axis=0, return_index=True)
    triangles, gardes_t = triangles[np.sort(uniques)], gardes_t[np.sort(uniques)]
    # seuls les sommets utilisés restent, dans l'ordre
    gardes, triangles = np.unique(triangles, return_inverse=True)
    if not details:
        return sommets[gardes], triangles.reshape(-1, 3).astype(np.int32)
    if len(gardes):
        position = np.minimum(np.searchsorted(gardes, inverse), len(gardes) - 1)
        vers = np.where(gardes[position] == inverse, position, -1)
    else:
        vers = np.full(len(points), -1)
    return sommets[gardes], triangles.reshape(-1, 3).astype(np.int32), gardes_t, vers


def vers_z_haut(sommets, haut):
    """Sommets tournés pour que l'axe `haut` (« z », « y » ou « x ») monte."""
    x, y, z = sommets.T
    if haut == "y":                       # beaucoup d'OBJ : Y vers le haut
        return np.column_stack([x, -z, y])
    if haut == "x":
        return np.column_stack([y, z, x])
    return sommets


def ecrire(chemin, sommets, triangles, **habillage):
    """`objet.npz` : sommets et triangles ; pour un objet texturé ou coloré,
    `habillage` : uv, triangles_uv, materiau, couleurs_materiaux (NaN : sans
    couleur), teintes_materiaux (ce qui multiplie la texture), couleurs (par
    sommet)."""
    np.savez_compressed(chemin, sommets=sommets.astype(np.float64), triangles=triangles.astype(np.int32),
                        **{nom: valeur for nom, valeur in habillage.items() if valeur is not None})


def charger(chemin):
    with np.load(chemin) as donnees:
        return donnees["sommets"], donnees["triangles"]


def charger_habillage(chemin):
    """Ce qu'`ecrire` a rangé en plus des sommets et triangles ({nom: tableau})."""
    with np.load(chemin) as donnees:
        return {nom: donnees[nom] for nom in donnees.files if nom not in ("sommets", "triangles")}


# ---------------------------------------------------------------------------
# Géométrie
# ---------------------------------------------------------------------------
def normales(sommets, triangles):
    """Normales unitaires des triangles (selon l'ordre de leurs sommets)."""
    n = np.cross(sommets[triangles[:, 1]] - sommets[triangles[:, 0]], sommets[triangles[:, 2]] - sommets[triangles[:, 0]])
    longueur = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.where(longueur > 0, longueur, 1)


def aretes(triangles):
    """Arêtes uniques du maillage : `sommets` (k, 2), et pour chacune ses deux
    premiers triangles `faces` (k, 2) et leurs sommets opposés `opposes`
    (k, 2) (-1 pour une arête de bord), et le nombre de triangles `nombre`."""
    m = len(triangles)
    paires = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    opposes = np.concatenate([triangles[:, 2], triangles[:, 0], triangles[:, 1]])
    faces = np.tile(np.arange(m), 3)
    paires = np.sort(paires, axis=1)
    uniques, inverse, nombre = np.unique(paires, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    ordre = np.argsort(inverse, kind="stable")
    debut = np.r_[0, np.cumsum(nombre)[:-1]]
    premier = ordre[debut]
    second = np.where(nombre > 1, ordre[np.minimum(debut + 1, len(ordre) - 1)], -1)
    return {"sommets": uniques.astype(np.int64),
            "faces": np.column_stack([faces[premier], np.where(second >= 0, faces[second], -1)]),
            "opposes": np.column_stack([opposes[premier], np.where(second >= 0, opposes[second], -1)]),
            "nombre": nombre}


def aretes_vives(sommets, triangles, angle, table=None):
    """Masque des arêtes vives (angle entre les normales de leurs triangles
    au-dessus de `angle` degrés, faces orientées ou non) et des bords."""
    table = table or aretes(triangles)
    n = normales(sommets, triangles)
    fa, fb = table["faces"].T
    bord = fb < 0
    cosinus = np.abs(np.einsum("ij,ij->i", n[fa], n[np.where(bord, fa, fb)]))  # orientation des faces ignorée
    return bord | (table["nombre"] > 2) | (cosinus < math.cos(math.radians(angle)))


def normaliser(sommets):
    """Sommets centrés sur leur boîte et ramenés dans une sphère de rayon 1."""
    centre = (sommets.max(0) + sommets.min(0)) / 2
    rayon = float(np.linalg.norm(sommets - centre, axis=1).max()) or 1.0
    return (sommets - centre) / rayon


def camera(azimut, elevation, roulis=0.0):
    """Matrice de rotation de la vue (voir le début du module)."""
    a, e, r = (math.radians(v) for v in (azimut, elevation, roulis))
    rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(e), -math.sin(e)], [0, math.sin(e), math.cos(e)]])
    ry = np.array([[math.cos(r), 0, math.sin(r)], [0, 1, 0], [-math.sin(r), 0, math.cos(r)]])
    return ry @ rx @ rz


def projeter(points, rotation, champ):
    """Points normalisés vus par la caméra : (x, y) à l'écran (unités de la
    sphère, y vers le bas) et `proche` (plus grand = plus près de l'œil ; −Y
    en vue parallèle, 1 / (d + Y) en perspective, qui varie linéairement à
    l'écran sur un triangle)."""
    vus = points @ rotation.T
    if champ > 0:
        d = 1.0 / math.sin(math.radians(champ) / 2)
        k = d / (d + vus[:, 1])
        return np.column_stack([vus[:, 0] * k, -vus[:, 2] * k, 1.0 / (d + vus[:, 1])])
    return np.column_stack([vus[:, 0], -vus[:, 2], -vus[:, 1]])


def cadrage(projetes, largeur, marge=0.02):
    """Cadrage des projetés : la boîte des points tient dans `largeur` px (et
    la hauteur qui va avec), à `marge` près. Retourne (echelle, decalage x,
    decalage y, hauteur) : pixel = projeté × echelle + decalage."""
    bas, haut = projetes[:, :2].min(0), projetes[:, :2].max(0)
    etendue = float(max(haut - bas)) or 1.0
    utile = largeur * (1 - 2 * marge)
    echelle = utile / etendue
    bord = largeur * marge
    dx = bord + (utile - (haut[0] - bas[0]) * echelle) / 2 - bas[0] * echelle
    dy = bord - bas[1] * echelle
    hauteur = max(1, int(math.ceil((haut[1] - bas[1]) * echelle + 2 * bord)))
    return echelle, dx, dy, hauteur


def en_pixels(projetes, cadre):
    """Projetés (x, y, proche) mis en pixels selon `cadre` (voir `cadrage`)."""
    echelle, dx, dy, _ = cadre
    pixels = np.array(projetes, dtype=np.float64, copy=True)
    pixels[:, 0] = projetes[:, 0] * echelle + dx
    pixels[:, 1] = projetes[:, 1] * echelle + dy
    return pixels


def cadrer(projetes, largeur, marge=0.02):
    """Projetés mis en pixels (voir `cadrage`) : (points, hauteur, pixels par unité)."""
    cadre = cadrage(projetes, largeur, marge)
    return en_pixels(projetes, cadre), cadre[3], cadre[0]


def silhouettes(pixels, table):
    """Masque des arêtes de contour pour la vue : les deux sommets opposés
    tombent du même côté de l'arête à l'écran (une face vue de face, l'autre
    de dos), quelle que soit l'orientation des faces ; plus les bords."""
    a, b = table["sommets"].T
    oa, ob = table["opposes"].T
    bord = ob < 0
    ob = np.where(bord, oa, ob)
    ab = pixels[b, :2] - pixels[a, :2]
    cote = lambda o: ab[:, 0] * (pixels[o, 1] - pixels[a, 1]) - ab[:, 1] * (pixels[o, 0] - pixels[a, 0])
    return bord | (cote(oa) * cote(ob) > 0)


# ---------------------------------------------------------------------------
# Aperçus
# ---------------------------------------------------------------------------
def segments_apercu(sommets, triangles, maximum=SEGMENTS_APERCU, grille=None):
    """Segments (k, 2, 3) d'un aperçu fil de fer, en coordonnées normalisées :
    les arêtes vives (30°), complétées par un fil de fer clairsemé si l'objet
    est lisse (sphère, scan) ; pour un relief, `grille` = (lignes, colonnes)
    du maillage, dont une ligne sur k est gardée."""
    points = normaliser(sommets)
    if grille is not None:
        lignes, colonnes = grille
        pas = max(1, int(math.ceil(max(lignes, colonnes) / 60)))
        index = np.arange(lignes * colonnes).reshape(lignes, colonnes)
        segments = []
        for ligne in index[::pas]:
            segments.append(np.column_stack([ligne[:-1], ligne[1:]]))
        for colonne in index.T[::pas]:
            segments.append(np.column_stack([colonne[:-1], colonne[1:]]))
        paires = np.concatenate(segments)
    else:
        table = aretes(triangles)
        vives = aretes_vives(sommets, triangles, 30, table)
        paires = table["sommets"][vives]
        if len(paires) < 200 and len(paires) < len(vives) // 20:  # objet lisse : des arêtes de plus, réparties
            reste = table["sommets"][~vives]
            pas = max(1, len(reste) // max(1, maximum // 4))
            paires = np.concatenate([paires, reste[::pas]])
    if len(paires) > maximum:
        paires = paires[np.linspace(0, len(paires) - 1, maximum).astype(np.int64)]
    return points[paires]


def apercu_binaire(segments):
    """`apercu3d.bin` : « A3D1 », nombre de segments (uint32), puis les
    segments en float32 petit-boutiste (x0, y0, z0, x1, y1, z1)."""
    return MAGIQUE_APERCU + struct.pack("<I", len(segments)) + segments.astype("<f4").tobytes()


def apercu_svg(sommets, triangles, largeur=480, azimut=30.0, elevation=25.0):
    """Aperçu SVG d'un maillage (sans lignes cachées : numpy seul, rapide,
    sûr dans le serveur) : arêtes vives et contours vus de trois quarts,
    d'autant plus clairs qu'ils sont loin."""
    points = normaliser(sommets)
    table = aretes(triangles)
    projetes = projeter(points, camera(azimut, elevation), 0)
    pixels, hauteur, _ = cadrer(projetes, largeur, 0.04)
    garder = aretes_vives(sommets, triangles, 30, table) | silhouettes(pixels, table)
    paires = table["sommets"][garder]
    if len(paires) > SEGMENTS_VIGNETTE:
        paires = paires[np.linspace(0, len(paires) - 1, SEGMENTS_VIGNETTE).astype(np.int64)]
    proche = projetes[paires, 2].mean(1)
    seuils = np.quantile(proche, [1 / 3, 2 / 3]) if len(proche) else (0, 0)
    groupes = []
    for opacite, masque in ((0.35, proche < seuils[0]), (0.65, (proche >= seuils[0]) & (proche < seuils[1])),
                            (1.0, proche >= seuils[1])):
        d = "".join(f"M{x0:.1f} {y0:.1f}L{x1:.1f} {y1:.1f}" for (x0, y0), (x1, y1) in pixels[paires[masque], :2])
        if d:
            groupes.append(f'<path stroke-opacity="{opacite}" d="{d}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{largeur}" height="{hauteur}" '
            f'viewBox="0 0 {largeur} {hauteur}"><rect width="100%" height="100%" fill="#fff"/>'
            f'<g fill="none" stroke="#222" stroke-width="1" stroke-linecap="round">{"".join(groupes)}</g></svg>')
