// « Créer une image avec Venice », depuis l'accueil : la toile cachée
// `generation` (un nœud Générer) est réglée avec le formulaire du nœud, puis
// exécutée comme les autres (coût confirmé avant l'appel, plafond du jour).
// Les images reçues entrent dans la bibliothèque ; chacune peut ouvrir sa toile.

import { el, notifier, LIBELLES_EXECUTION, EXECUTION_ACTIVE } from "./outils.js";
import { api, urlVignette } from "./api.js";
import { typeNoeud } from "./catalogue.js";
import { fenetre, ouvrir } from "./fenetres.js";
import { formulaireVenice, confirmerPaiement, oublierCompte } from "./venice.js";

const TOILE = "generation";
const NOEUD = "generer";
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

// Identifiant de l'image dont ouvrir la toile, ou null
export async function creerImageVenice() {
  await api("/api/generation", { methode: "POST", corps: {} });
  const donnees = await api(`/api/toiles/${TOILE}`);
  // ce que formulaireVenice attend de l'éditeur : la toile et changerReglages
  const ed = {
    toile: donnees.toile,
    changerReglages(id, valeurs) { this.toile.noeuds[id].reglages = { ...this.toile.noeuds[id].reglages, ...valeurs }; },
  };
  let ferme = false;
  const etat = el("p", { class: "discret etat-generation" });
  const images = el("div", { class: "grille-images" });
  const bouton = el("button", { class: "principal", onclick: () => generer() }, "Générer");
  const fond = fenetre("generation", "Créer une image avec Venice",
    el("div", { class: "contenu-generation" }, formulaireVenice(ed, NOEUD, typeNoeud("venice_generer")),
      el("div", { class: "actions" }, bouton), etat, images));

  const afficher = (idents) => images.replaceChildren(...idents.map((ident) => el("figure", {},
    el("button", { class: "vignette-image", title: "ouvrir sa toile", onclick: () => fond.fermer(ident) },
      el("img", { src: urlVignette(ident), alt: "image créée" })),
    el("figcaption", {}, el("button", { class: "petit", onclick: () => fond.fermer(ident) }, "Ouvrir sa toile")))));
  const dernieres = (toile) => toile.etats?.[NOEUD]?.resultat?.infos?.bibliotheque || [];

  async function enregistrer() {
    const actuelle = (await api(`/api/toiles/${TOILE}`)).toile.revision;  // réglée ailleurs entre-temps : la nôtre gagne
    const reponse = await api(`/api/toiles/${TOILE}`, { methode: "PUT", corps: { toile: ed.toile, revision: actuelle } });
    ed.toile.revision = reponse.revision;
  }

  async function lancer(confirmations = undefined) {
    try {
      await api(`/api/toiles/${TOILE}/executer`, { methode: "POST", corps: { noeud: NOEUD, forcer: true, confirmations } });
      return true;
    } catch (e) {
      if (e.statut === 409 && e.donnees?.a_confirmer && confirmations === undefined) {
        const confirmees = await confirmerPaiement(e.donnees.a_confirmer);
        return confirmees ? lancer(confirmees) : false;
      }
      throw e;
    }
  }

  async function generer() {
    bouton.disabled = true;
    try {
      await enregistrer();
      if (!(await lancer())) return;
      etat.textContent = "Venice crée l'image…";
      let toile;
      do {
        await pause(1500);
        toile = await api(`/api/toiles/${TOILE}`);
      } while (!ferme && toile.execution && EXECUTION_ACTIVE.has(toile.execution.etat));
      oublierCompte();
      if (ferme) return;
      const ex = toile.execution;
      if (ex?.etat !== "termine") {
        etat.textContent = ex?.erreur || LIBELLES_EXECUTION[ex?.etat] || "échec";
        return;
      }
      etat.textContent = "Images reçues, dans la bibliothèque : touche-en une pour ouvrir sa toile.";
      afficher(dernieres(toile));
    } catch (e) {
      notifier(e.message, true);
    } finally {
      bouton.disabled = false;
    }
  }

  if (dernieres(donnees).length) {
    etat.textContent = "Dernières images créées :";
    afficher(dernieres(donnees));
  }
  return ouvrir(fond, () => { ferme = true; });
}
