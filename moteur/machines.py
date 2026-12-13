"""
Machines de calcul : celle du serveur et d'autres, jointes par ssh, qui
prêtent leurs cœurs aux calculs.

Leur liste est dans `~/.config/img2svg2gcode/machines.toml` (hors du dépôt :
noms des machines du réseau), ou le fichier désigné par
`IMG2SVG2GCODE_MACHINES` :

    [[machine]]
    nom = "serveur"
    locale = true                   # le serveur lui-même

    [[machine]]
    nom = "pc"
    ssh = "pc-du-salon"             # hôte ssh (clé sans mot de passe)
    poste = "~/img2svg2gcode-calcul"
    vitesse = 2                     # les nœuds vont d'abord aux machines rapides

Sans ce fichier, le serveur calcule seul, avec tous ses cœurs
(`IMG2SVG2GCODE_COEURS` en limite le nombre). Réglages d'une machine :
`coeurs` (cœurs donnés aux calculs ; par défaut tous moins `reserve`),
`reserve` (cœurs laissés libres pour qui utilise la machine, 1 par défaut),
`vitesse` (1 par défaut), `options_ssh` (options ajoutées à ssh, par
exemple une clé dédiée : ["-i", "~/.ssh/cle", "-o", "IdentitiesOnly=yes"]).
Les cœurs déjà occupés par autre chose (charge de la machine) ne sont pas
pris, sauf avec `charge = false`.

Le poste de calcul d'une machine distante contient `code/` (copie du code du
serveur, même version, avec son environnement Python installé par uv) et
`donnees/` (entrées et résultats des nœuds qu'elle calcule, gardés une
semaine pour les nœuds suivants). Le serveur y copie son code (rsync) et lance `uv sync`
quand la version change, puis y démarre un lanceur (moteur/lanceur.py) par
ssh : nœuds, journal et annulations passent par cette connexion, et les
fichiers par rsync. Sans `ssh`, le poste est sur la machine du serveur
(essais) ; `code` désigne un code déjà installé, utilisé tel quel.
"""

import asyncio
import contextlib
import hashlib
import os
import shlex
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

from moteur.lanceur import Lanceur, LanceurIndisponible

ENV_MACHINES = "IMG2SVG2GCODE_MACHINES"
FICHIER = Path("~/.config/img2svg2gcode/machines.toml")
OPTIONS_SSH = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
DELAI_COMMANDE = 900  # uv sync d'un poste neuf : téléchargements compris
INTERVALLE = 30       # secondes entre deux relevés des machines
JOURS_GARDES = 7      # entrées et résultats gardés sur un poste pour les calculs suivants


class ErreurMachine(Exception):
    """Machine injoignable, ou commande qui y a échoué."""


# sans git (code déployé par copie d'un commit) : ce que git ignore ici
IGNORES = {".venv", ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}


def _fichiers_du_code(racine):
    """Fichiers du code : suivis par git (et nouveaux non ignorés), ou à
    défaut de git tous ceux du dossier, hors IGNORES."""
    try:
        sortie = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                cwd=racine, capture_output=True, check=True).stdout
        return {f for f in sortie.decode().split("\0") if f}
    except (OSError, subprocess.CalledProcessError):
        fichiers = set()
        for dossier, sous, noms in os.walk(racine):
            sous[:] = [d for d in sous if d not in IGNORES and not d.endswith(".egg-info")]
            fichiers |= {os.path.relpath(os.path.join(dossier, n), racine) for n in noms if not n.endswith(".pyc")}
        return fichiers


def version_du_code(racine):
    """(empreinte, fichiers) du code à copier sur les postes, d'après le
    contenu de ses fichiers."""
    racine = Path(racine)
    fichiers = sorted(f for f in _fichiers_du_code(racine) if (racine / f).is_file())
    empreinte = hashlib.sha256()
    for f in fichiers:
        empreinte.update(f.encode() + b"\0" + (racine / f).read_bytes() + b"\0")
    return empreinte.hexdigest()[:16], fichiers


def _chemin_shell(chemin):
    """Chemin pour le shell de la machine : `~/` y désigne son dossier personnel."""
    if chemin == "~":
        return '"$HOME"'
    if chemin.startswith("~/"):
        return '"$HOME"/' + shlex.quote(chemin[2:])
    return shlex.quote(chemin)


