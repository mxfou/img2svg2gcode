// Accueil : nouvelle toile (modèle + image), liste des toiles, bibliothèque.

import { el, notifier, dialogue, dateCourte, lireStockage, ecrireStockage, LIBELLES_EXECUTION } from "./outils.js";
import { api } from "./api.js";
import { modeles } from "./catalogue.js";
import { boutonEnvoi, envoyerEtSignaler, grilleBibliotheque, choisirImage, demanderNomModele } from "./fenetres.js";
import { creditEnBref } from "./venice.js";

const CLE_MODELE = "img2svg2gcode.modele";

// Dessins des modèles : encre sur papier blanc, lisibles dans les deux thèmes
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
  vide: `<svg viewBox="0 0 96 64" aria-hidden="true">
    <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
    <g fill="none" stroke="#9a9a94" stroke-width="2"><rect x="10" y="22" width="22" height="18" rx="3"/>
    <rect x="64" y="22" width="22" height="18" rx="3"/><path d="M32 31c12 0 20 0 32 0" stroke-dasharray="3 3"/></g></svg>`,
};
const DESCRIPTION_VIDE = "Une toile vierge : tu ajoutes toi-même les nœuds (filtres G'MIC, vectorisation, G-code…).";

function dessin(nom) {
  const modele = document.createElement("template");
  modele.innerHTML = DESSINS[nom] || DESSINS.vide;
  return modele.content;
}

// Les modèles enregistrés depuis une toile ont pour valeur « perso:<id> »
const PREFIXE_PERSO = "perso:";

async function creerToile(modele, image) {
  let corps;
  if (modele === "vide") {
    const noeuds = image ? { image: { type: "image", position: [0, 0], reglages: { image } } } : {};
    corps = { toile: { format: 1, nom: "", noeuds, notes: {}, cadres: {} }, nom: image ? "" : "nouvelle toile" };
  } else if (modele.startsWith(PREFIXE_PERSO)) {
    corps = { modele_perso: modele.slice(PREFIXE_PERSO.length), image };
  } else {
    corps = { modele, image };
  }
  try {
    const { id } = await api("/api/toiles", { methode: "POST", corps });
    location.hash = `#/toile/${id}`;
  } catch (e) {
    notifier(e.message, true);
  }
}

