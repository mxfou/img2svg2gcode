"""Nœuds Venice (appels payants) : confirmation, plafonds, quota, résultat
gardé, clé jamais transmise aux calculs. Venice est toujours remplacé par un
faux client : aucun test ne fait d'appel réel."""

import io
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from starlette.testclient import TestClient

import web
from moteur import execution, toile
from moteur.donnees import Donnees
from moteur.venice import Venice
from moteur.venice.catalogue import PRIX_DETOURER

ENTETES = {"X-Atelier": "1"}
_USD = lambda x: {"usd": x, "diem": x}  # noqa: E731

MODELES = {
    "image": [
        {"id": "pix", "model_spec": {
            "name": "Pixel", "traits": ["default"], "privacy": "private", "pricing": {"generation": _USD(0.01)},
            "constraints": {"promptCharacterLimit": 50, "steps": {"default": 25}}}},
        {"id": "palier", "model_spec": {
            "name": "Palier", "pricing": {"resolutions": {"1K": _USD(0.07), "2K": _USD(0.1)}},
            "constraints": {"promptCharacterLimit": 1000, "resolutions": ["1K", "2K"], "defaultResolution": "1K",
                            "aspectRatios": ["1:1", "16:9"], "defaultAspectRatio": "1:1"}}},
    ],
    "inpaint": [
        {"id": "retouche", "model_spec": {
            "name": "Retouche", "privacy": "anonymized", "pricing": {"inpaint": _USD(0.04),
                                            "inputImages": {"included": 1, "additional": _USD(0.01)}},
            "constraints": {"promptCharacterLimit": 1500, "aspectRatios": ["auto", "1:1"],
                            "combineImages": True, "maxInputImages": 3}}},
    ],
    "upscale": [{"id": "upscaler", "model_spec": {"pricing": {"upscale": {"2x": _USD(0.02), "4x": _USD(0.08)}}}}],
}


def _png(couleur=(200, 30, 120), taille=(40, 30)):
    tampon = io.BytesIO()
    Image.new("RGB", taille, couleur).save(tampon, "PNG")
    return tampon.getvalue()


class FauxVenice:
    def __init__(self):
        self.appels = []
        self.diem = 3.25

    def list_models(self, *, kind):
        return {"data": MODELES[kind]}

    def list_styles(self):
        return ["Anime"]

    def get_rate_limits(self):
        if self.diem is None:
            raise ConnectionError("Venice injoignable")
        return SimpleNamespace(diem=self.diem, usd=12.5, next_epoch="2026-12-12T00:00:00.000Z")

    def generate_images(self, **kw):
        self.appels.append(("generer", kw))
        return [_png((10 * k, 0, 0)) for k in range(kw.get("variants", 1))]

    def edit_image(self, **kw):
        self.appels.append(("editer", kw))
        return _png((0, 0, 255))

    def multi_edit_image(self, **kw):
        self.appels.append(("multi", kw))
        return _png((0, 255, 0))

    def upscale_image(self, image, **kw):
        self.appels.append(("agrandir", kw))
        return _png(taille=(80, 60))

    def remove_background_bytes(self, image):
        self.appels.append(("detourer", {}))
        return _png((0, 0, 0))


@pytest.fixture
def faux():
    return FauxVenice()


@pytest.fixture
def donnees(tmp_path, faux):
    d = Donnees(tmp_path / "donnees")
    d.env.venice = Venice(d.racine, lambda: faux, plafond_jour=2.0, reserve_diem=0.5)
    return d


def _toile_detourer(donnees, n_images=1):
    """Image(s) → Détourer → commande G'MIC libre."""
    noeuds = {}
    for k in range(n_images):
        fiche = donnees.bibliotheque.ajouter(_png((50 * k, 80, 80)), {"nom": f"essai{k}.png"})
        noeuds[f"image{k}"] = {"type": "image", "position": [0, 100 * k], "reglages": {"image": fiche["id"]}}
    noeuds["detourer"] = {"type": "venice_detourer", "position": [300, 0], "entrees": {
        "images": [{"noeud": f"image{k}", "port": "image"} for k in range(n_images)]}}
    noeuds["flou"] = {"type": "gmic_libre", "position": [600, 0], "reglages": {"commande": "blur 1"},
                      "entrees": {"images": [{"noeud": "detourer", "port": "images"}]}}
    t = toile.valider({"format": 1, "nom": "essai", "noeuds": noeuds})[0]
    return t, donnees.creer(t)


def _confirmer(t, dossier, env, *noeuds):
    return {n: {"reglages": execution.empreinte_reglages(t["noeuds"][n]),
                "plafond": execution.estimer(t, dossier, env, n)[0]} for n in noeuds}