class Machine:
    def __init__(self, nom, ssh=None, poste=None, locale=False, coeurs=None, reserve=1, vitesse=1.0, code=None,
                 charge=True, options_ssh=()):
        self.nom, self.ssh, self.poste, self.locale = nom, ssh, poste, bool(locale)
        # chemins de cette machine-ci (clé, hôtes connus) : `~` développé ici
        self.options_ssh = [os.path.expanduser(o) if o.startswith("~") else o for o in options_ssh]
        self.coeurs, self.reserve, self.vitesse, self.code = coeurs, reserve, float(vitesse), code
        self.charge = bool(charge)  # tenir compte de ce que la machine fait d'autre
        if not self.locale and not self.poste:
            raise ValueError(f"machine {nom} : `poste` manquant")
        self.lanceur = None      # lanceur de la machine (celui du serveur pour la machine locale)
        self.dossier = None      # poste, en chemin absolu sur la machine
        self.version = None      # version du code installée sur le poste
        self.pret = self.locale  # poste installé et lanceur démarré
        self.relevee = True      # cœurs libres relevés sur la machine (sinon : plafond fixe)
        self.plafond = 0         # cœurs utilisables pour les calculs, au dernier relevé
        self.occupes = 0         # cœurs donnés à nos nœuds en cours
        self.erreur = None

    def libres(self):
        return max(0, self.plafond - self.occupes) if self.pret else 0

    # --- commandes sur la machine -----------------------------------------------
    def commande(self, script):
        """argv qui exécute le script shell sur la machine."""
        return ["ssh", *OPTIONS_SSH, *self.options_ssh, self.ssh, script] if self.ssh else ["sh", "-c", script]

    async def executer(self, script, entree=None, delai=DELAI_COMMANDE):
        """Sortie standard du script exécuté sur la machine ; `ErreurMachine`
        s'il échoue."""
        processus = await asyncio.create_subprocess_exec(
            *self.commande(script), stdin=asyncio.subprocess.PIPE if entree is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            sortie, erreurs = await asyncio.wait_for(processus.communicate(entree), delai)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                processus.kill()
            await processus.wait()
            raise ErreurMachine(f"{self.nom} : délai dépassé") from None
        if processus.returncode != 0:
            raise ErreurMachine(f"{self.nom} : {erreurs.decode(errors='replace').strip()[-300:] or 'échec'}")
        return sortie.decode(errors="replace")

    def _distant(self, chemin):
        return f"{self.ssh}:{chemin}" if self.ssh else chemin

    async def _rsync(self, *arguments, entree=None):
        ssh = " ".join(shlex.quote(o) for o in ["ssh", *OPTIONS_SSH, *self.options_ssh])
        commande = ["rsync", "-a", *(["-e", ssh] if self.ssh else []), *arguments]
        processus = await asyncio.create_subprocess_exec(
            *commande, stdin=asyncio.subprocess.PIPE if entree is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, erreurs = await processus.communicate(entree)
        if processus.returncode != 0:
            raise ErreurMachine(f"{self.nom} : rsync : {erreurs.decode(errors='replace').strip()[-300:]}")

    async def envoyer(self, racine, fichiers):
        """Copie sur le poste les fichiers et dossiers `fichiers` (relatifs à
        `racine`, le dossier des données du serveur) ; ce qui y est déjà à
        jour n'est pas recopié."""
        if fichiers:
            liste = "".join(f"{f}\n" for f in fichiers).encode()
            await self._rsync("-r", "--files-from=-", f"{racine}/", self._distant(f"{self.dossier}/donnees/"),
                              entree=liste)

    async def rapatrier(self, relatif, destination):
        """Copie le dossier `relatif` des données du poste dans `destination`."""
        await self._rsync(self._distant(f"{self.dossier}/donnees/{relatif}/"), f"{destination}/")

    # --- poste de calcul ----------------------------------------------------------
    async def preparer(self, racine, version, fichiers, environnement):
        """Installe ou met à jour le poste (code de la version `version`,
        environnement Python), puis démarre son lanceur."""
        # (les toiles calculées ici il y a plus de JOURS_GARDES jours sont effacées)
        script = (f"mkdir -p {_chemin_shell(self.poste)}/code {_chemin_shell(self.poste)}/donnees/toiles && "
                  f"cd {_chemin_shell(self.poste)} && pwd && (cat code/.version 2>/dev/null || true) && "
                  f"find donnees/toiles -mindepth 1 -maxdepth 1 -type d -mtime +{JOURS_GARDES} "
                  "-exec rm -rf {} +")
        lignes = (await self.executer(script)).splitlines() + ["", ""]
        self.dossier, installee = lignes[0].strip(), lignes[1].strip()
        code = f"{self.dossier}/code"
        if self.code is None and installee != version:
            liste = "".join(f"{f}\n" for f in fichiers).encode()
            await self._rsync("--files-from=-", f"{racine}/", self._distant(f"{code}/"), entree=liste)
            await self.executer(f"cd {shlex.quote(code)} && PATH=\"$HOME/.local/bin:$PATH\" "
                                f"uv sync --frozen --no-dev --quiet && echo {version} > .version")
        if self.lanceur is not None and self.version != version:
            await self.lanceur.arreter()  # code changé : le lanceur doit le recharger
            self.lanceur = None
        if self.lanceur is None:
            dossier_code = self.code or code
            python = sys.executable if self.code else ".venv/bin/python"
            self.lanceur = Lanceur(racine, environnement, commande=self.commande(
                f"cd {shlex.quote(dossier_code)} && PYTHONUNBUFFERED=1 exec {shlex.quote(python)} "
                "-c 'from moteur.lanceur import principal; principal()'"))
        await self.lanceur.demarrer()
        self.version, self.pret, self.erreur = version, True, None

    async def mesurer(self):
        """Relève les cœurs et la charge de la machine : `plafond`."""
        etat = await self.lanceur.etat()
        machine = etat["coeurs"] or 1
        plafond = self.coeurs if self.coeurs else machine - self.reserve
        # ce que la machine fait d'autre que nos nœuds (moyenne sur une minute)
        autre = max(0.0, etat["charge"] - self.occupes) if self.charge else 0.0
        self.plafond = max(0, min(plafond, machine - self.reserve - round(autre)))

    def perdue(self, erreur):
        """Machine injoignable : plus de nœuds jusqu'au prochain relevé réussi."""
        self.pret, self.erreur, self.plafond = self.locale, str(erreur), (self.plafond if self.locale else 0)

    async def fermer(self):
        if self.lanceur is not None and not self.locale:
            await self.lanceur.arreter()


class Machines:
    """Les machines de calcul du serveur, et leur surveillance."""

    def __init__(self, liste, racine_code, environnement):
        self.liste = liste
        self.racine_code = racine_code
        self.environnement = environnement
        self.changement = asyncio.Event()
        self._version = None

    @classmethod
    def seule(cls, racine_code, environnement, lanceur_local, coeurs_local):
        """Le serveur seul, avec `coeurs_local` cœurs (sans réserve ni relevé
        de charge)."""
        machine = Machine("locale", locale=True, coeurs=coeurs_local, reserve=0)
        machine.lanceur, machine.plafond, machine.relevee = lanceur_local, coeurs_local, False
        return cls([machine], racine_code, environnement)

    @classmethod
    def depuis_config(cls, racine_code, environnement, lanceur_local, coeurs_local):
        """Machines du fichier de configuration, ou à défaut le serveur seul.
        `ValueError` si le fichier est invalide."""
        fichier = Path(os.environ.get(ENV_MACHINES) or FICHIER).expanduser()
        if not fichier.is_file():
            return cls.seule(racine_code, environnement, lanceur_local, coeurs_local)
        config = tomllib.loads(fichier.read_text(encoding="utf-8"))
        liste = []
        for options in config.get("machine", []):
            try:
                machine = Machine(**options)
            except TypeError as e:
                raise ValueError(f"{fichier} : {e}") from None
            if machine.locale:
                machine.lanceur = lanceur_local
                machine.plafond = (machine.coeurs or os.cpu_count() or 1) - (0 if machine.coeurs else machine.reserve)
            liste.append(machine)
        if len({m.nom for m in liste}) != len(liste):
            raise ValueError(f"{fichier} : deux machines du même nom")
        return cls(liste, racine_code, environnement)

    def plafond(self):
        """Plus grand nombre de cœurs qu'un nœud peut recevoir."""
        return max([m.plafond for m in self.liste if m.pret] or [1])

    def disponibles(self):
        return [m for m in self.liste if m.libres() > 0]

    def par_nom(self, nom):
        return next(m for m in self.liste if m.nom == nom)

    async def relever(self):
        """Prépare les postes qui ne sont pas prêts, et relève les cœurs libres."""
        if self._version is None and any(not m.locale for m in self.liste):
            self._version = await asyncio.to_thread(version_du_code, self.racine_code)
        for machine in self.liste:
            if not machine.relevee:
                continue
            try:
                if not machine.pret:
                    await machine.preparer(self.racine_code, *self._version, self.environnement)
                if machine.lanceur is not None:
                    await machine.mesurer()
            except (ErreurMachine, LanceurIndisponible, OSError, ValueError, KeyError) as e:
                machine.perdue(e)
        self.changement.set()

    async def surveiller(self):
        """Tâche de fond : relevé des machines toutes les INTERVALLE secondes."""
        while True:
            try:
                await self.relever()
            except Exception as e:  # noqa: BLE001 — la surveillance ne doit jamais s'arrêter
                print(f"⚠️  relevé des machines : {e!r}", file=sys.stderr)
            await asyncio.sleep(INTERVALLE)

    async def attendre(self, delai=INTERVALLE):
        """Attend un relevé (machine revenue, cœurs libérés…)."""
        self.changement.clear()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.changement.wait(), delai)

    async def fermer(self):
        for machine in self.liste:
            with contextlib.suppress(Exception):
                await machine.fermer()


def machine_preferee(ou, parents):
    """Machine qui a calculé le plus de parents d'un nœud (ses entrées y
    sont déjà), ou None."""
    compte = Counter(ou[p] for p in parents if p in ou)
    return compte.most_common(1)[0][0] if compte else None
