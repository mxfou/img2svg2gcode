"""
Lanceur des nœuds : un processus Python qui charge une fois pour toutes le
moteur (numpy, scipy, G'MIC, AutoTrace…), puis exécute chaque nœud dans une
copie de lui-même (fork), prête en quelques millisecondes au lieu d'environ
1,5 s pour démarrer un nouveau Python et tout recharger.

Chaque nœud garde son propre processus : sa mémoire est rendue à la fin, il
s'annule en tuant son groupe de processus, et sa sortie va dans le journal
de la toile, comme avec `cli.py noeud` lancé seul. Le lanceur ne calcule
jamais lui-même : chaque copie part d'un moteur chargé mais intact.

Protocole avec le serveur, une ligne JSON par message :
- serveur → lanceur (entrée standard) :
  {"id": n, "argv": [arguments de cli.py], "journal": chemin, "env": {…}}
  (`env` : variables d'environnement ajoutées pour ce nœud)
- lanceur → serveur (sortie standard) : {"pret": true} une fois le moteur
  chargé, puis {"id": n, "pid": pid} au lancement et {"id": n, "code": c}
  à la fin (code de sortie, ou -signal comme pour subprocess).
Quand le serveur ferme l'entrée standard, ou disparaît, le lanceur tue les
nœuds encore en cours et s'arrête.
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

# Délai pour charger le moteur, puis pour qu'un nœud demandé ait démarré
DELAI_DEMARRAGE = 120
DELAI_LANCEMENT = 30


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


def _enfant(demande, a_fermer):
    """Dans la copie : nouveau groupe de processus, sorties vers le journal,
    puis le nœud. Ne revient jamais."""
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
        journal = os.open(demande["journal"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        os.dup2(journal, 1)
        os.dup2(journal, 2)
        os.close(journal)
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
    _ecrire(sortie, {"pret": True})

    # fin d'une copie : SIGCHLD réveille la boucle par ce tube
    reveil_lecture, reveil_ecriture = os.pipe()
    os.set_blocking(reveil_lecture, False)
    os.set_blocking(reveil_ecriture, False)
    signal.set_wakeup_fd(reveil_ecriture)
    signal.signal(signal.SIGCHLD, lambda *_: None)

    selecteur = selectors.DefaultSelector()
    selecteur.register(entree, selectors.EVENT_READ, "demandes")
    selecteur.register(reveil_lecture, selectors.EVENT_READ, "fins")
    enfants = {}  # pid -> id de la demande
    tampon = b""
    try:
        while True:
            for cle, _ in selecteur.select():
                if cle.data == "demandes":
                    morceau = os.read(entree, 65536)
                    if not morceau:  # serveur parti
                        return
                    tampon += morceau
                    while b"\n" in tampon:
                        ligne, tampon = tampon.split(b"\n", 1)
                        if not ligne.strip():
                            continue
                        demande = json.loads(ligne)
                        pid = os.fork()
                        if pid == 0:
                            _enfant(demande, [entree, sortie, selecteur.fileno(), reveil_lecture, reveil_ecriture])
                        enfants[pid] = demande["id"]
                        _ecrire(sortie, {"id": demande["id"], "pid": pid})
                else:  # une ou plusieurs copies ont fini
                    with contextlib.suppress(BlockingIOError):
                        while os.read(reveil_lecture, 4096):
                            pass
                    while enfants:
                        pid, statut = os.waitpid(-1, os.WNOHANG)
                        if pid == 0:
                            break
                        if pid in enfants:
                            _ecrire(sortie, {"id": enfants.pop(pid), "code": os.waitstatus_to_exitcode(statut)})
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
    """Un nœud lancé par le lanceur : `pid` (aussi son groupe de processus)
    et `returncode`, comme un `asyncio.subprocess.Process`."""

    def __init__(self):
        self.pid = None
        self.returncode = None
        self._lance = asyncio.get_running_loop().create_future()
        # erreur de lancement lue même si plus personne n'attend
        self._lance.add_done_callback(lambda f: f.cancelled() or f.exception())
        self._fini = asyncio.Event()

    async def wait(self):
        await self._fini.wait()
        return self.returncode

    def _terminer(self, code):
        if self.returncode is None:
            self.returncode = code
        if not self._lance.done():
            self._lance.set_exception(LanceurIndisponible("lanceur arrêté avant le lancement du nœud"))
        self._fini.set()


class Lanceur:
    """Le lanceur vu du serveur : démarré à la première demande (le moteur
    se charge alors une fois), relancé s'il s'est arrêté."""

    def __init__(self, racine, environnement, python=sys.executable):
        self.racine = str(racine)
        self.environnement = environnement
        self.python = python
        self._processus = None
        self._lecteur = None
        self._noeuds = {}
        self._numeros = itertools.count(1)
        self._verrou = asyncio.Lock()

    @property
    def pid(self):
        """pid du lanceur en marche, ou None."""
        vivant = self._processus is not None and self._processus.returncode is None
        return self._processus.pid if vivant else None

    async def _demarrer(self):
        processus = await asyncio.create_subprocess_exec(
            self.python, "-c", "from moteur.lanceur import principal; principal()",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            cwd=self.racine, env=self.environnement)
        try:
            ligne = await asyncio.wait_for(processus.stdout.readline(), DELAI_DEMARRAGE)
            if json.loads(ligne or b"null") != {"pret": True}:
                raise LanceurIndisponible("le lanceur n'a pas pu charger le moteur")
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                processus.kill()
            await processus.wait()
            raise
        self._processus = processus
        self._lecteur = asyncio.create_task(self._lire(processus))

    async def _lire(self, processus):
        try:
            while ligne := await processus.stdout.readline():
                message = json.loads(ligne)
                noeud = self._noeuds.get(message.get("id"))
                if noeud is None:
                    continue
                if "pid" in message:
                    noeud.pid = message["pid"]
                    noeud._lance.set_result(None)
                if "code" in message:
                    self._noeuds.pop(message["id"], None)
                    noeud._terminer(message["code"])
        finally:
            # lanceur arrêté (systemd, mémoire…) : ses nœuds encore en cours
            # sont arrêtés aussi, et comptés comme interrompus
            for noeud in self._noeuds.values():
                if noeud.pid is not None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(noeud.pid, signal.SIGKILL)
                noeud._terminer(-signal.SIGTERM)
            self._noeuds.clear()
            with contextlib.suppress(ProcessLookupError):
                processus.kill()

    async def lancer(self, argv, journal, env=None):
        """Lance `cli.py <argv>` (sortie ajoutée au fichier `journal`, `env`
        ajouté à l'environnement) dans une copie du lanceur ; retourne un
        `NoeudLance` dès qu'il tourne. `LanceurIndisponible` si ce n'est pas
        possible."""
        async with self._verrou:
            if self.pid is None:
                try:
                    await self._demarrer()
                except (OSError, ValueError, asyncio.TimeoutError) as e:
                    raise LanceurIndisponible(str(e) or type(e).__name__) from e
            numero = next(self._numeros)
            noeud = NoeudLance()
            self._noeuds[numero] = noeud
            try:
                self._processus.stdin.write((json.dumps({"id": numero, "argv": [str(a) for a in argv],
                                                         "journal": str(journal), "env": env or {}}) + "\n").encode())
                await self._processus.stdin.drain()
            except (OSError, RuntimeError) as e:
                self._noeuds.pop(numero, None)
                raise LanceurIndisponible(str(e)) from e
        try:
            await asyncio.wait_for(asyncio.shield(noeud._lance), DELAI_LANCEMENT)
        except asyncio.TimeoutError as e:
            raise LanceurIndisponible("le nœud n'a pas démarré") from e
        return noeud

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
