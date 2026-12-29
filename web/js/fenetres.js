// Fenêtres par-dessus la page : choix d'un type de nœud, d'un modèle de
// branche, d'une image de la bibliothèque, visionneuse d'un résultat, nom
// d'un modèle.

import { el, notifier, dialogue, pastille } from "./outils.js";
import { api, envoyerFichier, envoyerFichiers, urlVignette, urlApercuObjet } from "./api.js";
import { tousLesTypes, modeles } from "./catalogue.js";
import { estImage, fichiersColles, versUnChamp, envoyerImageCollee, zoneCollage } from "./coller.js";

const ORDRE_CATEGORIES = ["Entrées", "Séparation", "Calques", "Tracé", "3D", "Venice", "G'MIC"];
const FICHIERS_3D = ".stl,.obj,.glb,.gltf,.zip,.mtl,.bin,image/*";

const normaliser = (texte) => texte.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");

export function fenetre(classe, titre, ...contenu) {
  const fond = el("div", { class: "fenetre-fond" });
  const boite = el("div", { class: `fenetre ${classe}`, role: "dialog", "aria-modal": "true", "aria-label": titre },
    el("div", { class: "fenetre-entete" }, el("h2", {}, titre),
      el("button", { class: "fermer", "aria-label": "fermer", onclick: () => fond.fermer(null) }, "✕")),
    ...contenu);
  fond.append(boite);
  return fond;
}

