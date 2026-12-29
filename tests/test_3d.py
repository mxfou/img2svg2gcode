"""Objets 3D : lecture des STL et OBJ, magasin, nœuds 3D, toile d'un objet
(moteur/maillage.py, moteur/objets3d.py, moteur/noeuds/trois_d.py).

Les maillages sont fabriqués ici : aucun vrai fichier (leurs en-têtes
contiennent souvent des noms et des chemins)."""

import struct

import numpy as np
import pytest
from starlette.testclient import TestClient

import web
from moteur import execution, fusion, maillage, registre
from moteur import toile as mt
from moteur.donnees import Donnees
from moteur.objets3d import Objets3d

ENTETES = {"X-Atelier": "1"}
# cube de côté 10, 12 triangles
SOMMETS = np.array([[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)], float)
TRIANGLES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                      [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])


def stl_binaire(sommets=SOMMETS, triangles=TRIANGLES, entete=b"solid mais binaire"):
    faces = sommets[triangles].astype("<f4")
    return entete.ljust(80, b" ") + struct.pack("<I", len(faces)) + b"".join(
        np.zeros(3, "<f4").tobytes() + f.tobytes() + b"\0\0" for f in faces)


def stl_ascii(sommets=SOMMETS, triangles=TRIANGLES):
    return ("solid cube\n" + "".join(
        "facet normal 0 0 0\n outer loop\n" + "".join(f"  vertex {x:g} {y:g} {z:g}\n" for x, y, z in sommets[t])
        + " endloop\nendfacet\n" for t in triangles) + "endsolid cube\n").encode()


# le même cube en OBJ : faces carrées, indices négatifs, formes a/b/c
OBJ = ("# cube\no cube\n" + "".join(f"v {x:g} {y:g} {z:g}\n" for x, y, z in SOMMETS) + "vt 0 0\nvn 0 0 1\nusemtl x\n"
       + "f 1/1/1 2/1/1 4/1/1 3/1/1\nf 5 7 8 6\nf -8 -4 -3 -7\nf 3//1 4//1 8//1 7//1\nf 1 3 7 5\nf 2 6 8 4\n").encode()


@pytest.fixture
def donnees(tmp_path):
    return Donnees(tmp_path / "donnees")


@pytest.fixture
def client(tmp_path):
    with TestClient(web.creer_app(tmp_path / "donnees", local=True), headers=ENTETES) as c:
        yield c


# --- lecture ------------------------------------------------------------------
@pytest.mark.parametrize("nom, donnees", [("cube.stl", stl_binaire()), ("cube.stl", stl_ascii()),
                                          ("cube.obj", OBJ), ("sans_extension", stl_binaire()), ("x", OBJ)])
def test_lecture_des_formats(nom, donnees):
    sommets, triangles, format_ = maillage.lire(donnees, nom)
    assert format_ == ("obj" if donnees is OBJ else "stl")
    assert len(sommets) == 8 and len(triangles) == 12  # sommets soudés
    table = maillage.aretes(triangles)
    assert len(table["sommets"]) == 18 and (table["nombre"] == 2).all()
    assert maillage.aretes_vives(sommets, triangles, 30, table).sum() == 12  # les diagonales des faces ne le sont pas


def test_soudure_et_nettoyage():
    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1e-9, 0, 0], [1, 0, 0], [0, 1, 0], [2, 0, 0], [5, 5, 5]], float)
    triangles = np.array([[0, 1, 2], [3, 4, 5],     # le même triangle, sommets à peine décalés : doublon
                          [0, 1, 6],                # aire nulle (alignés)
                          [0, 0, 1],                # sommet répété
                          [1, 6, 2]])
    sommets, gardes = maillage.souder(points, triangles)
    assert len(gardes) == 2 and len(sommets) == 4 and gardes.dtype == np.int32  # [5, 5, 5] n'est plus utilisé


