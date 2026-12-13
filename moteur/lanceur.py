"""
Lanceur des nœuds : un processus Python qui charge une fois pour toutes le
moteur (numpy, scipy, G'MIC, AutoTrace…), puis exécute chaque nœud dans une
copie de lui-même (fork), prête en quelques millisecondes au lieu d'environ
1,5 s pour démarrer un nouveau Python et tout recharger.

Chaque nœud garde son propre processus : sa mémoire est rendue à la fin, il
s'annule en tuant son groupe de processus, et sa sortie va dans le journal
de la toile, comme avec `cli.py noeud` lancé seul. Le lanceur ne calcule
jamais lui-même : chaque copie part d'un moteur chargé mais intact. Il tourne
sur la machine du serveur, ou sur une autre machine jointe par ssh (voir
moteur/machines.py) : tout passe alors par sa connexion.

Protocole avec le serveur, une ligne JSON par message :
- serveur → lanceur (entrée standard) :
  - {"id": n, "argv": [arguments de cli.py], "journal": chemin ou null,
    "env": {…}} lance un nœud (`env` : variables ajoutées pour lui ; sans
    journal, sa sortie revient par des messages « lignes ») ;
  - {"id": n, "signal": s} envoie le signal s au groupe du nœud n ;
  - {"id": n, "etat": true} demande les cœurs et la charge de la machine.
- lanceur → serveur (sortie standard) : {"pret": true, "coeurs": c} une fois
  le moteur chargé, puis {"id": n, "pid": pid} au lancement,
  {"id": n, "lignes": […]} pour la sortie d'un nœud sans journal,
  {"id": n, "code": c} à la fin (code de sortie, ou -signal comme pour
  subprocess) et {"id": n, "coeurs": c, "charge": x} pour un état.
Quand le serveur ferme l'entrée standard, ou disparaît, le lanceur tue les
nœuds encore en cours et s'arrête. Sur SIGTERM (arrêt du service), il le
transmet à ses nœuds et s'arrête quand ils ont fini, après avoir donné leurs
codes de sortie.
"""

import asyncio
import contextlib
import ctypes
import itertools
import json
import os
import selectors
import signal
import sys
import traceback
import warnings

# Délai pour charger le moteur, pour qu'un nœud demandé ait démarré, et pour
# un état de la machine
DELAI_DEMARRAGE = 120
DELAI_LANCEMENT = 30
DELAI_ETAT = 15


# ---------------------------------------------------------------------------
# Le lanceur lui-même (processus à part)
# ---------------------------------------------------------------------------
def _precharger():
    """Ce que les nœuds importent : tout le moteur et ses bibliothèques."""
    import cli  # noqa: F401
    import img_process  # noqa: F401
    from moteur import donnees, execution, registre  # noqa: F401
    registre.types()


def _ecrire(fd, message):
    os.write(fd, (json.dumps(message) + "\n").encode())


def _vider_stdio_c():
    """Sortie mise en tampon par le code C (G'MIC, AutoTrace) : os._exit ne
    la vide pas."""
    with contextlib.suppress(Exception):
        ctypes.CDLL(None).fflush(None)


def _executer_cli(argv):
    """Code de sortie de `cli.py <argv>`, exécuté dans ce processus."""
    import cli
    try:
        args = cli.construire_parser().parse_args(argv)
        args.func(args)
    except SystemExit as fin:
        if fin.code is None or isinstance(fin.code, int):
            return fin.code or 0
        print(fin.code, file=sys.stderr)
        return 1
    return 0


