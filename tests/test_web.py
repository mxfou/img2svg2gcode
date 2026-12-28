"""Serveur web de la toile : sécurité, bibliothèque, toiles, exécution."""

import io
import json
import os
import signal
import time
import zipfile

import numpy as np
import pytest
from PIL import Image
from starlette.testclient import TestClient

import web

ENTETES = {"X-Atelier": "1"}


def _png(largeur=60, hauteur=40, variante=0):
    img = np.full((hauteur, largeur, 3), 255, dtype=np.uint8)
    img[:, : largeur // 2] = (200, 30, 30)
    img[0, 0] = (variante, 255, 255)  # une autre image pour la bibliothèque (pas un doublon)
    img[:, largeur // 2:, 2] = np.linspace(80, 220, largeur - largeur // 2, dtype=np.uint8)
    img[:, largeur // 2:, :2] = 40
    tampon = io.BytesIO()
    Image.fromarray(img).save(tampon, "PNG")
    return tampon.getvalue()


@pytest.fixture
def client(tmp_path):
    with TestClient(web.creer_app(tmp_path / "donnees", local=True), headers=ENTETES) as c:
        yield c


def _attendre(client, ident, etats=("termine", "echec", "annule", "interrompu"), delai=120):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        execution = client.get(f"/api/toiles/{ident}").json()["execution"]
        if execution and execution["etat"] in etats:
            return execution
        time.sleep(0.2)
    raise AssertionError(f"toile {ident} : pas fini en {delai} s")


_VARIANTES = iter(range(1, 255))


def _image(client, nom="pont%20bleu.png"):
    """Une nouvelle image dans la bibliothèque (chaque appel : une autre)."""
    reponse = client.post("/api/bibliotheque", content=_png(variante=next(_VARIANTES)),
                          headers={"X-Nom-Fichier": nom})
    assert reponse.status_code == 201
    return reponse.json()


def _toile_vide(client):
    """Toile d'une nouvelle image : (identifiant, toile)."""
    reponse = client.post(f"/api/images/{_image(client)['id']}/toile", json={})
    assert reponse.status_code == 201
    ident = reponse.json()["id"]
    return ident, client.get(f"/api/toiles/{ident}").json()["toile"]


def _toile(client, modele="couleurs", **reglages):
    """Toile d'une nouvelle image avec une branche du modèle ; `reglages`
    {nœud: {clé: valeur}} est appliqué ; le tout est enregistré."""
    ident, toile = _toile_vide(client)
    toile = client.post(f"/api/toiles/{ident}/branche", json={"modele": modele, "toile": toile}).json()["toile"]
    for noeud, valeurs in reglages.items():
        toile["noeuds"][noeud]["reglages"].update(valeurs)
    reponse = client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": toile["revision"]})
    assert reponse.status_code == 200
    return ident


# --- sécurité ---------------------------------------------------------------
def test_requetes_refusees(tmp_path):
    app = web.creer_app(tmp_path / "d", local=True, hotes={"atelier:8765"})
    with TestClient(app, base_url="http://atelier:8765") as c:
        assert c.get("/api/toiles").status_code == 200
        # sans l'en-tête X-Atelier, ou venue d'un autre site : refusée
        vide = {"toile": {"format": 1, "noeuds": {}}}
        assert c.post("/api/toiles", json=vide).status_code == 403
        assert c.post("/api/toiles", json=vide,
                      headers={**ENTETES, "Origin": "http://mechant.example"}).status_code == 403
        assert c.post("/api/toiles", json=vide,
                      headers={**ENTETES, "Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert c.post("/api/toiles", json=vide,
                      headers={**ENTETES, "Origin": "http://atelier:8765"}).status_code == 201
        # nom d'hôte inattendu (DNS rebinding)
        assert c.get("/api/toiles", headers={"Host": "autre.example"}).status_code == 403
    # hors du tailnet
    with TestClient(web.creer_app(tmp_path / "d"), client=("8.8.8.8", 1234)) as c:
        assert c.get("/api/toiles").status_code == 403
    with TestClient(web.creer_app(tmp_path / "d"), client=("100.101.102.103", 1234)) as c:
        assert c.get("/api/toiles").status_code == 200


def test_corps_json_obligatoire(client):
    ident = _toile(client)
    assert client.post(f"/api/toiles/{ident}/executer", content=b"{}").status_code == 415


# --- bibliothèque -------------------------------------------------------------
def test_bibliotheque(client):
    fiche = _image(client)
    assert fiche["nom"] == "pont bleu.png" and (fiche["largeur"], fiche["hauteur"]) == (60, 40)
    liste = client.get("/api/bibliotheque").json()
    assert [f["id"] for f in liste["images"]] == [fiche["id"]]
    assert client.get(f"/api/bibliotheque/{fiche['id']}/vignette").status_code == 200
    original = client.get(f"/api/bibliotheque/{fiche['id']}/image").content
    assert client.post("/api/bibliotheque", content=b"rien").status_code == 400
    # la même image envoyée de nouveau : pas de doublon, sa fiche (200)
    reponse = client.post("/api/bibliotheque", content=original, headers={"X-Nom-Fichier": "copie.png"})
    assert reponse.status_code == 200 and reponse.json()["id"] == fiche["id"] and reponse.json()["deja"]
    assert len(client.get("/api/bibliotheque").json()["images"]) == 1

    # la toile d'une image : créée une fois, avec son seul nœud Image
    assert client.post(f"/api/images/{fiche['id']}/toile", json={}).json() == {"id": fiche["id"]}
    assert client.post(f"/api/images/{fiche['id']}/toile", json={}).status_code == 200
    assert client.post("/api/images/20990101-000000-abcdef/toile", json={}).status_code == 404
    toile = client.get(f"/api/toiles/{fiche['id']}").json()["toile"]
    assert list(toile["noeuds"]) == ["image"] and toile["nom"] == "pont bleu.png"
    [resume] = client.get("/api/toiles").json()
    assert resume["apercu"] == f"/api/bibliotheque/{fiche['id']}/vignette" and resume["branches"] == 0
    # son image de départ ne peut être ni retirée ni changée
    sans = {**toile, "noeuds": {}}
    assert client.put(f"/api/toiles/{fiche['id']}", json={"toile": sans, "revision": 1}).status_code == 400
    # renommer la toile renomme l'image
    toile["nom"] = "le pont"
    assert client.put(f"/api/toiles/{fiche['id']}", json={"toile": toile, "revision": 1}).status_code == 200
    assert client.get("/api/bibliotheque").json()["images"][0]["nom"] == "le pont"

    # une image qui sert de référence dans une autre toile ne peut pas être supprimée
    autre, toile_autre = _toile_vide(client)
    toile_autre["noeuds"]["reference"] = {"type": "image", "position": [0, 300], "reglages": {"image": fiche["id"]}}
    assert client.put(f"/api/toiles/{autre}", json={"toile": toile_autre, "revision": 1}).status_code == 200
    reponse = client.delete(f"/api/bibliotheque/{fiche['id']}")
    assert reponse.status_code == 409 and "pont bleu.png" in reponse.json()["erreur"]
    # supprimer une image supprime sa toile
    assert client.delete(f"/api/bibliotheque/{autre}").status_code == 204
    assert client.get(f"/api/bibliotheque/{autre}/image").status_code == 404
    assert client.get(f"/api/toiles/{autre}").status_code == 404
    assert client.delete(f"/api/bibliotheque/{fiche['id']}").status_code == 204


# --- toiles -------------------------------------------------------------------
def test_toile_revisions_et_conflit(client):
    ident = _toile(client)
    donnees = client.get(f"/api/toiles/{ident}").json()
    toile = donnees["toile"]
    r = toile["revision"]
    assert toile["nom"] == "pont bleu.png"
    assert {e["etat"] for e in donnees["etats"].values()} == {"jamais"}
    toile["noeuds"]["gravure"]["reglages"]["density"] = 70.0
    reponse = client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": r})
    assert reponse.status_code == 200 and reponse.json()["revision"] == r + 1
    # une autre page qui travaillait sur la révision précédente : conflit
    reponse = client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": r})
    assert reponse.status_code == 409 and reponse.json()["revision"] == r + 1
    toile["noeuds"]["gravure"]["reglages"]["density"] = 900
    assert client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": r + 1}).status_code == 400
    assert client.get("/api/toiles").json()[0]["id"] == ident
    assert client.delete(f"/api/toiles/{ident}").status_code == 204
    assert client.get(f"/api/toiles/{ident}").status_code == 404


def test_catalogue(client):
    reponse = client.get("/api/catalogue", headers={"Accept-Encoding": "gzip"})
    catalogue = reponse.json()
    types = {t["id"]: t for t in catalogue["types"]}
    assert "gmic:fx_engrave" in types and types["gcode"]["sorties"][0]["type"] == "gcode"
    assert {m["nom"] for m in catalogue["modeles"]} >= {"cmjn", "couleurs"}
    assert client.get("/api/catalogue", headers={"If-None-Match": reponse.headers["etag"]}).status_code == 304


# --- exécution ------------------------------------------------------------------
def test_execution_complete(client, capfd):
    ident = _toile(client, separation={"palette": ["#c81e1e", "#2828b4"]}, gcode={"taille_valeur": 60.0})
    assert client.post(f"/api/toiles/{ident}/executer", json={}).status_code == 202
    assert client.post(f"/api/toiles/{ident}/executer", json={}).status_code == 409
    execution = _attendre(client, ident)
    assert execution["etat"] == "termine", client.get(f"/api/toiles/{ident}/journal.txt").text
    # chaque nœud est passé par le lanceur, sans retomber sur un nouveau Python
    assert client.app.state.calculs.lanceur.pid is not None
    assert "lanceur indisponible" not in capfd.readouterr().err
    assert execution["faits"] == execution["plan"] and len(execution["plan"]) == 8
    donnees = client.get(f"/api/toiles/{ident}").json()
    assert {e["etat"] for e in donnees["etats"].values()} == {"a_jour"}
    journal = client.get(f"/api/toiles/{ident}/journal.txt").text
    assert "[1/8] Image (image)" in journal and "[8/8] Rendu du G-code (rendu)" in journal

    # fichiers produits, miniatures (luminosité 16 bits comprise), zip du G-code
    rendu = donnees["etats"]["rendu"]["resultat"]
    url = f"/api/toiles/{ident}/resultats/rendu/{rendu['empreinte']}/compose.png"
    assert client.get(url).headers["content-type"] == "image/png"
    assert client.get(url.replace("/resultats/", "/miniatures/") + "?taille=50").status_code == 200
    separation = donnees["etats"]["separation"]["resultat"]
    luminosite = separation["sorties"]["luminosite"][0]["fichier"]
    url = f"/api/toiles/{ident}/miniatures/separation/{separation['empreinte']}/{luminosite}"
    assert client.get(url).status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/toiles/{ident}/gcode.zip?noeud=gcode").content))
    # G-code « prêts » pour le traceur n°5 : <dessin>_<branche>_<couleur>_<vitesse>.gcode, la toile pour source
    assert sorted(archive.namelist()) == ["pont bleu_Couleurs_2828b4_3500.gcode",
                                          "pont bleu_Couleurs_c81e1e_3500.gcode", "toile.json"]
    assert archive.read("pont bleu_Couleurs_c81e1e_3500.gcode").decode().startswith(
        "; traceur5: 1\n; source: pont bleu.png\n")
    reponse = client.get(f"/api/toiles/{ident}/gcode?noeud=gcode&calque=couleur1_c81e1e")
    assert "pont%20bleu_Couleurs_c81e1e_3500.gcode" in reponse.headers["content-disposition"]
    assert reponse.text == archive.read("pont bleu_Couleurs_c81e1e_3500.gcode").decode()
    assert client.get(f"/api/toiles/{ident}/gcode?noeud=gcode&calque=inconnu").status_code == 404
    assert client.get(f"/api/toiles/{ident}/gcode.zip?noeud=rendu").status_code == 404
    # la liste montre toujours l'image de départ
    assert client.get("/api/toiles").json()[0]["apercu"] == f"/api/bibliotheque/{ident}/vignette"

    # rien à refaire ; puis un seul nœud forcé
    client.post(f"/api/toiles/{ident}/executer", json={})
    assert _attendre(client, ident)["plan"] == []
    client.post(f"/api/toiles/{ident}/executer", json={"noeud": "gravure", "forcer": True})
    assert _attendre(client, ident)["plan"] == ["gravure"]

    # flux d'évènements : état complet au premier message
    with client.stream("GET", f"/api/toiles/{ident}/evenements?une_fois") as flux:
        message = next(json.loads(ligne[6:]) for ligne in flux.iter_lines() if ligne.startswith("data: "))
    assert message["revision"] == 2 and message["etats"]["rendu"]["etat"] == "a_jour"
    assert "[1/1] Engrave (gravure)" in "\n".join(message["lignes"])


def test_envoi_au_traceur(tmp_path, monkeypatch):
    """Les G-code partent à la page du traceur n°5 (POST /televerser, en-tête
    X-Machines: page), à l'adresse configurée seulement."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    recus = []

    class Traceur(BaseHTTPRequestHandler):
        def do_POST(self):
            corps = self.rfile.read(int(self.headers["Content-Length"]))
            recus.append((self.path, self.headers.get("X-Machines"), corps.decode()))
            reponse = json.dumps({"ok": True, "valeur": {}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reponse)))
            self.end_headers()
            self.wfile.write(reponse)

        def log_message(self, *_):
            pass

    serveur = HTTPServer(("127.0.0.1", 0), Traceur)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
            ident = _toile(c, separation={"palette": ["#c81e1e", "#2828b4"]}, gcode={"taille_valeur": 60.0})
            c.post(f"/api/toiles/{ident}/executer", json={})
            assert _attendre(c, ident)["etat"] == "termine"
            assert c.get("/api/traceur").json() == {"configure": False, "hote": None}
            assert c.post(f"/api/toiles/{ident}/traceur", json={"noeud": "gcode"}).status_code == 404
            monkeypatch.setenv("IMG2SVG2GCODE_TRACEUR", f"http://127.0.0.1:{serveur.server_port}/")
            assert c.get("/api/traceur").json() == {"configure": True, "hote": "127.0.0.1"}
            reponse = c.post(f"/api/toiles/{ident}/traceur", json={"noeud": "gcode"})
            assert reponse.status_code == 200 and all(e["ok"] for e in reponse.json()["envois"])
    finally:
        serveur.shutdown()
    assert sorted(r[0] for r in recus) == [
        "/televerser?nom=pont%20bleu_Couleurs_2828b4_3500.gcode",
        "/televerser?nom=pont%20bleu_Couleurs_c81e1e_3500.gcode"]
    assert all("; stylo:" not in r[2] and "; couleur: #" in r[2] for r in recus)  # pas de stylo nommé
    assert all(r[1] == "page" and r[2].startswith("; traceur5: 1\n; source: pont bleu.png\n") for r in recus)


def test_execution_d_un_noeud_et_echec(client):
    ident = _toile(client)
    client.post(f"/api/toiles/{ident}/executer", json={"noeud": "normalisation"})
    assert _attendre(client, ident)["plan"] == ["image", "separation", "normalisation"]
    etats = client.get(f"/api/toiles/{ident}").json()["etats"]
    assert etats["normalisation"]["etat"] == "a_jour" and etats["gravure"]["etat"] == "jamais"
    # un nœud qui échoue arrête le calcul
    toile = client.get(f"/api/toiles/{ident}").json()["toile"]
    toile["noeuds"]["libre"] = {"type": "gmic_libre", "position": [0, 300],
                                "reglages": {"commande": "commande_qui_n_existe_pas"},
                                "entrees": {"images": [{"noeud": "normalisation", "port": "couleurs"}]}}
    client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": toile["revision"]})
    client.post(f"/api/toiles/{ident}/executer", json={"noeud": "libre"})
    execution = _attendre(client, ident)
    assert execution["etat"] == "echec" and execution["en_cours"] == "libre"
    assert "commande_qui_n_existe_pas" in client.get(f"/api/toiles/{ident}/journal.txt").text
    # le motif de l'échec, tiré du journal, suit le message
    assert execution["erreur"].startswith("le nœud libre (")
    assert "commande_qui_n_existe_pas" in execution["erreur"].split("a échoué : ", 1)[1]


def test_motif_d_echec(tmp_path):
    journal = tmp_path / "journal.txt"
    journal.write_text(
        "[1/2] G-code (gcode) · 6 cœurs\n"
        "[gcode] ⚠️  aucun trait après le nettoyage\n"
        "[gcode] [cyan] 10212 chemins après nettoyage\n"
        "[rendu] ⚠️  autre nœud\n"
        "[gcode] ⚠️  le dessin dépasse la feuille A3 portrait (297 × 420 mm)\n"
        "[casse] ⚠️  un avertissement d'abord\n"
        "[casse] Traceback (most recent call last):\n"
        '[casse]   File "x.py", line 1, in <module>\n'
        "[casse]     f()\n"
        "[casse] ZeroDivisionError: division by zero\n", encoding="utf-8")
    assert web.motif_d_echec(journal, "gcode") == "le dessin dépasse la feuille A3 portrait (297 × 420 mm)"
    assert web.motif_d_echec(journal, "casse") == "ZeroDivisionError: division by zero"
    assert web.motif_d_echec(journal, "muet") is None
    assert web.motif_d_echec(journal, "muet", -9) == "arrêté par le signal SIGKILL"
    assert web.motif_d_echec(tmp_path / "absent.txt", "gcode") is None


def _toile_lente(client):
    """Toile dont le nœud « libre » dure 30 s (commande shell sleep)."""
    ident = _toile(client)
    toile = client.get(f"/api/toiles/{ident}").json()["toile"]
    toile["noeuds"]["libre"] = {"type": "gmic_libre", "position": [0, 300],
                                "reglages": {"commande": 'x "sleep 30"'}, "entrees": {}}
    client.put(f"/api/toiles/{ident}", json={"toile": toile, "revision": toile["revision"]})
    client.post(f"/api/toiles/{ident}/executer", json={"noeud": "libre"})
    _attendre(client, ident, etats=("en_cours",))
    return ident


def _processus_en_cours(calculs, ident, noeud=None):
    """Le processus du nœud `noeud` (par défaut : le premier en cours) de la
    toile, dès qu'il est lancé."""
    for _ in range(100):
        en_cours = calculs.processus.get(ident) or {}
        if noeud in en_cours or (noeud is None and en_cours):
            return en_cours[noeud] if noeud else next(iter(en_cours.values()))
        time.sleep(0.1)
    raise AssertionError("aucun nœud lancé")


def test_annulation(client):
    ident = _toile_lente(client)
    debut = time.monotonic()
    assert client.post(f"/api/toiles/{ident}/annuler").status_code == 200
    execution = _attendre(client, ident)
    assert execution["etat"] == "annule" and time.monotonic() - debut < 10
    assert client.post(f"/api/toiles/{ident}/annuler").status_code == 409


def test_arret_exterieur_marque_interrompu(client):
    """systemd qui arrête le service envoie SIGTERM à tout le groupe : le
    calcul est interrompu, pas en échec."""
    ident = _toile_lente(client)
    os.killpg(_processus_en_cours(client.app.state.calculs, ident).pid, signal.SIGTERM)
    assert _attendre(client, ident)["etat"] == "interrompu"


def _toile_simple(client):
    """Toile Image → commande G'MIC libre (un petit calcul de deux nœuds)."""
    image = _image(client)["id"]
    noeuds = {"image": {"type": "image", "position": [0, 0], "reglages": {"image": image}},
              "libre": {"type": "gmic_libre", "position": [300, 0], "reglages": {"commande": "negate"},
                        "entrees": {"images": [{"noeud": "image", "port": "image"}]}}}
    return client.post("/api/toiles", json={"toile": {"format": 1, "nom": "simple", "noeuds": noeuds}}).json()["id"]


def test_lanceur_garde_le_moteur_charge(client):
    """Les nœuds sont des copies d'un même lanceur, gardé d'un calcul à l'autre."""
    ident = _toile_simple(client)
    lanceur = client.app.state.calculs.lanceur
    assert lanceur is not None and lanceur.pid is None  # démarré au premier nœud seulement
    client.post(f"/api/toiles/{ident}/executer", json={})
    assert _attendre(client, ident)["etat"] == "termine"
    premier = lanceur.pid
    assert premier is not None
    journal = client.get(f"/api/toiles/{ident}/journal.txt").text
    assert journal.count("terminé en") == 2
    client.post(f"/api/toiles/{ident}/executer", json={"noeud": "libre", "forcer": True})
    assert _attendre(client, ident)["etat"] == "termine" and lanceur.pid == premier


def test_lanceur_arrete_en_plein_calcul(client):
    """Lanceur tué (mémoire, plantage) : son nœud en cours est arrêté, puis
    relancé par un nouveau lanceur, et le calcul finit."""
    ident = _toile_branches(client, {"lent": 'x "sleep 4"'})
    client.post(f"/api/toiles/{ident}/executer", json={})
    calculs = client.app.state.calculs
    noeud, premier = _processus_en_cours(calculs, ident, "lent").pid, calculs.lanceur.pid
    os.kill(premier, signal.SIGKILL)
    for _ in range(50):  # plus rien dans le groupe du nœud (sleep compris)
        try:
            os.killpg(noeud, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("nœud encore en vie")
    execution = _attendre(client, ident)
    assert execution["etat"] == "termine" and "lent" in execution["faits"]
    assert calculs.lanceur.pid not in (None, premier)
    journal = client.get(f"/api/toiles/{ident}/journal.txt").text
    assert "perdue : le nœud repart" in journal and journal.count("(lent)") == 2


def test_sans_lanceur(tmp_path, monkeypatch):
    """Sans lanceur (désactivé, ou qui ne démarre pas) : un nouveau Python par nœud."""
    monkeypatch.setenv("IMG2SVG2GCODE_LANCEUR", "0")
    with TestClient(web.creer_app(tmp_path / "a", local=True), headers=ENTETES) as c:
        assert c.app.state.calculs.lanceur is None
        ident = _toile_simple(c)
        c.post(f"/api/toiles/{ident}/executer", json={})
        assert _attendre(c, ident)["etat"] == "termine"
    monkeypatch.delenv("IMG2SVG2GCODE_LANCEUR")
    with TestClient(web.creer_app(tmp_path / "b", local=True), headers=ENTETES) as c:
        c.app.state.calculs.lanceur.python = str(tmp_path / "python-absent")
        ident = _toile_simple(c)
        c.post(f"/api/toiles/{ident}/executer", json={})
        assert _attendre(c, ident)["etat"] == "termine"
        assert c.get(f"/api/toiles/{ident}/journal.txt").text.count("terminé en") == 2


def _toile_branches(client, commandes):
    """Image → une commande G'MIC libre par branche ({nœud: commande})."""
    image = _image(client)["id"]
    noeuds = {"image": {"type": "image", "position": [0, 0], "reglages": {"image": image}}}
    for k, (nom, commande) in enumerate(commandes.items()):
        noeuds[nom] = {"type": "gmic_libre", "position": [300, 150 * k], "reglages": {"commande": commande},
                       "entrees": {"images": [{"noeud": "image", "port": "image"}]}}
    return client.post("/api/toiles", json={"toile": {"format": 1, "nom": "branches", "noeuds": noeuds}}).json()["id"]


def _actifs(client, ident, nombre, delai=60):
    """Nœuds en cours dès qu'ils sont `nombre` à calculer en même temps."""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        execution = client.get(f"/api/toiles/{ident}").json()["execution"]
        if execution and len(execution.get("actifs") or []) == nombre:
            return set(execution["actifs"])
        time.sleep(0.1)
    raise AssertionError(f"jamais {nombre} nœuds en même temps")


def test_branches_en_parallele(tmp_path, monkeypatch):
    """Deux branches indépendantes calculent en même temps, chacune avec sa
    part des cœurs (ici 2 en tout), et leurs lignes du journal sont marquées."""
    monkeypatch.setenv("IMG2SVG2GCODE_COEURS", "2")
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        lent = 'e coeurs=$IMG2SVG2GCODE_COEURS x "sleep 3"'
        ident = _toile_branches(c, {"lent1": lent, "lent2": lent})
        c.post(f"/api/toiles/{ident}/executer", json={})
        assert _actifs(c, ident, 2) == {"lent1", "lent2"}
        execution = _attendre(c, ident)
        assert execution["etat"] == "termine" and sorted(execution["faits"]) == ["image", "lent1", "lent2"]
        assert execution["actifs"] == []
        journal = c.get(f"/api/toiles/{ident}/journal.txt").text
        assert "(lent1) · 1 cœur" in journal and "(lent2) · 1 cœur" in journal
        assert journal.count("coeurs=1") == 2
        assert "[lent1]    terminé en" in journal and "[lent2]    terminé en" in journal


def test_echec_d_une_branche(client):
    """Une branche qui échoue arrête le calcul, mais l'autre, déjà lancée,
    finit et garde son résultat."""
    ident = _toile_branches(client, {"casse": "commande_qui_n_existe_pas", "lent": 'x "sleep 2"'})
    client.post(f"/api/toiles/{ident}/executer", json={})
    execution = _attendre(client, ident)
    assert execution["etat"] == "echec" and execution["en_cours"] == "casse" and "lent" in execution["faits"]
    etats = client.get(f"/api/toiles/{ident}").json()["etats"]
    assert etats["lent"]["etat"] == "a_jour" and etats["casse"]["etat"] == "jamais"


def test_annulation_de_deux_branches(client):
    ident = _toile_branches(client, {"a": 'x "sleep 30"', "b": 'x "sleep 30"'})
    client.post(f"/api/toiles/{ident}/executer", json={})
    _actifs(client, ident, 2)
    debut = time.monotonic()
    assert client.post(f"/api/toiles/{ident}/annuler").status_code == 200
    execution = _attendre(client, ident)
    assert execution["etat"] == "annule" and time.monotonic() - debut < 10
    assert not client.app.state.calculs.processus.get(ident)


def _machines(tmp_path, monkeypatch, serveur=False):
    """Machines de calcul : une machine « simulee » (poste dans tmp_path, sur
    cette machine, sans ssh ni copie du code) et, si `serveur`, le serveur
    lui-même, plus lent."""
    lignes = ['[[machine]]', 'nom = "simulee"', f'poste = "{tmp_path / "poste"}"', f'code = "{web.RACINE}"',
              'coeurs = 2', 'reserve = 0', 'charge = false', 'vitesse = 2', '']
    if serveur:
        lignes += ['[[machine]]', 'nom = "serveur"', 'locale = true', 'coeurs = 1', 'reserve = 0', 'charge = false', '']
    (tmp_path / "machines.toml").write_text("\n".join(lignes))
    monkeypatch.setenv("IMG2SVG2GCODE_MACHINES", str(tmp_path / "machines.toml"))


def test_calcul_sur_une_autre_machine(tmp_path, monkeypatch):
    """Le serveur ne calcule pas : les nœuds partent sur l'autre machine avec
    leurs entrées (image de la bibliothèque, résultats des parents), leur
    journal passe par sa connexion, et leurs résultats reviennent."""
    _machines(tmp_path, monkeypatch)
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        ident = _toile_branches(c, {"a": "negate", "b": "e coeurs=$IMG2SVG2GCODE_COEURS"})
        c.post(f"/api/toiles/{ident}/executer", json={})
        execution = _attendre(c, ident)
        journal = c.get(f"/api/toiles/{ident}/journal.txt").text
        assert execution["etat"] == "termine", journal
        donnees = c.get(f"/api/toiles/{ident}").json()
        assert {e["etat"] for e in donnees["etats"].values()} == {"a_jour"}
        assert "(image) · 1 cœur sur simulee" in journal and "(b) · 1 cœur sur simulee" in journal
        assert "[a]    terminé en" in journal and "coeurs=1" in journal
        resultat = donnees["etats"]["a"]["resultat"]
        fichier = resultat["sorties"]["images"][0]["fichier"]
        assert c.get(f"/api/toiles/{ident}/resultats/a/{resultat['empreinte']}/{fichier}").status_code == 200
    assert (tmp_path / "poste" / "donnees" / "toiles" / ident / "resultats" / "a").is_dir()


def test_machine_perdue_en_plein_calcul(tmp_path, monkeypatch):
    """La machine disparaît pendant un nœud : il repart sur une autre."""
    _machines(tmp_path, monkeypatch, serveur=True)
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        ident = _toile_branches(c, {"lent": 'x "sleep 3"'})
        calculs = c.app.state.calculs
        for _ in range(100):  # poste de la machine prêt (moteur chargé)
            if calculs.machines.par_nom("simulee").pret:
                break
            time.sleep(0.1)
        c.post(f"/api/toiles/{ident}/executer", json={})
        _processus_en_cours(calculs, ident, "lent")
        os.kill(calculs.machines.par_nom("simulee").lanceur.pid, signal.SIGKILL)
        execution = _attendre(c, ident)
        journal = c.get(f"/api/toiles/{ident}/journal.txt").text
        assert execution["etat"] == "termine", journal
        assert "(lent) · 2 cœurs sur simulee" in journal and "machine simulee perdue" in journal
        assert "(lent) · 1 cœur sur serveur" in journal


def test_annulation_sur_une_autre_machine(tmp_path, monkeypatch):
    _machines(tmp_path, monkeypatch)
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        ident = _toile_branches(c, {"lent": 'x "sleep 30"'})
        c.post(f"/api/toiles/{ident}/executer", json={})
        _processus_en_cours(c.app.state.calculs, ident, "lent")
        debut = time.monotonic()
        assert c.post(f"/api/toiles/{ident}/annuler").status_code == 200
        assert _attendre(c, ident)["etat"] == "annule" and time.monotonic() - debut < 10


def test_calcul_en_cours_au_demarrage_marque_interrompu(tmp_path):
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        ident = _toile(c)
    (tmp_path / "d" / "toiles" / ident / "execution.json").write_text(json.dumps({"etat": "en_cours"}))
    with TestClient(web.creer_app(tmp_path / "d", local=True), headers=ENTETES) as c:
        assert c.get(f"/api/toiles/{ident}").json()["execution"]["etat"] == "interrompu"


def test_chemins_proteges(client):
    ident = _toile(client)
    for url in [f"/api/toiles/{ident}/resultats/image/../toile.json",
                f"/api/toiles/{ident}/resultats/image/abc/image.png",
                f"/api/toiles/{ident}/resultats/image/{'0' * 24}/..%2Ftoile.json",
                f"/api/toiles/{ident}/ancien/..%2Ftoile.json",
                "/api/toiles/..%2F..%2Fetc/journal.txt",
                "/api/bibliotheque/..%2Fmeta/image"]:
        assert client.get(url).status_code == 404, url


def test_version_de_la_page(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "js" / "a.js").write_text("1")
    avant = web.version_interface(tmp_path)
    (tmp_path / "js" / "a.js").write_text("2")
    assert web.version_interface(tmp_path) != avant


def test_branches_et_modeles(client):
    """Une branche ajoutée depuis un modèle intégré ou enregistré ; un modèle
    fait d'une sélection (sans l'image de la toile, avec réglages et notes).
    Même nom : 409, sauf à remplacer ; renommer et supprimer."""
    ident, toile = _toile_vide(client)
    reponse = client.post(f"/api/toiles/{ident}/branche", json={"modele": "cmjn", "toile": toile})
    assert reponse.status_code == 200
    ajout = reponse.json()
    toile = ajout["toile"]
    assert "cmjn" in ajout["noeuds"] and toile["cadres"][ajout["cadre"]]["titre"] == "CMJN"
    assert toile["noeuds"]["cmjn"]["entrees"]["image"] == [{"noeud": "image", "port": "image"}]
    # rien n'est enregistré : la page reprend la toile
    assert list(client.get(f"/api/toiles/{ident}").json()["toile"]["noeuds"]) == ["image"]
    # sans toile dans la requête : l'enregistrée ; branchée sur un autre nœud
    assert client.post(f"/api/toiles/{ident}/branche", json={"modele": "cmjn"}).status_code == 200
    reponse = client.post(f"/api/toiles/{ident}/branche", json={"modele": "cmjn", "toile": toile, "point": "gcode"})
    assert reponse.status_code == 400 and "sélectionne un nœud" in reponse.json()["erreur"]
    assert client.post(f"/api/toiles/{ident}/branche", json={"modele": "inconnu"}).status_code == 400
    assert client.post(f"/api/toiles/{ident}/branche", json={"modele": "perso:20990101-000000-abcdef"}
                       ).status_code == 404

    toile["noeuds"]["gravure"]["reglages"]["radius"] = 0.7
    toile["notes"] = {"n1": {"position": [0, 200], "taille": [200, 100], "texte": "ma recette"}}
    selection = {"toile": toile, "noeuds": ["image", "cmjn", "niveaux", "gravure"], "notes": ["n1"]}
    assert client.post("/api/modeles", json={**selection, "titre": "  "}).status_code == 400
    assert client.post("/api/modeles", json={**selection, "noeuds": "cmjn", "titre": "x"}).status_code == 400
    reponse = client.post("/api/modeles", json={**selection, "noeuds": ["niveaux", "deformation"], "titre": "x"})
    assert reponse.status_code == 400 and "plusieurs sorties extérieures" in reponse.json()["erreur"]
    reponse = client.post("/api/modeles", json={**selection, "titre": "Ma  recette"})
    assert reponse.status_code == 201
    modele = reponse.json()["id"]
    [resume] = client.get("/api/modeles").json()
    assert resume["id"] == modele and resume["titre"] == "Ma recette" and resume["noeuds"] == 3

    # même nom (casse comprise) : refusé, puis remplacé
    reponse = client.post("/api/modeles", json={**selection, "titre": "ma recette"})
    assert reponse.status_code == 409 and reponse.json()["id"] == modele
    assert client.post("/api/modeles", json={**selection, "titre": "ma recette", "remplacer": True}
                       ).json()["id"] == modele
    assert len(client.get("/api/modeles").json()) == 1

    # la branche enregistrée, ajoutée à la toile d'une autre image
    autre, toile_autre = _toile_vide(client)
    ajout = client.post(f"/api/toiles/{autre}/branche", json={"modele": f"perso:{modele}", "toile": toile_autre}
                        ).json()
    copie = ajout["toile"]
    assert sorted(ajout["noeuds"]) == ["cmjn", "gravure", "niveaux"]
    assert copie["noeuds"]["gravure"]["reglages"]["radius"] == 0.7
    assert copie["cadres"][ajout["cadre"]]["titre"] == "ma recette"  # titre du modèle remplacé
    assert [n["texte"] for n in copie["notes"].values()] == ["ma recette"]
    assert copie["noeuds"]["image"]["reglages"]["image"] == autre
    assert client.put(f"/api/toiles/{autre}", json={"toile": copie, "revision": 1}).status_code == 200

    # renommer (pas sur le nom d'un autre), supprimer
    autre_modele = client.post("/api/modeles", json={**selection, "titre": "Autre"}).json()["id"]
    assert client.put(f"/api/modeles/{modele}", json={"titre": "autre"}).status_code == 409
    assert client.put(f"/api/modeles/{modele}", json={"titre": "Recette du pont"}).status_code == 204
    assert [m["titre"] for m in client.get("/api/modeles").json()] == ["Autre", "Recette du pont"]
    assert client.delete(f"/api/modeles/{autre_modele}").status_code == 204
    assert [m["id"] for m in client.get("/api/modeles").json()] == [modele]
    assert client.put("/api/modeles/inconnu", json={"titre": "x"}).status_code == 404
    # modifier sans l'en-tête X-Atelier : refusé
    assert client.delete(f"/api/modeles/{modele}", headers={"X-Atelier": ""}).status_code == 403


def test_toile_de_generation(client):
    """La toile cachée de « Créer une image avec Venice » : un nœud Générer,
    absente de la liste des toiles."""
    assert client.post("/api/generation", json={}).json() == {"id": "generation"}
    toile = client.get("/api/toiles/generation").json()["toile"]
    assert {i: n["type"] for i, n in toile["noeuds"].items()} == {"generer": "venice_generer"}
    toile["noeuds"]["generer"]["reglages"]["consigne"] = "un pont"
    assert client.put("/api/toiles/generation", json={"toile": toile, "revision": 1}).status_code == 200
    assert client.post("/api/generation", json={}).status_code == 200
    assert client.get("/api/toiles/generation").json()["toile"]["noeuds"]["generer"]["reglages"]["consigne"] == "un pont"
    assert client.get("/api/toiles").json() == []


def test_mes_palettes(client):
    couleurs = [{"hex": "#d8322a", "stylo": "feutre rouge"}, {"hex": "#1f4ea8"}]
    assert client.get("/api/palettes").json() == []
    reponse = client.post("/api/palettes", json={"titre": "Feutres", "couleurs": couleurs})
    assert reponse.status_code == 201
    ident = reponse.json()["id"]
    [palette] = client.get("/api/palettes").json()
    assert palette["titre"] == "Feutres" and palette["couleurs"][1] == {"hex": "#1f4ea8", "stylo": ""}
    double = client.post("/api/palettes", json={"titre": "feutres", "couleurs": couleurs[:1]})
    assert double.status_code == 409 and double.json()["id"] == ident
    assert client.post("/api/palettes", json={"titre": "feutres", "couleurs": couleurs[:1],
                                              "remplacer": True}).status_code == 201
    assert len(client.get("/api/palettes").json()[0]["couleurs"]) == 1
    assert client.post("/api/palettes", json={"titre": "vide", "couleurs": []}).status_code == 400
    assert client.post("/api/palettes", json={"titre": "x", "couleurs": [{"hex": "rouge"}]}).status_code == 400
    assert client.put(f"/api/palettes/{ident}", json={"titre": "Mes feutres"}).status_code == 204
    assert client.get("/api/palettes").json()[0]["titre"] == "Mes feutres"
    assert client.put("/api/palettes/20260101-000000-abcdef", json={"titre": "x"}).status_code == 404
    assert client.delete(f"/api/palettes/{ident}").status_code == 204
    assert client.get("/api/palettes").json() == []
    assert client.delete("/api/palettes/abc").status_code == 404