def test_fichiers_refuses(monkeypatch):
    for nom, donnees, message in (("x.stl", b"", "ni un STL"), ("x.stl", b"bonjour", "ni un STL"),
                                  ("x.stl", b"solid x\nfacet normal 0 0 0\nvertex 1 2 3\nendsolid", "trois sommets"),
                                  ("x.obj", b"v 1 2 3\nf 1 2 9\n", "sommet inconnu"),
                                  ("x.obj", b"# rien\n", "sans sommet"),
                                  ("x.obj", b"v 1 2 3\nv 1 2 3\nv 1 2 3\nf 1 2 3\n", "aire non nulle"),
                                  ("x.stl", stl_ascii().replace(b"vertex 0 0 0", b"vertex 0 nan 0"), "invalides")):
        with pytest.raises(ValueError, match=message):
            maillage.lire(donnees, nom)
    monkeypatch.setattr(maillage, "TRIANGLES_MAX", 10)
    with pytest.raises(ValueError, match="au plus"):
        maillage.lire(stl_binaire(), "cube.stl")


def test_axe_vers_le_haut():
    point = np.array([[1.0, 2.0, 3.0]])
    assert maillage.vers_z_haut(point, "z").tolist() == [[1, 2, 3]]
    assert maillage.vers_z_haut(point, "y").tolist() == [[1, -3, 2]]   # le Y d'un OBJ monte
    assert maillage.vers_z_haut(point, "x").tolist() == [[2, 3, 1]]


def test_camera_et_contours():
    # convention de la caméra (reprise telle quelle dans web/js/orienter.js)
    r = maillage.camera(30, 25, 10)
    assert np.allclose(r @ r.T, np.eye(3))
    # vu de dessus (élévation 90°), le haut de l'objet est le plus près de l'œil
    assert np.allclose(maillage.projeter(np.array([[0.0, 0.0, 1.0]]), maillage.camera(0, 90), 0), [[0, 0, 1]])
    # azimut 90° : l'objet tourne, son côté +X part au loin
    assert np.allclose(maillage.projeter(np.array([[1.0, 0.0, 0.0]]), maillage.camera(90, 0), 0), [[0, 0, -1]])
    point = np.array([[0.3, -0.2, 0.5]])
    assert np.allclose(maillage.projeter(point, maillage.camera(30, 25, 10), 40), [[0.46856, -0.40643, 0.37154]], atol=1e-5)
    assert np.allclose(maillage.projeter(point, maillage.camera(-120, 60, -15), 0), [[-0.34108, -0.02415, 0.51292]], atol=1e-5)
    # cube vu de trois quarts : son contour est un hexagone
    points = maillage.normaliser(SOMMETS)
    pixels, hauteur, _ = maillage.cadrer(maillage.projeter(points, maillage.camera(35, 30), 0), 1000)
    assert pixels[:, 0].min() >= 0 and pixels[:, 0].max() <= 1000 and pixels[:, 1].max() <= hauteur
    table = maillage.aretes(TRIANGLES)
    contour = maillage.silhouettes(pixels, table) & maillage.aretes_vives(SOMMETS, TRIANGLES, 30, table)
    assert contour.sum() == 6


def test_apercus():
    svg = maillage.apercu_svg(SOMMETS, TRIANGLES)
    assert svg.startswith("<svg") and svg.count("M") >= 9
    segments = maillage.segments_apercu(SOMMETS, TRIANGLES)
    assert segments.shape == (12, 2, 3) and np.abs(segments).max() <= 1 + 1e-9
    binaire = maillage.apercu_binaire(segments)
    assert binaire[:4] == b"A3D1" and struct.unpack_from("<I", binaire, 4)[0] == 12 and len(binaire) == 8 + 12 * 24
    grille = maillage.segments_apercu(np.zeros((6, 3)) + np.arange(6)[:, None], np.array([[0, 1, 3]]), grille=(2, 3))
    assert len(grille) == 2 * 2 + 3 * 1  # 2 lignes de 2 segments, 3 colonnes de 1


