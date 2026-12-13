#!/usr/bin/env python3
"""
Fabrique le module `gmic` (gmic-py 3.6.3.post1) compilé avec OpenMP, rangé
dans ce dossier et utilisé sur ARM à la place du module officiel (voir
`[tool.uv.sources]` dans pyproject.toml).

Le module officiel est compilé sans OpenMP : chaque filtre G'MIC n'y utilise
qu'un cœur. Avec OpenMP, « engrave » sur une seule image va 2 à 3 fois plus
vite sur un Raspberry Pi 5, et les fichiers produits sont identiques octet
pour octet (cas de référence des tests).

On part de la source officielle (sdist), vérifiée par son empreinte, avec
les options par défaut de gmic-py, sauf OpenMP. Elle ne contient pas la
bibliothèque standard de G'MIC (`gmic_stdlib_community.h`), et le site de
G'MIC ne garde pas les anciennes versions : on la reprend, octets
identiques, dans le module officiel de la même version.

Deux façons de le fabriquer :

- sur la machine (ARM, Raspberry Pi) : il faut uv, g++, cmake, ninja,
  pkg-config et les bibliothèques de développement (Debian : libpng-dev
  zlib1g-dev libjpeg-dev libtiff-dev libfftw3-dev libx11-dev). Le module
  utilise ces bibliothèques du système (et libgomp) : il ne sert que sur une
  machine qui les a.

      python3 roues/construire_gmic.py

- dans le conteneur « manylinux » des modules officiels (x86_64, avec
  podman), selon leur recette (tools/before_all.sh, cibuildwheel) : les
  bibliothèques, libgomp comprise, sont intégrées au module, qui marche sur
  toute distribution Linux x86_64 récente (glibc 2.34 ou plus).

      python3 roues/construire_gmic.py --manylinux
"""

import hashlib
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
import zlib
from pathlib import Path

VERSION = "3.6.3.post1"
PYPI = "https://files.pythonhosted.org/packages"
SOURCE = (f"{PYPI}/dd/27/52f880c349b609725ed8f7b46926b63c0f3195b1cb339ea6f0d659d5eb67/gmic-{VERSION}.tar.gz",
          "06b5b9d54291c90b6ae0fb5602abf024a3be9f22208f5d8704be5d89b319b2a1")
# Module officiel d'où l'on reprend la bibliothèque standard (la même dans
# tous les modules d'une version)
OFFICIEL = (f"{PYPI}/b4/f4/fe52d522a6fa4bee7c5c86d4fb47cc50ab908efd4b1f29d8990c4384abd5/"
            f"gmic-{VERSION}-cp312-abi3-manylinux_2_34_aarch64.whl",
            "1bc44e814ff6b9b643872d3dee2e6cb432557b32f1a99ca711b5973448d9fbf1")
DOSSIER = Path(__file__).resolve().parent
IMAGE_MANYLINUX = "quay.io/pypa/manylinux_2_34_x86_64"
# recette des modules officiels (tools/before_all.sh et [tool.cibuildwheel]
# de gmic-py), plus OpenMP
RECETTE_MANYLINUX = """set -e
dnf install -y -q libX11-devel libXext-devel libtiff-devel libpng-devel libjpeg-devel fftw-devel zlib-devel
cd /source
CIBUILDWHEEL=1 /opt/python/cp312-cp312/bin/python -m pip wheel . --no-deps -w /sortie/brut \
    --config-settings=cmake.define.ENABLE_OPENMP=ON
auditwheel repair -w /sortie/roues /sortie/brut/*.whl
"""


def telecharger(adresse, empreinte, destination):
    with urllib.request.urlopen(adresse, timeout=120) as reponse:
        donnees = reponse.read()
    if hashlib.sha256(donnees).hexdigest() != empreinte:
        sys.exit(f"empreinte inattendue pour {adresse}")
    destination.write_bytes(donnees)
    return destination


