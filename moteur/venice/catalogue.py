"""Catalogue Venice mis en forme pour les nœuds Venice (repris de l'atelier d'images).

Lit ``/models?type=image`` et ``?type=inpaint`` (appels metadata non facturés),
garde ce dont le formulaire a besoin (formats, résolutions, qualités, fond
transparent, limite de consigne) et sait **estimer le prix** d'un appel pour le
garde-budget DIEM. Caché ``CACHE_TTL_S`` ; en cas d'échec de Venice on ressert
la dernière version connue.

Trois familles de taille, exclusives côté API : ``pixel`` (largeur × hauteur),
``ratio`` (format seul), ``tier`` (format + résolution 1K/2K/4K).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field


log = logging.getLogger(__name__)

CACHE_TTL_S = 600.0

# Tailles proposées aux modèles ``pixel`` (multiples de 16, ≤ 1280).
TAILLES_PIXEL: tuple[str, ...] = (
    "1024x1024", "1280x768", "768x1280", "1024x768", "768x1024", "512x512",
)

# Tarifs de l'agrandissement (repli si le catalogue ne les donne pas).
PRIX_AGRANDIR_DEFAUT = {2: 0.02, 4: 0.08}
# Le détourage n'a pas de tarif publié dans le catalogue : coût constaté le 2026-12-07.
PRIX_DETOURER = 0.03

# Formats de sortie de la modification d'image
FORMATS_SORTIE: tuple[str, ...] = ("png", "jpeg", "webp")

# Modèle par défaut documenté par l'API quand le catalogue n'en marque aucun.
DEFAUT_API = {"inpaint": "firered-image-edit"}

# Clé de tarif de base selon le type de catalogue.
_CLE_PRIX = {"image": "generation", "inpaint": "inpaint"}


@dataclass(frozen=True)
class Modele:
    """Un modèle de génération ou d'édition, prêt pour le formulaire."""
    id: str
    nom: str
    description: str
    famille: str                      # pixel | ratio | tier
    ratios: tuple[str, ...]
    ratio_defaut: str | None
    resolutions: tuple[str, ...]
    resolution_defaut: str | None
    qualites: tuple[str, ...]
    qualite_defaut: str | None
    limite_consigne: int
    transparent: bool
    pas_defaut: int
    recommande: bool
    defaut: bool                      # modèle que Venice désigne comme défaut
    prix_base: float | None
    prix_resolutions: dict[str, float] = field(default_factory=dict)
    prix_qualites: dict[str, dict[str, float]] = field(default_factory=dict)
    # Édition à plusieurs images : nombre maximal d'images en entrée (base
    # comprise), images comprises dans le prix de base, prix de chaque suivante.
    max_images: int = 1
    images_incluses: int = 1
    prix_image_supp: float = 0.0
    # « private » : calculé chez Venice, rien n'est gardé ; « anonymized » :
    # transmis sans l'identité du compte à l'entreprise qui fait le modèle,
    # qui suit ses propres règles de conservation ; "" si Venice ne dit rien.
    confidentialite: str = ""

    def prix(self, *, resolution: str | None = None, qualite: str | None = None,
             images: int = 1) -> float:
        """Prix estimé d'UNE image rendue (USD = DIEM), ``images`` = nombre
        d'images fournies en entrée. 0 si le catalogue ne dit rien."""
        res = resolution or self.resolution_defaut
        q = qualite or self.qualite_defaut
        if res and q and q in self.prix_qualites.get(res, {}):
            base = self.prix_qualites[res][q]
        elif res and res in self.prix_resolutions:
            base = self.prix_resolutions[res]
        else:
            base = self.prix_base or 0.0
        return base + max(0, images - self.images_incluses) * self.prix_image_supp

    def en_json(self) -> dict:
        return {
            "id": self.id, "nom": self.nom, "description": self.description,
            "famille": self.famille,
            "ratios": list(self.ratios), "ratio_defaut": self.ratio_defaut,
            "resolutions": list(self.resolutions),
            "resolution_defaut": self.resolution_defaut,
            "qualites": list(self.qualites), "qualite_defaut": self.qualite_defaut,
            "limite_consigne": self.limite_consigne,
            "transparent": self.transparent, "recommande": self.recommande,
            "prix_base": self.prix_base,
            "prix_resolutions": self.prix_resolutions,
            "prix_qualites": self.prix_qualites,
            "max_images": self.max_images,
            "images_incluses": self.images_incluses,
            "prix_image_supp": self.prix_image_supp,
            "confidentialite": self.confidentialite,
        }


def _usd(noeud) -> float | None:
    if isinstance(noeud, dict) and isinstance(noeud.get("usd"), (int, float)):
        return float(noeud["usd"])
    return None