# --- magasin ------------------------------------------------------------------------
def test_magasin(tmp_path):
    pris = set()
    objets = Objets3d(tmp_path / "objets3d", lambda ident: ident in pris)
    fiche = objets.ajouter(stl_binaire(), "  pièce   de test.stl ")
    assert fiche["nom"] == "pièce de test.stl" and fiche["ext"] == "stl"
    assert (fiche["sommets"], fiche["triangles"]) == (8, 12) and fiche["boite"] == [[0, 0, 0], [10, 10, 10]]
    assert objets.ajouter(stl_binaire(), "autre.stl") == {**fiche, "deja": True}
    assert objets.chemin(fiche["id"]).read_bytes() == stl_binaire()
    assert objets.chemin_apercu(fiche["id"]).read_text().startswith("<svg")
    assert objets.fichiers(fiche["id"]) == [objets.racine / "meta" / f"{fiche['id']}.json", objets.chemin(fiche["id"])]
    obj = objets.ajouter(OBJ, "cube.obj")
    assert [f["id"] for f in objets.lister()] == sorted([fiche["id"], obj["id"]], reverse=True)
    objets.renommer(obj["id"], "Cube")
    assert objets.fiche(obj["id"])["nom"] == "Cube"
    with pytest.raises(ValueError):
        objets.ajouter(b"pas un objet", "x.stl")
    assert objets.supprimer(obj["id"]) and objets.fiche(obj["id"]) is None and objets.chemin(obj["id"]) is None
    assert objets.fiche("../meta") is None and objets.chemin_apercu("x") is None


def test_identifiant_libre_parmi_images_et_toiles(donnees, monkeypatch):
    image = donnees.bibliotheque.ajouter(open("exemples/pont.png", "rb").read(), {"nom": "pont"})["id"]
    tirages = [image.split("-")[2], "abcdef"]  # le premier identifiant tiré est celui de l'image
    monkeypatch.setattr("moteur.objets3d.secrets.token_hex", lambda n: tirages.pop(0) if n == 3 and tirages else "0" * 2 * n)
    monkeypatch.setattr("moteur.objets3d.time.strftime",
                        lambda motif, t=None: image[:15] if motif == "%Y%m%d-%H%M%S" else "2026-12-28T00:00:00Z")
    fiche = donnees.objets3d.ajouter(stl_binaire(), "cube.stl")
    assert fiche["id"] != image and fiche["id"].endswith("-abcdef")


# --- nœud Objet 3D et toile d'un objet ----------------------------------------------
def test_toile_d_un_objet(donnees):
    fiche = donnees.objets3d.ajouter(OBJ, "cube.obj")
    ident = donnees.toile_de_l_objet(fiche["id"])
    assert ident == fiche["id"] and donnees.toile_de_l_objet(fiche["id"]) == ident
    toile = donnees.lire(ident)
    assert toile["nom"] == "cube.obj" and toile["noeuds"]["objet"]["type"] == "objet3d"
    assert mt.noeud_de_depart(toile) == "objet" and mt.source_de_la_toile(toile) == ("objet3d", fiche["id"])
    # le nœud de départ reste, sur cet objet ; renommer la toile renomme l'objet
    sans = {**toile, "noeuds": {}}
    with pytest.raises(ValueError, match="Objet 3D"):
        donnees.enregistrer(ident, sans)
    change = {**toile, "noeuds": {"objet": {**toile["noeuds"]["objet"], "reglages": {"objet": ""}}}}
    with pytest.raises(ValueError, match="Objet 3D"):
        donnees.enregistrer(ident, change)
    donnees.enregistrer(ident, {**toile, "nom": "Cube de test"})
    assert donnees.objets3d.fiche(fiche["id"])["nom"] == "Cube de test"
    with pytest.raises(KeyError):
        donnees.toile_de_l_objet("20260101-000000-abcdef")


def test_noeud_objet_3d(donnees):
    fiche = donnees.objets3d.ajouter(OBJ, "cube.obj")
    ident = donnees.toile_de_l_objet(fiche["id"])
    toile = donnees.lire(ident)
    execution.executer(toile, donnees.dossier_toile(ident), donnees.env)
    resultat = execution.etats(toile, donnees.dossier_toile(ident), donnees.env)["objet"]["resultat"]
    [calque] = resultat["sorties"]["objet"]
    assert calque["meta"]["triangles"] == 12 and calque["meta"]["apercu"] == "apercu3d.bin"
    sommets, triangles = maillage.charger(f"{resultat['dossier']}/objet.npz")
    # un OBJ a l'axe Y vers le haut : il est tourné pour que Z monte
    assert np.allclose(sommets, maillage.vers_z_haut(maillage.lire(OBJ, "cube.obj")[0], "y"))
    assert open(f"{resultat['dossier']}/apercu3d.bin", "rb").read(4) == b"A3D1"
    # sans objet, ou un objet disparu : le nœud ne peut pas s'exécuter
    t = mt.valider({**mt.nouvelle_toile("x"), "noeuds": {"o": {"type": "objet3d"}}})[0]
    assert execution.empreintes(t, donnees.env)["o"]["erreur"] == "aucun objet 3D choisi"
    t["noeuds"]["o"]["reglages"]["objet"] = "20260101-000000-abcdef"
    assert execution.empreintes(t, donnees.env)["o"]["erreur"] == "objet 3D introuvable"