def _enfant(demande, a_fermer, sortie_tube):
    """Dans la copie : nouveau groupe de processus, sorties vers le journal
    (ou le tube `sortie_tube`), puis le nœud. Ne revient jamais."""
    code = 1
    try:
        for fd in a_fermer:
            with contextlib.suppress(OSError):
                os.close(fd)
        os.setsid()
        # signaux comme dans un Python neuf (le lanceur ignore Ctrl+C et
        # guette la fin de ses copies)
        signal.set_wakeup_fd(-1)
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        if sortie_tube is None:
            sortie_tube = os.open(demande["journal"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        os.dup2(sortie_tube, 1)
        os.dup2(sortie_tube, 2)
        os.close(sortie_tube)
        nul = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nul, 0)
        os.close(nul)
        # une ligne = une écriture, comme `cli.py` lancé par le serveur
        sys.stdout = open(1, "w", encoding="utf-8", errors="backslashreplace", buffering=1, closefd=False)
        sys.stderr = open(2, "w", encoding="utf-8", errors="backslashreplace", buffering=1, closefd=False)
        os.environ.update(demande.get("env") or {})
        code = _executer_cli(demande["argv"])
    except BaseException:  # noqa: BLE001 — tout finit dans le journal
        with contextlib.suppress(Exception):
            traceback.print_exc()
    finally:
        for flux in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                flux.flush()
        _vider_stdio_c()
        os._exit(code if isinstance(code, int) and 0 <= code < 256 else 1)


def principal():
    """Boucle du lanceur : précharge le moteur, puis lance les nœuds demandés
    et signale leur fin."""
    entree, sortie = os.dup(0), os.dup(1)
    # rien d'autre que le protocole sur la sortie du lanceur : ce qu'écrivent
    # les bibliothèques part avec ses erreurs (journal du service)
    os.dup2(2, 1)
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C : c'est le serveur qui arrête tout
    # numpy et scipy gardent des fils d'exécution au repos ; les nœuds
    # font déjà des fork avec ces bibliothèques chargées
    warnings.filterwarnings("ignore", message=r".*multi-threaded, use of fork\(\)", category=DeprecationWarning)
    _precharger()
    _ecrire(sortie, {"pret": True, "coeurs": os.cpu_count()})

    # fin d'une copie, ou SIGTERM : le signal réveille la boucle par ce tube
    reveil_lecture, reveil_ecriture = os.pipe()
    os.set_blocking(reveil_lecture, False)
    os.set_blocking(reveil_ecriture, False)
    signal.set_wakeup_fd(reveil_ecriture)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    arret = []
    signal.signal(signal.SIGTERM, lambda *_: arret.append(True))

    selecteur = selectors.DefaultSelector()
    selecteur.register(entree, selectors.EVENT_READ, "demandes")
    selecteur.register(reveil_lecture, selectors.EVENT_READ, "reveil")
    enfants = {}  # pid -> id de la demande
    pids = {}     # id -> pid
    tubes = {}    # id -> [fd de lecture de la sortie du nœud, début de ligne en attente]
    tampon = b""

    def lire_tube(ident, jusqu_au_bout=False):
        """Lignes complètes reçues d'un nœud sans journal ; tout ce qui reste
        si `jusqu_au_bout` (le nœud a fini)."""
        fd, reste = tubes[ident]
        fin = False
        while True:
            try:
                morceau = os.read(fd, 65536)
            except BlockingIOError:
                break
            if not morceau:
                fin = True
                break
            reste += morceau
            if not jusqu_au_bout:
                break
        *lignes, reste = reste.split(b"\n")
        if (fin or jusqu_au_bout) and reste:
            lignes, reste = [*lignes, reste], b""
        if lignes:
            _ecrire(sortie, {"id": ident, "lignes": [l.decode("utf-8", "replace") for l in lignes]})
        tubes[ident][1] = reste
        if fin or jusqu_au_bout:
            selecteur.unregister(fd)
            os.close(fd)
            del tubes[ident]

    def lancer(demande):
        ident, tube = demande["id"], None
        if demande.get("journal") is None:
            tube = os.pipe()
            os.set_blocking(tube[0], False)
        a_fermer = [entree, sortie, selecteur.fileno(), reveil_lecture, reveil_ecriture,
                    *(fd for fd, _ in tubes.values()), *([tube[0]] if tube else [])]
        pid = os.fork()
        if pid == 0:
            _enfant(demande, a_fermer, tube[1] if tube else None)
        if tube:
            os.close(tube[1])
            tubes[ident] = [tube[0], b""]
            selecteur.register(tube[0], selectors.EVENT_READ, ("sortie", ident))
        enfants[pid], pids[ident] = ident, pid
        _ecrire(sortie, {"id": ident, "pid": pid})

    def traiter(demande):
        ident = demande.get("id")
        if "argv" in demande:
            lancer(demande)
        elif "signal" in demande:
            if ident in pids:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(pids[ident], int(demande["signal"]))
        elif "etat" in demande:
            _ecrire(sortie, {"id": ident, "coeurs": os.cpu_count(), "charge": os.getloadavg()[0]})

    try:
        while True:
            if arret and not enfants:
                return
            for cle, _ in selecteur.select():
                if cle.data == "demandes":
                    morceau = os.read(entree, 65536)
                    if not morceau:  # serveur parti
                        return
                    tampon += morceau
                    while b"\n" in tampon:
                        ligne, tampon = tampon.split(b"\n", 1)
                        if ligne.strip():
                            traiter(json.loads(ligne))
                elif isinstance(cle.data, tuple):  # sortie d'un nœud sans journal
                    if cle.data[1] in tubes:
                        lire_tube(cle.data[1])
                else:  # copies finies, ou SIGTERM
                    with contextlib.suppress(BlockingIOError):
                        while os.read(reveil_lecture, 4096):
                            pass
                    if arret:
                        for pid in enfants:
                            with contextlib.suppress(ProcessLookupError, PermissionError):
                                os.killpg(pid, signal.SIGTERM)
                    while enfants:
                        pid, statut = os.waitpid(-1, os.WNOHANG)
                        if pid == 0:
                            break
                        if pid in enfants:
                            ident = enfants.pop(pid)
                            pids.pop(ident, None)
                            if ident in tubes:
                                lire_tube(ident, jusqu_au_bout=True)
                            _ecrire(sortie, {"id": ident, "code": os.waitstatus_to_exitcode(statut)})
    except BrokenPipeError:
        pass
    finally:
        for pid in enfants:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)


