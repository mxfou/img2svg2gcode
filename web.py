#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interface web d'img2svg2gcode : la toile à nœuds (Starlette + uvicorn).

Lancement :

    uv run web.py                                   # http://127.0.0.1:8765
    uv run web.py --hote <ip tailscale> --port 8765 --donnees ~/donnees

Les données (toiles et bibliothèque d'images) sont rangées par défaut dans
`~/.local/share/img2svg2gcode` (voir `moteur/donnees.py`).

Les calculs passent par une file d'attente et sont exécutés un par un. Dans
un calcul, les nœuds qui ne dépendent pas les uns des autres tournent en même
temps, dans la limite des cœurs donnés aux calculs (`IMG2SVG2GCODE_COEURS`,
par défaut tous) : l'ordonnanceur (`moteur/ordonnanceur.py`) donne à chacun
des cœurs, qu'il respecte (processus par calque, fils OpenMP de G'MIC), et
ses lignes du journal commencent par « [nœud] ». Chaque nœud tourne dans son
propre processus (`cli.py noeud`), dans son groupe de processus : on peut
l'annuler proprement, et un plantage ne fait pas tomber le serveur. Ces processus
sont des copies d'un lanceur qui a chargé le moteur une fois pour toutes
(`moteur/lanceur.py`) : un nœud démarre en quelques millisecondes au lieu
d'environ 1,5 s. `IMG2SVG2GCODE_LANCEUR=0` revient à un nouveau Python par
nœud, comme le fait aussi le serveur si le lanceur ne démarre pas.

