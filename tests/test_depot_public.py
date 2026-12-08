"""Le dépôt est public : aucune adresse du tailnet ni clé d'API dans les
fichiers suivis par git (le fichier de clé Venice reste dans ~/.config)."""

import ipaddress
import re
import subprocess
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
TAILNET = ipaddress.ip_network("100.64.0.0/10")
# Adresses de la plage écrites exprès : le réseau lui-même (filtre d'accès)
# et une adresse fictive des tests
PERMISES = {"100.64.0.0", "100.101.102.103"}
MOTIF_IPV4 = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")
# Clés Venice (« VENICE_INFERENCE_KEY_… »), écrites en morceaux pour que ce
# fichier ne se signale pas lui-même
MOTIF_CLE = re.compile("VENICE_" + "INFERENCE_KEY_" + r"[A-Za-z0-9_-]{8,}")


def _fichiers_suivis():
    sortie = subprocess.run(["git", "ls-files", "-z"], cwd=RACINE, capture_output=True, check=True).stdout
    for nom in sortie.decode().split("\0"):
        chemin = RACINE / nom
        if nom and chemin.is_file() and chemin.stat().st_size < 20_000_000:
            try:
                yield nom, chemin.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue  # fichier binaire (images d'exemple)


def test_ni_adresse_du_tailnet_ni_cle_dans_le_depot():
    problemes = []
    for nom, texte in _fichiers_suivis():
        for adresse in MOTIF_IPV4.findall(texte):
            try:
                dans_le_tailnet = ipaddress.ip_address(adresse) in TAILNET
            except ValueError:
                continue
            if dans_le_tailnet and adresse not in PERMISES:
                problemes.append(f"{nom} : adresse du tailnet {adresse}")
        if MOTIF_CLE.search(texte):
            problemes.append(f"{nom} : clé Venice")
    assert not problemes, "\n".join(problemes)
