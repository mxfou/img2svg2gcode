"""Objets 3D texturés : lecture (OBJ et .mtl, glTF), magasin, nœud Objet 3D,
et le nœud « Image d'un objet 3D ». Tous les objets sont fabriqués ici."""

import base64
import io
import json
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from starlette.testclient import TestClient

import web
from moteur import execution, maillage, registre
from moteur import toile as mt
from moteur.donnees import Donnees
from moteur.noeuds import image3d, traits3d
from moteur.objets3d import Objets3d

# Un cube de côté 10, six faces de six couleurs : la texture (48 × 32) a six cases de 16 px
COULEURS = [(220, 30, 30), (30, 160, 40), (30, 60, 220), (240, 200, 20), (200, 40, 200), (20, 200, 200)]
FACES = [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]  # (axe, côté) : -x, +x, -y, +y, -z, +z


def texture_png(couleurs=COULEURS):
    image = Image.new("RGB", (48, 32))
    for k, couleur in enumerate(couleurs):
        image.paste(couleur, (16 * (k % 3), 16 * (k // 3), 16 * (k % 3) + 16, 16 * (k // 3) + 16))
    tampon = io.BytesIO()
    image.save(tampon, "PNG")
    return tampon.getvalue()


def cube_par_faces():
    """24 sommets (4 par face), 12 triangles, et (s, t) de chaque sommet dans
    la case de sa face (t vers le bas, une marge pour la lecture bilinéaire)."""
    points, uv, triangles = [], [], []
    for k, (axe, cote) in enumerate(FACES):
        a, b = [i for i in range(3) if i != axe]
        s0, t0 = (k % 3) / 3, (k // 3) / 2
        for du, dv in ((0, 0), (1, 0), (1, 1), (0, 1)):
            p = [0.0, 0.0, 0.0]
            p[axe], p[a], p[b] = 10.0 * cote, 10.0 * du, 10.0 * dv
            points.append(p)
            uv.append((s0 + (0.1 + 0.8 * du) / 3, t0 + (0.1 + 0.8 * dv) / 2))
        n = 4 * k
        triangles += [(n, n + 1, n + 2), (n, n + 2, n + 3)]
    return np.array(points), np.array(triangles), np.array(uv)


def cube_obj(mtl="cube.mtl", couleurs_sommets=None):
    points, triangles, uv = cube_par_faces()
    lignes = [f"mtllib {mtl}"] if mtl else []
    for i, p in enumerate(points):
        lignes.append("v " + " ".join(f"{v:g}" for v in p)
                      + ("" if couleurs_sommets is None else " " + " ".join(f"{c:g}" for c in couleurs_sommets[i])))
    lignes += [f"vt {s:.6f} {1 - t:.6f}" for s, t in uv]  # OBJ : v vers le haut
    lignes.append("usemtl peinture")
    lignes += [f"f {a + 1}/{a + 1} {b + 1}/{b + 1} {c + 1}/{c + 1}" for a, b, c in triangles]
    return ("\n".join(lignes) + "\n").encode()


MTL = b"newmtl peinture\nKd 0.5 0.5 0.5\nmap_Kd -s 1 1 1 textures\\Peinture.PNG\n"


def glb(points, triangles, uv, image, facteur=(1, 1, 1, 1), noeud=None, extensions=None):
    """Un .glb minimal : un maillage, sa texture intégrée, un nœud."""
    morceaux, vues = [], []

    def ajouter(octets):
        debut = sum(len(m) for m in morceaux)
        morceaux.append(octets + b"\0" * (-len(octets) % 4))
        vues.append({"buffer": 0, "byteOffset": debut, "byteLength": len(octets)})
        return len(vues) - 1
    position = ajouter(np.asarray(points, "<f4").tobytes())
    coords = ajouter(np.asarray(uv, "<f4").tobytes())
    indices = ajouter(np.asarray(triangles, "<u4").tobytes())
    vue_image = ajouter(image)
    document = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, **(noeud or {})}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": list(facteur), "baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}], "images": [{"bufferView": vue_image, "mimeType": "image/png"}],
        "accessors": [{"bufferView": position, "componentType": 5126, "count": len(points), "type": "VEC3"},
                      {"bufferView": coords, "componentType": 5126, "count": len(uv), "type": "VEC2"},
                      {"bufferView": indices, "componentType": 5125, "count": 3 * len(triangles), "type": "SCALAR"}],
        "bufferViews": vues, "buffers": [{"byteLength": sum(len(m) for m in morceaux)}]}
    if extensions:
        document["extensionsUsed"] = extensions
    texte = json.dumps(document).encode()
    texte += b" " * (-len(texte) % 4)
    binaire = b"".join(morceaux)
    total = 12 + 8 + len(texte) + 8 + len(binaire)
    return (b"glTF" + struct.pack("<II", 2, total) + struct.pack("<I4s", len(texte), b"JSON") + texte
            + struct.pack("<I4s", len(binaire), b"BIN\0") + binaire)