Les nœuds payants (Venice) font exception : ils tournent dans le serveur
(les processus de calcul ne voient jamais la clé d'API), seulement après
confirmation de leur coût par la page (réponse 409 avec `a_confirmer`), et
un calcul fait uniquement d'appels Venice passe par une seconde file
(« réseau ») : il n'attend pas la fin d'une longue gravure. Annuler pendant
un appel payant laisse l'appel se terminer : l'image est payée et gardée
dans la bibliothèque.

Sécurité : le serveur n'accepte que les connexions du tailnet (et de la
machine elle-même s'il écoute en local), et toute requête qui modifie
quelque chose doit porter l'en-tête `X-Atelier: 1`, qu'une page d'un autre
site ne peut pas envoyer. La commande G'MIC libre permet d'exécuter
n'importe quoi sur la machine : ne jamais exposer ce serveur hors du tailnet.
"""

import argparse
import asyncio
import contextlib
import gzip
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path

from PIL import Image
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import img_process as ip
from moteur import execution, objets3d, ordonnanceur, registre, traceur
from moteur import toile as mt
from moteur.donnees import TOILE_GENERATION, ConflitRevision, Donnees, ModeleExistant, PaletteExistante
from moteur.lanceur import Lanceur, LanceurIndisponible
from moteur.machines import ErreurMachine, Machines, machine_preferee
from moteur.resultats import Resultats
from moteur.venice import Venice
from moteur.venice.catalogue import PRIX_DETOURER, TAILLES_PIXEL

RACINE = Path(__file__).resolve().parent
DOSSIER_WEB = RACINE / "web"

TAILLE_MAX_ENVOI = 40 * 1024 * 1024  # image envoyée (octets)
TAILLE_MAX_OBJET = objets3d.OCTETS_MAX  # objet 3D envoyé (STL, OBJ, glTF, .zip), ou un fichier de texture
TAILLE_MAX_TOILE = 2 * 1024 * 1024   # document JSON d'une toile
TAILLE_MINIATURE_MAX = 2000          # px
MOTIF_NOM_FICHIER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
MOTIF_EMPREINTE = re.compile(r"^[0-9a-f]{24}$")
ETATS_ACTIFS = {"en_attente", "en_cours"}
# Réseaux autorisés : le tailnet Tailscale (IPv4 et IPv6)
RESEAUX_TAILNET = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
RESEAUX_LOCAUX = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]


def _maintenant():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def version_interface(dossier=DOSSIER_WEB):
    """Empreinte des fichiers de la page, sous-dossiers compris : change dès
    que l'un d'eux est modifié. Une page ouverte la compare à celle qu'elle a
    chargée pour savoir si elle doit se recharger."""
    empreinte = hashlib.sha256()
    for fichier in sorted(Path(dossier).rglob("*")):
        if fichier.is_file():
            empreinte.update(str(fichier.relative_to(dossier)).encode())
            empreinte.update(fichier.read_bytes())
    return empreinte.hexdigest()[:12]


class FichiersPage(StaticFiles):
    """Fichiers de la page servis avec Cache-Control: no-cache : le navigateur
    les revalide (ETag) à chaque chargement au lieu de garder une ancienne
    version en cache après une mise à jour."""

    def file_response(self, *args, **kwargs):
        reponse = super().file_response(*args, **kwargs)
        reponse.headers["Cache-Control"] = "no-cache"
        return reponse


# ---------------------------------------------------------------------------
# Sécurité
# ---------------------------------------------------------------------------
class Securite:
    """Middleware ASGI : connexions du tailnet seulement (et locales si
    `local`), noms d'hôte attendus (contre le « DNS rebinding ») et, pour
    toute requête qui modifie quelque chose, en-tête `X-Atelier: 1` et
    origine identique (contre les requêtes envoyées par une autre page)."""

    def __init__(self, app, local=False, hotes=None):
        self.app = app
        self.reseaux = RESEAUX_TAILNET + (RESEAUX_LOCAUX if local else [])
        self.local = local
        self.hotes = {h.lower() for h in hotes} if hotes else None

    def _client_autorise(self, client):
        if not client:
            return False
        if self.local and client[0] == "testclient":
            return True
        try:
            adresse = ipaddress.ip_address(client[0])
        except ValueError:
            return False
        return any(adresse in reseau for reseau in self.reseaux)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        entetes = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        hote = entetes.get("host", "").lower()
        refus = None
        if not self._client_autorise(scope.get("client")):
            refus = "accès réservé au tailnet"
        elif self.hotes is not None and hote not in self.hotes:
            refus = "nom d'hôte inattendu"
        elif scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            origine = entetes.get("origin")
            site = entetes.get("sec-fetch-site")
            if entetes.get("x-atelier") != "1":
                refus = "en-tête X-Atelier manquant"
            elif origine and urllib.parse.urlsplit(origine).netloc.lower() != hote:
                refus = "requête venue d'un autre site"
            elif site and site not in ("same-origin", "none"):
                refus = "requête venue d'un autre site"
        if refus:
            reponse = JSONResponse({"erreur": refus}, status_code=403)
            return await reponse(scope, receive, send)
        return await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Calculs : file d'attente, un processus par nœud
# ---------------------------------------------------------------------------
ENV_LANCEUR = "IMG2SVG2GCODE_LANCEUR"


def environnement_calcul():
    """Environnement des processus de calcul : sans les secrets du serveur
    (clés d'API)."""
    environnement = {k: v for k, v in os.environ.items() if not k.startswith("VENICE_")}
    environnement["PYTHONUNBUFFERED"] = "1"
    return environnement


class Calculs:
    """File d'attente des calculs, processus en cours et état d'exécution de
    chaque toile (`execution.json` dans son dossier)."""

    def __init__(self, donnees):
        self.donnees = donnees
        # Une file par genre de calcul : « local » (G'MIC, tracé…, un à la
        # fois) et « reseau » (uniquement des appels Venice). Les asyncio.Queue
        # sont créées dans la boucle du serveur.
        self.files = {}
        self.attente = {"local": [], "reseau": []}  # toiles en attente, dans l'ordre (pour la position)
        self.processus = {}       # toile -> {nœud en cours: son processus}
        self.annulations = set()  # toiles dont l'annulation a été demandée
        self.lanceur = None       # moteur.lanceur.Lanceur, s'il est utilisé
        self.machines = None      # moteur.machines.Machines : où calculer

    def dossier(self, ident):
        try:
            dossier = self.donnees.dossier_toile(ident)
        except KeyError:
            raise HTTPException(404, "toile inconnue") from None
        if not (dossier / "toile.json").is_file():
            raise HTTPException(404, "toile inconnue")
        return dossier

    def lire(self, ident):
        """État de la dernière exécution de la toile, ou None."""
        try:
            return json.loads((self.dossier(ident) / "execution.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def ecrire(self, ident, etat):
        chemin = self.dossier(ident) / "execution.json"
        temporaire = chemin.with_name(f".execution-{secrets.token_hex(4)}.json")
        temporaire.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporaire, chemin)

    def actif(self, ident):
        etat = self.lire(ident)
        return bool(etat and etat["etat"] in ETATS_ACTIFS)

    def position(self, ident):
        """Rang dans sa file d'attente (1 = la prochaine), ou None."""
        for attente in self.attente.values():
            if ident in attente:
                return attente.index(ident) + 1
        return None

    def demander(self, ident, cible=None, forcer=False, confirmations=None, file="local"):
        if self.actif(ident):
            raise HTTPException(409, "un calcul est déjà prévu ou en cours pour cette toile")
        (self.dossier(ident) / "journal.txt").unlink(missing_ok=True)
        self.ecrire(ident, {"etat": "en_attente", "cible": cible, "forcer": bool(forcer),
                            "confirmations": confirmations or {}, "file": file,
                            "demande": _maintenant(), "debut": None, "fin": None,
                            "plan": [], "faits": [], "en_cours": None, "erreur": None})
        self.annulations.discard(ident)
        self.attente[file].append(ident)
        self.files[file].put_nowait(ident)

    def annuler(self, ident):
        etat = self.lire(ident)
        if not etat or etat["etat"] not in ETATS_ACTIFS:
            raise HTTPException(409, "aucun calcul à annuler")
        self.annulations.add(ident)
        processus = self.processus.get(ident) or {}
        attente = next((a for a in self.attente.values() if ident in a), None)
        if not processus and attente is not None:  # pas encore commencé
            attente.remove(ident)
            etat.update(etat="annule", fin=_maintenant())
            self.ecrire(ident, etat)
        for un in list(processus.values()):
            _tuer(un)
        if self.machines is not None:  # calcul qui attend une machine : il s'arrête tout de suite
            self.machines.changement.set()
        # appel payant en cours (dans le serveur) : il se termine, puis le calcul s'arrête

    async def executeur(self, file):
        """Tâche de fond : exécute un par un les calculs de la file `file`."""
        while True:
            ident = await self.files[file].get()
            if ident in self.attente[file]:
                self.attente[file].remove(ident)
            try:
                await self._executer(ident)
            except Exception as erreur:  # le serveur doit survivre à tout
                print(f"⚠️  toile {ident} : {erreur!r}", file=sys.stderr)
                with contextlib.suppress(Exception):
                    etat = self.lire(ident)
                    etat.update(etat="echec", fin=_maintenant(), erreur=str(erreur), en_cours=None)
                    self.ecrire(ident, etat)
            finally:
                self.processus.pop(ident, None)
                self.annulations.discard(ident)
                self.files[file].task_done()

    async def _executer(self, ident):
        etat = self.lire(ident)
        # Annulé pendant l'attente, ou doublon dans la file : rien à faire
        if not etat or etat["etat"] != "en_attente" or ident in self.annulations:
            return
        dossier = self.dossier(ident)
        env = self.donnees.env
        toile = self.donnees.lire(ident)  # cliché : la toile peut changer pendant le calcul
        confirmations = etat.get("confirmations") or {}
        etat.update(etat="en_cours", debut=_maintenant())
        try:
            plan = await run_in_threadpool(execution.planifier, toile, dossier, env,
                                           etat["cible"], etat["forcer"], confirmations)
            if plan["a_confirmer"]:
                raise ValueError("réglages d'un nœud payant changés depuis la confirmation : "
                                 "relance le calcul pour confirmer de nouveau")
        except ValueError as e:
            etat.update(etat="echec", fin=_maintenant(), erreur=str(e))
            self.ecrire(ident, etat)
            return
        await run_in_threadpool(Resultats(dossier).nettoyer, set(toile["noeuds"]))
        etat.update(plan=plan["noeuds"], ignores=plan["ignores"], actifs=[])
        self.ecrire(ident, etat)

        with open(dossier / "journal.txt", "ab") as journal:
            def noter(texte):
                journal.write(f"{texte}\n".encode())
                journal.flush()

            for ident_noeud, raison in plan["ignores"]:
                noter(f"⚠️  nœud {ident_noeud} ignoré : {raison}")
            if not plan["noeuds"]:
                noter("tout est à jour")
            resultat = await self._ordonnancer(ident, toile, dossier, plan["noeuds"], etat, confirmations,
                                               journal, noter)
        etat.update(etat=resultat, fin=_maintenant(), actifs=[],
                    en_cours=None if resultat == "termine" else etat["en_cours"])
        self.ecrire(ident, etat)

    async def _ordonnancer(self, ident, toile, dossier, plan, etat, confirmations, journal, noter):
        """Exécute les nœuds du plan, plusieurs à la fois quand ils ne dépendent
        pas les uns des autres, dans la limite des cœurs donnés aux calculs
        (voir moteur/ordonnanceur.py) ; retourne l'état final du calcul. Après
        un échec, plus rien ne démarre et les nœuds en cours finissent (leurs
        résultats sont gardés) ; une annulation les arrête."""
        env, machines = self.donnees.env, self.machines
        parents = ordonnanceur.parents_dans_le_plan(toile, plan)
        rang = {n: k for k, n in enumerate(plan)}
        restants = list(plan)  # pas encore démarrés, dans l'ordre du plan
        prets = {}             # nœud prêt qui attend des cœurs -> (empreintes, lectures, cœurs utiles)
        faits, taches, coeurs = set(), {}, {}
        ou = {}                # nœud calculé pendant ce calcul -> machine (ses résultats y sont)
        pertes = {}            # nœud -> nombre de fois où sa machine a disparu
        plusieurs = len(machines.liste) > 1 or not machines.liste[0].locale
        numero, numeros, resultat, attente_signalee = 0, {}, "termine", False
        try:
            while True:
                if resultat == "termine" and ident in self.annulations:
                    resultat = "annule"
                nouveaux = resultat == "termine"
                while nouveaux and resultat == "termine":  # un nœud déjà à jour en libère d'autres
                    nouveaux = False
                    for noeud in [n for n in restants if parents[n] <= faits and n not in prets]:
                        type_noeud = registre.type_noeud(toile["noeuds"][noeud]["type"])
                        try:  # empreintes recalculées : celles d'après un nœud payant sont maintenant connues
                            empreintes, lectures, a_faire = await run_in_threadpool(
                                execution.preparer_noeud, toile, dossier, env, noeud, etat["cible"], etat["forcer"])
                        except ValueError as e:
                            numero += 1
                            noter(f"[{numero}/{len(plan)}] {type_noeud.titre} ({noeud})")
                            resultat, etat["erreur"], etat["en_cours"] = "echec", str(e), noeud
                            break
                        if not a_faire:
                            numero += 1
                            noter(f"[{numero}/{len(plan)}] {type_noeud.titre} ({noeud})")
                            noter("   déjà à jour")
                            restants.remove(noeud)
                            faits.add(noeud)
                            etat["faits"].append(noeud)
                            nouveaux = True
                            continue
                        calques = await run_in_threadpool(execution.calques_en_entree, toile, dossier, noeud,
                                                          empreintes, lectures)
                        prets[noeud] = (empreintes, lectures,
                                        ordonnanceur.coeurs_utiles(type_noeud, calques, machines.plafond()))
                attente = [n for n in restants if n in prets] if resultat == "termine" else []
                if attente:
                    locaux = [n for n in attente if prets[n][2] > 0]
                    places = ordonnanceur.placer(
                        {m.nom: m.libres() for m in machines.liste}, {m.nom: m.vitesse for m in machines.liste},
                        [(n, prets[n][2], machine_preferee(ou, parents[n])) for n in locaux])
                    for noeud in attente:
                        if noeud in places:
                            machine, part = machines.par_nom(places[noeud][0]), places[noeud][1]
                        elif prets[noeud][2] == 0:  # appel payant : dans le serveur
                            machine, part = None, 0
                        else:
                            continue  # pas de cœur libre : il attend
                        empreintes, lectures, _ = prets.pop(noeud)
                        restants.remove(noeud)
                        if noeud not in numeros:  # un nœud relancé garde son numéro
                            numero += 1
                            numeros[noeud] = numero
                        titre = registre.type_noeud(toile["noeuds"][noeud]["type"]).titre
                        noter(f"[{numeros[noeud]}/{len(plan)}] {titre} ({noeud})"
                              + (f" · {part} cœur{'s' if part > 1 else ''}" if part else "")
                              + (f" sur {machine.nom}" if machine and plusieurs else ""))
                        if machine:
                            machine.occupes += part
                        coeurs[noeud] = (machine, part)
                        etat["actifs"].append(noeud)
                        etat["en_cours"] = noeud
                        tache = asyncio.create_task(self._un_noeud(
                            ident, toile, dossier, noeud, empreintes, lectures, machine, part,
                            confirmations.get(noeud), journal, noter))
                        taches[tache] = noeud
                self.ecrire(ident, etat)
                if not taches:
                    if not attente:
                        break
                    # des nœuds prêts, mais aucun cœur libre sur aucune machine
                    if not attente_signalee:
                        noter("en attente d'une machine de calcul…")
                        attente_signalee = True
                    await machines.attendre()
                    continue
                termines, _ = await asyncio.wait(taches, return_when=asyncio.FIRST_COMPLETED)
                for tache in termines:
                    noeud = taches.pop(tache)
                    machine, part = coeurs.pop(noeud)
                    if machine:
                        machine.occupes -= part
                    etat["actifs"].remove(noeud)
                    code, message, perdu = tache.result()
                    if perdu and resultat == "termine" and ident not in self.annulations and pertes.get(noeud, 0) < 2:
                        # machine disparue (éteinte, connexion coupée…) : le nœud repart, ailleurs si possible
                        pertes[noeud] = pertes.get(noeud, 0) + 1
                        if machine and not machine.locale:
                            machine.perdue("perdue pendant un calcul")
                        noter(f"[{noeud}] machine {machine.nom if machine else ''} perdue : le nœud repart")
                        restants = sorted([*restants, noeud], key=rang.get)
                        continue
                    if code == 0:
                        faits.add(noeud)
                        etat["faits"].append(noeud)
                        if machine:
                            ou[noeud] = machine.nom
                    elif resultat != "termine":
                        pass  # calcul déjà arrêté : le premier motif reste
                    elif ident in self.annulations:
                        resultat = "annule"
                    elif code == -signal.SIGTERM:
                        # arrêté de l'extérieur (systemd qui arrête le service) : pas un échec
                        resultat = "interrompu"
                    else:
                        titre = registre.type_noeud(toile["noeuds"][noeud]["type"]).titre
                        resultat, etat["en_cours"] = "echec", noeud
                        if not message:  # nœud lancé dans un processus : son motif est dans le journal
                            message = await run_in_threadpool(motif_d_echec, dossier / "journal.txt", noeud, code)
                        etat["erreur"] = f"le nœud {noeud} ({titre}) a échoué" + (f" : {message}" if message else "")
        finally:
            # sortie inattendue : rien ne doit continuer de tourner
            for processus in list((self.processus.get(ident) or {}).values()):
                _tuer(processus)
            if taches:
                await asyncio.gather(*taches, return_exceptions=True)
        if resultat == "termine" and restants:  # ne devrait pas arriver : dépendance jamais satisfaite
            resultat, etat["erreur"] = "echec", f"nœuds jamais prêts : {', '.join(restants)}"
        return resultat

    async def _un_noeud(self, ident, toile, dossier, noeud, empreintes, lectures, machine, coeurs, confirmation,
                        journal, noter):
        """Exécute un nœud : (code de sortie, message d'erreur ou None, perdu :
        sa machine a disparu avant la fin). Ses lignes du journal commencent
        par « [nœud] »."""
        prefixe = f"[{noeud}] "
        if machine is None:  # appel payant, dans le serveur
            code, message = await run_in_threadpool(
                _executer_payant, toile, dossier, self.donnees.env, noeud, empreintes, lectures, confirmation,
                lambda texte: noter(prefixe + texte))
            return code, message, False
        fichier_plan = dossier / f".plan-{noeud}.json"
        fichier_plan.write_text(json.dumps({"toile": toile, "empreintes": empreintes, "lectures": lectures},
                                           ensure_ascii=False), encoding="utf-8")
        env = {ip.ENV_COEURS: str(coeurs)}
        try:
            if machine.locale:
                processus = await self.lancer_noeud(
                    ["noeud", ident, noeud, "--plan", str(fichier_plan), "--donnees", str(self.donnees.racine),
                     "--prefixe", prefixe], journal, env)
            else:
                donnees = f"{machine.dossier}/donnees"
                try:
                    await machine.envoyer(self.donnees.racine, self._entrees(ident, toile, noeud, empreintes, lectures))
                    processus = await machine.lanceur.lancer(
                        ["noeud", ident, noeud, "--plan", f"{donnees}/toiles/{ident}/{fichier_plan.name}",
                         "--donnees", donnees, "--prefixe", prefixe], None, env,
                        lignes=lambda lignes: [noter(ligne) for ligne in lignes])
                except (ErreurMachine, LanceurIndisponible) as e:
                    noter(f"{prefixe}{e}")
                    return -signal.SIGTERM, None, True
            self.processus.setdefault(ident, {})[noeud] = processus
            if ident in self.annulations:  # annulé pendant le lancement
                _tuer(processus)
            code = await processus.wait()
            if code == 0 and not machine.locale:
                try:
                    await self._rapatrier(machine, ident, dossier, noeud, empreintes[noeud])
                except (ErreurMachine, OSError, RuntimeError) as e:
                    noter(f"{prefixe}résultat non rapatrié de {machine.nom} : {e}")
                    return -signal.SIGTERM, None, True
            return code, None, getattr(processus, "perdu", False)
        finally:
            (self.processus.get(ident) or {}).pop(noeud, None)
            fichier_plan.unlink(missing_ok=True)

    def _entrees(self, ident, toile, noeud, empreintes, lectures):
        """Fichiers et dossiers (relatifs au dossier des données) qu'il faut à
        un nœud calculé ailleurs : son plan, les résultats qu'il lit et les
        fichiers de données qu'il lit lui-même (l'image d'un nœud Image…)."""
        racine, dossier = self.donnees.racine, self.donnees.dossier_toile(ident)
        fichiers = [str((dossier / f".plan-{noeud}.json").relative_to(racine))]
        for liens in (toile["noeuds"][noeud].get("entrees") or {}).values():
            for lien in liens:
                lecture = lectures.get(lien["noeud"]) or empreintes[lien["noeud"]]
                fichiers.append(str((dossier / "resultats" / lien["noeud"] / lecture).relative_to(racine)))
        contenu = toile["noeuds"][noeud]
        for chemin in registre.type_noeud(contenu["type"]).fichiers_donnees(contenu["reglages"], self.donnees.env):
            chemin = Path(chemin).resolve()
            if not chemin.is_relative_to(racine):
                raise ValueError(f"fichier hors du dossier des données : {chemin.name}")
            fichiers.append(str(chemin.relative_to(racine)))
        return fichiers

    async def _rapatrier(self, machine, ident, dossier, noeud, empreinte):
        """Copie ici le résultat calculé sur `machine`, et le met à sa place."""
        resultats = Resultats(dossier)
        temporaire = resultats.preparer(noeud)
        try:
            await machine.rapatrier(f"toiles/{ident}/resultats/{noeud}/{empreinte}", temporaire)
            await run_in_threadpool(resultats.installer, noeud, temporaire, empreinte)
        except BaseException:
            resultats.abandonner(temporaire)
            raise

    async def lancer_noeud(self, argv, journal, env=None):
        """Lance `cli.py <argv>`, sortie ajoutée au fichier ouvert `journal`,
        `env` ajouté à son environnement, dans son propre groupe de
        processus (annulation propre) : par le lanceur, ou à défaut dans un
        nouveau Python."""
        if self.lanceur is not None:
            try:
                return await self.lanceur.lancer(argv, journal.name, env)
            except LanceurIndisponible as e:
                print(f"⚠️  lanceur indisponible ({e}) : nœud lancé dans un nouveau processus", file=sys.stderr)
        return await asyncio.create_subprocess_exec(
            sys.executable, str(RACINE / "cli.py"), *argv,
            stdout=journal, stderr=asyncio.subprocess.STDOUT, cwd=str(RACINE),
            env={**environnement_calcul(), **(env or {})}, start_new_session=True)

    def marquer_interrompus(self):
        """Au démarrage : les calculs qui tournaient quand le serveur s'est
        arrêté ne reprendront pas."""
        for ident in [*self.donnees.lister(), TOILE_GENERATION]:
            etat = self.lire(ident) if self.donnees.existe(ident) else None
            if etat and etat["etat"] in ETATS_ACTIFS:
                etat.update(etat="interrompu", fin=_maintenant())
                self.ecrire(ident, etat)


def motif_d_echec(chemin_journal, noeud, code=1):
    """Pourquoi un nœud lancé dans un processus a échoué, d'après ses lignes
    du journal (« [nœud] … ») : la dernière de sa trace d'exception, ou à
    défaut son dernier « ⚠️ » (cli.py noeud écrit ainsi une ValueError) ;
    le signal qui l'a tué s'il n'a rien écrit (code négatif) ; None sinon."""
    prefixe = f"[{noeud}] "
    try:
        lignes = chemin_journal.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lignes = []
    message, trace = None, False
    for ligne in lignes:
        if not ligne.startswith(prefixe):
            continue
        texte = ligne[len(prefixe):]
        if texte.startswith("Traceback ("):
            trace = True
        elif trace and texte.strip() and not texte[0].isspace():
            message = texte.strip()  # « Exception: … » ; « During handling… » est remplacé par la suivante
        elif "⚠️" in texte:
            message, trace = texte.split("⚠️", 1)[1].strip(), False
    if message is None and code < 0:
        try:
            message = f"arrêté par le signal {signal.Signals(-code).name}"
        except ValueError:
            message = f"arrêté par le signal {-code}"
    return message


def _executer_payant(toile, dossier, env, noeud, empreintes, lectures, confirmation, noter):
    """Nœud payant, exécuté dans le serveur (fil du pool) : (code, message d'erreur)."""
    try:
        sortie = execution.executer_noeud(toile, dossier, env, noeud, empreintes, noter, lectures, confirmation)
    except ValueError as e:
        noter(f"⚠️  {e}")
        return 1, str(e)
    except Exception as e:  # noqa: BLE001 — le serveur survit, l'erreur est dans le journal
        noter(f"⚠️  erreur inattendue : {type(e).__name__}")
        print(f"⚠️  nœud payant {noeud} : {e!r}", file=sys.stderr)
        return 1, None
    for message in sortie["avertissements"]:
        noter(f"⚠️  {message}")
    noter(f"   terminé en {sortie['duree']:g} s")
    return 0, None


def _signaler(processus, signe):
    """Envoie `signe` au groupe de processus d'un nœud, ici ou sur sa machine."""
    if hasattr(processus, "signaler"):
        processus.signaler(signe)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(processus.pid, signe)


def _tuer(processus, delai=5):
    """Arrête un nœud et tous ses processus (même groupe) : SIGTERM, puis
    SIGKILL s'il tourne encore après `delai` secondes."""
    _signaler(processus, signal.SIGTERM)

    async def achever():
        await asyncio.sleep(delai)
        if processus.returncode is None:
            _signaler(processus, signal.SIGKILL)
    asyncio.get_running_loop().create_task(achever())


# ---------------------------------------------------------------------------
# Lecture d'une toile pour la page
# ---------------------------------------------------------------------------
def _resultat_pour_la_page(resultat):
    """sortie.json d'un résultat, sans chemin du disque."""
    if not resultat:
        return None
    return {cle: resultat.get(cle) for cle in ("empreinte", "debut", "fin", "duree", "sorties", "infos",
                                                "avertissements")}


def etats_pour_la_page(donnees, ident, toile):
    etats = execution.etats(toile, donnees.dossier_toile(ident), donnees.env)
    return {n: {**e, "resultat": _resultat_pour_la_page(e["resultat"])} for n, e in etats.items()}


async def _corps_json(request, taille_max=64 * 1024):
    """Corps JSON (objet) de la requête ; 415, 413 ou 400 sinon."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "corps JSON attendu (Content-Type: application/json)")
    corps = await request.body()
    if len(corps) > taille_max:
        raise HTTPException(413, "document trop gros")
    try:
        donnees = json.loads(corps)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "JSON invalide") from None
    if not isinstance(donnees, dict):
        raise HTTPException(400, "objet JSON attendu")
    return donnees


def _image_de_la_toile(toile):
    """Image de départ de la toile (celle de son nœud `image`, sinon du
    premier nœud Image qui en a une), ou None."""
    genre, source = mt.source_de_la_toile(toile)
    return source if genre == "image" else None


def resume_toile(donnees, calculs, ident):
    """Résumé pour l'accueil ; la vignette est toujours celle de la source
    (l'image de départ, ou l'aperçu de l'objet 3D). `genre` : « image » ou
    « objet3d » pour la toile d'une image ou d'un objet (même identifiant),
    None pour une toile libre."""
    toile = donnees.lire(ident)
    dossier = donnees.dossier_toile(ident)
    type_source, source = mt.source_de_la_toile(toile)
    image = source if type_source == "image" else None
    genre = None
    if source == ident:
        genre = "image" if type_source == "image" else "objet3d"
    apercu = None
    if type_source == "image":
        apercu = f"/api/bibliotheque/{source}/vignette"
    elif type_source == "objet3d":
        apercu = f"/api/objets3d/{source}/apercu.svg"
    return {"id": ident, "nom": toile["nom"], "cree": toile.get("cree"), "revision": toile["revision"],
            "modifie": time.strftime("%Y-%m-%dT%H:%M:%S",
                                     time.localtime((dossier / "toile.json").stat().st_mtime)),
            "noeuds": len(toile["noeuds"]), "branches": len(toile["cadres"]), "image": image,
            "genre": genre, "source": source, "execution": calculs.lire(ident), "apercu": apercu}


def images_utilisees(donnees):
    """{identifiant d'image : [noms des autres toiles qui l'utilisent]} (sa
    propre toile n'y est pas : elle part avec l'image)."""
    utilisees = {}
    for ident in donnees.lister():
        try:
            toile = donnees.lire(ident)
        except (KeyError, ValueError):
            continue
        for contenu in toile["noeuds"].values():
            image = contenu["reglages"].get("image") if contenu["type"] == "image" else None
            if image and image != ident:
                utilisees.setdefault(image, []).append(toile["nom"] or ident)
    return utilisees


def objets_utilises(donnees):
    """{identifiant d'objet 3D : [noms des autres toiles qui l'utilisent]}."""
    utilises = {}
    for ident in donnees.lister():
        try:
            toile = donnees.lire(ident)
        except (KeyError, ValueError):
            continue
        for contenu in toile["noeuds"].values():
            objet = contenu["reglages"].get("objet") if contenu["type"] == "objet3d" else None
            if objet and objet != ident:
                utilises.setdefault(objet, []).append(toile["nom"] or ident)
    return utilises


# ---------------------------------------------------------------------------
# Routes : configuration
# ---------------------------------------------------------------------------
_CONFIG = {}


def _config_compressee():
    """Catalogue des types de nœuds (quelques centaines de Ko), calculé une
    fois et compressé : les types ne changent pas pendant que le serveur tourne."""
    if not _CONFIG:
        types = [t.en_json() for t in registre.types().values()]
        contenu = json.dumps({"types": types, "modeles": mt.modeles(), "types_donnees": registre.TYPES_DONNEES,
                              "limites": {"taille_max_envoi": TAILLE_MAX_ENVOI,
                                          "taille_max_objet": TAILLE_MAX_OBJET}}, ensure_ascii=False).encode()
        _CONFIG["brut"] = contenu
        _CONFIG["gzip"] = gzip.compress(contenu, 6)
        _CONFIG["etag"] = '"' + hashlib.sha256(contenu).hexdigest()[:16] + '"'
    return _CONFIG


async def route_catalogue(request):
    config = await run_in_threadpool(_config_compressee)
    entetes = {"ETag": config["etag"], "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == config["etag"]:
        return Response(status_code=304, headers=entetes)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(config["gzip"], media_type="application/json",
                        headers={**entetes, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return Response(config["brut"], media_type="application/json", headers=entetes)


async def route_version(request):
    return JSONResponse({"version": await run_in_threadpool(version_interface)},
                        headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Routes : bibliothèque
# ---------------------------------------------------------------------------
async def route_bibliotheque(request):
    donnees = request.app.state.donnees
    try:
        n = max(1, min(200, int(request.query_params.get("n", "60"))))
    except ValueError:
        raise HTTPException(400, "n : entier attendu") from None
    fiches, suite = await run_in_threadpool(donnees.bibliotheque.lister, request.query_params.get("avant"), n)
    return JSONResponse({"images": fiches, "suite": suite})


async def route_bibliotheque_ajouter(request):
    """Image brute dans le corps de la requête ; son nom d'origine dans
    l'en-tête X-Nom-Fichier (encodé URL)."""
    donnees = request.app.state.donnees
    nom = os.path.basename(urllib.parse.unquote(request.headers.get("x-nom-fichier", "image")))[:120] or "image"
    morceaux, taille = [], 0
    async for morceau in request.stream():
        taille += len(morceau)
        if taille > TAILLE_MAX_ENVOI:
            raise HTTPException(413, f"fichier trop gros (maximum {TAILLE_MAX_ENVOI // 2 ** 20} Mo)")
        morceaux.append(morceau)
    if not taille:
        raise HTTPException(400, "fichier vide")
    try:
        fiche = await run_in_threadpool(donnees.bibliotheque.ajouter, b"".join(morceaux),
                                        {"nom": nom, "origine": "envoi"})
    except ValueError as e:
        raise HTTPException(413 if "trop grande" in str(e) else 400, str(e)) from None
    # une image déjà dans la bibliothèque : sa fiche, avec "deja"
    return JSONResponse(fiche, status_code=200 if fiche.get("deja") else 201)


def _fichier_bibliotheque(request, vignette):
    donnees = request.app.state.donnees
    trouve = (donnees.bibliotheque.chemin_vignette if vignette else donnees.bibliotheque.chemin_image)(
        request.path_params["image"])
    if not trouve:
        raise HTTPException(404, "image inconnue")
    return FileResponse(trouve[0], media_type=trouve[1], headers={"Cache-Control": "max-age=86400"})


async def route_bibliotheque_image(request):
    return _fichier_bibliotheque(request, vignette=False)


async def route_bibliotheque_vignette(request):
    return _fichier_bibliotheque(request, vignette=True)


async def route_bibliotheque_supprimer(request):
    """L'image et sa toile (résultats compris) ; refusé si une autre toile
    s'en sert ou si un calcul tourne sur la sienne."""
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    image = request.path_params["image"]
    if donnees.bibliotheque.fiche(image) is None:
        raise HTTPException(404, "image inconnue")
    utilisees = await run_in_threadpool(images_utilisees, donnees)
    if image in utilisees:
        raise HTTPException(409, f"image utilisée par : {', '.join(utilisees[image])}")
    if donnees.existe(image):
        if calculs.actif(image):
            raise HTTPException(409, "annuler d'abord le calcul en cours sur sa toile")
        await run_in_threadpool(donnees.supprimer, image)
    await run_in_threadpool(donnees.bibliotheque.supprimer, image)
    return Response(status_code=204)


async def route_image_toile(request):
    """Toile de l'image (créée au besoin, avec son seul nœud Image) : {"id"}."""
    donnees = request.app.state.donnees
    image = request.path_params["image"]
    existait = donnees.existe(image)
    try:
        ident = await run_in_threadpool(donnees.toile_de_l_image, image)
    except KeyError:
        raise HTTPException(404, "image inconnue") from None
    return JSONResponse({"id": ident}, status_code=200 if existait else 201)


async def route_objets3d(request):
    """Tous les objets 3D (fiches), du plus récent au plus ancien."""
    return JSONResponse({"objets": await run_in_threadpool(request.app.state.donnees.objets3d.lister)})


async def _fichier_envoye(request):
    """(nom d'origine (en-tête X-Nom-Fichier, encodé URL), octets) du fichier
    brut dans le corps de la requête."""
    nom = os.path.basename(urllib.parse.unquote(request.headers.get("x-nom-fichier", "objet")))[:120] or "objet"
    morceaux, taille = [], 0
    async for morceau in request.stream():
        taille += len(morceau)
        if taille > TAILLE_MAX_OBJET:
            raise HTTPException(413, f"fichier trop gros (maximum {TAILLE_MAX_OBJET // 2 ** 20} Mo)")
        morceaux.append(morceau)
    if not taille:
        raise HTTPException(400, "fichier vide")
    return nom, b"".join(morceaux)


def _erreur_objet(e):
    return HTTPException(413 if "trop" in str(e) or "au plus" in str(e) else 400, str(e))


async def route_objet3d_ajouter(request):
    """Fichier STL, OBJ, GLB, glTF ou .zip (un objet et ses textures) brut
    dans le corps de la requête ; son nom d'origine dans l'en-tête
    X-Nom-Fichier (encodé URL). 201 (nouveau) ou 200 (déjà là)."""
    nom, octets = await _fichier_envoye(request)
    try:
        fiche = await run_in_threadpool(request.app.state.donnees.objets3d.ajouter, octets, nom)
    except ValueError as e:
        raise _erreur_objet(e) from None
    return JSONResponse(fiche, status_code=200 if fiche.get("deja") else 201)


async def route_objet3d_fiche(request):
    fiche = request.app.state.donnees.objets3d.fiche(request.path_params["objet"])
    if fiche is None:
        raise HTTPException(404, "objet 3D inconnu")
    return JSONResponse(fiche)


async def route_objet3d_textures(request):
    """Un fichier de texture de l'objet (.mtl, image, .bin d'un glTF, ou un
    .zip de tout cela), brut, son nom dans X-Nom-Fichier : la fiche à jour."""
    nom, octets = await _fichier_envoye(request)
    try:
        fiche = await run_in_threadpool(request.app.state.donnees.objets3d.ajouter_annexes,
                                        request.path_params["objet"], {nom: octets})
    except KeyError:
        raise HTTPException(404, "objet 3D inconnu") from None
    except ValueError as e:
        raise _erreur_objet(e) from None
    return JSONResponse(fiche)


async def route_objet3d_textures_retirer(request):
    try:
        fiche = await run_in_threadpool(request.app.state.donnees.objets3d.retirer_annexes, request.path_params["objet"])
    except KeyError:
        raise HTTPException(404, "objet 3D inconnu") from None
    return JSONResponse(fiche)


async def route_objet3d_apercu(request):
    chemin = request.app.state.donnees.objets3d.chemin_apercu(request.path_params["objet"])
    if chemin is None:
        raise HTTPException(404, "objet 3D inconnu")
    return FileResponse(chemin, media_type="image/svg+xml",
                        headers={**_entetes_fichier(chemin), "Cache-Control": "max-age=86400"})


async def route_objet3d_fichier(request):
    magasin = request.app.state.donnees.objets3d
    objet = request.path_params["objet"]
    chemin, fiche = magasin.chemin(objet), magasin.fiche(objet)
    if chemin is None:
        raise HTTPException(404, "objet 3D inconnu")
    nom = re.sub(r"[^\w. -]+", "_", fiche.get("nom") or chemin.name)
    if not nom.lower().endswith(f".{fiche['ext']}"):
        nom = f"{nom}.{fiche['ext']}"
    return FileResponse(chemin, media_type="application/octet-stream", filename=nom)


async def route_objet3d_supprimer(request):
    """L'objet et sa toile (résultats compris) ; refusé si une autre toile
    s'en sert ou si un calcul tourne sur la sienne."""
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    objet = request.path_params["objet"]
    if donnees.objets3d.fiche(objet) is None:
        raise HTTPException(404, "objet 3D inconnu")
    utilises = await run_in_threadpool(objets_utilises, donnees)
    if objet in utilises:
        raise HTTPException(409, f"objet utilisé par : {', '.join(utilises[objet])}")
    if donnees.existe(objet):
        if calculs.actif(objet):
            raise HTTPException(409, "annuler d'abord le calcul en cours sur sa toile")
        await run_in_threadpool(donnees.supprimer, objet)
    await run_in_threadpool(donnees.objets3d.supprimer, objet)
    return Response(status_code=204)


async def route_objet3d_toile(request):
    """Toile de l'objet 3D (créée au besoin, avec son seul nœud Objet 3D) : {"id"}."""
    donnees = request.app.state.donnees
    objet = request.path_params["objet"]
    existait = donnees.existe(objet)
    try:
        ident = await run_in_threadpool(donnees.toile_de_l_objet, objet)
    except KeyError:
        raise HTTPException(404, "objet 3D inconnu") from None
    return JSONResponse({"id": ident}, status_code=200 if existait else 201)


async def route_generation(request):
    """Toile cachée de « Créer une image avec Venice » (un nœud Générer),
    créée au besoin : {"id"}."""
    donnees = request.app.state.donnees

    def preparer():
        toile = donnees.lire(TOILE_GENERATION) if donnees.existe(TOILE_GENERATION) else None
        if toile and toile["noeuds"].get("generer", {}).get("type") == "venice_generer":
            return
        neuve = {"format": mt.FORMAT, "nom": "Créer une image avec Venice",
                 "noeuds": {"generer": {"type": "venice_generer", "position": [0, 0]}}}
        if toile is None:
            donnees.creer(neuve, TOILE_GENERATION)
        else:
            donnees.enregistrer(TOILE_GENERATION, neuve)
    await run_in_threadpool(preparer)
    return JSONResponse({"id": TOILE_GENERATION})


# ---------------------------------------------------------------------------
# Routes : toiles
# ---------------------------------------------------------------------------
def _ident(request):
    request.app.state.calculs.dossier(request.path_params["toile"])  # 404 si inconnue
    return request.path_params["toile"]


async def route_toiles(request):
    donnees, calculs = request.app.state.donnees, request.app.state.calculs

    def lister():
        resumes = []
        for ident in donnees.lister():
            with contextlib.suppress(KeyError, ValueError):
                resumes.append(resume_toile(donnees, calculs, ident))
        # les plus récentes d'abord (date de création, celle du travail pour une toile convertie)
        return sorted(resumes, key=lambda r: r["cree"] or r["modifie"], reverse=True)
    return JSONResponse(await run_in_threadpool(lister))


async def route_toile_creer(request):
    """{"toile": {...}, "nom": "…"} : toile libre, qui n'appartient à aucune
    image (essais, outils). La page ouvre la toile d'une image par
    POST /api/images/{image}/toile."""
    donnees = request.app.state.donnees
    corps = await _corps_json(request, TAILLE_MAX_TOILE)
    try:
        nouvelle = mt.valider(corps.get("toile"))[0]
        if isinstance(corps.get("nom"), str):
            nouvelle["nom"] = corps["nom"][:120]
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    ident = await run_in_threadpool(donnees.creer, nouvelle)
    return JSONResponse({"id": ident}, status_code=201)


async def route_branche(request):
    """{"modele": "cmjn" | "perso:<id>", "point": nœud | null, "toile": {...}}
    → {"toile", "noeuds", "cadre"} : la toile (celle de la page, sinon
    l'enregistrée) avec une branche du modèle de plus, branchée sur `point`
    (par défaut l'image). Rien n'est enregistré : la page reprend la toile."""
    donnees = request.app.state.donnees
    ident = _ident(request)
    corps = await _corps_json(request, TAILLE_MAX_TOILE)
    modele = str(corps.get("modele") or "")
    try:
        if modele.startswith("perso:"):
            try:
                titre, branche = await run_in_threadpool(donnees.branche_du_modele, modele.removeprefix("perso:"))
            except KeyError:
                raise HTTPException(404, "modèle inconnu") from None
        else:
            titre, branche = mt.branche_integree(modele)
        toile = corps.get("toile")
        toile = mt.valider(toile if toile is not None else donnees.lire(ident), strict=False)[0]
        toile, correspondance, cadre = mt.ajouter_branche(toile, branche, corps.get("point") or None,
                                                          titre, strict=False)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return JSONResponse({"toile": toile, "noeuds": list(correspondance.values()), "cadre": cadre})


async def route_toile(request):
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    ident = _ident(request)

    def lire():
        toile = donnees.lire(ident)
        dossier = donnees.dossier_toile(ident)
        ancien = sorted(f.name for f in (dossier / "ancien").iterdir()) if (dossier / "ancien").is_dir() else []
        return {"id": ident, "toile": toile, "etats": etats_pour_la_page(donnees, ident, toile),
                "execution": calculs.lire(ident), "position": calculs.position(ident), "ancien": ancien}
    return JSONResponse(await run_in_threadpool(lire))


async def route_toile_enregistrer(request):
    """{"toile": {...}, "revision": n} : n est la révision sur laquelle la page
    a travaillé ; si la toile a été enregistrée entre-temps : 409."""
    donnees = request.app.state.donnees
    ident = _ident(request)
    corps = await _corps_json(request, TAILLE_MAX_TOILE)
    revision = corps.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int):
        raise HTTPException(400, "révision attendue")
    try:
        toile = await run_in_threadpool(donnees.enregistrer, ident, corps.get("toile"), revision)
    except ConflitRevision as e:
        return JSONResponse({"erreur": str(e), "revision": e.actuelle}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    etats = await run_in_threadpool(etats_pour_la_page, donnees, ident, toile)
    return JSONResponse({"revision": toile["revision"], "etats": etats})


async def route_modeles(request):
    """Modèles enregistrés depuis une toile (ceux du dépôt sont dans le catalogue)."""
    return JSONResponse(await run_in_threadpool(request.app.state.donnees.lister_modeles))


async def route_modele_enregistrer(request):
    """{"toile": {...}, "noeuds": [...], "notes": [...], "titre": "…",
    "remplacer": false} : les nœuds choisis (sans l'image de la toile)
    deviennent un modèle de branche. 201 {"id"} ; 409 {"erreur", "id"} si un
    modèle porte déjà ce nom et `remplacer` est faux."""
    donnees = request.app.state.donnees
    corps = await _corps_json(request, TAILLE_MAX_TOILE)
    noeuds, notes = corps.get("noeuds"), corps.get("notes") or []
    if (not isinstance(noeuds, list) or not isinstance(notes, list)
            or not all(isinstance(i, str) for i in [*noeuds, *notes])):
        raise HTTPException(400, "noeuds : liste d'identifiants attendue")
    try:
        toile = mt.valider(corps.get("toile"), strict=False)[0]
        branche = mt.branche_depuis_selection(toile, noeuds, notes, source=mt.source_de_la_toile(toile)[1])
        ident = await run_in_threadpool(donnees.enregistrer_modele, branche, corps.get("titre"),
                                        corps.get("remplacer") is True)
    except ModeleExistant as e:
        return JSONResponse({"erreur": str(e), "id": e.ident}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return JSONResponse({"id": ident}, status_code=201)


async def route_modele_renommer(request):
    """{"titre": "…"} ; 409 si un autre modèle porte déjà ce nom."""
    donnees = request.app.state.donnees
    corps = await _corps_json(request)
    try:
        await run_in_threadpool(donnees.renommer_modele, request.path_params["modele"], corps.get("titre"))
    except KeyError:
        raise HTTPException(404, "modèle inconnu") from None
    except ModeleExistant as e:
        return JSONResponse({"erreur": str(e), "id": e.ident}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return Response(status_code=204)


async def route_modele_supprimer(request):
    try:
        await run_in_threadpool(request.app.state.donnees.supprimer_modele, request.path_params["modele"])
    except KeyError:
        raise HTTPException(404, "modèle inconnu") from None
    return Response(status_code=204)


async def route_palettes(request):
    """« Mes palettes » : [{id, titre, couleurs, cree, modifie}]."""
    return JSONResponse(await run_in_threadpool(request.app.state.donnees.lister_palettes))


async def route_palette_enregistrer(request):
    """{"titre": "…", "couleurs": [{hex, stylo}…], "remplacer": false} : 201
    {"id"} ; 409 {"erreur", "id"} si une palette porte déjà ce nom et
    `remplacer` est faux."""
    corps = await _corps_json(request)
    try:
        ident = await run_in_threadpool(request.app.state.donnees.enregistrer_palette, corps.get("couleurs"),
                                        corps.get("titre"), corps.get("remplacer") is True)
    except PaletteExistante as e:
        return JSONResponse({"erreur": str(e), "id": e.ident}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return JSONResponse({"id": ident}, status_code=201)


async def route_palette_renommer(request):
    """{"titre": "…"} ; 409 si une autre palette porte déjà ce nom."""
    corps = await _corps_json(request)
    try:
        await run_in_threadpool(request.app.state.donnees.renommer_palette, request.path_params["palette"],
                                corps.get("titre"))
    except KeyError:
        raise HTTPException(404, "palette inconnue") from None
    except PaletteExistante as e:
        return JSONResponse({"erreur": str(e), "id": e.ident}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return Response(status_code=204)


async def route_palette_supprimer(request):
    try:
        await run_in_threadpool(request.app.state.donnees.supprimer_palette, request.path_params["palette"])
    except KeyError:
        raise HTTPException(404, "palette inconnue") from None
    return Response(status_code=204)


async def route_toile_supprimer(request):
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    ident = _ident(request)
    if calculs.actif(ident):
        raise HTTPException(409, "annuler d'abord le calcul en cours")
    await run_in_threadpool(donnees.supprimer, ident)
    return Response(status_code=204)


def _confirmations(valeur):
    """{nœud: {"reglages": empreinte, "plafond": dollars}} envoyé par la page."""
    if valeur is None:
        return {}
    if not isinstance(valeur, dict) or len(valeur) > 50:
        raise HTTPException(400, "confirmations invalides")
    propres = {}
    for noeud, confirmation in valeur.items():
        plafond = confirmation.get("plafond") if isinstance(confirmation, dict) else None
        if (not mt.MOTIF_ID.match(str(noeud)) or not isinstance(confirmation.get("reglages"), str)
                or len(confirmation["reglages"]) > 64 or isinstance(plafond, bool)
                or not isinstance(plafond, (int, float)) or not 0 <= plafond <= 1000):
            raise HTTPException(400, "confirmations invalides")
        propres[noeud] = {"reglages": confirmation["reglages"], "plafond": float(plafond)}
    return propres


def _a_confirmer(donnees, toile, dossier, noeuds):
    """Ce que la page affiche pour faire confirmer des appels payants."""
    venice = donnees.env.venice
    details = []
    for noeud in noeuds:
        type_noeud = registre.type_noeud(toile["noeuds"][noeud]["type"])
        detail = {"noeud": noeud, "titre": toile["noeuds"][noeud].get("titre") or type_noeud.titre,
                  "reglages": execution.empreinte_reglages(toile["noeuds"][noeud])}
        try:
            detail["cout"], detail["detail"] = execution.estimer(toile, dossier, donnees.env, noeud)
        except ValueError as e:
            detail["erreur"] = str(e)
        details.append(detail)
    return {"noeuds": details, "depense_jour": venice.depenses.du_jour() if venice else None,
            "plafond_jour": venice.depenses.plafond_jour if venice else None,
            "diem": venice.quota() if venice and venice.disponible() else None}


async def route_executer(request):
    """{"noeud": id ou null (tous), "forcer": bool, "confirmations": {...}}.
    Des appels payants sans confirmation valable : 409 avec `a_confirmer`
    (nœuds, coût estimé de chacun, dépense du jour)."""
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    ident = _ident(request)
    corps = await _corps_json(request)
    noeud, forcer = corps.get("noeud"), bool(corps.get("forcer"))
    toile = await run_in_threadpool(donnees.lire, ident)
    if noeud is not None and noeud not in toile["noeuds"]:
        raise HTTPException(400, "nœud inconnu")
    confirmations = _confirmations(corps.get("confirmations"))
    if calculs.actif(ident):
        raise HTTPException(409, "un calcul est déjà prévu ou en cours pour cette toile")
    dossier = calculs.dossier(ident)
    try:
        plan = await run_in_threadpool(execution.planifier, toile, dossier, donnees.env, noeud, forcer, confirmations)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if plan["a_confirmer"]:
        details = await run_in_threadpool(_a_confirmer, donnees, toile, dossier, plan["a_confirmer"])
        return JSONResponse({"erreur": "appels payants à confirmer", "a_confirmer": details}, status_code=409)
    payants = [n for n in plan["noeuds"] if registre.type_noeud(toile["noeuds"][n]["type"]).payant]
    file = "reseau" if plan["noeuds"] and len(payants) == len(plan["noeuds"]) else "local"
    calculs.demander(ident, noeud, forcer, {n: confirmations[n] for n in payants}, file)
    return JSONResponse({"execution": calculs.lire(ident), "position": calculs.position(ident)}, status_code=202)


VENICE_ABSENT = {"disponible": False, "erreur": "Clé d'API Venice absente du serveur : dépose-la dans "
                                                "~/.config/img2svg2gcode/venice.env."}


def _compte_venice(venice):
    """Crédit restant chez Venice (DIEM du jour et leur renouvellement,
    dollars) et dépense du jour notée ici ; soldes à None si illisibles."""
    soldes = venice.soldes()
    return {"disponible": True,
            "diem": None if soldes is None else soldes.diem,
            "usd": None if soldes is None else soldes.usd,
            "renouvellement_diem": None if soldes is None else soldes.next_epoch,
            "reserve_diem": venice.reserve_diem,
            "depense_jour": round(venice.depenses.du_jour(), 4), "plafond_jour": venice.depenses.plafond_jour}


async def route_venice_compte(request):
    """Crédit Venice seul, pour l'en-tête de l'accueil et le panneau de la
    toile (sans le catalogue des modèles)."""
    venice = request.app.state.donnees.env.venice

    def lire():
        if venice is None or not venice.disponible():
            return VENICE_ABSENT
        return _compte_venice(venice)
    return JSONResponse(await run_in_threadpool(lire), headers={"Cache-Control": "no-store"})


async def route_venice(request):
    """Accès à Venice : clé configurée, crédit et dépense du jour, modèles
    (avec leurs formats et leurs tarifs) pour les formulaires des nœuds."""
    venice = request.app.state.donnees.env.venice

    def lire():
        if venice is None or not venice.disponible():
            return VENICE_ABSENT
        etat = _compte_venice(venice)
        cat = venice.catalogue
        try:
            etat.update(generation=[m.en_json() for m in cat.modeles("image")],
                        edition=[m.en_json() for m in cat.modeles("inpaint")],
                        generation_defaut=cat.id_defaut("image"), edition_defaut=cat.id_defaut("inpaint"),
                        styles=cat.styles(), tailles_pixel=list(TAILLES_PIXEL),
                        prix_agrandir={str(k): v for k, v in cat.prix_agrandir().items()},
                        prix_detourer=PRIX_DETOURER)
        except Exception:  # noqa: BLE001 — Venice injoignable et catalogue jamais chargé
            etat["erreur"] = "Catalogue Venice indisponible, réessaie dans un instant."
        return etat
    return JSONResponse(await run_in_threadpool(lire), headers={"Cache-Control": "no-store"})


async def route_annuler(request):
    calculs = request.app.state.calculs
    ident = _ident(request)
    calculs.annuler(ident)
    return JSONResponse({"execution": calculs.lire(ident)})


async def route_evenements(request):
    """Flux SSE d'une toile ouverte : lignes du journal au fil de l'eau, état
    de l'exécution, état des nœuds quand il change et révision de la toile
    (une autre page l'a enregistrée). Chaque évènement porte en `id` la
    position atteinte dans le journal : après une coupure, le navigateur
    renvoie `Last-Event-ID` et le flux reprend là où il s'était arrêté."""
    donnees, calculs = request.app.state.donnees, request.app.state.calculs
    ident = _ident(request)
    dossier = donnees.dossier_toile(ident)
    chemin_journal = dossier / "journal.txt"
    try:
        position = int(request.headers.get("last-event-id", "0"))
    except ValueError:
        position = 0

    une_fois = request.query_params.get("une_fois") is not None  # état courant puis fin (tests, outils)

    async def flux():
        nonlocal position
        dernier = {"execution": None, "revision": None, "date": None, "envoi": 0.0}
        while True:
            try:
                date = (dossier / "toile.json").stat().st_mtime_ns
            except OSError:  # toile supprimée
                yield "event: fin\ndata: {}\n\n"
                return
            execution_courante = calculs.lire(ident)
            actif = bool(execution_courante and execution_courante["etat"] in ETATS_ACTIFS)
            lignes, reinitialiser = [], False
            if chemin_journal.is_file():
                if chemin_journal.stat().st_size < position:  # nouvelle exécution
                    position, reinitialiser = 0, True
                with open(chemin_journal, "rb") as f:
                    f.seek(position)
                    contenu = f.read()
                # on n'envoie que des lignes complètes, sauf hors exécution
                coupure = contenu.rfind(b"\n") + 1 if actif else len(contenu)
                lignes = contenu[:coupure].decode("utf-8", errors="replace").splitlines()
                position += coupure
            elif position:
                position, reinitialiser = 0, True
            message = {}
            # Premier passage, toile enregistrée ou exécution qui avance :
            # révision et état des nœuds à jour
            if date != dernier["date"] or execution_courante != dernier["execution"]:
                with contextlib.suppress(OSError, ValueError, KeyError):
                    toile = await run_in_threadpool(donnees.lire, ident)
                    message["etats"] = await run_in_threadpool(etats_pour_la_page, donnees, ident, toile)
                    message["revision"] = toile["revision"]
                    message["execution"] = execution_courante
                    message["position"] = calculs.position(ident)
                    dernier.update(date=date, execution=execution_courante, revision=toile["revision"])
            if lignes or reinitialiser:
                message.update(lignes=lignes, reinitialiser=reinitialiser)
            if message:
                dernier["envoi"] = time.monotonic()
                yield f"id: {position}\ndata: {json.dumps(message, ensure_ascii=False)}\n\n"
            if une_fois:
                yield "event: fin\ndata: {}\n\n"
                return
            elif time.monotonic() - dernier["envoi"] > 15:
                dernier["envoi"] = time.monotonic()
                yield ": toujours là\n\n"  # garde la connexion ouverte
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.4 if actif else 1.0)

    return StreamingResponse(flux(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def route_journal_brut(request):
    chemin = request.app.state.donnees.dossier_toile(_ident(request)) / "journal.txt"
    if not chemin.is_file():
        raise HTTPException(404, "pas encore de journal")
    return FileResponse(chemin, media_type="text/plain; charset=utf-8")


def _fichier_resultat(request):
    """Chemin d'un fichier produit par un nœud, après validation stricte."""
    p = request.path_params
    dossier = request.app.state.donnees.dossier_toile(_ident(request))
    if (not mt.MOTIF_ID.match(p["noeud"]) or not MOTIF_EMPREINTE.match(p["empreinte"])
            or not MOTIF_NOM_FICHIER.match(p["fichier"])):
        raise HTTPException(404, "fichier inconnu")
    chemin = dossier / "resultats" / p["noeud"] / p["empreinte"] / p["fichier"]
    if not chemin.is_file():
        raise HTTPException(404, "fichier inconnu")
    return chemin


def _entetes_fichier(chemin):
    if chemin.suffix == ".svg":  # un SVG ouvert directement ne doit rien exécuter
        return {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"}
    return {}


async def route_fichier(request):
    chemin = _fichier_resultat(request)
    telecharger = request.query_params.get("telecharger") is not None
    # un résultat ne change jamais : son chemin contient son empreinte
    return FileResponse(chemin, filename=chemin.name if telecharger else None,
                        headers={**_entetes_fichier(chemin), "Cache-Control": "max-age=31536000, immutable"})


async def route_ancien(request):
    """Fichier figé de l'ancien pipeline (travail converti)."""
    dossier = request.app.state.donnees.dossier_toile(_ident(request)) / "ancien"
    nom = request.path_params["fichier"]
    if not MOTIF_NOM_FICHIER.match(nom) or not (dossier / nom).is_file():
        raise HTTPException(404, "fichier inconnu")
    telecharger = request.query_params.get("telecharger") is not None
    return FileResponse(dossier / nom, filename=nom if telecharger else None, headers=_entetes_fichier(dossier / nom))


def _miniature(source, cache, taille):
    if not cache.is_file() or cache.stat().st_mtime < source.stat().st_mtime:
        cache.parent.mkdir(exist_ok=True)
        with Image.open(source) as img:
            if img.mode.startswith("I"):  # PNG 16 bits (luminosité)
                img = img.point(lambda v: v * (1 / 256)).convert("L")
            elif img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGBA")
            img.thumbnail((taille, taille))
            img.save(cache, optimize=True)


async def route_miniature(request):
    """PNG réduit (mis en cache) d'une image produite par un nœud. ?taille= (px)."""
    source = _fichier_resultat(request)
    try:
        taille = max(32, min(TAILLE_MINIATURE_MAX, int(request.query_params.get("taille", "400"))))
    except ValueError:
        raise HTTPException(400, "taille invalide") from None
    if source.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(404, "miniature disponible pour les images uniquement")
    p = request.path_params
    cache = source.parents[3] / ".miniatures" / f"{p['noeud']}-{p['empreinte']}-{p['fichier']}-{taille}.png"
    await run_in_threadpool(_miniature, source, cache, taille)
    return FileResponse(cache, headers={"Cache-Control": "max-age=31536000, immutable"})


ENV_TRACEUR = "IMG2SVG2GCODE_TRACEUR"  # adresse de la page du traceur n°5 (http://hôte:port)


async def _gcode_du_noeud(request, noeud):
    """(toile, [(calque, nom exporté, texte exporté)]) des G-code du résultat
    à jour (ou le plus récent) du nœud `noeud` : noms
    <dessin>_<branche>_<couleur>_<vitesse>.gcode (branche : le cadre du nœud,
    voir `branche_du_gcode`) et source (la toile) dans l'en-tête."""
    donnees = request.app.state.donnees
    ident = _ident(request)
    toile = donnees.lire(ident)
    if noeud not in toile["noeuds"]:
        raise HTTPException(404, "nœud inconnu")
    etat = (await run_in_threadpool(execution.etats, toile, donnees.dossier_toile(ident), donnees.env))[noeud]
    resultat = etat["resultat"]
    gcodes = (resultat or {}).get("sorties", {}).get("gcode", [])
    if not gcodes:
        raise HTTPException(404, "aucun G-code pour ce nœud")
    dessin = toile["nom"] or ident
    branche = mt.branche_du_gcode(toile, noeud)

    def lire():
        fichiers, noms = [], set()
        for calque in gcodes:
            texte = (Path(resultat["dossier"]) / calque["fichier"]).read_text(encoding="utf-8")
            if not traceur.est_pret(texte):  # ancien G-code (conversion) : tel quel
                fichiers.append((calque["nom"], calque["fichier"], texte))
                continue
            encre_ = calque.get("meta", {}).get("encre") or {}
            vitesse = calque.get("meta", {}).get("traceur", {}).get("vitesse", 0)
            nom = traceur.nom_export(dessin, encre_.get("hex"), vitesse, encre_.get("nom") or calque["nom"], branche)
            if nom in noms:  # deux encres de même couleur
                nom = traceur.nom_export(dessin, encre_.get("hex"), vitesse,
                                         branche=f"{branche}_{calque['nom']}" if branche else calque["nom"])
            noms.add(nom)
            fichiers.append((calque["nom"], nom, traceur.exporter(texte, dessin)))
        return fichiers
    return toile, await run_in_threadpool(lire)


async def route_zip_gcode(request):
    """G-code du résultat à jour (ou le plus récent) d'un nœud : ?noeud=id,
    prêts pour le traceur (noms et source de l'export)."""
    toile, fichiers = await _gcode_du_noeud(request, request.query_params.get("noeud", ""))

    def compresser():
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as archive:
            for _, nom, texte in fichiers:
                archive.writestr(nom, texte)
            archive.writestr("toile.json", json.dumps(toile, ensure_ascii=False, indent=1))
        return tampon.getvalue()
    contenu = await run_in_threadpool(compresser)
    nom = re.sub(r"[^A-Za-z0-9_.-]+", "_", toile["nom"] or _ident(request)).strip("_") or _ident(request)
    return Response(contenu, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="gcode-{nom}.zip"'})


async def route_gcode_export(request):
    """Un G-code tel qu'il part au traceur : ?noeud=id&calque=nom."""
    _, fichiers = await _gcode_du_noeud(request, request.query_params.get("noeud", ""))
    calque = request.query_params.get("calque", "")
    trouve = next((f for f in fichiers if f[0] == calque), None)
    if trouve is None:
        raise HTTPException(404, "G-code inconnu")
    _, nom, texte = trouve
    ascii_ = re.sub(r'[^\x20-\x7e]|["\\]', "_", nom)  # pour les outils qui ignorent filename*
    return Response(texte.encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{ascii_}"; '
                                                    f"filename*=UTF-8''{urllib.parse.quote(nom)}"})


def adresse_traceur():
    """Adresse de la page du traceur n°5 (`IMG2SVG2GCODE_TRACEUR`), ou ""."""
    return os.environ.get(ENV_TRACEUR, "").strip().rstrip("/")


async def route_traceur(request):
    """Le traceur n°5 est-il configuré (adresse de sa page) ?"""
    adresse = adresse_traceur()
    return JSONResponse({"configure": bool(adresse),
                         "hote": urllib.parse.urlsplit(adresse).hostname if adresse else None})


async def route_traceur_envoyer(request):
    """Envoie au traceur n°5 les G-code d'un nœud ({"noeud": id}) : ils
    arrivent dans sa page, groupe « G-code prêts pour le traceur ». Le
    serveur n'écrit qu'à l'adresse configurée."""
    adresse = adresse_traceur()
    if not adresse:
        raise HTTPException(404, f"traceur non configuré ({ENV_TRACEUR})")
    corps = await _corps_json(request)
    _, fichiers = await _gcode_du_noeud(request, str(corps.get("noeud", "")))

    def envoyer():
        import requests
        envois = []
        for _, nom, texte in fichiers:
            try:
                # nom encodé : espace en %20, « + » en %2B (sinon lu comme une espace)
                reponse = requests.post(f"{adresse}/televerser?nom={urllib.parse.quote(nom, safe='')}",
                                        data=texte.encode("utf-8"), headers={"X-Machines": "page"}, timeout=120)
                valeur = reponse.json()
                ok = bool(reponse.ok and valeur.get("ok"))
                envois.append({"nom": nom, "ok": ok, "erreur": None if ok else valeur.get("erreur") or reponse.reason})
            except (requests.RequestException, ValueError) as e:
                envois.append({"nom": nom, "ok": False, "erreur": f"traceur injoignable ({type(e).__name__})"})
        return envois
    envois = await run_in_threadpool(envoyer)
    return JSONResponse({"envois": envois}, status_code=200 if all(e["ok"] for e in envois) else 502)


async def erreur_http(request, exc):
    return JSONResponse({"erreur": exc.detail}, status_code=exc.status_code)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
def creer_app(dossier_donnees=None, local=False, hotes=None, venice=None):
    """Construit l'application (utilisée aussi par les tests). `local`
    autorise les connexions de la machine elle-même ; `hotes`, s'il est
    donné, est la liste des noms d'hôte acceptés (en-tête Host) ; `venice`
    remplace l'accès à Venice (tests)."""
    donnees = Donnees(dossier_donnees)
    donnees.env.venice = venice if venice is not None else Venice(donnees.racine)
    calculs = Calculs(donnees)

    @contextlib.asynccontextmanager
    async def cycle_de_vie(app):
        calculs.files = {file: asyncio.Queue() for file in calculs.attente}
        calculs.marquer_interrompus()
        if os.environ.get(ENV_LANCEUR, "1") != "0":  # démarré au premier nœud à calculer
            calculs.lanceur = Lanceur(RACINE, environnement_calcul())
        try:
            calculs.machines = Machines.depuis_config(RACINE, environnement_calcul(), calculs.lanceur,
                                                      ip.coeurs_alloues())
        except (OSError, ValueError) as e:
            print(f"⚠️  machines de calcul : {e} ; le serveur calcule seul", file=sys.stderr)
            calculs.machines = Machines.seule(RACINE, environnement_calcul(), calculs.lanceur, ip.coeurs_alloues())
        taches = [asyncio.create_task(calculs.executeur(file)) for file in calculs.files]
        if any(m.relevee for m in calculs.machines.liste):
            taches.append(asyncio.create_task(calculs.machines.surveiller()))
        app.state.donnees = donnees
        app.state.calculs = calculs
        yield
        for tache in taches:
            tache.cancel()
        for processus in [p for noeuds in calculs.processus.values() for p in noeuds.values()]:
            _signaler(processus, signal.SIGKILL)
        await calculs.machines.fermer()
        if calculs.lanceur is not None:
            await calculs.lanceur.arreter()
        calculs.marquer_interrompus()

    t = "{toile:str}"
    routes = [
        Route("/api/catalogue", route_catalogue),
        Route("/api/version", route_version),
        Route("/api/bibliotheque", route_bibliotheque, methods=["GET"]),
        Route("/api/bibliotheque", route_bibliotheque_ajouter, methods=["POST"]),
        Route("/api/bibliotheque/{image:str}", route_bibliotheque_supprimer, methods=["DELETE"]),
        Route("/api/bibliotheque/{image:str}/image", route_bibliotheque_image),
        Route("/api/bibliotheque/{image:str}/vignette", route_bibliotheque_vignette),
        Route("/api/images/{image:str}/toile", route_image_toile, methods=["POST"]),
        Route("/api/objets3d", route_objets3d, methods=["GET"]),
        Route("/api/objets3d", route_objet3d_ajouter, methods=["POST"]),
        Route("/api/objets3d/{objet:str}/apercu.svg", route_objet3d_apercu, methods=["GET"]),
        Route("/api/objets3d/{objet:str}/fichier", route_objet3d_fichier, methods=["GET"]),
        Route("/api/objets3d/{objet:str}", route_objet3d_fiche, methods=["GET"]),
        Route("/api/objets3d/{objet:str}", route_objet3d_supprimer, methods=["DELETE"]),
        Route("/api/objets3d/{objet:str}/textures", route_objet3d_textures, methods=["POST"]),
        Route("/api/objets3d/{objet:str}/textures", route_objet3d_textures_retirer, methods=["DELETE"]),
        Route("/api/objets3d/{objet:str}/toile", route_objet3d_toile, methods=["POST"]),
        Route("/api/generation", route_generation, methods=["POST"]),
        Route("/api/toiles", route_toiles, methods=["GET"]),
        Route("/api/toiles", route_toile_creer, methods=["POST"]),
        Route(f"/api/toiles/{t}", route_toile, methods=["GET"]),
        Route(f"/api/toiles/{t}", route_toile_enregistrer, methods=["PUT"]),
        Route(f"/api/toiles/{t}", route_toile_supprimer, methods=["DELETE"]),
        Route(f"/api/toiles/{t}/branche", route_branche, methods=["POST"]),
        Route("/api/modeles", route_modeles, methods=["GET"]),
        Route("/api/modeles", route_modele_enregistrer, methods=["POST"]),
        Route("/api/modeles/{modele:str}", route_modele_renommer, methods=["PUT"]),
        Route("/api/modeles/{modele:str}", route_modele_supprimer, methods=["DELETE"]),
        Route("/api/palettes", route_palettes, methods=["GET"]),
        Route("/api/palettes", route_palette_enregistrer, methods=["POST"]),
        Route("/api/palettes/{palette:str}", route_palette_renommer, methods=["PUT"]),
        Route("/api/palettes/{palette:str}", route_palette_supprimer, methods=["DELETE"]),
        Route("/api/venice", route_venice),
        Route("/api/venice/compte", route_venice_compte),
        Route(f"/api/toiles/{t}/executer", route_executer, methods=["POST"]),
        Route(f"/api/toiles/{t}/annuler", route_annuler, methods=["POST"]),
        Route(f"/api/toiles/{t}/evenements", route_evenements),
        Route(f"/api/toiles/{t}/journal.txt", route_journal_brut),
        Route(f"/api/toiles/{t}/gcode.zip", route_zip_gcode),
        Route(f"/api/toiles/{t}/gcode", route_gcode_export),
        Route(f"/api/toiles/{t}/traceur", route_traceur_envoyer, methods=["POST"]),
        Route("/api/traceur", route_traceur),
        Route(f"/api/toiles/{t}/ancien/{{fichier:str}}", route_ancien),
        Route(f"/api/toiles/{t}/resultats/{{noeud:str}}/{{empreinte:str}}/{{fichier:str}}", route_fichier),
        Route(f"/api/toiles/{t}/miniatures/{{noeud:str}}/{{empreinte:str}}/{{fichier:str}}", route_miniature),
        Mount("/", FichiersPage(directory=DOSSIER_WEB, html=True)),
    ]
    app = Starlette(routes=routes, lifespan=cycle_de_vie, exception_handlers={HTTPException: erreur_http})
    app.add_middleware(Securite, local=local, hotes=hotes)
    return app


def noms_tailscale():
    """Noms MagicDNS de cette machine (court et complet), lus auprès de
    Tailscale au démarrage : la page s'ouvre aussi par http://<nom>:<port>.
    Vide sans Tailscale."""
    try:
        sortie = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5)
        moi = json.loads(sortie.stdout).get("Self") or {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return set()
    noms = set()
    dns = (moi.get("DNSName") or "").rstrip(".").lower()
    if dns:
        noms |= {dns, dns.split(".")[0]}
    if moi.get("HostName"):
        noms.add(moi["HostName"].lower())
    return noms


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description="Interface web d'img2svg2gcode (toile à nœuds)")
    parser.add_argument("--hote", default="127.0.0.1", help="adresse d'écoute (défaut : 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="port (défaut : 8765)")
    parser.add_argument("--donnees", help="dossier des données (défaut : ~/.local/share/img2svg2gcode)")
    parser.add_argument("--hotes", help="noms d'hôte acceptés en plus de l'adresse d'écoute et des noms "
                                        "MagicDNS de la machine, séparés par des virgules")
    args = parser.parse_args()
    local = ipaddress.ip_address(args.hote).is_loopback if re.match(r"^[0-9a-f.:]+$", args.hote) else False
    hotes = {f"{args.hote}:{args.port}", f"localhost:{args.port}", f"127.0.0.1:{args.port}"}
    hotes |= {h.strip() for h in (args.hotes or os.environ.get("IMG2SVG2GCODE_HOTES", "")).split(",") if h.strip()}
    hotes |= {f"{nom}:{args.port}" for nom in noms_tailscale()}
    app = creer_app(args.donnees, local=local, hotes=hotes)
    print(f"🌐 interface web : http://{args.hote}:{args.port}  (données dans {Donnees(args.donnees).racine})")
    uvicorn.run(app, host=args.hote, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