def test_aucun_appel_sans_confirmation(donnees, faux):
    t, ident = _toile_detourer(donnees)
    dossier = donnees.dossier_toile(ident)
    plan = execution.planifier(t, dossier, donnees.env)
    assert plan["a_confirmer"] == ["detourer"] and "detourer" not in plan["noeuds"]
    with pytest.raises(ValueError, match="à confirmer"):
        execution.executer(t, dossier, donnees.env)
    # le nœud suivant attend le nœud payant, il n'est pas « incomplet »
    etats = execution.etats(t, dossier, donnees.env)
    assert etats["flou"]["etat"] == "jamais" and etats["flou"]["attend"] == ["detourer"]
    # une confirmation pour d'autres réglages ne vaut pas
    with pytest.raises(ValueError, match="à confirmer"):
        execution.executer(t, dossier, donnees.env, confirmations={"detourer": {"reglages": "autre", "plafond": 5}})
    assert faux.appels == []


def test_un_noeud_payant_garde_son_resultat(donnees, faux):
    t, ident = _toile_detourer(donnees)
    dossier = donnees.dossier_toile(ident)
    assert execution.estimer(t, dossier, donnees.env, "detourer") == (PRIX_DETOURER, "1 image")
    confirmations = _confirmer(t, dossier, donnees.env, "detourer")
    plan = execution.executer(t, dossier, donnees.env, confirmations=confirmations)
    assert plan["noeuds"] == ["image0", "detourer", "flou"] and len(faux.appels) == 1
    etats = execution.etats(t, dossier, donnees.env)
    assert {e["etat"] for e in etats.values()} == {"a_jour"}
    # l'image reçue est dans la bibliothèque, la dépense dans le relevé
    resultat = etats["detourer"]["resultat"]
    fiche = donnees.bibliotheque.fiche(resultat["infos"]["bibliotheque"][0])
    assert fiche["origine"] == "Venice · Détourer (Venice)" and fiche["cout_estime"] == PRIX_DETOURER
    assert donnees.env.venice.depenses.du_jour() == pytest.approx(PRIX_DETOURER)

    # l'image d'entrée change : le nœud payant garde son résultat (« entrées
    # modifiées »), le nœud suivant reste à jour, rien n'est relancé
    t["noeuds"]["image0"]["reglages"]["cote_max"] = 1000
    etats = execution.etats(t, dossier, donnees.env)
    assert etats["detourer"]["etat"] == "perime" and etats["detourer"]["garde"]
    assert etats["flou"]["etat"] == "a_jour"
    plan = execution.executer(t, dossier, donnees.env)
    assert plan["noeuds"] == ["image0"] and len(faux.appels) == 1
    # relance demandée explicitement : à confirmer, puis un second appel
    assert execution.planifier(t, dossier, donnees.env, cible="detourer")["a_confirmer"] == ["detourer"]
    execution.executer(t, dossier, donnees.env, cible="detourer",
                       confirmations=_confirmer(t, dossier, donnees.env, "detourer"))
    assert len(faux.appels) == 2
    assert execution.etats(t, dossier, donnees.env)["detourer"]["etat"] == "a_jour"


def test_plafond_confirme_quota_et_plafond_du_jour(donnees, faux):
    t, ident = _toile_detourer(donnees, n_images=2)
    dossier = donnees.dossier_toile(ident)
    # plafond confirmé trop bas (estimé pour 1 image, il y en a 2)
    confirmations = {"detourer": {"reglages": execution.empreinte_reglages(t["noeuds"]["detourer"]),
                                  "plafond": PRIX_DETOURER}}
    with pytest.raises(ValueError, match="plafond confirmé"):
        execution.executer(t, dossier, donnees.env, confirmations=confirmations)
    assert faux.appels == []
    confirmations["detourer"]["plafond"] = 2 * PRIX_DETOURER
    # quota Venice sous la réserve
    faux.diem = 0.5
    with pytest.raises(ValueError, match="quota Venice"):
        execution.executer(t, dossier, donnees.env, confirmations=confirmations)
    assert faux.appels == []
    # plafond du jour : le premier appel passe, le second non ; l'image
    # payée reste dans la bibliothèque, le nœud n'a pas de résultat
    faux.diem = 3.0
    donnees.env.venice.depenses.plafond_jour = 0.05
    avant = len(donnees.bibliotheque.lister(n=200)[0])
    with pytest.raises(ValueError, match="plafond du jour"):
        execution.executer(t, dossier, donnees.env, confirmations=confirmations)
    assert len(faux.appels) == 1
    assert len(donnees.bibliotheque.lister(n=200)[0]) == avant + 1
    assert execution.etats(t, dossier, donnees.env)["detourer"]["etat"] == "jamais"


