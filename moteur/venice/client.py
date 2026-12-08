"""Client Venice réduit aux besoins de la toile : images, catalogue, quota
(repris de l'atelier d'images).

Authentification ``Authorization: Bearer <clé>``. La clé n'est jamais
journalisée ni recopiée dans une erreur. Elle vient de ``VENICE_API_KEY``,
du fichier désigné par ``VENICE_API_KEY_FILE``, ou à défaut du fichier
``~/.config/img2svg2gcode/venice.env`` (la clé seule, ou une ligne
``VENICE_API_KEY=…``). Référence de l'API :
``https://api.venice.ai/api/v1/swagger.yaml``.
"""
from __future__ import annotations

import base64
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://api.venice.ai/api/v1"
ENV_CLE, ENV_FICHIER_CLE = "VENICE_API_KEY", "VENICE_API_KEY_FILE"
FICHIER_CLE_DEFAUT = "~/.config/img2svg2gcode/venice.env"
# (connexion, réponse) en secondes : une édition 4K peut dépasser la minute.
DELAIS = (10, 300)


class VeniceError(Exception):
    """Base des erreurs de ce module."""


class CleManquante(VeniceError):
    """Aucune clé d'API Venice trouvée dans l'environnement."""


@dataclass
class VeniceRateLimited(VeniceError):
    retry_after: float

    def __str__(self) -> str:
        return f"débit limité (réessayer dans {self.retry_after} s)"


@dataclass
class VeniceRejected(VeniceError):
    status: int
    body: str = ""

    def __str__(self) -> str:
        return f"HTTP {self.status}: {self.body[:200]}" if self.body else f"HTTP {self.status}"


@dataclass(frozen=True)
class VeniceRateLimits:
    """Quota du compte : ``diem`` = allocation du jour RESTANTE (1 DIEM = 1 $/jour),
    ``usd`` = crédit payant (ne se remet pas à zéro)."""
    usd: float
    diem: float
    access_permitted: bool
    next_epoch: str | None = None


def _controle(resp: requests.Response) -> None:
    if 200 <= resp.status_code < 300:
        return
    if resp.status_code == 429:
        try:
            attente = float(resp.headers.get("Retry-After", "0"))
        except ValueError:
            attente = 0.0
        raise VeniceRateLimited(retry_after=attente)
    try:
        corps = (resp.text or "")[:500]
    except Exception:  # noqa: BLE001 — corps illisible : on garde le statut
        corps = ""
    raise VeniceRejected(status=resp.status_code, body=corps)