export async function afficherAccueil(racine) {
  const integres = [...modeles(), { nom: "vide", titre: "Vide", description: DESCRIPTION_VIDE }];
  let perso = [];
  let choisi = lireStockage(CLE_MODELE);
  const choisir = (valeur) => { choisi = valeur; ecrireStockage(CLE_MODELE, valeur); };
  const radio = (valeur) => el("input", { type: "radio", name: "modele", value: valeur, checked: valeur === choisi,
                                           onchange: () => choisir(valeur) });
  const cartes = el("div", {});

  function dessinerModeles() {
    const valeurs = [...integres.map((m) => m.nom), ...perso.map((m) => PREFIXE_PERSO + m.id)];
    if (!valeurs.includes(choisi)) choisi = integres[0].nom;
    // replaceChildren écrirait « null » en texte : le fieldset vide est retiré avant
    cartes.replaceChildren(...[
      el("fieldset", { class: "choix-mode" }, el("legend", {}, "Modèle de la toile"),
        integres.map((m) => el("label", { class: "carte-mode" }, radio(m.nom), dessin(m.nom),
          el("span", { class: "texte-mode" }, el("strong", {}, m.titre), el("span", { class: "discret" }, m.description))))),
      perso.length ? el("fieldset", { class: "choix-mode modeles-perso" }, el("legend", {}, "Mes modèles"),
        perso.map((m) => el("label", { class: "carte-mode" }, radio(PREFIXE_PERSO + m.id),
          el("span", { class: "texte-mode" }, el("strong", {}, m.titre),
            el("span", { class: "actions-modele" },
              el("button", { type: "button", class: "petit", onclick: (e) => { e.preventDefault(); renommer(m); } }, "Renommer"),
              el("button", { type: "button", class: "petit danger", onclick: (e) => { e.preventDefault(); supprimer(m); } },
                "Supprimer")))))) : null].filter(Boolean));
  }

  async function chargerModeles() {
    perso = await api("/api/modeles");
    dessinerModeles();
  }

  async function renommer(m) {
    const titre = await demanderNomModele("Renommer le modèle", "", m.titre, "Renommer");
    if (!titre || titre === m.titre) return;
    try { await api(`/api/modeles/${m.id}`, { methode: "PUT", corps: { titre } }); await chargerModeles(); }
    catch (e) { notifier(e.message, true); }
  }

  async function supprimer(m) {
    const ok = await dialogue("Supprimer le modèle ?", `« ${m.titre} » ne sera plus proposé. Les toiles créées avec restent.`,
      [{ libelle: "Annuler", valeur: false }, { libelle: "Supprimer", valeur: true, danger: true }]);
    if (!ok) return;
    try { await api(`/api/modeles/${m.id}`, { methode: "DELETE" }); await chargerModeles(); }
    catch (e) { notifier(e.message, true); }
  }
  dessinerModeles();

  const champ = el("input", { type: "file", accept: "image/*", hidden: true });
  const zone = el("div", { class: "zone-envoi", tabindex: "0", role: "button" },
    el("strong", {}, "Glisse une image ici"),
    el("span", {}, "ou clique pour en choisir une (JPG, PNG…) : elle rejoint la bibliothèque"),
    champ);
  const envoyer = (fichier) => envoyerEtSignaler(fichier, zone.querySelector("strong"),
    (fiche) => creerToile(choisi, fiche.id));
  zone.addEventListener("click", (e) => { if (e.target !== champ) champ.click(); });
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); champ.click(); } });
  champ.addEventListener("change", () => { if (champ.files[0]) envoyer(champ.files[0]); champ.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("survol"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("survol"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("survol");
    if (e.dataTransfer.files[0]) envoyer(e.dataTransfer.files[0]);
  });
  const autres = el("div", { class: "actions" },
    el("button", { onclick: async () => { const image = await choisirImage(); if (image) creerToile(choisi, image); } },
      "Choisir dans la bibliothèque…"),
    el("button", { onclick: () => creerToile("vide", "") }, "Toile vierge, sans image"));

  const toiles = el("div", { class: "liste-toiles" }, el("p", { class: "discret" }, "chargement…"));
  const bibliotheque = el("div", {}, el("p", { class: "discret" }, "chargement…"));
  racine.replaceChildren(
    el("section", { class: "nouvelle-toile" }, el("h2", {}, "Nouvelle toile"), cartes, zone, autres),
    el("section", {}, el("h2", {}, "Toiles"), toiles),
    el("section", {}, el("div", { class: "titre-section" }, el("h2", {}, "Bibliothèque d'images"),
      boutonEnvoi(() => dessinerBibliotheque())), bibliotheque));

  async function dessinerToiles() {
    const resumes = await api("/api/toiles");
    if (!resumes.length) {
      toiles.replaceChildren(el("p", { class: "vide" }, "Aucune toile pour l'instant."));
      return;
    }
    toiles.replaceChildren(...resumes.map((t) => el("article", { class: "carte carte-toile" },
      el("a", { href: `#/toile/${t.id}`, class: "lien-toile" },
        t.apercu ? el("img", { src: t.apercu, alt: "", loading: "lazy" }) : el("div", { class: "sans-apercu" }, "pas encore d'aperçu"),
        el("div", { class: "infos" }, el("span", { class: "nom" }, t.nom || "toile sans nom"),
          el("span", { class: "discret" }, `${t.noeuds} nœuds · ${dateCourte(t.cree || t.modifie)}`))),
      el("div", { class: "ligne" },
        t.execution ? el("span", { class: `badge ${t.execution.etat}` }, LIBELLES_EXECUTION[t.execution.etat]) : el("span"),
        el("button", { class: "petit danger", onclick: async () => {
          const ok = await dialogue("Supprimer la toile ?", `« ${t.nom || t.id} » et tous ses résultats seront effacés. `
            + "Les images de la bibliothèque restent.", [{ libelle: "Annuler", valeur: false },
            { libelle: "Supprimer", valeur: true, danger: true }]);
          if (!ok) return;
          try { await api(`/api/toiles/${t.id}`, { methode: "DELETE" }); dessinerToiles(); } catch (e) { notifier(e.message, true); }
        } }, "Supprimer")))));
  }

  async function dessinerBibliotheque() {
    bibliotheque.replaceChildren(await grilleBibliotheque({
      choisir: (fiche) => creerToile(choisi, fiche.id),
      supprimer: async (fiche) => {
        try { await api(`/api/bibliotheque/${fiche.id}`, { methode: "DELETE" }); dessinerBibliotheque(); }
        catch (e) { notifier(e.message, true); }
      },
    }));
  }

  afficherCredit();
  await Promise.all([chargerModeles(), dessinerToiles(), dessinerBibliotheque()]).catch((e) => notifier(e.message, true));
}

// Crédit Venice restant, dans la barre du haut (rien sans clé d'API)
async function afficherCredit() {
  const zone = document.getElementById("credit-venice");
  try {
    const credit = await creditEnBref();
    zone.hidden = !credit;
    if (credit) {
      zone.textContent = credit.texte;
      zone.title = credit.detail;
    }
  } catch {
    zone.hidden = true;
  }
}
