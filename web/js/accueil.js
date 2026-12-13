// Accueil : une image = une toile. Les images qui ont une toile (vignette :
// l'image de départ), puis les autres images de la bibliothèque. Envoyer ou
// choisir une image ouvre sa toile ; Venice peut aussi en créer une.

import { el, notifier, dialogue, dateCourte, LIBELLES_EXECUTION } from "./outils.js";
import { api } from "./api.js";
import { envoyerEtSignaler, grilleBibliotheque } from "./fenetres.js";
import { creditEnBref, chargerVenice } from "./venice.js";
import { creerImageVenice } from "./generation.js";

// Toile de l'image (créée au besoin, avec son seul nœud Image), puis ouverte
export async function ouvrirToileImage(image) {
  try {
    const { id } = await api(`/api/images/${image}/toile`, { methode: "POST", corps: {} });
    location.hash = `#/toile/${id}`;
  } catch (e) {
    notifier(e.message, true);
  }
}

const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

export async function afficherAccueil(racine) {
  const champ = el("input", { type: "file", accept: "image/*", hidden: true });
  const zone = el("div", { class: "zone-envoi", tabindex: "0", role: "button" },
    el("strong", {}, "Glisse une image ici"),
    el("span", {}, "ou clique pour en choisir une (JPG, PNG…) : elle rejoint la bibliothèque et sa toile s'ouvre"),
    champ);
  const envoyer = (fichier) => envoyerEtSignaler(fichier, zone.querySelector("strong"), (fiche) => {
    if (fiche.deja) notifier("Cette image est déjà dans la bibliothèque : voici sa toile.");
    ouvrirToileImage(fiche.id);
  });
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
  const boutonVenice = el("button", { hidden: true, onclick: async () => {
    const image = await creerImageVenice();
    if (image) ouvrirToileImage(image);
    else dessinerTout();  // des images ont pu arriver dans la bibliothèque
  } }, "✨ Créer une image avec Venice");
  chargerVenice().then((v) => { boutonVenice.hidden = !v.disponible; }).catch(() => {});

  const toiles = el("div", { class: "liste-toiles" }, el("p", { class: "discret" }, "chargement…"));
  const autres = el("div", {}, el("p", { class: "discret" }, "chargement…"));
  const resumeAutres = el("span", { class: "discret" });
  racine.replaceChildren(
    el("section", { class: "nouvelle-toile" }, el("h2", {}, "Nouvelle image"), zone,
      el("div", { class: "actions" }, boutonVenice)),
    el("section", {}, el("h2", {}, "Images"), toiles),
    el("section", {}, el("details", { class: "autres-images" },
      el("summary", {}, el("h2", {}, "Autres images de la bibliothèque "), resumeAutres),
      el("p", { class: "discret" }, "Images sans toile (résultats Venice, images de référence…) : "
                                   + "en toucher une ouvre sa toile."),
      autres)));

  async function supprimer(titre, texte, chemin) {
    const ok = await dialogue(titre, texte, [{ libelle: "Annuler", valeur: false },
      { libelle: "Supprimer", valeur: true, danger: true }]);
    if (!ok) return;
    try { await api(chemin, { methode: "DELETE" }); dessinerTout(); } catch (e) { notifier(e.message, true); }
  }

  async function dessinerTout() {
    const resumes = (await api("/api/toiles")).sort((a, b) => (b.modifie || "").localeCompare(a.modifie || ""));
    const avecToile = new Set(resumes.map((t) => t.image).filter(Boolean));
    toiles.replaceChildren(...(resumes.length ? resumes.map((t) => {
      const image = t.image === t.id;  // la toile d'une image (sinon une toile libre)
      const detail = t.branches ? pluriel(t.branches, "branche") : t.noeuds > 1 ? pluriel(t.noeuds, "nœud") : "image seule";
      return el("article", { class: "carte carte-toile" },
        el("a", { href: `#/toile/${t.id}`, class: "lien-toile" },
          t.apercu ? el("img", { src: t.apercu, alt: "", loading: "lazy" }) : el("div", { class: "sans-apercu" }, "sans image"),
          el("div", { class: "infos" }, el("span", { class: "nom" }, t.nom || "sans nom"),
            el("span", { class: "discret" }, `${detail} · ${dateCourte(t.modifie)}`))),
        el("div", { class: "ligne" },
          t.execution ? el("span", { class: `badge ${t.execution.etat}` }, LIBELLES_EXECUTION[t.execution.etat]) : el("span"),
          el("button", { class: "petit danger", onclick: () => (image
            ? supprimer("Supprimer l'image et sa toile ?", `« ${t.nom || t.id} » : l'image, sa toile et tous ses résultats `
              + "seront effacés.", `/api/bibliotheque/${t.id}`)
            : supprimer("Supprimer la toile ?", `« ${t.nom || t.id} » et tous ses résultats seront effacés.`,
              `/api/toiles/${t.id}`)) }, "Supprimer")));
    }) : [el("p", { class: "vide" }, "Aucune image pour l'instant : envoie-en une.")]));

    const grille = await grilleBibliotheque({
      sauf: avecToile, vide: "Toutes les images de la bibliothèque ont leur toile.",
      choisir: (fiche) => ouvrirToileImage(fiche.id),
      supprimer: (fiche) => supprimer("Supprimer l'image ?", `« ${fiche.nom || fiche.id} » sera effacée de la bibliothèque.`,
        `/api/bibliotheque/${fiche.id}`),
    });
    autres.replaceChildren(grille);
    const n = grille.querySelectorAll("figure").length;
    resumeAutres.textContent = n ? `(${n})` : "";
  }

  afficherCredit();
  await dessinerTout().catch((e) => notifier(e.message, true));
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