def analyser(brut: dict, genre: str) -> Modele:
    """``Modele`` depuis une entrée brute de ``/models`` (``genre`` = image | inpaint)."""
    spec = brut.get("model_spec") or {}
    cons = spec.get("constraints") or {}
    tarifs = spec.get("pricing") or {}
    pas = cons.get("steps") if isinstance(cons.get("steps"), dict) else {}
    resolutions = tuple(cons.get("resolutions") or ())
    ratios = tuple(cons.get("aspectRatios") or ())
    famille = "tier" if resolutions else ("ratio" if ratios else "pixel")
    prix_res = {
        r: p for r, n in (tarifs.get("resolutions") or {}).items()
        if (p := _usd(n)) is not None
    }
    prix_q: dict[str, dict[str, float]] = {}
    for r, par_q in (tarifs.get("quality") or {}).items():
        if isinstance(par_q, dict):
            prix_q[r] = {q: p for q, n in par_q.items() if (p := _usd(n)) is not None}
    # Doc Venice : sans ``maxInputImages``, 3 images (1 si ``combineImages`` est faux).
    max_images = 1
    if genre == "inpaint":
        max_images = int(cons.get("maxInputImages") or (3 if cons.get("combineImages") else 1))
    entrees = tarifs.get("inputImages") if isinstance(tarifs.get("inputImages"), dict) else {}
    return Modele(
        id=str(brut.get("id", "?")),
        nom=str(spec.get("name") or brut.get("id", "?")),
        description=str(spec.get("description") or ""),
        famille=famille,
        ratios=ratios,
        ratio_defaut=cons.get("defaultAspectRatio"),
        resolutions=resolutions,
        resolution_defaut=cons.get("defaultResolution"),
        qualites=tuple(cons.get("qualities") or ()),
        qualite_defaut=cons.get("defaultQuality"),
        limite_consigne=int(cons.get("promptCharacterLimit", 1500)),
        transparent=bool(cons.get("supportsTransparentBackground")),
        pas_defaut=int(pas.get("default", 0) or 0),
        recommande="venice_recommendations" in (spec.get("model_sets") or ()),
        defaut="default" in (spec.get("traits") or ()),
        prix_base=_usd(tarifs.get(_CLE_PRIX[genre])),
        prix_resolutions=prix_res,
        prix_qualites=prix_q,
        max_images=max(1, max_images),
        images_incluses=int(entrees.get("included", 1)) if entrees else 1,
        prix_image_supp=_usd(entrees.get("additional")) or 0.0,
        confidentialite=str(spec.get("privacy") or ""),
    )


class Catalogue:
    """Cache des modèles, styles et tarifs. Thread-safe (les routes tournent
    dans le pool de threads de FastAPI)."""

    def __init__(self, fabrique_client):
        self._client = fabrique_client        # () -> VeniceClient
        self._verrou = threading.Lock()
        self._modeles: dict[str, tuple[float, list[Modele]]] = {}
        self._styles: tuple[float, list[str]] | None = None
        self._agrandir: tuple[float, dict[int, float]] | None = None

    def modeles(self, genre: str) -> list[Modele]:
        """Modèles ``image`` ou ``inpaint`` hors ligne exclus, triés par nom."""
        with self._verrou:
            acquis = self._modeles.get(genre)
            if acquis and time.monotonic() - acquis[0] < CACHE_TTL_S:
                return acquis[1]
            try:
                donnees = self._client().list_models(kind=genre)
                bruts = donnees.get("data") or []
                liste = sorted(
                    (analyser(b, genre) for b in bruts
                     if not (b.get("model_spec") or {}).get("offline")),
                    key=lambda m: m.nom.lower(),
                )
            except Exception as exc:  # noqa: BLE001 — on ressert l'ancien catalogue
                log.warning("catalogue %s indisponible (%s)", genre, type(exc).__name__)
                if acquis:
                    return acquis[1]
                raise
            self._modeles[genre] = (time.monotonic(), liste)
            return liste

    def id_defaut(self, genre: str) -> str | None:
        """Modèle présélectionné : celui que Venice marque ``default``, sinon
        le défaut documenté de l'API pour l'édition, sinon le premier recommandé."""
        liste = self.modeles(genre)
        choix = (
            next((m for m in liste if m.defaut), None)
            or next((m for m in liste if m.id == DEFAUT_API.get(genre)), None)
            or next((m for m in liste if m.recommande), None)
            or (liste[0] if liste else None)
        )
        return choix.id if choix else None

    def modele(self, genre: str, ident: str) -> Modele | None:
        return next((m for m in self.modeles(genre) if m.id == ident), None)

    def styles(self) -> list[str]:
        """Presets de style ; liste vide si Venice ne répond pas (non bloquant)."""
        with self._verrou:
            if self._styles and time.monotonic() - self._styles[0] < CACHE_TTL_S:
                return self._styles[1]
            try:
                styles = sorted(self._client().list_styles())
            except Exception as exc:  # noqa: BLE001
                log.warning("styles indisponibles (%s)", type(exc).__name__)
                return self._styles[1] if self._styles else []
            self._styles = (time.monotonic(), styles)
            return styles

    def prix_agrandir(self) -> dict[int, float]:
        """Tarif de l'agrandissement par facteur (catalogue, sinon repli)."""
        with self._verrou:
            if self._agrandir and time.monotonic() - self._agrandir[0] < CACHE_TTL_S:
                return self._agrandir[1]
            prix = dict(PRIX_AGRANDIR_DEFAUT)
            try:
                bruts = self._client().list_models(kind="upscale").get("data") or []
                tarifs = ((bruts[0].get("model_spec") or {}).get("pricing") or {}).get("upscale") or {}
                for facteur in (2, 4):
                    p = _usd(tarifs.get(f"{facteur}x"))
                    if p is not None:
                        prix[facteur] = p
            except Exception as exc:  # noqa: BLE001
                log.warning("tarif agrandissement indisponible (%s)", type(exc).__name__)
            self._agrandir = (time.monotonic(), prix)
            return prix
