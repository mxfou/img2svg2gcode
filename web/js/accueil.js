// Accueil : une image = une toile, un objet 3D (STL, OBJ) = une toile. Les
// toiles (vignette : l'image de départ, ou l'aperçu de l'objet), puis les
// images et les objets sans toile. Envoyer ou choisir une image (un objet)
// ouvre sa toile ; Venice peut aussi créer une image.

import { el, notifier, dialogue, dateCourte, LIBELLES_EXECUTION } from "./outils.js";
import { api } from "./api.js";
import { envoyerEtSignaler, grilleBibliotheque, grilleObjets3d } from "./fenetres.js";
import { creditEnBref, chargerVenice } from "./venice.js";
import { creerImageVenice } from "./generation.js";
import { fichiersColles, versUnChamp } from "./coller.js";

// Toile de l'image (créée au besoin, avec son seul nœud Image), puis ouverte
export async function ouvrirToileImage(image) {
  await ouvrirToile(`/api/images/${image}/toile`);
}

// Toile de l'objet 3D (créée au besoin, avec son seul nœud Objet 3D), puis ouverte
export async function ouvrirToileObjet(objet) {
  await ouvrirToile(`/api/objets3d/${objet}/toile`);
}

async function ouvrirToile(adresse) {
  try {
    const { id } = await api(adresse, { methode: "POST", corps: {} });
    location.hash = `#/toile/${id}`;
  } catch (e) {
    notifier(e.message, true);
  }
}

const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

// Ctrl+V sur l'accueil : comme un fichier déposé (une image copiée ouvre sa toile)
let envoyerColles = null;
document.addEventListener("paste", (e) => {
  const accueil = document.querySelector("#vue-accueil");
  if (!envoyerColles || !accueil || accueil.hidden || document.querySelector(".fenetre-fond, .dialogue-fond")
      || versUnChamp(e)) return;
  const fichiers = fichiersColles(e);
  if (!fichiers.length) return;
  e.preventDefault();
  envoyerColles(fichiers);
});

export async function afficherAccueil(racine) {
  const champ = el("input", { type: "file", accept: "image/*,.stl,.obj,.glb,.gltf,.zip,.mtl,.bin", hidden: true,
                              multiple: true });
  const zone = el("div", { class: "zone-envoi", tabindex: "0", role: "button" },
    el("strong", {}, "Glisse une image ou un fichier 3D ici, ou colle une image (Ctrl+V)"),
    el("span", {}, "ou clique pour en choisir un (JPG, PNG… ou STL, OBJ, GLB ; un OBJ avec son .mtl et ses textures, "
      + "ensemble ou dans un .zip) : il rejoint la bibliothèque et sa toile s'ouvre"),
    champ);
  const envoyer = (fichiers) => envoyerEtSignaler([...fichiers], zone.querySelector("strong"), (fiche) => {
    const objet = fiche.genre === "objet3d";
    if (fiche.deja) notifier(objet ? "Cet objet 3D est déjà là : voici sa toile."
                                   : "Cette image est déjà dans la bibliothèque : voici sa toile.");
    (objet ? ouvrirToileObjet : ouvrirToileImage)(fiche.id);
  });
  envoyerColles = envoyer;
  zone.addEventListener("click", (e) => { if (e.target !== champ) champ.click(); });
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); champ.click(); } });
  champ.addEventListener("change", () => { if (champ.files.length) envoyer(champ.files); champ.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("survol"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("survol"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("survol");
    if (e.dataTransfer.files.length) envoyer(e.dataTransfer.files);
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
  const autresObjets = el("div", {}, el("p", { class: "discret" }, "chargement…"));
  const resumeObjets = el("span", { class: "discret" });
  const sectionObjets = el("section", { hidden: true }, el("details", { class: "autres-images" },
    el("summary", {}, el("h2", {}, "Autres objets 3D "), resumeObjets),
    el("p", { class: "discret" }, "Objets 3D sans toile : en toucher un ouvre sa toile."),
    autresObjets));
  racine.replaceChildren(
    el("section", { class: "nouvelle-toile" }, el("h2", {}, "Nouvelle image ou objet 3D"), zone,
      el("div", { class: "actions" }, boutonVenice)),
    el("section", {}, el("h2", {}, "Toiles"), toiles),
    el("section", {}, el("details", { class: "autres-images" },
      el("summary", {}, el("h2", {}, "Autres images de la bibliothèque "), resumeAutres),
      el("p", { class: "discret" }, "Images sans toile (résultats Venice, images de référence…) : "
                                   + "en toucher une ouvre sa toile."),
      autres)),
    sectionObjets);

  async function supprimer(titre, texte, chemin) {
    const ok = await dialogue(titre, texte, [{ libelle: "Annuler", valeur: false },
      { libelle: "Supprimer", valeur: true, danger: true }]);
    if (!ok) return;
    try { await api(chemin, { methode: "DELETE" }); dessinerTout(); } catch (e) { notifier(e.message, true); }
  }

  async function dessinerTout() {
    const resumes = (await api("/api/toiles")).sort((a, b) => (b.modifie || "").localeCompare(a.modifie || ""));
    const avecToile = new Set(resumes.map((t) => t.image).filter(Boolean));
    const objetsAvecToile = new Set(resumes.filter((t) => t.genre === "objet3d").map((t) => t.id));
    toiles.replaceChildren(...(resumes.length ? resumes.map((t) => {
      const image = t.genre === "image", objet = t.genre === "objet3d";  // sinon une toile libre
      const detail = t.branches ? pluriel(t.branches, "branche") : t.noeuds > 1 ? pluriel(t.noeuds, "nœud")
        : objet ? "objet seul" : "image seule";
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
            : objet ? supprimer("Supprimer l'objet 3D et sa toile ?", `« ${t.nom || t.id} » : le fichier, sa toile et tous `
              + "ses résultats seront effacés.", `/api/objets3d/${t.id}`)
            : supprimer("Supprimer la toile ?", `« ${t.nom || t.id} » et tous ses résultats seront effacés.`,
              `/api/toiles/${t.id}`)) }, "Supprimer")));
    }) : [el("p", { class: "vide" }, "Aucune toile pour l'instant : envoie une image ou un fichier 3D.")]));

    const grille = await grilleBibliotheque({
      sauf: avecToile, vide: "Toutes les images de la bibliothèque ont leur toile.",
      choisir: (fiche) => ouvrirToileImage(fiche.id),
      supprimer: (fiche) => supprimer("Supprimer l'image ?", `« ${fiche.nom || fiche.id} » sera effacée de la bibliothèque.`,
        `/api/bibliotheque/${fiche.id}`),
    });
    autres.replaceChildren(grille);
    const n = grille.querySelectorAll("figure").length;
    resumeAutres.textContent = n ? `(${n})` : "";
    const objets = await grilleObjets3d({
      sauf: objetsAvecToile, vide: "",
      choisir: (fiche) => ouvrirToileObjet(fiche.id),
      supprimer: (fiche) => supprimer("Supprimer l'objet 3D ?", `« ${fiche.nom || fiche.id} » sera effacé.`,
        `/api/objets3d/${fiche.id}`),
    });
    const m = objets.querySelectorAll?.("figure").length || 0;
    autresObjets.replaceChildren(objets);
    resumeObjets.textContent = m ? `(${m})` : "";
    sectionObjets.hidden = !m;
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