def archive(fichiers):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        for nom, octets in fichiers.items():
            z.writestr(nom, octets)
    return tampon.getvalue()


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def test_obj_et_sa_texture():
    annexes = maillage.Annexes({"cube.mtl": MTL, "Peinture.PNG": texture_png()})
    objet = maillage.lire_complet(cube_obj(), "cube.obj", annexes)
    assert len(objet["sommets"]) == 8 and len(objet["triangles"]) == 12  # soudé, mais chaque coin garde sa texture
    assert objet["uv"].shape == (24, 2) and (objet["triangles_uv"] >= 0).all()
    assert objet["materiaux"] == [{"nom": "peinture", "couleur": [0.5, 0.5, 0.5], "texture": "Peinture.PNG"}]
    assert objet["manquants"] == [] and (objet["materiau"] == 0).all()
    # les coins de chaque triangle soudé restent dans la case de sa face
    cases = (objet["uv"][objet["triangles_uv"]] * [3, 2]).astype(int)
    assert (cases == cases[:, :1]).all() and len({tuple(c) for c in cases[:, 0]}) == 6
    # ce qui manque est nommé ; une image seule, sans .mtl, habille tout l'objet
    assert maillage.lire_complet(cube_obj(), "cube.obj")["manquants"] == ["cube.mtl"]
    assert maillage.lire_complet(cube_obj(), "cube.obj", maillage.Annexes({"cube.mtl": MTL}))["manquants"] == ["Peinture.PNG"]
    seule = maillage.lire_complet(cube_obj(), "cube.obj", maillage.Annexes({"photo.jpg": b"..."}))
    assert seule["materiaux"][0]["texture"] == "photo.jpg" and seule["manquants"] == []
    # la géométrie seule ne change pas
    sommets, triangles, format_ = maillage.lire(cube_obj(), "cube.obj")
    assert format_ == "obj" and np.allclose(sommets, objet["sommets"]) and (triangles == objet["triangles"]).all()


def test_mtl_et_couleurs_des_sommets():
    materiaux = maillage.lire_mtl("newmtl a\nKd 1 0 0\nmap_Kd -s 1 1 1 -o 0 0 -bm 0.5 dossier/ma texture.jpg\n"
                                  "newmtl b\nKd 0 2 0\n")
    assert materiaux == {"a": {"couleur": [1.0, 0.0, 0.0], "texture": "dossier/ma texture.jpg"},
                         "b": {"couleur": [0.0, 1.0, 0.0], "texture": None}}
    assert maillage.nom_annexe("C:\\scans\\ma texture.jpg") == "ma texture.jpg"
    couleurs = [(255, 0, 0)] * 12 + [(0, 0, 255)] * 12
    objet = maillage.lire_complet(cube_obj(mtl=None, couleurs_sommets=couleurs), "cube.obj")
    assert objet["couleurs"].shape == (8, 3) and objet["couleurs"].max() == 1.0 and objet["uv"] is not None