# ---------------------------------------------------------------------------
# Côté serveur
# ---------------------------------------------------------------------------
class LanceurIndisponible(Exception):
    """Le lanceur n'a pas démarré, ou n'a pas lancé le nœud."""


class NoeudLance:
    """Un nœud lancé par le lanceur : `pid` (aussi son groupe de processus,
    sur la machine du lanceur), `returncode` comme un
    `asyncio.subprocess.Process`, et `perdu` si le lanceur a disparu avant
    la fin du nœud (machine éteinte, connexion coupée…)."""

    def __init__(self, lanceur, numero, lignes=None):
        self.lanceur, self.numero, self.lignes = lanceur, numero, lignes
        self.pid = None
        self.returncode = None
        self.perdu = False
        self.processus = None  # processus du lanceur qui l'a lancé
        self._lance = asyncio.get_running_loop().create_future()
        # erreur de lancement lue même si plus personne n'attend
        self._lance.add_done_callback(lambda f: f.cancelled() or f.exception())
        self._fini = asyncio.Event()

    async def wait(self):
        await self._fini.wait()
        return self.returncode

    def signaler(self, signe):
        """Envoie `signe` au groupe de processus du nœud."""
        if self.returncode is not None or self.pid is None:
            return
        if self.lanceur.locale:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.pid, signe)
        else:
            asyncio.get_running_loop().create_task(
                self.lanceur._envoyer({"id": self.numero, "signal": int(signe)}))

    def _terminer(self, code):
        if self.returncode is None:
            self.returncode = code
        if not self._lance.done():
            self._lance.set_exception(LanceurIndisponible("lanceur arrêté avant le lancement du nœud"))
        self._fini.set()