def test_fichiers_envoyes_a_une_machine_distante(client):
    reponse = client.post("/api/objets3d", content=stl_binaire(), headers={"X-Nom-Fichier": "cube.stl"})
    objet = reponse.json()["id"]
    ident = client.post(f"/api/objets3d/{objet}/toile").json()["id"]
    toile = client.get(f"/api/toiles/{ident}").json()["toile"]
    calculs = client.app.state.calculs
    fichiers = calculs._entrees(ident, toile, "objet", {}, {})
    assert f"objets3d/meta/{objet}.json" in fichiers and f"objets3d/fichiers/{objet}.stl" in fichiers
    type_objet = registre.type_noeud("objet3d")
    assert type_objet.fichiers_donnees({"objet": ""}, client.app.state.donnees.env) == []


def test_routes_des_objets(client, monkeypatch):
    nouveau = client.post("/api/objets3d", content=stl_ascii(), headers={"X-Nom-Fichier": "cube%20ascii.stl"})
    assert nouveau.status_code == 201 and nouveau.json()["nom"] == "cube ascii.stl"
    objet = nouveau.json()["id"]
    double = client.post("/api/objets3d", content=stl_ascii(), headers={"X-Nom-Fichier": "x.stl"})
    assert double.status_code == 200 and double.json()["deja"] and double.json()["id"] == objet
    assert client.post("/api/objets3d", content=b"", headers={"X-Nom-Fichier": "x.stl"}).status_code == 400
    assert client.post("/api/objets3d", content=b"pas un objet", headers={"X-Nom-Fichier": "x.stl"}).status_code == 400
    monkeypatch.setattr(web, "TAILLE_MAX_OBJET", 100)
    assert client.post("/api/objets3d", content=OBJ, headers={"X-Nom-Fichier": "x.obj"}).status_code == 413
    assert [o["id"] for o in client.get("/api/objets3d").json()["objets"]] == [objet]
    apercu = client.get(f"/api/objets3d/{objet}/apercu.svg")
    assert apercu.status_code == 200 and apercu.headers["content-type"] == "image/svg+xml"
    assert "sandbox" in apercu.headers["content-security-policy"]
    fichier = client.get(f"/api/objets3d/{objet}/fichier")
    assert fichier.content == stl_ascii() and "cube%20ascii.stl" in fichier.headers["content-disposition"]
    assert client.get("/api/objets3d/20260101-000000-abcdef/apercu.svg").status_code == 404
    # sa toile
    creee = client.post(f"/api/objets3d/{objet}/toile")
    assert creee.status_code == 201 and client.post(f"/api/objets3d/{objet}/toile").status_code == 200
    [resume] = [t for t in client.get("/api/toiles").json() if t["id"] == objet]
    assert resume["genre"] == "objet3d" and resume["apercu"] == f"/api/objets3d/{objet}/apercu.svg"
    # utilisé par une autre toile : la suppression est refusée
    image = client.post("/api/bibliotheque", content=open("exemples/pont.png", "rb").read(),
                        headers={"X-Nom-Fichier": "pont.png"}).json()["id"]
    autre = client.post(f"/api/images/{image}/toile").json()["id"]
    toile = client.get(f"/api/toiles/{autre}").json()["toile"]
    toile["noeuds"]["mon_objet"] = {"type": "objet3d", "position": [0, 300], "reglages": {"objet": objet}, "entrees": {}}
    assert client.put(f"/api/toiles/{autre}", json={"toile": toile, "revision": toile["revision"]}).status_code == 200
    assert client.delete(f"/api/objets3d/{objet}").status_code == 409
    toile = client.get(f"/api/toiles/{autre}").json()["toile"]
    del toile["noeuds"]["mon_objet"]
    client.put(f"/api/toiles/{autre}", json={"toile": toile, "revision": toile["revision"]})
    assert client.delete(f"/api/objets3d/{objet}").status_code == 204
    assert client.get(f"/api/toiles/{objet}").status_code == 404 and client.get("/api/objets3d").json()["objets"] == []