class VeniceClient:
    def __init__(self, api_key: str, *, base_url: str = BASE_URL,
                 session: requests.Session | None = None):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._session = session or requests.Session()

    # --- interne ------------------------------------------------------------

    def _entetes(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"}

    def _get(self, chemin: str, **kw: Any) -> requests.Response:
        resp = self._session.get(self._base_url + chemin, headers=self._entetes(), timeout=DELAIS, **kw)
        _controle(resp)
        return resp

    def _post(self, chemin: str, **kw: Any) -> requests.Response:
        resp = self._session.post(self._base_url + chemin, headers=self._entetes(), timeout=DELAIS, **kw)
        _controle(resp)
        return resp

    # --- images -------------------------------------------------------------

    def generate_images(
        self, *, prompt: str, model: str, height: int = 1024, width: int = 1024,
        steps: int = 20, cfg_scale: float = 7.5, style: str | None = None,
        negative_prompt: str = "", safe_mode: bool = False, hide_watermark: bool = True,
        aspect_ratio: str | None = None, resolution: str | None = None,
        variants: int = 1, seed: int | None = None, image_format: str | None = None,
        quality: str | None = None, transparent_background: bool = False,
    ) -> list[bytes]:
        """Génère 1 à 4 images (``POST /image/generate``), rendues en octets.

        Trois familles de taille, exclusives : modèles « pixel »
        (``width``/``height``), « ratio » (``aspect_ratio``), « palier »
        (``aspect_ratio`` + ``resolution`` 1K/2K/4K). Dès qu'``aspect_ratio``
        est donné, largeur et hauteur ne sont pas envoyées. Les options
        facultatives ne partent que si elles sont renseignées ;
        ``transparent_background`` exige un format png/webp."""
        corps: dict[str, Any] = {
            "prompt": prompt, "model": model, "steps": steps, "cfg_scale": cfg_scale,
            "negative_prompt": negative_prompt, "return_binary": False,
            "hide_watermark": hide_watermark, "embed_exif_metadata": False,
            "safe_mode": safe_mode,
        }
        if aspect_ratio is not None:
            corps["aspect_ratio"] = aspect_ratio
            if resolution is not None:
                corps["resolution"] = resolution
        else:
            corps["height"], corps["width"] = height, width
        if style is not None:
            corps["style_preset"] = style
        if variants > 1:
            corps["variants"] = variants
        if seed is not None:
            corps["seed"] = seed
        if image_format is not None:
            corps["format"] = image_format
        if quality is not None:
            corps["quality"] = quality
        if transparent_background:
            corps["transparent_background"] = True
        return [base64.b64decode(i) for i in self._post("/image/generate", json=corps).json()["images"]]

    @staticmethod
    def _options_edition(corps: dict, aspect_ratio, resolution, output_format, transparent) -> dict:
        if aspect_ratio is not None:
            corps["aspect_ratio"] = aspect_ratio
            if resolution is not None:
                corps["resolution"] = resolution
        if output_format is not None:
            corps["output_format"] = output_format
        if transparent:
            corps["transparent_background"] = True
        return corps

    def edit_image(
        self, *, prompt: str, image_url: str, model: str = "firered-image-edit",
        safe_mode: bool = True, aspect_ratio: str | None = None,
        resolution: str | None = None, output_format: str | None = None,
        transparent_background: bool = False,
    ) -> bytes:
        """Modifie une image par consigne (``POST /image/edit``, pas de masque).
        ``image_url`` = URL ou image encodée en base64."""
        corps = self._options_edition(
            {"prompt": prompt, "image": image_url, "model": model, "safe_mode": safe_mode},
            aspect_ratio, resolution, output_format, transparent_background)
        return self._post("/image/edit", json=corps).content

    def multi_edit_image(
        self, *, prompt: str, images: list[str], model: str = "firered-image-edit",
        safe_mode: bool = True, aspect_ratio: str | None = None,
        resolution: str | None = None, output_format: str | None = None,
        transparent_background: bool = False,
    ) -> bytes:
        """Modifie avec **plusieurs images** (``POST /image/multi-edit``) : la
        première est la base, les autres des références. Maximum par modèle :
        ``constraints.maxInputImages`` (3 si absent). Requête < 32 Mio.
        ⚠️ Ici le champ du modèle s'appelle ``modelId`` (pas ``model``)."""
        if not images:
            raise ValueError("multi_edit_image: au moins une image")
        corps = self._options_edition(
            {"prompt": prompt, "images": list(images), "modelId": model, "safe_mode": safe_mode},
            aspect_ratio, resolution, output_format, transparent_background)
        return self._post("/image/multi-edit", json=corps).content

    def remove_background_bytes(self, image: bytes) -> bytes:
        """Détoure une image (``POST /image/background-remove``) → PNG transparent."""
        return self._post("/image/background-remove",
                          files={"image": ("image.png", image, "application/octet-stream")}).content

    def upscale_image(self, image: bytes, *, scale: int = 2, creativity: float | None = None) -> bytes:
        """Agrandit une image (``POST /image/upscale``, envoi multipart).
        ``creativity`` 0–0,02 (défaut de l'API 0,01), envoyé seulement si donné."""
        champs = {"scale": str(scale)}
        if creativity is not None:
            champs["creativity"] = str(creativity)
        return self._post("/image/upscale", files={"image": ("image.png", image, "image/png")},
                          data=champs).content

    # --- catalogue et quota (appels non facturés) ---------------------------

    def list_models(self, *, kind: str = "image") -> dict:
        """JSON de ``/models?type=<kind>`` (``image``, ``inpaint``, ``upscale``…)."""
        return self._get("/models", params={"type": kind}).json()

    def list_styles(self) -> list[str]:
        corps = self._get("/image/styles").json() or {}
        return [s for s in (corps.get("data") or corps.get("styles") or []) if isinstance(s, str)]

    def get_rate_limits(self) -> VeniceRateLimits:
        donnees = (self._get("/api_keys/rate_limits").json() or {}).get("data", {})
        soldes = donnees.get("balances") or {}
        return VeniceRateLimits(
            usd=float(soldes.get("USD", 0.0)), diem=float(soldes.get("DIEM", 0.0)),
            access_permitted=bool(donnees.get("accessPermitted", False)),
            next_epoch=donnees.get("nextEpochBegins"),
        )


_verrou = threading.Lock()
_client: VeniceClient | None = None


def _lire_cle(fichier: Path) -> str:
    """Clé d'un fichier : la clé seule, ou une ligne ``VENICE_API_KEY=…``."""
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#"):
            continue
        if ligne.startswith(f"{ENV_CLE}="):
            ligne = ligne[len(ENV_CLE) + 1:].strip().strip("'\"")
        return ligne
    return ""


def client_depuis_env() -> VeniceClient:
    """Client partagé, construit à la première demande depuis ``VENICE_API_KEY``,
    le fichier ``VENICE_API_KEY_FILE`` ou le fichier par défaut.
    ``CleManquante`` sinon."""
    global _client
    with _verrou:
        if _client is None:
            cle = os.environ.get(ENV_CLE, "").strip()
            fichier = os.environ.get(ENV_FICHIER_CLE, "").strip()
            if not cle:
                chemin = Path(fichier or FICHIER_CLE_DEFAUT).expanduser()
                if fichier or chemin.is_file():
                    try:
                        cle = _lire_cle(chemin)
                    except (OSError, UnicodeDecodeError):
                        raise CleManquante("Fichier de clé Venice illisible.") from None
            if not cle:
                raise CleManquante(
                    f"Clé d'API Venice absente : définis {ENV_CLE}, {ENV_FICHIER_CLE} "
                    f"ou dépose-la dans {FICHIER_CLE_DEFAUT}.")
            _client = VeniceClient(cle)
        return _client