export function ouvrir(fond, auFermer = () => {}) {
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

// --- choix d'un modèle de branche ----------------------------------------------
// Dessins des modèles intégrés : encre sur papier blanc, lisibles dans les deux thèmes
const DESSINS = {
  cmjn: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <g class="melange"><circle cx="39" cy="25" r="15" fill="#00aeef"/><circle cx="57" cy="25" r="15" fill="#ec008c"/>
    <circle cx="48" cy="40" r="15" fill="#fff200"/></g></svg>`,
  couleurs: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <path d="M1 7a6 6 0 0 1 6-6h82a6 6 0 0 1 6 6v39H1z" fill="#7cc0ea"/><circle cx="70" cy="18" r="9" fill="#f5a623"/>
    <path d="M1 40c14-13 30-17 46-8s32 3 48-6v24H1z" fill="#3f9a5a"/>
    <path d="M1 44c20-6 46-6 94 0v13a6 6 0 0 1-6 6H7a6 6 0 0 1-6-6z" fill="#b5523b"/></svg>`,
  traits3d: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <g fill="none" stroke="#2a2a2a" stroke-width="1.6" stroke-linejoin="round">
    <path d="M30 22l18-9 18 9v22l-18 9-18-9z"/><path d="M30 22l18 9 18-9M48 31v22"/></g>
    <path d="M30 22l18-9 18 9" fill="none" stroke="#9e9e9e" stroke-width="1" stroke-dasharray="2 2" transform="translate(0 22)"/></svg>`,
  couleurs3d: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <path d="M30 22l18-9 18 9-18 9z" fill="#f5a623"/><path d="M30 22l18 9v22l-18-9z" fill="#3f9a5a"/>
    <path d="M48 31l18-9v22l-18 9z" fill="#7cc0ea"/>
    <g fill="none" stroke="#2a2a2a" stroke-width="1.6" stroke-linejoin="round">
    <path d="M30 22l18-9 18 9v22l-18 9-18-9z"/><path d="M30 22l18 9 18-9M48 31v22"/></g></svg>`,
  relief: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <g fill="#fff" stroke="#2a2a2a" stroke-width="1.3">
    <path d="M10 22h24c4 0 6-8 9-8s5 8 9 8h34"/><path d="M10 30h20c5 0 7-12 12-12s7 12 12 12h32"/>
    <path d="M10 38h18c6 0 8-16 14-16s8 16 14 16h30"/><path d="M10 46h22c4 0 6-9 10-9s6 9 10 9h34"/></g></svg>`,
  perso: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <g fill="none" stroke="#9a9a94" stroke-width="2"><rect x="8" y="22" width="20" height="18" rx="3"/>
    <rect x="38" y="22" width="20" height="18" rx="3"/><rect x="68" y="22" width="20" height="18" rx="3"/>
    <path d="M28 31h10M58 31h10"/></g></svg>`,
};

function dessinModele(nom) {
  const modele = document.createElement("template");
  modele.innerHTML = DESSINS[nom] || DESSINS.perso;
  return modele.content;
}

// Modèle d'une nouvelle branche : "cmjn", "couleurs"… ou "perso:<id>" ; null
// si annulé. `point` : le nœud sur lequel elle sera branchée (sinon le nœud de
// départ) ; `types` : les types de données qu'il produit (seuls les modèles qui
// en reçoivent un, ou rien, sont proposés).
export function choisirModele({ point = null, types = null } = {}) {
  const convient = (m) => !m.entree || !types || types.has(m.entree);
  const mesModeles = el("div", { class: "liste-modeles" }, el("p", { class: "discret" }, "chargement…"));
  let fond;
  const carte = (valeur, dessin, titre, description, actions = null) => el("div", { class: "carte-modele" },
    el("button", { class: "choisir-modele", onclick: () => fond.fermer(valeur) }, dessinModele(dessin),
      el("span", { class: "texte-mode" }, el("strong", {}, titre), el("span", { class: "discret" }, description))),
    actions);
  const dessinerPerso = async () => {
    const tous = await api("/api/modeles");
    const liste = tous.filter(convient);
    mesModeles.replaceChildren(...(liste.length ? liste.map((m) => carte(`perso:${m.id}`, "perso", m.titre,
      `${m.noeuds} nœud${m.noeuds > 1 ? "s" : ""}`, el("span", { class: "actions-modele" },
        el("button", { class: "petit", onclick: () => renommer(m) }, "Renommer"),
        el("button", { class: "petit danger", onclick: () => supprimer(m) }, "Supprimer"))))
      : [el("p", { class: "discret" }, (tous.length ? "Aucun ne se branche sur ce nœud. " : "Aucun pour l'instant. ")
                                      + "Pour en créer un : sélectionne des nœuds d'une toile "
                                      + "(ou un cadre), puis « Enregistrer comme modèle… ».")]));
  };
  const renommer = async (m) => {
    const titre = await demanderNomModele("Renommer le modèle", "", m.titre, "Renommer");
    if (!titre || titre === m.titre) return;
    try { await api(`/api/modeles/${m.id}`, { methode: "PUT", corps: { titre } }); await dessinerPerso(); }
    catch (e) { notifier(e.message, true); }
  };
  const supprimer = async (m) => {
    const ok = await dialogue("Supprimer le modèle ?", `« ${m.titre} » ne sera plus proposé. Les branches déjà ajoutées restent.`,
      [{ libelle: "Annuler", valeur: false }, { libelle: "Supprimer", valeur: true, danger: true }]);
    if (!ok) return;
    try { await api(`/api/modeles/${m.id}`, { methode: "DELETE" }); await dessinerPerso(); }
    catch (e) { notifier(e.message, true); }
  };
  fond = fenetre("modeles", "Ajouter une branche",
    el("p", { class: "discret" }, point ? `Elle sera branchée sur le nœud « ${point} » (sélectionné).`
                                        : "Elle sera branchée sur le nœud de départ de la toile."),
    el("h3", {}, "Modèles"),
    modeles().some(convient)
      ? el("div", { class: "liste-modeles" }, modeles().filter(convient).map((m) => carte(m.nom, m.nom, m.titre, m.description)))
      : el("p", { class: "discret" }, "Aucun modèle intégré ne se branche sur ce nœud."),
    el("h3", {}, "Mes modèles"), mesModeles);
  dessinerPerso().catch((e) => mesModeles.replaceChildren(el("p", { class: "erreur" }, e.message)));
  return ouvrir(fond);
}

// --- bibliothèque ----------------------------------------------------------------
export function boutonEnvoi(apresEnvoi, libelle = "Envoyer une image", accept = "image/*", plusieurs = false) {
  const champ = el("input", { type: "file", accept, hidden: true, multiple: plusieurs });
  const bouton = el("button", { onclick: () => champ.click() }, libelle);
  champ.addEventListener("change", async () => {
    const fichiers = [...champ.files];
    champ.value = "";
    if (fichiers.length) await envoyerEtSignaler(plusieurs ? fichiers : fichiers[0], bouton, apresEnvoi);
  });
  return el("span", {}, bouton, champ);
}

// Textures qui manquent encore à un objet 3D (nommées par son .mtl ou son glTF)
export function signalerTexturesManquantes(fiche) {
  const manquants = fiche?.textures?.manquants || [];
  if (manquants.length) {
    notifier(`Textures manquantes : ${manquants.join(", ")}. Ajoute-les dans le nœud Objet 3D (« Ajouter la texture… »).`);
  }
}

// Envoie un fichier, ou plusieurs (un objet 3D et ses textures)
export async function envoyerEtSignaler(fichiers, bouton, apresEnvoi) {
  const libelle = bouton?.textContent;
  try {
    const progression = (p) => { if (bouton) bouton.textContent = `envoi… ${Math.round(p * 100)} %`; };
    const fiche = Array.isArray(fichiers) ? await envoyerFichiers(fichiers, progression)
      : await envoyerFichier(fichiers, progression);
    if (fiche.genre === "objet3d") signalerTexturesManquantes(fiche);
    apresEnvoi(fiche);
  } catch (e) {
    notifier(e.message, true);
  } finally {
    if (bouton) bouton.textContent = libelle;
  }
}

export async function grilleBibliotheque({ choisir = null, supprimer = false, sauf = new Set(),
                                          vide = "La bibliothèque est vide : envoie une image." } = {}) {
  const images = (await api("/api/bibliotheque?n=200")).images.filter((f) => !sauf.has(f.id));
  if (!images.length) return el("p", { class: "vide" }, vide);
  return el("div", { class: "grille-images" }, images.map((fiche) => el("figure", {},
    el(choisir ? "button" : "div", { class: "vignette-image", onclick: choisir ? () => choisir(fiche) : null,
                                     title: fiche.nom || fiche.id },
      el("img", { src: urlVignette(fiche.id), alt: fiche.nom || "", loading: "lazy" })),
    el("figcaption", {}, el("span", { class: "nom" }, fiche.nom || fiche.id),
      el("span", { class: "discret" }, `${fiche.largeur}×${fiche.hauteur}`),
      supprimer ? el("button", { class: "petit danger", onclick: () => supprimer(fiche) }, "Supprimer") : null))));
}

// Objets 3D : leur aperçu au trait, leur nom, leur nombre de triangles
export async function grilleObjets3d({ choisir = null, supprimer = false, sauf = new Set(),
                                      vide = "Aucun objet 3D : envoie un fichier STL, OBJ ou GLB." } = {}) {
  const objets = (await api("/api/objets3d")).objets.filter((f) => !sauf.has(f.id));
  if (!objets.length) return el("p", { class: "vide" }, vide);
  return el("div", { class: "grille-images" }, objets.map((fiche) => el("figure", {},
    el(choisir ? "button" : "div", { class: "vignette-image", onclick: choisir ? () => choisir(fiche) : null,
                                     title: fiche.nom || fiche.id },
      el("img", { src: urlApercuObjet(fiche.id), alt: fiche.nom || "", loading: "lazy" })),
    el("figcaption", {}, el("span", { class: "nom" }, fiche.nom || fiche.id),
      el("span", { class: "discret" }, `${fiche.triangles.toLocaleString("fr-FR")} triangles`
        + (fiche.textures?.utilisees?.length ? " · texturé" : "")),
      supprimer ? el("button", { class: "petit danger", onclick: () => supprimer(fiche) }, "Supprimer") : null))));
}

export function choisirObjet3d() {
  const contenu = el("div", { class: "contenu-bibliotheque" }, el("p", { class: "discret" }, "chargement…"));
  let fond;
  const dessiner = async () => {
    contenu.replaceChildren(await grilleObjets3d({ choisir: (fiche) => fond.fermer(fiche.id) }));
  };
  fond = fenetre("bibliotheque", "Choisir un objet 3D",
    el("div", { class: "barre-fenetre" }, boutonEnvoi((fiche) => fond.fermer(fiche.id),
      "Envoyer un fichier 3D (STL, OBJ et ses textures, GLB, .zip)", FICHIERS_3D, true)), contenu);
  dessiner().catch((e) => notifier(e.message, true));
  return ouvrir(fond);
}

export function choisirImage() {
  const contenu = el("div", { class: "contenu-bibliotheque" }, el("p", { class: "discret" }, "chargement…"));
  let fond;
  const dessiner = async () => {
    contenu.replaceChildren(await grilleBibliotheque({ choisir: (fiche) => fond.fermer(fiche.id) }));
  };
  // Ctrl+V dans la fenêtre : l'image collée rejoint la bibliothèque et est choisie
  const coller = async (e) => {
    if (versUnChamp(e)) return;
    const image = fichiersColles(e).find(estImage);
    if (!image) return;
    e.preventDefault();
    const fiche = await envoyerImageCollee(image, (etat) => { if (etat) notifier(`Image collée : ${etat}`); });
    if (fiche) fond.fermer(fiche.id);
  };
  fond = fenetre("bibliotheque", "Choisir une image",
    el("div", { class: "barre-fenetre" }, boutonEnvoi((fiche) => fond.fermer(fiche.id)),
      zoneCollage((fiche) => fond.fermer(fiche.id), "📋 ou coller une image : Ctrl+V (au doigt : appui long ici, « Coller »)")),
    contenu);
  dessiner().catch((e) => notifier(e.message, true));
  document.addEventListener("paste", coller);
  return ouvrir(fond, () => document.removeEventListener("paste", coller));
}

// --- visionneuse ------------------------------------------------------------------
export function ouvrirVisionneuse({ titre, source, telechargement }) {
  const fond = fenetre("visionneuse", titre,
    el("div", { class: "visionneuse-image" }, el("img", { src: source, alt: titre })),
    telechargement ? el("a", { class: "bouton-lien", href: telechargement }, "Télécharger") : null);
  return ouvrir(fond);
}

// --- pipette : choisir les couleurs d'une palette sur une image -------------------
// Toucher ou cliquer l'image ajoute la couleur de l'endroit, moyennée sur
// quelques pixels (un pixel seul d'une photo est bruité). Au doigt, une loupe
// montre ce qu'il y a sous le doigt : on glisse pour ajuster, la couleur est
// prise quand on lève le doigt. Retourne la nouvelle palette, ou null.
const COTE_ECHANTILLON = 2048;  // image réduite à ce côté pour l'échantillonnage

const hexa = (rgb) => `#${rgb.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

export function pipette({ source, palette = [], maximum = 12 }) {
  let couleurs = [...palette];
  let pixels = null;  // ImageData de l'image (réduite), posée sur du blanc
  const canevas = el("canvas", { class: "pipette-image", "aria-label": "image où prendre les couleurs" });
  const loupe = el("canvas", { class: "pipette-loupe", width: 132, height: 132, hidden: true });
  const teinte = el("span", { class: "pastille grande" });
  const code = el("span", { class: "discret" }, "—");
  const etat = el("p", { class: "discret" }, "chargement de l'image…");
  const liste = el("div", { class: "pipette-palette" });
  const appliquer = el("button", { class: "principal", onclick: () => fond.fermer(couleurs) }, "Appliquer la palette");
  const fond = fenetre("pipette", "Pipette : couleurs de la palette",
    el("p", { class: "discret pipette-aide" }, "Touche ou clique l'image : la couleur de l'endroit rejoint la palette, "
      + "dans l'ordre (couleur 1, 2…). Touche une pastille pour la retirer."),
    el("div", { class: "pipette-zone" }, canevas, loupe),
    el("div", { class: "pipette-survol" }, teinte, code),
    etat, liste,
    el("div", { class: "actions pipette-actions" },
      el("button", { onclick: () => fond.fermer(null) }, "Annuler"), appliquer));

  const dessinerPalette = () => {
    liste.replaceChildren(...couleurs.map((c, i) => el("button", {
      class: "pipette-couleur", title: `retirer ${c}`, "aria-label": `retirer la couleur ${i + 1} (${c})`,
      onclick: () => { couleurs.splice(i, 1); dessinerPalette(); },
    }, el("span", { class: "pastille grande", style: { background: c } }), el("span", {}, `${i + 1}`))));
    if (!couleurs.length) liste.append(el("span", { class: "discret" }, "palette vide : elle sera trouvée automatiquement"));
    etat.textContent = couleurs.length >= maximum ? `${maximum} couleurs au plus : retire-en une pour en ajouter.` : "";
  };

  // Point de l'image sous le pointeur (coordonnées dans l'image réduite)
  const point = (e) => {
    const r = canevas.getBoundingClientRect();
    return { x: Math.floor((e.clientX - r.left) / r.width * pixels.width),
             y: Math.floor((e.clientY - r.top) / r.height * pixels.height) };
  };
  // Moyenne sur un carré d'environ 5 pixels de l'écran
  const moyenne = ({ x, y }) => {
    const rayon = Math.max(1, Math.round(2 * pixels.width / canevas.getBoundingClientRect().width));
    const somme = [0, 0, 0];
    let n = 0;
    for (let j = Math.max(0, y - rayon); j <= Math.min(pixels.height - 1, y + rayon); j++) {
      for (let i = Math.max(0, x - rayon); i <= Math.min(pixels.width - 1, x + rayon); i++) {
        const k = 4 * (j * pixels.width + i);
        somme[0] += pixels.data[k]; somme[1] += pixels.data[k + 1]; somme[2] += pixels.data[k + 2];
        n++;
      }
    }
    return n ? hexa(somme.map((s) => s / n)) : null;
  };
  const survoler = (e) => {
    if (!pixels) return null;
    const p = point(e);
    if (p.x < 0 || p.y < 0 || p.x >= pixels.width || p.y >= pixels.height) return null;
    const couleur = moyenne(p);
    teinte.style.background = couleur;
    code.textContent = couleur;
    return { p, couleur };
  };
  const montrerLoupe = (e, p) => {
    const zone = canevas.parentElement.getBoundingClientRect();
    const ctx = loupe.getContext("2d");
    const champ = 11;  // pixels de l'image montrés, agrandis 12 fois
    ctx.imageSmoothingEnabled = false;
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, loupe.width, loupe.height);
    ctx.drawImage(canevas, p.x - (champ >> 1), p.y - (champ >> 1), champ, champ, 0, 0, loupe.width, loupe.height);
    ctx.strokeStyle = "#000";
    ctx.lineWidth = 2;
    ctx.strokeRect(loupe.width / 2 - 8, loupe.height / 2 - 8, 16, 16);
    loupe.hidden = false;
    // au-dessus du doigt, sans sortir de la zone
    const x = Math.min(Math.max(e.clientX - zone.left - loupe.width / 2, 0), zone.width - loupe.width);
    const y = e.clientY - zone.top - loupe.height - 36;
    loupe.style.left = `${x}px`;
    loupe.style.top = `${y < 0 ? e.clientY - zone.top + 36 : y}px`;
  };
  let appui = null;
  canevas.addEventListener("pointerdown", (e) => {
    if (!pixels) return;
    canevas.setPointerCapture(e.pointerId);
    appui = e.pointerId;
    const s = survoler(e);
    if (s && e.pointerType !== "mouse") montrerLoupe(e, s.p);
  });
  canevas.addEventListener("pointermove", (e) => {
    const s = survoler(e);
    if (s && appui === e.pointerId && e.pointerType !== "mouse") montrerLoupe(e, s.p);
  });
  const lacher = (e, prendre) => {
    if (appui !== e.pointerId) return;
    appui = null;
    loupe.hidden = true;
    const s = prendre ? survoler(e) : null;
    if (s && couleurs.length < maximum && !couleurs.includes(s.couleur)) {
      couleurs.push(s.couleur);
      dessinerPalette();
    }
  };
  canevas.addEventListener("pointerup", (e) => lacher(e, true));
  canevas.addEventListener("pointercancel", (e) => lacher(e, false));

  const image = new Image();
  image.onload = () => {
    const echelle = Math.min(1, COTE_ECHANTILLON / Math.max(image.naturalWidth, image.naturalHeight));
    canevas.width = Math.max(1, Math.round(image.naturalWidth * echelle));
    canevas.height = Math.max(1, Math.round(image.naturalHeight * echelle));
    const ctx = canevas.getContext("2d", { willReadFrequently: true });
    ctx.fillStyle = "#fff";  // transparence : le papier
    ctx.fillRect(0, 0, canevas.width, canevas.height);
    ctx.drawImage(image, 0, 0, canevas.width, canevas.height);
    pixels = ctx.getImageData(0, 0, canevas.width, canevas.height);
    dessinerPalette();
  };
  image.onerror = () => { etat.textContent = "Image illisible."; };
  image.src = source;
  dessinerPalette();
  etat.textContent = "chargement de l'image…";
  return ouvrir(fond);
}

// Nom d'un modèle (ou d'une palette) enregistré, demandé dans une fenêtre ; null si annulé
export async function demanderNomModele(titre, explication, valeur, libelle, quoi = "nom du modèle") {
  const champ = el("input", { type: "text", value: valeur, maxlength: 80, "aria-label": quoi });
  const attente = dialogue(titre, el("div", {}, explication ? el("p", {}, explication) : null,
    el("label", { class: "reglage" }, quoi, champ)),
  [{ libelle: "Annuler", valeur: false }, { libelle, valeur: true, principal: true }]);
  champ.addEventListener("keydown", (e) => {
    if (e.key === "Enter") champ.closest(".dialogue")?.querySelector("button.principal")?.click();
  });
  champ.focus();
  champ.select();
  if (!await attente) return null;
  const nom = champ.value.trim();
  if (!nom) notifier("Il faut un nom.", true);
  return nom || null;
}

// --- Mes palettes : des palettes gardées pour toutes les toiles ---------------------
// `couleurs` : celles du nœud, qu'on peut enregistrer. Retourne les couleurs
// [{hex, stylo}] de la palette à charger dans le nœud, ou null.
export function pastillesStylos(couleurs) {
  return el("span", { class: "pastilles-stylos" }, couleurs.map((c) => el("span", {
    class: "pastille-stylo", title: c.stylo ? `${c.stylo} (${c.hex})` : c.hex,
  }, pastille(c.hex), c.stylo ? el("span", {}, c.stylo) : null)));
}

export function mesPalettes({ couleurs = [] } = {}) {
  const liste = el("div", { class: "liste-palettes" }, el("p", { class: "discret" }, "chargement…"));
  let fond;
  const carte = (palette) => el("div", { class: "carte-palette" },
    el("button", { class: "choisir-palette", title: "charger cette palette dans le nœud",
                   onclick: () => fond.fermer(palette.couleurs) },
      el("strong", {}, palette.titre), pastillesStylos(palette.couleurs)),
    el("span", { class: "actions-modele" },
      el("button", { class: "petit", onclick: () => renommer(palette) }, "Renommer"),
      el("button", { class: "petit danger", onclick: () => supprimer(palette) }, "Supprimer")));
  const dessiner = async () => {
    const palettes = await api("/api/palettes");
    liste.replaceChildren(...(palettes.length ? palettes.map(carte)
      : [el("p", { class: "discret" }, "Aucune pour l'instant : « Enregistrer cette palette… » garde celle du nœud.")]));
  };
  const enregistrer = async () => {
    const titre = await demanderNomModele("Enregistrer la palette",
      `${couleurs.length} couleur${couleurs.length > 1 ? "s" : ""}, avec le nom de leurs stylos : elle sera proposée `
      + "dans toutes les toiles.", "", "Enregistrer", "nom de la palette");
    if (!titre) return;
    const envoyer = (remplacer) => api("/api/palettes", { methode: "POST", corps: { titre, couleurs, remplacer } });
    try {
      await envoyer(false);
    } catch (e) {
      if (e.statut !== 409) { notifier(e.message, true); return; }
      const remplacer = await dialogue("Remplacer la palette ?",
        `Une palette s'appelle déjà « ${titre} » : la remplacer par celle-ci ?`,
        [{ libelle: "Annuler", valeur: false }, { libelle: "Remplacer", valeur: true, danger: true }]);
      if (!remplacer) return;
      try { await envoyer(true); } catch (e2) { notifier(e2.message, true); return; }
    }
    notifier(`Palette « ${titre} » enregistrée`);
    await dessiner();
  };
  const renommer = async (palette) => {
    const titre = await demanderNomModele("Renommer la palette", "", palette.titre, "Renommer", "nom de la palette");
    if (!titre || titre === palette.titre) return;
    try { await api(`/api/palettes/${palette.id}`, { methode: "PUT", corps: { titre } }); await dessiner(); }
    catch (e) { notifier(e.message, true); }
  };
  const supprimer = async (palette) => {
    const ok = await dialogue("Supprimer la palette ?",
      `« ${palette.titre} » ne sera plus proposée. Les nœuds qui l'ont chargée gardent leurs couleurs.`,
      [{ libelle: "Annuler", valeur: false }, { libelle: "Supprimer", valeur: true, danger: true }]);
    if (!ok) return;
    try { await api(`/api/palettes/${palette.id}`, { methode: "DELETE" }); await dessiner(); }
    catch (e) { notifier(e.message, true); }
  };
  fond = fenetre("palettes", "Mes palettes",
    el("p", { class: "discret" }, "Des palettes gardées pour toutes les toiles. En charger une remplace les couleurs "
                                + "du nœud (Annuler les rend)."),
    couleurs.length
      ? el("div", { class: "actions" }, el("button", { onclick: enregistrer }, "Enregistrer cette palette…"))
      : el("p", { class: "discret" }, "La palette du nœud est vide : rien à enregistrer pour l'instant."),
    liste);
  dessiner().catch((e) => liste.replaceChildren(el("p", { class: "erreur" }, e.message)));
  return ouvrir(fond);
}
