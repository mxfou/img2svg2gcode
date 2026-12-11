"""Accès à Venice pour les nœuds payants : client, catalogue des modèles et
garde-fous de dépense.

Avant chaque appel payant, `Venice.payer` vérifie, dans l'ordre :

1. le plafond du jour : la somme des coûts estimés des appels du jour
   (relevé local `depenses.jsonl` du dossier des données) ne dépasse pas
   `IMG2SVG2GCODE_PLAFOND_JOUR` dollars (2 par défaut ; négatif : pas de
   plafond) ;
2. le quota Venice du jour : il doit rester au moins
   `IMG2SVG2GCODE_RESERVE_DIEM` DIEM (0,5 par défaut ; négatif : pas de
   contrôle) après l'appel. Si le quota est illisible, on laisse passer :
   l'appel échouera de lui-même si Venice est indisponible.

Le plafond de chaque calcul est celui que la page a fait confirmer (voir
`moteur.execution`). Les appels payants passent un par un (verrou) : deux
calculs simultanés ne peuvent pas dépasser ensemble le plafond du jour.
"""

import json
import logging
import os
import threading
import time
from pathlib import Path

from moteur.venice.catalogue import Catalogue
from moteur.venice.client import CleManquante, VeniceError, VeniceRateLimited, client_depuis_env

log = logging.getLogger(__name__)

ENV_PLAFOND_JOUR = "IMG2SVG2GCODE_PLAFOND_JOUR"
ENV_RESERVE_DIEM = "IMG2SVG2GCODE_RESERVE_DIEM"


def _reel_env(nom, defaut):
    try:
        return float(os.environ.get(nom, str(defaut)).replace(",", "."))
    except ValueError:
        return defaut


class Depenses:
    """Relevé local des appels payants : une ligne JSON par appel."""

    def __init__(self, fichier, plafond_jour):
        self.fichier = Path(fichier)
        self.plafond_jour = plafond_jour
        self._verrou = threading.Lock()

    def du_jour(self, jour=None):
        """Total (dollars) des appels du jour (date locale AAAA-MM-JJ)."""
        jour = jour or time.strftime("%Y-%m-%d")
        total = 0.0
        try:
            lignes = self.fichier.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0.0
        for ligne in lignes:
            try:
                depense = json.loads(ligne)
            except ValueError:
                continue
            if str(depense.get("date", "")).startswith(jour):
                total += float(depense.get("cout") or 0)
        return total

    def verifier(self, cout):
        if self.plafond_jour < 0:
            return
        deja = self.du_jour()
        if deja + cout > self.plafond_jour + 1e-9:
            raise ValueError(
                f"plafond du jour atteint : {deja:.2f} $ déjà dépensés aujourd'hui, cet appel coûte "
                f"{cout:.2f} $, plafond {self.plafond_jour:g} $ ({ENV_PLAFOND_JOUR})")

    def noter(self, cout, details):
        ligne = json.dumps({"date": time.strftime("%Y-%m-%dT%H:%M:%S"), "cout": round(cout, 4), **details},
                           ensure_ascii=False)
        with self._verrou, open(self.fichier, "a", encoding="utf-8") as f:
            f.write(ligne + "\n")


class Venice:
    """Ce que partagent les nœuds Venice d'un serveur (ou d'un test)."""

    def __init__(self, dossier_donnees, fabrique_client=None, plafond_jour=None, reserve_diem=None):
        self.fabrique = fabrique_client or client_depuis_env
        self.catalogue = Catalogue(self.fabrique)
        self.depenses = Depenses(Path(dossier_donnees) / "depenses.jsonl",
                                 _reel_env(ENV_PLAFOND_JOUR, 2.0) if plafond_jour is None else plafond_jour)
        self.reserve_diem = _reel_env(ENV_RESERVE_DIEM, 0.5) if reserve_diem is None else reserve_diem
        self._verrou = threading.Lock()

    def disponible(self):
        """Vrai si une clé d'API est configurée (sans appel réseau)."""
        try:
            self.fabrique()
            return True
        except CleManquante:
            return False

    def soldes(self):
        """Soldes du compte chez Venice (`VeniceRateLimits` : DIEM restants
        aujourd'hui, crédit en dollars, prochain renouvellement des DIEM),
        ou None si illisibles. Appel réseau gratuit."""
        try:
            return self.fabrique().get_rate_limits()
        except Exception as exc:  # noqa: BLE001 — affichage seulement
            log.warning("quota Venice illisible (%s)", type(exc).__name__)
            return None

    def quota(self):
        """DIEM restants aujourd'hui chez Venice, ou None si illisible."""
        soldes = self.soldes()
        return None if soldes is None else soldes.diem

    def _verifier_quota(self, cout):
        if self.reserve_diem < 0:
            return
        diem = self.quota()
        if diem is not None and diem - cout < self.reserve_diem:
            raise ValueError(f"quota Venice du jour presque épuisé : il reste {diem:.2f} DIEM, cet appel "
                             f"coûte {cout:.2f}, réserve de {self.reserve_diem:g} ({ENV_RESERVE_DIEM})")

    def payer(self, cout, appel, details):
        """Vérifie plafond du jour et quota, exécute `appel(client)` et note
        la dépense ; les erreurs de Venice deviennent des `ValueError` au
        message lisible (sans la clé)."""
        with self._verrou:
            self.depenses.verifier(cout)
            self._verifier_quota(cout)
            try:
                resultat = appel(self.fabrique())
            except VeniceRateLimited as exc:
                raise ValueError(f"Venice limite le débit, réessaie dans {exc.retry_after:.0f} s") from None
            except VeniceError as exc:
                raise ValueError(f"Venice a refusé la demande ({exc})") from None
            self.depenses.noter(cout, details)
            return resultat