def test_glb_et_gltf():
    points, triangles, uv = cube_par_faces()
    png = texture_png()
    # tourné d'un quart de tour autour de X et décalé : la hiérarchie des nœuds est appliquée
    q = np.sin(np.pi / 4)
    objet = maillage.lire_complet(glb(points, triangles, uv, png, (0.5, 0.5, 0.5, 1),
                                      {"rotation": [q, 0, 0, q], "translation": [100, 0, 0]}), "cube.glb")
    assert objet["format"] == "glb" and len(objet["sommets"]) == 8
    assert np.allclose(objet["sommets"].min(0), [100, -10, 0]) and np.allclose(objet["sommets"].max(0), [110, 0, 10])
    assert objet["images"] == {"image_0.png": png} and objet["materiaux"][0]["texture"] == "image_0.png"
    assert objet["materiaux"][0]["teinte"] == pytest.approx([0.735357] * 3, abs=1e-4)  # 0,5 linéaire en sRGB
    # .gltf : le tampon et l'image à côté
    document = json.loads(glb(points, triangles, uv, png)[20:].split(b"BIN\0")[0][:-4].rstrip())
    binaire = glb(points, triangles, uv, png).split(b"BIN\0", 1)[1]
    document["buffers"][0]["uri"] = "cube%20donnees.bin"
    gltf = json.dumps(document).encode()
    lu = maillage.lire_complet(gltf, "cube.gltf", maillage.Annexes({"cube donnees.bin": binaire}))
    assert lu["format"] == "gltf" and len(lu["triangles"]) == 12 and lu["uv"] is not None
    with pytest.raises(ValueError, match="« cube donnees.bin » manque"):
        maillage.lire_complet(gltf, "cube.gltf")
    with pytest.raises(ValueError, match="Draco"):
        maillage.lire_complet(glb(points, triangles, uv, png, extensions=["KHR_draco_mesh_compression"]), "c.glb")
    bande = maillage._triangles_gltf(np.arange(5), 5)
    assert bande.tolist() == [[0, 1, 2], [1, 3, 2], [2, 3, 4]]


# ---------------------------------------------------------------------------
# Magasin et nœud Objet 3D
# ---------------------------------------------------------------------------
def test_magasin_et_textures(tmp_path):
    objets = Objets3d(tmp_path)
    fiche = objets.ajouter(cube_obj(), "cube.obj")
    assert fiche["uv"] is True and fiche["textures"]["manquants"] == ["cube.mtl"]
    fiche = objets.ajouter_annexes(fiche["id"], {"cube.mtl": MTL})
    assert fiche["textures"]["manquants"] == ["Peinture.PNG"] and fiche["textures"]["utilisees"] == []
    fiche = objets.ajouter_annexes(fiche["id"], {"peinture.png": texture_png()})  # la casse ne compte pas
    assert fiche["textures"] == {"utilisees": ["peinture.png"], "fichiers": ["cube.mtl", "peinture.png"],
                                 "manquants": [], "empreinte": fiche["textures"]["empreinte"]}
    empreinte = fiche["textures"]["empreinte"]
    assert len(objets.fichiers(fiche["id"])) == 4  # fiche, objet, .mtl, image
    # la même image, renommée : remplacée, même empreinte de contenu mais pas de nom
    fiche = objets.ajouter_annexes(fiche["id"], {"PEINTURE.png": texture_png()})
    assert fiche["textures"]["fichiers"] == ["PEINTURE.png", "cube.mtl"] and fiche["textures"]["empreinte"] != empreinte
    with pytest.raises(ValueError, match="image illisible"):
        objets.ajouter_annexes(fiche["id"], {"x.png": b"pas une image"})
    with pytest.raises(ValueError, match="ni .mtl"):
        objets.ajouter_annexes(fiche["id"], {"x.exe": b"MZ"})
    fiche = objets.retirer_annexes(fiche["id"])
    assert fiche["textures"]["manquants"] == ["cube.mtl"] and not (tmp_path / "textures" / fiche["id"]).exists()
    # un .zip : l'objet et ses textures d'un coup ; renvoyé, les textures s'ajoutent à l'objet déjà là
    zip_ = archive({"scan/cube.obj": cube_obj(), "scan/cube.mtl": MTL, "scan/textures/Peinture.PNG": texture_png(),
                    "__MACOSX/._cube.obj": b"x", "lisez-moi.txt": b"x"})
    deja = objets.ajouter(zip_, "scan.zip")
    assert deja["deja"] and deja["id"] == fiche["id"] and deja["textures"]["utilisees"] == ["Peinture.PNG"]
    with pytest.raises(ValueError, match="plusieurs objets"):
        objets.ajouter(archive({"a.obj": cube_obj(), "b.stl": b"solid"}), "deux.zip")
    assert objets.supprimer(fiche["id"]) and not (tmp_path / "textures" / fiche["id"]).exists()
    # un .glb porte ses textures
    points, triangles, uv = cube_par_faces()
    fiche = objets.ajouter(glb(points, triangles, uv, texture_png()), "cube.glb")
    assert fiche["ext"] == "glb" and fiche["textures"]["utilisees"] == ["image_0.png"]
    assert fiche["textures"]["empreinte"] is None


