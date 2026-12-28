"""Nœuds d'entrée : une image de la bibliothèque."""

from PIL import Image as Pil, ImageOps

from moteur.execution import versions
from moteur.registre import Port, Reglage, TypeNoeud, enregistrer

PIXELS_MAX = 25_000_000  # au-delà, des heures de calcul sur le Pi


class Image(TypeNoeud):
    id = "image"
    titre = "Image"
    categorie = "Entrées"
    description = ("Une image de la bibliothèque, redressée selon son orientation (EXIF), "
                   "posée sur du blanc si elle est transparente, et réduite si elle est grande : "
                   "les nœuds suivants travaillent pixel par pixel.")
    sorties = (Port("image", "images", "image"),)
    reglages = (
        Reglage("image", "image", "image", ""),
        Reglage("cote_max", "réduire à (px, côté le plus long ; 0 : taille d'origine)", "entier", 2000,
                0, 10000, 100),
    )

    def empreinte_extra(self, reglages, env):
        if not reglages["image"]:
            raise ValueError("aucune image choisie")
        fiche = env.bibliotheque.fiche(reglages["image"])
        if fiche is None:
            raise ValueError("image introuvable dans la bibliothèque")
        return {"image": fiche["empreinte"], **versions("pillow")}

    def fichiers_donnees(self, reglages, env):
        fiche = env.bibliotheque.fiche(reglages["image"]) if reglages.get("image") else None
        if not fiche:
            return []
        racine = env.bibliotheque.racine
        return [racine / "meta" / f"{fiche['id']}.json", racine / "img" / f"{fiche['id']}.{fiche['ext']}"]

    def executer(self, ctx):
        chemin, _ = ctx.env.bibliotheque.chemin_image(ctx.reglages["image"])
        with Pil.open(chemin) as img:
            img.load()
            img = ImageOps.exif_transpose(img)  # photos de téléphone
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                img = img.convert("RGBA")
                img = Pil.alpha_composite(Pil.new("RGBA", img.size, (255, 255, 255, 255)), img)
            img = img.convert("RGB")
        cote_max = ctx.reglages["cote_max"]
        if cote_max and max(img.size) > cote_max:
            rapport = cote_max / max(img.size)
            taille = (max(1, round(img.width * rapport)), max(1, round(img.height * rapport)))
            ctx.journal(f"réduction : {img.width}×{img.height} → {taille[0]}×{taille[1]} px")
            img = img.resize(taille, Pil.LANCZOS)
        if img.width * img.height > PIXELS_MAX:
            raise ValueError(f"image trop grande ({img.width}×{img.height} px, maximum "
                             f"{PIXELS_MAX // 1_000_000} Mpx) : choisir une réduction")
        img.save(ctx.chemin("image.png"))
        ctx.ajouter("image", "image.png", "image",
                    {"largeur_source_px": img.width, "hauteur_source_px": img.height})


enregistrer(Image())
