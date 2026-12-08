// Fenêtres par-dessus la page : choix d'un type de nœud, choix d'une image
// de la bibliothèque, visionneuse d'un résultat.

import { el, notifier } from "./outils.js";
import { api, envoyerImage, urlVignette } from "./api.js";
import { tousLesTypes } from "./catalogue.js";

const ORDRE_CATEGORIES = ["Entrées", "Séparation", "Calques", "Tracé", "Venice", "G'MIC"];

const normaliser = (texte) => texte.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");

function fenetre(classe, titre, ...contenu) {
  const fond = el("div", { class: "fenetre-fond" });
  const boite = el("div", { class: `fenetre ${classe}`, role: "dialog", "aria-modal": "true", "aria-label": titre },
    el("div", { class: "fenetre-entete" }, el("h2", {}, titre),
      el("button", { class: "fermer", "aria-label": "fermer", onclick: () => fond.fermer(null) }, "✕")),
    ...contenu);
  fond.append(boite);
  return fond;
}

function ouvrir(fond, auFermer = () => {}) {
  return new Promise((resoudre) => {
    const touche = (e) => { if (e.key === "Escape") fond.fermer(null); };
    fond.fermer = (valeur) => {
      fond.remove();
      document.removeEventListener("keydown", touche);
      auFermer();
      resoudre(valeur);
    };
    fond.addEventListener("pointerdown", (e) => { if (e.target === fond) fond.fermer(null); });
    // Le clic qui suit le toucher qui a ouvert la fenêtre (double-toucher)
    // tomberait sur elle : on l'ignore pendant un court instant.
    const ouverture = Date.now();
    fond.addEventListener("click", (e) => {
      if (Date.now() - ouverture < 400) { e.stopPropagation(); e.preventDefault(); }
    }, true);
    document.addEventListener("keydown", touche);
    document.body.append(fond);
  });
}

// --- choix d'un type de nœud ---------------------------------------------------
export function choisirType({ connexion = null } = {}) {
  let types = tousLesTypes();
  if (connexion) {
    types = types.filter((t) => (connexion.cote === "sortie" ? t.entrees : t.sorties).some((p) => p.type === connexion.type));
  }
  const rang = (categorie) => {
    const i = ORDRE_CATEGORIES.findIndex((c) => categorie === c);
    if (i >= 0) return i;
    // filtres G'MIC, puis ceux de la communauté, puis le reste
    return ORDRE_CATEGORIES.length + (categorie.startsWith("G'MIC ·") ? 0 : categorie.startsWith("G'MIC") ? 1 : 2);
  };
  const categories = [...new Set(types.map((t) => t.categorie))]
    .sort((a, b) => rang(a) - rang(b) || a.localeCompare(b, "fr"));
  const index = types.map((t) => ({ type: t, texte: normaliser(`${t.titre} ${t.id} ${t.categorie} ${t.description}`) }));
  const recherche = el("input", { type: "search", placeholder: "chercher un nœud (gravure, flou, contour…)",
                                  "aria-label": "chercher un nœud", autocomplete: "off" });
  const liste = el("div", { class: "liste-types" });
  const fond = fenetre("ajout", connexion ? "Ajouter un nœud branché" : "Ajouter un nœud", recherche, liste);
  const article = (t) => el("button", { class: "type", onclick: () => fond.fermer(t.id) },
    el("strong", {}, t.titre), t.payant ? el("span", { class: "badge payant" }, "payant") : null,
    el("span", { class: "discret" }, t.description || t.id));
  const dessiner = () => {
    const mots = normaliser(recherche.value).split(/\s+/).filter(Boolean);
    if (mots.length) {
      const trouves = index.filter((i) => mots.every((m) => i.texte.includes(m))).map((i) => i.type);
      liste.replaceChildren(trouves.length ? el("div", { class: "groupe-types" }, trouves.slice(0, 120).map(article))
                                           : el("p", { class: "vide" }, "aucun nœud ne correspond"));
      return;
    }
    liste.replaceChildren(...categories.map((categorie) => {
      const membres = types.filter((t) => t.categorie === categorie);
      const propre = !/^G'MIC.* · /.test(categorie);  // les familles de filtres restent fermées
      return el("details", { class: "groupe-types", open: propre || null },
        el("summary", {}, `${categorie} `, el("span", { class: "discret" }, `(${membres.length})`)),
        membres.map(article));
    }));
  };
  recherche.addEventListener("input", dessiner);
  recherche.addEventListener("keydown", (e) => {
    if (e.key === "Enter") liste.querySelector("button.type")?.click();
  });
  dessiner();
  const promesse = ouvrir(fond);
  if (matchMedia("(pointer: fine)").matches) recherche.focus();
  return promesse;
}

// --- bibliothèque ----------------------------------------------------------------
export function boutonEnvoi(apresEnvoi, libelle = "Envoyer une image") {
  const champ = el("input", { type: "file", accept: "image/*", hidden: true });
  const bouton = el("button", { onclick: () => champ.click() }, libelle);
  champ.addEventListener("change", async () => {
    const fichier = champ.files[0];
    champ.value = "";
    if (fichier) await envoyerEtSignaler(fichier, bouton, apresEnvoi);
  });
  return el("span", {}, bouton, champ);
}

export async function envoyerEtSignaler(fichier, bouton, apresEnvoi) {
  const libelle = bouton?.textContent;
  try {
    const fiche = await envoyerImage(fichier, (p) => { if (bouton) bouton.textContent = `envoi… ${Math.round(p * 100)} %`; });
    apresEnvoi(fiche);
  } catch (e) {
    notifier(e.message, true);
  } finally {
    if (bouton) bouton.textContent = libelle;
  }
}

export async function grilleBibliotheque({ choisir = null, supprimer = false } = {}) {
  const { images } = await api("/api/bibliotheque?n=200");
  if (!images.length) return el("p", { class: "vide" }, "La bibliothèque est vide : envoie une image.");
  return el("div", { class: "grille-images" }, images.map((fiche) => el("figure", {},
    el(choisir ? "button" : "div", { class: "vignette-image", onclick: choisir ? () => choisir(fiche) : null,
                                     title: fiche.nom || fiche.id },
      el("img", { src: urlVignette(fiche.id), alt: fiche.nom || "", loading: "lazy" })),
    el("figcaption", {}, el("span", { class: "nom" }, fiche.nom || fiche.id),
      el("span", { class: "discret" }, `${fiche.largeur}×${fiche.hauteur}`),
      supprimer ? el("button", { class: "petit danger", onclick: () => supprimer(fiche) }, "Supprimer") : null))));
}

export function choisirImage() {
  const contenu = el("div", { class: "contenu-bibliotheque" }, el("p", { class: "discret" }, "chargement…"));
  let fond;
  const dessiner = async () => {
    contenu.replaceChildren(await grilleBibliotheque({ choisir: (fiche) => fond.fermer(fiche.id) }));
  };
  fond = fenetre("bibliotheque", "Choisir une image",
    el("div", { class: "barre-fenetre" }, boutonEnvoi((fiche) => fond.fermer(fiche.id))), contenu);
  dessiner().catch((e) => notifier(e.message, true));
  return ouvrir(fond);
}

// --- visionneuse ------------------------------------------------------------------
export function ouvrirVisionneuse({ titre, source, telechargement }) {
  const fond = fenetre("visionneuse", titre,
    el("div", { class: "visionneuse-image" }, el("img", { src: source, alt: titre })),
    telechargement ? el("a", { class: "bouton-lien", href: telechargement }, "Télécharger") : null);
  return ouvrir(fond);
}