def test_la_fusion_ignore_les_toiles_d_objets(donnees):
    fiche = donnees.objets3d.ajouter(stl_binaire(), "cube.stl")
    ident = donnees.toile_de_l_objet(fiche["id"])
    groupes, sans_image = fusion.regrouper(donnees)
    assert ident not in sans_image and not groupes


# --- 3D en traits -------------------------------------------------------------------
from moteur.noeuds import traits3d  # noqa: E402


def sphere(n=48, rayon=1.0, centre=(0, 0, 0)):
    """Sphère en latitudes et longitudes (n × 2n quadrilatères)."""
    theta, phi = np.meshgrid(np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1), indexing="ij")
    points = np.stack([np.sin(theta) * np.cos(phi), np.sin(theta) * np.sin(phi), np.cos(theta)], -1).reshape(-1, 3)
    i = (np.arange(n)[:, None] * (2 * n + 1) + np.arange(2 * n)[None, :]).ravel()
    triangles = np.concatenate([np.column_stack([i, i + 2 * n + 1, i + 1]), np.column_stack([i + 1, i + 2 * n + 1, i + 2 * n + 2])])
    return maillage.souder(points * rayon + np.array(centre), triangles)


def vue(sommets, triangles, azimut=35, elevation=30, champ=0, largeur=1000):
    points = maillage.normaliser(sommets)
    projetes = maillage.projeter(points, maillage.camera(azimut, elevation), champ)
    cadre = maillage.cadrage(projetes, largeur)
    pixels = maillage.en_pixels(projetes, cadre)
    plan = traits3d.plans(pixels, triangles)
    return points, pixels, cadre[3], plan


def longueur(parties):
    return float(np.hypot(parties[:, 2] - parties[:, 0], parties[:, 3] - parties[:, 1]).sum())


def test_tampon_de_profondeur_exact():
    rng = np.random.default_rng(1)
    pixels = np.column_stack([rng.uniform(-5, 70, 60), rng.uniform(-5, 50, 60), rng.uniform(-1, 1, 60)])
    triangles = rng.integers(0, 60, (40, 3))
    triangles = triangles[(triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2]) & (triangles[:, 0] != triangles[:, 2])]
    plan = traits3d.plans(pixels, triangles)
    tampon = traits3d.tampon_profondeur(pixels, triangles, 64, 48, plan, morceau=200)  # petits paquets
    # vérité : pour chaque pixel, le plus proche des triangles qui contiennent son centre
    yy, xx = np.mgrid[:48, :64].astype(float)
    meilleur = np.full((48, 64), -np.inf)
    for (a, b, c), pa, pb, pc in zip(triangles, *plan[:3]):
        A, B, C = pixels[a], pixels[b], pixels[c]
        s = (B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0])
        if abs(s) < 1e-12:
            continue
        l0 = ((B[0] - xx) * (C[1] - yy) - (B[1] - yy) * (C[0] - xx)) / s
        l1 = ((C[0] - xx) * (A[1] - yy) - (C[1] - yy) * (A[0] - xx)) / s
        dedans = (l0 >= -1e-9) & (l1 >= -1e-9) & (1 - l0 - l1 >= -1e-9)
        meilleur = np.where(dedans, np.maximum(meilleur, pa * xx + pb * yy + pc), meilleur)
    t = np.maximum(tampon, 0)
    vu = np.where(tampon >= 0, plan[0][t] * xx + plan[1][t] * yy + plan[2][t], -np.inf)
    assert np.allclose(vu, meilleur) and (tampon >= 0).sum() > 500


