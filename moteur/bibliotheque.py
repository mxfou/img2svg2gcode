"""Bibliothèque d'images commune à toutes les toiles.

Reprise de la galerie de l'atelier d'images. Une image = trois fichiers :

- `img/<id>.<ext>` : l'image telle qu'envoyée ou produite (png, jpg ou webp ;
  les autres formats lisibles par Pillow sont convertis en PNG) ;
- `vignette/<id>.webp` : un aperçu de 480 px au plus ;
- `meta/<id>.json` : sa fiche (nom, taille, empreinte sha256 du fichier…).

`id` = `AAAAMMJJ-HHMMSS-xxxxxx` (UTC + aléa) : trier les identifiants donne
l'ordre chronologique, sans base de données.
"""

import hashlib
import io
import json
import re
import secrets
import time
from pathlib import Path

from PIL import Image

RE_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
COTE_VIGNETTE = 480
PIXELS_MAX_ORIGINAL = 100_000_000  # au-delà, Pillow refuse (bombe de décompression)
TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def deviner_ext(donnees):
    """Format d'après les octets de tête (`png` / `jpg` / `webp`), sinon None."""
    if donnees[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if donnees[:3] == b"\xff\xd8\xff":
        return "jpg"
    if donnees[:4] == b"RIFF" and donnees[8:12] == b"WEBP":
        return "webp"
    return None


class Bibliotheque:
    def __init__(self, racine):
        self.racine = Path(racine).resolve()
        for sous in ("img", "vignette", "meta"):
            (self.racine / sous).mkdir(parents=True, exist_ok=True)

    # --- écriture ----------------------------------------------------------
    def ajouter(self, donnees, meta=None):
        """Enregistre une image et sa fiche ; retourne la fiche. `ValueError`
        si ce n'est pas une image lisible ou si elle est trop grande."""
        meta = dict(meta or {})
        try:
            with Image.open(io.BytesIO(donnees)) as img:
                largeur, hauteur = img.size
                if largeur * hauteur > PIXELS_MAX_ORIGINAL:
                    raise ValueError(f"image trop grande ({largeur}×{hauteur} px, "
                                     f"maximum {PIXELS_MAX_ORIGINAL // 1_000_000} Mpx)")
                ext = deviner_ext(donnees)
                if ext is None:  # AVIF, TIFF, BMP… : converti en PNG
                    img.load()
                    tampon = io.BytesIO()
                    (img if img.mode in ("RGB", "RGBA", "L", "LA") else img.convert("RGBA")).save(tampon, "PNG")
                    donnees, ext = tampon.getvalue(), "png"
        except ValueError:
            raise
        except Exception:
            raise ValueError("fichier illisible : ce n'est pas une image reconnue") from None
        ident = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(3)
        (self.racine / "img" / f"{ident}.{ext}").write_bytes(donnees)
        self._vignette(ident, donnees)
        fiche = {**meta, "id": ident, "cree": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "ext": ext, "octets": len(donnees), "largeur": largeur, "hauteur": hauteur,
                 "empreinte": hashlib.sha256(donnees).hexdigest()}
        (self.racine / "meta" / f"{ident}.json").write_text(
            json.dumps(fiche, ensure_ascii=False, indent=1), encoding="utf-8")
        return fiche

    def ajouter_fichier(self, chemin, meta=None):
        chemin = Path(chemin)
        return self.ajouter(chemin.read_bytes(), {"nom": chemin.name, **(meta or {})})

    def _vignette(self, ident, donnees):
        try:
            with Image.open(io.BytesIO(donnees)) as img:
                img.thumbnail((COTE_VIGNETTE, COTE_VIGNETTE))
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                img.save(self.racine / "vignette" / f"{ident}.webp", "WEBP", quality=80)
        except Exception:  # vignette au mieux : l'image d'origine la remplace
            pass

    def supprimer(self, ident):
        fiche = self.fiche(ident)
        if fiche is None:
            return False
        for chemin in (self.racine / "img" / f"{ident}.{fiche['ext']}",
                       self.racine / "vignette" / f"{ident}.webp",
                       self.racine / "meta" / f"{ident}.json"):
            chemin.unlink(missing_ok=True)
        return True

    # --- lecture -----------------------------------------------------------
    def fiche(self, ident):
        if not isinstance(ident, str) or not RE_ID.match(ident):
            return None
        try:
            return json.loads((self.racine / "meta" / f"{ident}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def chemin_image(self, ident):
        """(chemin, type MIME) de l'image, ou None."""
        fiche = self.fiche(ident)
        if fiche is None or fiche.get("ext") not in TYPES:
            return None
        chemin = self.racine / "img" / f"{ident}.{fiche['ext']}"
        return (chemin, TYPES[fiche["ext"]]) if chemin.is_file() else None

    def chemin_vignette(self, ident):
        """Vignette si elle existe, sinon l'image d'origine."""
        if not isinstance(ident, str) or not RE_ID.match(ident):
            return None
        chemin = self.racine / "vignette" / f"{ident}.webp"
        if chemin.is_file():
            return chemin, "image/webp"
        return self.chemin_image(ident)

    def lister(self, avant=None, n=60):
        """Les `n` fiches les plus récentes (strictement avant `avant`), et le
        curseur de la page suivante (None à la fin)."""
        idents = sorted((p.stem for p in (self.racine / "meta").glob("*.json") if RE_ID.match(p.stem)),
                        reverse=True)
        if avant:
            idents = [i for i in idents if i < avant]
        page = idents[:n]
        fiches = [f for i in page if (f := self.fiche(i)) is not None]
        return fiches, (page[-1] if len(idents) > n else None)
