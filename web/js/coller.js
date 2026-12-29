// Coller une image du presse-papiers : Ctrl+V, ou au doigt un appui long sur
// une zone de collage puis « Coller ». La page est servie en HTTP simple, où
// navigator.clipboard.read n'existe pas : seul l'événement « paste » donne
// les fichiers copiés (une capture d'écran, une image copiée d'une page ou
// d'un logiciel, un fichier copié dans le gestionnaire de fichiers).

import { el, notifier } from "./outils.js";
import { envoyerImage } from "./api.js";

export const estImage = (fichier) => /^image\//.test(fichier?.type || "");

const EXTENSIONS = { "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp",
                     "image/bmp": "bmp", "image/tiff": "tif", "image/avif": "avif" };

// Une image copiée (et non un fichier) s'appelle « image.png » : elle prend
// un nom daté (sans « / », que le serveur prendrait pour un dossier)
export function nommer(fichier, date = new Date()) {
  if (fichier.name && !/^(image|blob)(\.\w+)?$/i.test(fichier.name)) return fichier;
  const jour = date.toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });
  const heure = date.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  const ext = EXTENSIONS[fichier.type] || "png";
  return new File([fichier], `image collée le ${jour} à ${heure}.${ext}`, { type: fichier.type });
}

// Fichiers d'un événement « paste », les images copiées renommées
export function fichiersColles(e) {
  const donnees = e.clipboardData;
  if (!donnees) return [];
  let fichiers = [...(donnees.files || [])];
  if (!fichiers.length) {
    fichiers = [...(donnees.items || [])].filter((i) => i.kind === "file").map((i) => i.getAsFile()).filter(Boolean);
  }
  return fichiers.map((f) => nommer(f));
}

// Vrai si le collage vise un champ de saisie (qui garde son collage ordinaire)
export const versUnChamp = (e) => e.target instanceof Element
  && !!e.target.closest("input, textarea, select, [contenteditable]");

// Envoie l'image à la bibliothèque, avec la progression dans `afficher(texte)` ;
// sa fiche, ou null (erreur notifiée)
export async function envoyerImageCollee(fichier, afficher = () => {}) {
  try {
    afficher("envoi… 0 %");
    return await envoyerImage(fichier, (p) => afficher(`envoi… ${Math.round(p * 100)} %`));
  } catch (e) {
    notifier(e.message, true);
    return null;
  } finally {
    afficher(null);
  }
}

// Zone où coller une image : cliquée puis Ctrl+V, ou au doigt un appui long
// puis « Coller » (inputmode none : pas de clavier à l'écran). Rien ne s'y
// écrit ; `recevoir(fiche)` reçoit la fiche de l'image envoyée.
export function zoneCollage(recevoir, texte = "📋 Coller une image : clique ici puis Ctrl+V (au doigt : appui long, « Coller »)") {
  const zone = el("div", { class: "zone-collage", contenteditable: "true", inputmode: "none", spellcheck: "false",
                           role: "textbox", "aria-label": "zone où coller une image", dataset: { texte } });
  const afficher = (etat) => { zone.dataset.texte = etat || texte; };
  zone.addEventListener("beforeinput", (e) => e.preventDefault());
  zone.addEventListener("drop", (e) => e.preventDefault());
  zone.addEventListener("paste", async (e) => {
    e.preventDefault();
    e.stopPropagation();
    const image = fichiersColles(e).find(estImage);
    if (!image) {
      notifier("Le presse-papiers ne contient pas d'image", true);
      return;
    }
    const fiche = await envoyerImageCollee(image, afficher);
    if (fiche) recevoir(fiche);
  });
  return zone;
}