def _toile_objet(donnees, octets, nom, noeuds):
    fiche = donnees.objets3d.ajouter(octets, nom)
    ident = donnees.toile_de_l_objet(fiche["id"])
    toile = donnees.lire(ident)
    toile["noeuds"].update(noeuds)
    toile = mt.valider(toile)[0]
    donnees.enregistrer(ident, toile)
    return fiche, ident, toile


def lien(noeud, port):
    return [{"noeud": noeud, "port": port}]


def reglages_image(**valeurs):
    return {**{r.cle: r.defaut for r in registre.type_noeud("image3d").reglages}, **valeurs}


def test_objet_texture_jusqu_a_l_image(donnees):
    vues = {"face": {"azimut": 0, "elevation": 0}, "dessus": {"azimut": 0, "elevation": 90}}
    noeuds = {nom: {"type": "image3d", "entrees": {"objet": lien("objet", "objet")},
                    "reglages": {**v, "perspective": 0, "rendu": "couleurs", "largeur": 300, "lissage": 1}}
              for nom, v in vues.items()}
    fiche, ident, toile = _toile_objet(donnees, cube_obj(), "cube.obj", noeuds)
    dossier = donnees.dossier_toile(ident)
    execution.executer(toile, dossier, donnees.env)
    etats = execution.etats(toile, dossier, donnees.env)
    assert "textures" not in etats["objet"]["resultat"]["sorties"]["objet"][0]["meta"]  # rien pour peindre : gris
    assert "fichiers de texture manquants : cube.mtl" in etats["objet"]["resultat"]["avertissements"][0]
    # la texture ajoutée, l'objet est à recalculer, puis l'image montre la bonne face
    donnees.objets3d.ajouter_annexes(fiche["id"], {"cube.mtl": MTL, "Peinture.PNG": texture_png()})
    assert execution.etats(toile, dossier, donnees.env)["objet"]["etat"] == "perime"
    execution.executer(toile, dossier, donnees.env)
    etats = execution.etats(toile, dossier, donnees.env)
    objet = etats["objet"]["resultat"]
    assert objet["sorties"]["objet"][0]["meta"]["textures"] == ["texture_0.png"]
    assert (Path(objet["dossier"]) / "texture_0.png").read_bytes() == texture_png()
    for nom, face in (("face", 5), ("dessus", 3)):  # un OBJ a Y vers le haut : de face, sa face +z ; de dessus, +y
        image = np.asarray(Image.open(f"{etats[nom]['resultat']['dossier']}/image.png"))
        h, w = image.shape[:2]
        assert np.abs(image[h // 2, w // 2].astype(int) - COULEURS[face]).max() <= 2, nom
        assert (image[2, 2] == 255).all()  # fond blanc


def test_un_stl_reste_sans_habillage(donnees):
    from test_3d import stl_binaire
    _, ident, toile = _toile_objet(donnees, stl_binaire(), "cube.stl", {})
    execution.executer(toile, donnees.dossier_toile(ident), donnees.env)
    resultat = execution.etats(toile, donnees.dossier_toile(ident), donnees.env)["objet"]["resultat"]
    with np.load(f"{resultat['dossier']}/objet.npz") as npz:
        assert sorted(npz.files) == ["sommets", "triangles"]
    assert "textures" not in resultat["sorties"]["objet"][0]["meta"] and not resultat["avertissements"]


def test_le_magasin_envoie_les_textures_aux_machines(donnees):
    fiche = donnees.objets3d.ajouter(archive({"cube.obj": cube_obj(), "cube.mtl": MTL, "Peinture.PNG": texture_png()}),
                                     "cube.zip")
    fichiers = registre.type_noeud("objet3d").fichiers_donnees({"objet": fiche["id"]}, donnees.env)
    assert sorted(Path(f).name for f in fichiers) == sorted(["Peinture.PNG", f"{fiche['id']}.json", f"{fiche['id']}.obj",
                                                            "cube.mtl"])


# ---------------------------------------------------------------------------
# L'image : perspective, alignement sur les traits, lumière, fond
# ---------------------------------------------------------------------------
def _objet_npz(dossier, sommets, triangles, **habillage):
    chemin = Path(dossier) / "objet.npz"
    maillage.ecrire(chemin, sommets, triangles, **habillage)
    return str(chemin)


def test_texture_lue_avec_la_perspective(tmp_path):
    # un carré vu de biais en forte perspective, sa texture moitié rouge, moitié bleue
    sommets = np.array([[-1, 0, -1], [1, 0, -1], [1, 0, 1], [-1, 0, 1]], float)
    triangles = np.array([[0, 1, 2], [0, 2, 3]])
    uv = np.column_stack([(sommets[:, 0] + 1) / 2, (1 - sommets[:, 2]) / 2]).astype(np.float32)
    texture = Image.new("RGB", (64, 4), (255, 0, 0))
    texture.paste((0, 0, 255), (32, 0, 64, 4))
    texture.save(tmp_path / "t.png")
    r = reglages_image(azimut=60, elevation=0, perspective=70, largeur=400, lissage=1, rendu="couleurs", fond="noir")
    chemin = _objet_npz(tmp_path, sommets, triangles, uv=uv, triangles_uv=triangles.astype(np.int32),
                        materiau=np.zeros(2, np.int32), couleurs_materiaux=np.full((1, 3), np.nan, np.float32))
    image3d.rendre(chemin, [str(tmp_path / "t.png")], tmp_path, r)
    image = np.asarray(Image.open(tmp_path / "image.png")).astype(int)
    # attendu : la ligne x = 0 de l'objet (le centre du carré), projetée
    rotation = maillage.camera(60, 0)
    cadre = maillage.cadrage(maillage.projeter(maillage.normaliser(sommets), rotation, 70), 400)
    centre, gauche, droite = maillage.en_pixels(maillage.projeter(np.array([[0, 0, 0], [-1, 0, 0], [1, 0, 0]]) / np.sqrt(2),
                                                                  rotation, 70), cadre)
    ligne = image[int(centre[1])]
    rouges = np.flatnonzero((ligne[:, 0] > 128) & (ligne[:, 2] < 128))
    bleus = np.flatnonzero((ligne[:, 2] > 128) & (ligne[:, 0] < 128))
    bord = (rouges.max() + 1) if rouges.mean() < bleus.mean() else (bleus.max() + 1)
    assert abs(bord - centre[0]) <= 1.5
    assert abs((gauche[0] + droite[0]) / 2 - centre[0]) > 10  # sans la correction, on serait loin


def test_l_image_tombe_sous_les_traits(tmp_path):
    from test_3d import SOMMETS, TRIANGLES
    chemin = _objet_npz(tmp_path, SOMMETS, TRIANGLES)
    vue = {"azimut": 35, "elevation": 20, "roulis": 10, "perspective": 30, "largeur": 600}
    r_traits = {**{x.cle: x.defaut for x in registre.type_noeud("traits3d").reglages}, **vue,
                "style": "contour", "caches": False}
    traits3d.dessiner(chemin, tmp_path, r_traits)
    import re
    chemins = " ".join(re.findall(r' d="([^"]+)"', (tmp_path / "traits.svg").read_text()))
    xy = np.array(re.findall(r"([-\d.]+) ([-\d.]+)", chemins), dtype=float)
    image3d.rendre(chemin, [], tmp_path, reglages_image(**vue, lissage=4))
    masque = np.asarray(Image.open(tmp_path / "masque.png")) > 127
    lignes, colonnes = np.nonzero(masque)
    assert masque.shape[1] == 600
    assert abs(colonnes.min() - xy[:, 0].min()) <= 1 and abs(colonnes.max() + 1 - xy[:, 0].max()) <= 1
    assert abs(lignes.min() - xy[:, 1].min()) <= 1 and abs(lignes.max() + 1 - xy[:, 1].max()) <= 1


def test_lumiere_fond_profondeur_et_masque(tmp_path):
    from test_3d import sphere
    sommets, triangles = sphere()
    chemin = _objet_npz(tmp_path, sommets, triangles)
    r = reglages_image(azimut=0, elevation=0, perspective=0, largeur=200, rendu="gris", fond="transparent",
                       lumiere_azimut=-90, lumiere_hauteur=0, ambiance=10)
    resume = image3d.rendre(chemin, [], tmp_path, r)
    image = np.asarray(Image.open(tmp_path / "image.png"))
    assert image.shape == (200, 200, 4) and image[0, 0, 3] == 0 and image[100, 100, 3] == 255
    gris = image[90:110, :, 0].astype(float)
    assert gris[:, 40:60].mean() > 2 * gris[:, 140:160].mean()  # éclairée par la gauche
    profondeur = np.asarray(Image.open(tmp_path / "profondeur.png")).astype(int)
    assert profondeur[0, 0] == 0 and profondeur[100, 100] > profondeur[100, 15] > 0  # le centre est le plus près
    masque = np.asarray(Image.open(tmp_path / "masque.png"))
    assert masque[0, 0] == 0 and masque[100, 100] == 255 and 0 < masque[100, 2:10].max()
    assert resume["couverture"] == pytest.approx(np.pi / 4 * (0.96 ** 2), rel=0.03)


def test_couleurs_des_sommets(tmp_path):
    couleurs = np.array([[1, 0, 0] if p[2] == 0 else [0, 0, 1] for p in cube_par_faces()[0]])
    objet = maillage.lire_complet(cube_obj(mtl=None, couleurs_sommets=couleurs), "cube.obj")
    from moteur.noeuds.trois_d import habille
    assert habille(objet)
    chemin = _objet_npz(tmp_path, objet["sommets"], objet["triangles"], couleurs=objet["couleurs"],
                        materiau=np.zeros(12, np.int32), couleurs_materiaux=np.full((1, 3), np.nan, np.float32))
    image3d.rendre(chemin, [None], tmp_path, reglages_image(azimut=0, elevation=0, perspective=0, largeur=200,
                                                            rendu="couleurs", lissage=1))
    image = np.asarray(Image.open(tmp_path / "image.png")).astype(int)
    haut, bas = image[10, 100], image[-11, 100]
    assert haut[2] > 200 and haut[0] < 60 and bas[0] > 200 and bas[2] < 60  # bleu en haut (z = 10), rouge en bas


def test_vue_partagee(donnees):
    """Une Vue 3D branchée sur 3D en traits et Image d'un objet 3D : ils prennent sa vue (et sa lumière, si
    elle la partage), et restent superposés."""
    from test_3d import stl_binaire
    vue = {"azimut": -70.0, "elevation": 40.0, "roulis": 15.0, "perspective": 0.0}
    lumiere = {"lumiere_azimut": 60.0, "lumiere_hauteur": 10.0}
    image = {"largeur": 600, "rendu": "gris", "lissage": 1}
    noeuds = {
        "vue": {"type": "vue3d", "reglages": {**vue, **lumiere}},
        "traits": {"type": "traits3d", "reglages": {"style": "contour", "caches": False, "largeur": 600},
                   "entrees": {"objet": lien("objet", "objet"), "vue": lien("vue", "vue")}},
        "image": {"type": "image3d", "reglages": image, "entrees": {"objet": lien("objet", "objet"), "vue": lien("vue", "vue")}},
        "temoin": {"type": "image3d", "reglages": {**image, **vue, **lumiere}, "entrees": {"objet": lien("objet", "objet")}},
    }
    _, ident, toile = _toile_objet(donnees, stl_binaire(), "cube.stl", noeuds)
    dossier = donnees.dossier_toile(ident)
    execution.executer(toile, dossier, donnees.env)
    etats = execution.etats(toile, dossier, donnees.env)
    lire = lambda nom, fichier="image.png": np.asarray(Image.open(f"{etats[nom]['resultat']['dossier']}/{fichier}"))
    assert etats["vue"]["resultat"]["sorties"]["vue"][0]["meta"] == {**vue, "lumiere": True, **lumiere}
    assert (lire("image") == lire("temoin")).all()  # la vue et la lumière de la Vue 3D, pas les siennes
    import re
    chemins = " ".join(re.findall(r' d="([^"]+)"', Path(f"{etats['traits']['resultat']['dossier']}/traits.svg").read_text()))
    xy = np.array(re.findall(r"([-\d.]+) ([-\d.]+)", chemins), dtype=float)
    colonnes = np.nonzero(lire("image", "masque.png").max(0) > 127)[0]
    assert abs(colonnes.min() - xy[:, 0].min()) <= 1 and abs(colonnes.max() + 1 - xy[:, 0].max()) <= 1
    # la vue changée : les deux sont à recalculer ; la lumière plus partagée : l'image reprend la sienne
    toile["noeuds"]["vue"]["reglages"].update(azimut=-60.0, lumiere=False)
    etats = execution.etats(toile, dossier, donnees.env)
    assert etats["image"]["etat"] == etats["traits"]["etat"] == "perime" and etats["temoin"]["etat"] == "a_jour"
    toile["noeuds"]["vue"]["reglages"]["azimut"] = -70.0
    execution.executer(toile, dossier, donnees.env)
    etats = execution.etats(toile, dossier, donnees.env)
    assert etats["vue"]["resultat"]["sorties"]["vue"][0]["meta"] == {**vue, "lumiere": False}
    assert not (lire("image") == lire("temoin")).all()


# ---------------------------------------------------------------------------
# Serveur et modèle
# ---------------------------------------------------------------------------
@pytest.fixture
def client(tmp_path):
    with TestClient(web.creer_app(tmp_path / "donnees", local=True), headers={"X-Atelier": "1"}) as c:
        yield c


def test_routes_des_textures(client):
    reponse = client.post("/api/objets3d", content=cube_obj(), headers={"X-Nom-Fichier": "cube.obj"})
    assert reponse.status_code == 201
    ident = reponse.json()["id"]
    assert client.get(f"/api/objets3d/{ident}").json()["textures"]["manquants"] == ["cube.mtl"]
    reponse = client.post(f"/api/objets3d/{ident}/textures", content=archive({"cube.mtl": MTL, "t/Peinture.PNG": texture_png()}),
                          headers={"X-Nom-Fichier": "textures.zip"})
    assert reponse.status_code == 200 and reponse.json()["textures"]["utilisees"] == ["Peinture.PNG"]
    reponse = client.post(f"/api/objets3d/{ident}/textures", content=b"x", headers={"X-Nom-Fichier": "x.png"})
    assert reponse.status_code == 400 and "illisible" in reponse.json()["erreur"]
    assert client.delete(f"/api/objets3d/{ident}/textures").json()["textures"]["fichiers"] == []
    assert client.post("/api/objets3d/20990101-000000-abcdef/textures", content=MTL,
                       headers={"X-Nom-Fichier": "a.mtl"}).status_code == 404
    reponse = client.post("/api/objets3d", content=archive({"cube.obj": cube_obj(), "cube.mtl": MTL}),
                          headers={"X-Nom-Fichier": "cube.zip"})
    assert reponse.status_code == 200 and reponse.json()["deja"] and reponse.json()["textures"]["manquants"] == ["Peinture.PNG"]


def test_modele_couleurs_et_traits(donnees):
    _, ident, toile = _toile_objet(donnees, cube_obj(), "cube.obj", {})
    titre, branche = mt.branche_integree("couleurs3d")
    toile, correspondance, _ = mt.ajouter_branche(toile, branche, titre=titre)
    noeuds = toile["noeuds"]
    for nom in ("image", "traits"):
        assert noeuds[correspondance[nom]]["entrees"]["objet"] == lien("objet", "objet")
        assert noeuds[correspondance[nom]]["entrees"]["vue"] == lien(correspondance["vue"], "vue")
    assert noeuds[correspondance["rendu"]]["entrees"]["gcode"] == (lien(correspondance["gcode"], "gcode")
                                                                   + lien(correspondance["gcode_traits"], "gcode"))
    types = {m["nom"]: m["entree"] for m in mt.modeles()}
    assert types["couleurs3d"] == "objet3d"