@pytest.mark.parametrize("champ", [0, 40])
def test_aretes_cachees_du_cube(champ):
    points, pixels, hauteur, plan = vue(SOMMETS, TRIANGLES, champ=champ)
    table = maillage.aretes(TRIANGLES)
    vives = maillage.aretes_vives(points, TRIANGLES, 30, table)
    paires = table["sommets"][vives]
    tampon = traits3d.tampon_profondeur(pixels, TRIANGLES, 1000, hauteur, plan)
    vus, caches = traits3d.decouper(pixels[paires[:, 0]], pixels[paires[:, 1]], table["faces"][vives],
                                    traits3d.visibilite(tampon, plan))
    # les 3 arêtes qui partent du sommet le plus loin sont cachées
    loin = int(np.argmin(pixels[:, 2]))
    cachees = (paires == loin).any(1)
    attendu = lambda masque: longueur(np.column_stack([pixels[paires[masque, 0], :2], pixels[paires[masque, 1], :2]]))
    assert longueur(vus) == pytest.approx(attendu(~cachees), rel=0.02)
    assert longueur(caches) == pytest.approx(attendu(cachees), rel=0.02)


def test_un_cube_devant_un_autre():
    deuxieme = SOMMETS + np.array([4.0, 25.0, 0.0])  # derrière le premier, un peu à droite
    sommets = np.concatenate([SOMMETS, deuxieme])
    triangles = np.concatenate([TRIANGLES, TRIANGLES + 8])
    points, pixels, hauteur, plan = vue(sommets, triangles, azimut=0, elevation=10)
    tampon = traits3d.tampon_profondeur(pixels, triangles, 1000, hauteur, plan)
    assert set(np.unique(tampon[tampon >= 0]) // 12) == {0, 1}  # on voit un peu du second
    table = maillage.aretes(triangles)
    du_second = (table["sommets"] >= 8).all(1)
    paires = table["sommets"][du_second]
    vus, caches = traits3d.decouper(pixels[paires[:, 0]], pixels[paires[:, 1]], table["faces"][du_second],
                                    traits3d.visibilite(tampon, plan))
    assert longueur(caches) > 0.3 * (longueur(vus) + longueur(caches))  # le premier en cache une bonne part


def test_contour_d_une_sphere():
    sommets, triangles = sphere()
    points, pixels, hauteur, plan = vue(sommets, triangles)
    table = maillage.aretes(triangles)
    contour = maillage.silhouettes(pixels, table)
    paires = table["sommets"][contour]
    tampon = traits3d.tampon_profondeur(pixels, triangles, 1000, hauteur, plan)
    vus, _ = traits3d.decouper(pixels[paires[:, 0]], pixels[paires[:, 1]], table["faces"][contour],
                               traits3d.visibilite(tampon, plan))
    centre = np.array([500, hauteur / 2])
    rayons = np.hypot(*(vus[:, :2] - centre).T)
    assert rayons.std() / rayons.mean() < 0.02 and longueur(vus) == pytest.approx(2 * np.pi * rayons.mean(), rel=0.05)


def test_tranches_et_polylignes():
    points = maillage.normaliser(SOMMETS)
    segments, faces = traits3d.tranches(points, TRIANGLES, 1, 5)
    assert segments.shape == (40, 2, 3) and len(faces) == 40  # 5 plans × 4 faces × 2 triangles
    niveaux = np.unique(np.round(segments[:, :, 1], 9))
    for niveau in niveaux:  # chaque plan : un carré fermé (bouts communs identiques)
        dans = np.isclose(segments[:, 0, 1], niveau)
        polylignes = traits3d.enchainer(segments[dans][:, :, [0, 2]].reshape(-1, 4))
        assert len(polylignes) == 1 and len(polylignes[0]) == 9 and np.allclose(polylignes[0][0], polylignes[0][-1])
    assert len(niveaux) == 5 and np.allclose(np.diff(niveaux), niveaux[1] - niveaux[0])


def test_tranches_dans_les_trois_directions(tmp_path):
    chemin = tmp_path / "objet.npz"
    maillage.ecrire(chemin, SOMMETS, TRIANGLES)
    reglages = {r.cle: r.defaut for r in registre.type_noeud("traits3d").reglages}
    reglages.update(style="tranches", tranches=6, contours=False, caches=False)
    segments = {}
    for direction in ("x", "y", "z", "xyz"):
        dossier = tmp_path / direction
        dossier.mkdir()
        resume = traits3d.dessiner(str(chemin), str(dossier), {**reglages, "direction": direction})
        segments[direction] = resume["sorties"]["traits"]["segments"]
    assert segments["x"] == segments["y"] == segments["z"] > 0
    assert segments["xyz"] == segments["x"] + segments["y"] + segments["z"]


def test_relief_vu_de_dessus_sans_rien_de_cache():
    y, x = np.mgrid[:40, :60]
    hauteurs = np.exp(-(((x - 30) / 12) ** 2 + ((y - 20) / 9) ** 2))
    from moteur.noeuds.trois_d import grille_relief
    sommets, triangles = grille_relief(hauteurs, 0.2)
    assert len(sommets) == 2400 and len(triangles) == 2 * 59 * 39
    points, pixels, hauteur, plan = vue(sommets, triangles, azimut=0, elevation=90)
    segments, faces = traits3d.tranches(points, triangles, 1, 20)
    bouts = [maillage.en_pixels(maillage.projeter(segments[:, k], maillage.camera(0, 90), 0),
                                maillage.cadrage(maillage.projeter(points, maillage.camera(0, 90), 0), 1000))
             for k in (0, 1)]
    tampon = traits3d.tampon_profondeur(pixels, triangles, 1000, hauteur, plan)
    vus, caches = traits3d.decouper(bouts[0], bouts[1], np.column_stack([faces, np.full(len(faces), -1)]),
                                    traits3d.visibilite(tampon, plan))
    assert longueur(caches) < 0.002 * longueur(vus)


def test_hachures_plus_serrees_dans_l_ombre():
    sommets, triangles = sphere()
    points, pixels, hauteur, plan = vue(sommets, triangles, azimut=0, elevation=0)
    tampon = traits3d.tampon_profondeur(pixels, triangles, 1000, hauteur, plan)
    tons = traits3d.eclairage(points, triangles, maillage.camera(0, 0), traits3d.direction_lumiere(-90, 0))
    hachures = traits3d.hachures(tampon, tons, 3, 10.0)  # lumière venue de la gauche
    milieu = (hachures[:, 0] + hachures[:, 2]) / 2
    gauche, droite = longueur(hachures[milieu < 500]), longueur(hachures[milieu >= 500])
    assert droite > 2 * gauche and droite > 0  # la moitié éclairée garde une bande sombre près de l'ombre
    # l'orientation des faces n'y change rien
    retournes = traits3d.eclairage(points, triangles[:, ::-1], maillage.camera(0, 0), traits3d.direction_lumiere(-90, 0))
    assert np.allclose(retournes, tons)
    # le fond (hors de l'objet) n'est jamais hachuré
    assert ((hachures[:, [1, 3]] >= 0) & (hachures[:, [1, 3]] <= hauteur)).all()


def test_mm_par_pixel_comme_le_g_code(tmp_path):
    from moteur.noeuds.trace import GCode
    chemin = tmp_path / "traits.svg"
    traits3d.ecrire_svg(chemin, 2000, 1500, np.array([[0, 0, 100, 0]], float), [])
    calque = {"chemin": str(chemin), "meta": {"largeur_source_px": 2000}}
    for taille in ({"taille_mode": "largeur_mm", "taille_valeur": 300}, {"taille_mode": "hauteur_mm", "taille_valeur": 120},
                   {"taille_mode": "mm_par_px", "taille_valeur": 0.07}):
        assert traits3d.mm_par_pixel(taille, 2000, 1500) == pytest.approx(GCode.facteur(taille, calque))
    assert traits3d.mm_par_pixel(None, 2000, 1500) == pytest.approx(0.1)


def _toile_relief(donnees, reglages_traits, avec_taille=True, gcode_taille=True, reglages_gcode=None):
    import io
    from PIL import Image
    y, x = np.mgrid[:120, :180]
    image = (255 * np.exp(-(((x - 90) / 40) ** 2 + ((y - 60) / 30) ** 2))).astype(np.uint8)
    tampon = io.BytesIO()
    Image.fromarray(image).save(tampon, "PNG")
    ident = donnees.toile_de_l_image(donnees.bibliotheque.ajouter(tampon.getvalue(), {"nom": "bosse.png"})["id"])
    lien = lambda n, p: [{"noeud": n, "port": p}]
    toile = donnees.lire(ident)
    toile["noeuds"].update({
        "relief": {"type": "relief3d", "reglages": {"hauteur": 25, "resolution": 120}, "entrees": {"image": lien("image", "image")}},
        "taille": {"type": "taille_dessin", "reglages": {"taille_valeur": 150}},
        "traits": {"type": "traits3d", "reglages": reglages_traits,
                   "entrees": {"objet": lien("relief", "objet"), **({"taille": lien("taille", "taille")} if avec_taille else {})}},
        "gcode": {"type": "gcode", "reglages": reglages_gcode or {},
                  "entrees": {"traces": lien("traits", "traces"), **({"taille": lien("taille", "taille")} if gcode_taille else {})}}})
    toile = mt.valider(toile)[0]
    donnees.enregistrer(ident, toile)
    execution.executer(toile, donnees.dossier_toile(ident), donnees.env)
    return execution.etats(toile, donnees.dossier_toile(ident), donnees.env)


def test_relief_en_traits_jusqu_au_g_code(donnees):
    etats = _toile_relief(donnees, {"style": "tranches", "tranches": 40, "elevation": 35, "ombres": True,
                                    "ombres_stylo": True})
    traits = etats["traits"]["resultat"]
    assert {c["nom"]: c["meta"]["encre"]["nom"] for p in traits["sorties"].values() for c in p} == {
        "traits": "traits", "ombres": "ombres", "caches": "caches"}
    dessin = traits["infos"]["dessin"]
    assert dessin["largeur"] == 2000 and dessin["segments"]["traits"] > 1000 and dessin["segments"]["caches"] > 0
    svg = open(f"{traits['dossier']}/traits.svg", encoding="utf-8").read()
    assert svg.splitlines()[1] == f'<svg xmlns="http://www.w3.org/2000/svg" width="2000" height="{dessin["hauteur"]}">'
    # aucun morceau perdu au nettoyage du G-code : la longueur écrite est celle du dessin
    import svgpathtools
    chemins, _ = svgpathtools.svg2paths(f"{traits['dossier']}/traits.svg")
    longueur_svg = sum(segment.length() for chemin in chemins for segment in chemin)
    gcode = {c["nom"]: c["meta"]["traceur"]["bilan"] for c in etats["gcode"]["resultat"]["sorties"]["gcode"]}
    assert set(gcode) == {"traits", "ombres"}
    assert gcode["traits"]["ecrit_mm"] == pytest.approx(longueur_svg * 150 / 2000, rel=0.01)
    assert not etats["gcode"]["resultat"]["avertissements"]


def test_le_g_code_previent_des_morceaux_perdus(donnees):
    # 3D en traits préparé pour 150 mm de large, G-code à 100 mm : morceaux de 1,05 × 100 / 150 = 0,7 mm
    etats = _toile_relief(donnees, {"style": "tranches", "tranches": 40}, gcode_taille=False,
                          reglages_gcode={"taille_valeur": 100})
    meta = etats["traits"]["resultat"]["sorties"]["traces"][0]["meta"]
    assert meta["prepare_pour"] == {"mm_par_unite": pytest.approx(150 / 2000), "morceau_mm": 1.05}
    avertissements = etats["gcode"]["resultat"]["avertissements"]
    assert len(avertissements) == 1 and avertissements[0] == (
        "traits : ses morceaux de 0,7 mm passent sous le nettoyage (1 mm), une partie des traits est perdue : il a "
        "été préparé pour 150 mm de large, et le G-code le trace sur 100 mm. Brancher la même « Taille du dessin » "
        "sur les deux nœuds")
    # plus grand que prévu : rien de perdu ; nettoyage au-dessus des morceaux : prévenu aussi
    from moteur.noeuds.trace import morceaux_perdus
    calque = {"nom": "traits", "chemin": "", "meta": meta}
    assert morceaux_perdus([calque], 0.1, 1.0) == []
    assert morceaux_perdus([calque], 150 / 2000, 0) == []
    assert morceaux_perdus([calque], 150 / 2000, 1.5)[0].endswith("régler le nettoyage à 1 mm ou moins")


def test_trop_de_segments(donnees, monkeypatch):
    monkeypatch.setattr(traits3d, "SEGMENTS_MAX", 50)
    with pytest.raises(ValueError, match="segments à tracer, 50 au plus : moins de tranches, un angle"):
        _toile_relief(donnees, {"style": "fil"}, avec_taille=False)