def test_generer_puis_la_suite_dans_le_meme_calcul(donnees, faux):
    """Le nœud suivant un nœud payant jamais exécuté s'exécute après lui :
    son empreinte n'est connue qu'une fois l'image reçue."""
    noeuds = {
        "generer": {"type": "venice_generer", "position": [0, 0],
                    "reglages": {"consigne": "un pont", "variantes": 2}},
        "flou": {"type": "gmic_libre", "position": [300, 0], "reglages": {"commande": "blur 1"},
                 "entrees": {"images": [{"noeud": "generer", "port": "images"}]}},
    }
    t = toile.valider({"format": 1, "nom": "essai", "noeuds": noeuds})[0]
    ident = donnees.creer(t)
    dossier = donnees.dossier_toile(ident)
    assert execution.estimer(t, dossier, donnees.env, "generer") == (pytest.approx(0.02), "Pixel, 2 images")
    plan = execution.executer(t, dossier, donnees.env, confirmations=_confirmer(t, dossier, donnees.env, "generer"))
    assert plan["noeuds"] == ["generer", "flou"]
    nom, parametres = faux.appels[0]
    assert nom == "generer" and parametres["model"] == "pix" and parametres["width"] == 1024
    sorties = execution.etats(t, dossier, donnees.env)["flou"]["resultat"]["sorties"]["images"]
    assert [c["nom"] for c in sorties] == ["image_1", "image_2"]


def test_reglages_verifies_aupres_du_catalogue(donnees, faux):
    noeuds = {"generer": {"type": "venice_generer", "position": [0, 0], "reglages": {}}}
    t = toile.valider({"format": 1, "nom": "essai", "noeuds": noeuds})[0]
    dossier = donnees.dossier_toile(donnees.creer(t))
    with pytest.raises(ValueError, match="écris une consigne"):
        execution.estimer(t, dossier, donnees.env, "generer")
    t["noeuds"]["generer"]["reglages"].update(consigne="un pont", modele="palier", taille="4:3")
    with pytest.raises(ValueError, match="format non proposé par Palier"):
        execution.estimer(t, dossier, donnees.env, "generer")
    t["noeuds"]["generer"]["reglages"].update(taille="16:9", resolution="2K")
    assert execution.estimer(t, dossier, donnees.env, "generer")[0] == pytest.approx(0.1)
    t["noeuds"]["generer"]["reglages"]["modele"] = "inconnu"
    with pytest.raises(ValueError, match="modèle Venice inconnu"):
        execution.estimer(t, dossier, donnees.env, "generer")


def test_modifier_avec_des_references(donnees, faux):
    noeuds = {}
    for k in range(4):
        fiche = donnees.bibliotheque.ajouter(_png((60 * k, 10, 10)), {"nom": f"i{k}.png"})
        noeuds[f"i{k}"] = {"type": "image", "position": [0, 100 * k], "reglages": {"image": fiche["id"]}}
    noeuds["modifier"] = {"type": "venice_modifier", "position": [300, 0],
                          "reglages": {"consigne": "en hiver", "modele": "retouche"},
                          "entrees": {"base": [{"noeud": "i0", "port": "image"}],
                                      "references": [{"noeud": "i1", "port": "image"},
                                                     {"noeud": "i2", "port": "image"}]}}
    t = toile.valider({"format": 1, "nom": "essai", "noeuds": noeuds})[0]
    dossier = donnees.dossier_toile(donnees.creer(t))
    cout, detail = execution.estimer(t, dossier, donnees.env, "modifier")
    assert cout == pytest.approx(0.04 + 2 * 0.01) and detail == "Retouche, 1 image et 2 références"
    execution.executer(t, dossier, donnees.env, confirmations=_confirmer(t, dossier, donnees.env, "modifier"))
    nom, parametres = faux.appels[0]
    assert nom == "multi" and len(parametres["images"]) == 3 and parametres["model"] == "retouche"
    # 3 références : 4 images en tout, le modèle en accepte 3
    t["noeuds"]["modifier"]["entrees"]["references"].append({"noeud": "i3", "port": "image"})
    with pytest.raises(ValueError, match="2 références au plus"):
        execution.estimer(t, dossier, donnees.env, "modifier")


# --- serveur -----------------------------------------------------------------------------------
@pytest.fixture
def client(tmp_path, faux):
    venice = Venice(tmp_path / "donnees", lambda: faux, plafond_jour=2.0, reserve_diem=0.5)
    with TestClient(web.creer_app(tmp_path / "donnees", local=True, venice=venice), headers=ENTETES) as c:
        yield c