class Lanceur:
    """Le lanceur vu du serveur : démarré à la première demande (le moteur
    se charge alors une fois), relancé s'il s'est arrêté. Par défaut sur
    cette machine ; `commande` le démarre ailleurs (ssh), et les pid de ses
    nœuds sont alors ceux de l'autre machine."""

    def __init__(self, racine, environnement, python=sys.executable, commande=None):
        self.racine = str(racine)
        self.environnement = environnement
        self.python = python
        self.commande = commande
        self.coeurs = None  # cœurs de sa machine, donnés au démarrage
        self._processus = None
        self._lecteur = None
        self._noeuds = {}
        self._etats = {}
        self._numeros = itertools.count(1)
        self._verrou = asyncio.Lock()

    @property
    def locale(self):
        return self.commande is None

    @property
    def pid(self):
        """pid du lanceur en marche, ou None."""
        vivant = self._processus is not None and self._processus.returncode is None
        return self._processus.pid if vivant else None

    async def _demarrer(self):
        commande = self.commande or [self.python, "-c", "from moteur.lanceur import principal; principal()"]
        processus = await asyncio.create_subprocess_exec(
            *commande, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            cwd=self.racine, env=self.environnement, limit=2 ** 22)
        try:
            ligne = await asyncio.wait_for(processus.stdout.readline(), DELAI_DEMARRAGE)
            pret = json.loads(ligne or b"null")
            if not isinstance(pret, dict) or not pret.get("pret"):
                raise LanceurIndisponible("le lanceur n'a pas pu charger le moteur")
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                processus.kill()
            await processus.wait()
            raise
        self.coeurs = pret.get("coeurs")
        self._processus = processus
        self._lecteur = asyncio.create_task(self._lire(processus))

    async def demarrer(self):
        """Démarre le lanceur s'il ne tourne pas. `LanceurIndisponible` sinon."""
        async with self._verrou:
            if self.pid is None:
                try:
                    await self._demarrer()
                except (OSError, ValueError, asyncio.TimeoutError) as e:
                    raise LanceurIndisponible(str(e) or type(e).__name__) from e

    async def _envoyer(self, message):
        processus = self._processus
        if processus is None or processus.returncode is not None:
            raise LanceurIndisponible("lanceur arrêté")
        try:
            processus.stdin.write((json.dumps(message) + "\n").encode())
            await processus.stdin.drain()
        except (OSError, RuntimeError) as e:
            raise LanceurIndisponible(str(e)) from e

    async def _lire(self, processus):
        try:
            while ligne := await processus.stdout.readline():
                message = json.loads(ligne)
                numero = message.get("id")
                if numero in self._etats:
                    if not self._etats[numero].done():
                        self._etats[numero].set_result(message)
                    continue
                noeud = self._noeuds.get(numero)
                if noeud is None:
                    continue
                if "pid" in message:
                    noeud.pid = message["pid"]
                    noeud._lance.set_result(None)
                if "lignes" in message and noeud.lignes is not None:
                    noeud.lignes(message["lignes"])
                if "code" in message:
                    self._noeuds.pop(numero, None)
                    noeud._terminer(message["code"])
        finally:
            # lanceur arrêté (mémoire, machine éteinte, connexion coupée…) :
            # ses nœuds (pas ceux d'un lanceur qui l'a déjà remplacé) sont
            # perdus ; ici, on les arrête aussi (ailleurs, le lanceur l'a fait
            # en perdant sa connexion)
            for numero, noeud in list(self._noeuds.items()):
                if noeud.processus is not processus:
                    continue
                if self.locale and noeud.pid is not None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(noeud.pid, signal.SIGKILL)
                noeud.perdu = True
                noeud._terminer(-signal.SIGTERM)
                del self._noeuds[numero]
            for attente in self._etats.values():
                if not attente.done():
                    attente.set_exception(LanceurIndisponible("lanceur arrêté"))
            # tenu pour arrêté dès maintenant, sans attendre qu'asyncio ait vu
            # la fin du processus : le prochain nœud en démarre un autre
            if self._processus is processus:
                self._processus = None
            with contextlib.suppress(ProcessLookupError):
                processus.kill()

    async def lancer(self, argv, journal, env=None, lignes=None):
        """Lance `cli.py <argv>` dans une copie du lanceur : sortie ajoutée au
        fichier `journal` (sur la machine du lanceur), ou, sans journal,
        donnée ligne par ligne à `lignes(liste)` ; `env` est ajouté à son
        environnement. Retourne un `NoeudLance` dès qu'il tourne.
        `LanceurIndisponible` si ce n'est pas possible."""
        numero = next(self._numeros)
        noeud = NoeudLance(self, numero, lignes)
        demande = {"id": numero, "argv": [str(a) for a in argv],
                   "journal": None if journal is None else str(journal), "env": env or {}}
        for essai in (1, 2):  # un lanceur qui vient de s'arrêter est remplacé une fois
            await self.demarrer()
            noeud.processus = self._processus
            self._noeuds[numero] = noeud
            try:
                await self._envoyer(demande)
                break
            except LanceurIndisponible:
                self._noeuds.pop(numero, None)
                if essai == 2:
                    raise
                await self._oublier()
        try:
            await asyncio.wait_for(asyncio.shield(noeud._lance), DELAI_LANCEMENT)
        except asyncio.TimeoutError as e:
            raise LanceurIndisponible("le nœud n'a pas démarré") from e
        return noeud

    async def _oublier(self):
        """Le lanceur ne répond plus : arrêté, pour qu'un autre démarre."""
        processus, self._processus = self._processus, None
        if processus is not None and processus.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                processus.kill()

    async def etat(self):
        """{"coeurs", "charge"} de la machine du lanceur (démarré au besoin).
        `LanceurIndisponible` si elle ne répond pas."""
        await self.demarrer()
        numero = next(self._numeros)
        attente = asyncio.get_running_loop().create_future()
        self._etats[numero] = attente
        try:
            await self._envoyer({"id": numero, "etat": True})
            return await asyncio.wait_for(attente, DELAI_ETAT)
        except asyncio.TimeoutError as e:
            raise LanceurIndisponible("pas de réponse") from e
        finally:
            self._etats.pop(numero, None)

    async def arreter(self):
        """Arrête le lanceur (et les nœuds qu'il aurait encore en cours)."""
        processus, self._processus = self._processus, None
        if processus is None:
            return
        with contextlib.suppress(Exception):
            processus.stdin.close()
        try:
            await asyncio.wait_for(processus.wait(), 5)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                processus.kill()
            await processus.wait()
        if self._lecteur is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._lecteur, 5)