def bibliotheque_standard(module):
    """Bibliothèque standard rangée dans un module compilé, telle quelle :
    format `serialize` de CImg (« 1 uint8 little_endian », dimensions, taille,
    puis un flux zlib)."""
    trouvees = []
    for m in re.finditer(rb"1 uint8 little_endian\n1 (\d+) 1 1 #(\d+)\n", module):
        fin = m.end() + int(m.group(2))
        try:
            texte = zlib.decompress(module[m.end():fin])
        except zlib.error:
            continue
        if texte.startswith(b"#@gmic"):
            trouvees.append(module[m.start():fin])
    if len(trouvees) != 1:
        sys.exit(f"bibliothèque standard introuvable ({len(trouvees)} candidates)")
    return trouvees[0]


def module_de_la_roue(roue):
    with zipfile.ZipFile(roue) as z:
        (nom,) = [n for n in z.namelist() if re.fullmatch(r"gmic/__init__\..*\.so", n)]
        return z.read(nom)


def entete(bibliotheque):
    lignes = [f"// Bibliothèque standard de G'MIC reprise du module gmic {VERSION} officiel (octets identiques)",
              "#ifndef gmic_stdlib_community_h", "#define gmic_stdlib_community_h",
              f"const unsigned int size_data_gmic = {len(bibliotheque)};", "const unsigned char data_gmic[] = {"]
    lignes += [",".join(map(str, bibliotheque[i:i + 32])) + "," for i in range(0, len(bibliotheque), 32)]
    return "\n".join(lignes + ["};", "#endif", ""])


def main():
    manylinux = "--manylinux" in sys.argv[1:]
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    with tempfile.TemporaryDirectory() as temporaire:
        temporaire = Path(temporaire)
        print("téléchargement de la source et du module officiel…", flush=True)
        source = telecharger(*SOURCE, temporaire / "source.tar.gz")
        officiel = telecharger(*OFFICIEL, temporaire / "officiel.whl")
        with tarfile.open(source) as archive:
            if hasattr(tarfile, "data_filter"):
                archive.extractall(temporaire, filter="data")
            else:  # Python sans filtre d'extraction : chemins vérifiés ici
                for membre in archive.getmembers():
                    chemin = (temporaire / membre.name).resolve()
                    if not (membre.isfile() or membre.isdir()) or not chemin.is_relative_to(temporaire.resolve()):
                        sys.exit(f"élément inattendu dans la source : {membre.name}")
                archive.extractall(temporaire)
        dossier_source = temporaire / f"gmic-{VERSION}"
        bibliotheque = bibliotheque_standard(module_de_la_roue(officiel))
        (dossier_source / "lib" / "gmic" / "src" / "gmic_stdlib_community.h").write_text(entete(bibliotheque))

        print("compilation (plusieurs minutes)…", flush=True)
        if manylinux:
            subprocess.run(["podman", "run", "--rm", "-v", f"{dossier_source}:/source:Z",
                            "-v", f"{temporaire}:/sortie:Z", IMAGE_MANYLINUX, "bash", "-c", RECETTE_MANYLINUX],
                           check=True)
        else:
            subprocess.run([uv, "build", "--wheel", "--python", "3.12", "--out-dir", str(temporaire / "roues"),
                            "-C", "cmake.define.ENABLE_OPENMP=ON", str(dossier_source)], check=True, cwd=temporaire)
        (roue,) = (temporaire / "roues").glob("gmic-*.whl")
        module = module_de_la_roue(roue)
        if bibliotheque_standard(module) != bibliotheque:
            sys.exit("la bibliothèque standard du module compilé diffère de l'officielle")
        with zipfile.ZipFile(roue) as z:
            if b"libgomp" not in module and not any("libgomp" in n for n in z.namelist()):
                sys.exit("le module compilé n'utilise pas OpenMP")
        architecture = "x86_64" if manylinux else platform.machine()
        for ancienne in DOSSIER.glob(f"gmic-*_{architecture}.whl"):
            ancienne.unlink()
        destination = DOSSIER / roue.name
        shutil.copy2(roue, destination)
    print(f"écrit : {destination}\nsha256 : {hashlib.sha256(destination.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