def _attendre(client, ident, delai=120):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        execution_ = client.get(f"/api/toiles/{ident}").json()["execution"]
        if execution_ and execution_["etat"] in ("termine", "echec", "annule", "interrompu"):
            return execution_
        time.sleep(0.2)
    raise AssertionError("calcul pas fini")


def test_confirmation_par_la_page_et_cle_jamais_transmise(client, faux, monkeypatch):
    secret = "cle-de-test-0123456789"
    monkeypatch.setenv("VENICE_API_KEY", secret)
    image = client.post("/api/bibliotheque", content=_png(), headers={"X-Nom-Fichier": "a.png"}).json()["id"]
    noeuds = {
        "image": {"type": "image", "position": [0, 0], "reglages": {"image": image}},
        "detourer": {"type": "venice_detourer", "position": [300, 0],
                     "entrees": {"images": [{"noeud": "image", "port": "image"}]}},
        # affiche la clé si le processus de calcul la voyait
        "espion": {"type": "gmic_libre", "position": [600, 0], "reglages": {"commande": "e [$VENICE_API_KEY]"},
                   "entrees": {"images": [{"noeud": "detourer", "port": "images"}]}},
    }
    ident = client.post("/api/toiles", json={"toile": {"format": 1, "nom": "essai", "noeuds": noeuds}}).json()["id"]
    venice = client.get("/api/venice").json()
    assert venice["disponible"] and venice["generation_defaut"] == "pix" and venice["prix_detourer"] == PRIX_DETOURER
    confidentialite = {m["id"]: m["confidentialite"] for m in venice["generation"] + venice["edition"]}
    assert confidentialite == {"pix": "private", "palier": "", "retouche": "anonymized"}

    reponse = client.post(f"/api/toiles/{ident}/executer", json={"noeud": None})
    assert reponse.status_code == 409
    a_confirmer = reponse.json()["a_confirmer"]
    (noeud,) = a_confirmer["noeuds"]
    assert noeud["noeud"] == "detourer" and noeud["cout"] == PRIX_DETOURER and a_confirmer["depense_jour"] == 0
    assert faux.appels == []
    confirmations = {"detourer": {"reglages": noeud["reglages"], "plafond": noeud["cout"]}}
    reponse = client.post(f"/api/toiles/{ident}/executer", json={"noeud": None, "confirmations": confirmations})
    assert reponse.status_code == 202 and reponse.json()["execution"]["file"] == "local"
    assert _attendre(client, ident)["etat"] == "termine"
    assert len(faux.appels) == 1
    journal = client.get(f"/api/toiles/{ident}/journal.txt").text
    assert "[]" in journal and secret not in journal

    # relancer le seul nœud payant passe par la file « réseau »
    reponse = client.post(f"/api/toiles/{ident}/executer", json={"noeud": "detourer", "forcer": True,
                                                                 "confirmations": confirmations})
    assert reponse.status_code == 202 and reponse.json()["execution"]["file"] == "reseau"
    assert _attendre(client, ident)["etat"] == "termine" and len(faux.appels) == 2
    depenses = [json.loads(l) for l in (client.app.state.donnees.racine / "depenses.jsonl").read_text().splitlines()]
    assert [d["noeud"] for d in depenses] == ["detourer", "detourer"]


def test_credit_venice(client, faux):
    compte = client.get("/api/venice/compte").json()
    assert compte == {"disponible": True, "diem": 3.25, "usd": 12.5, "renouvellement_diem": "2026-12-12T00:00:00.000Z",
                      "reserve_diem": 0.5, "depense_jour": 0, "plafond_jour": 2.0}
    assert "generation" not in compte and faux.appels == []
    venice = client.get("/api/venice").json()
    assert {k: venice[k] for k in compte} == compte and venice["generation_defaut"] == "pix"
    faux.diem = None  # soldes illisibles : le reste s'affiche quand même
    compte = client.get("/api/venice/compte").json()
    assert compte["disponible"] and compte["diem"] is None and compte["usd"] is None and compte["depense_jour"] == 0


def test_venice_sans_cle(tmp_path, monkeypatch):
    from moteur.venice import client as module_client
    monkeypatch.delenv("VENICE_API_KEY", raising=False)
    monkeypatch.setenv("VENICE_API_KEY_FILE", str(tmp_path / "absente"))
    monkeypatch.setattr(module_client, "_client", None)
    with TestClient(web.creer_app(tmp_path / "donnees", local=True), headers=ENTETES) as c:
        etat = c.get("/api/venice").json()
        compte = c.get("/api/venice/compte").json()
    assert etat["disponible"] is False and "absente" in etat["erreur"]
    assert compte == etat
