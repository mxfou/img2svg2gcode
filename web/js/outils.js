// Utilitaires communs : sélection, création d'éléments, notifications, stockage local.

export const $ = (selecteur, racine = document) => racine.querySelector(selecteur);
export const $$ = (selecteur, racine = document) => [...racine.querySelectorAll(selecteur)];

// el("div", {class: "x", onclick: f}, enfant1, "texte", …)
export function el(balise, attributs = {}, ...enfants) {
  const noeud = document.createElement(balise);
  return remplir(noeud, attributs, enfants);
}

const SVG_NS = "http://www.w3.org/2000/svg";
export function elSvg(balise, attributs = {}, ...enfants) {
  return remplir(document.createElementNS(SVG_NS, balise), attributs, enfants);
}

function remplir(noeud, attributs, enfants) {
  for (const [cle, valeur] of Object.entries(attributs)) {
    if (valeur === undefined || valeur === null || valeur === false) continue;
    if (cle.startsWith("on")) noeud.addEventListener(cle.slice(2), valeur);
    else if (cle === "class") noeud.setAttribute("class", valeur);
    else if (cle === "dataset") Object.assign(noeud.dataset, valeur);
    else if (cle === "style" && typeof valeur === "object") Object.assign(noeud.style, valeur);
    else if (valeur === true) noeud.setAttribute(cle, "");
    else noeud.setAttribute(cle, valeur);
  }
  noeud.append(...enfants.flat().filter((e) => e !== null && e !== undefined && e !== false));
  return noeud;
}

let minuterieNotification = null;
export function notifier(message, erreur = false) {
  const boite = $("#notification");
  boite.textContent = message;
  boite.classList.toggle("erreur", erreur);
  boite.hidden = false;
  clearTimeout(minuterieNotification);
  minuterieNotification = setTimeout(() => { boite.hidden = true; }, erreur ? 6000 : 3000);
}

export function lireStockage(cle) {
  try { return localStorage.getItem(cle); } catch { return null; }  // stockage indisponible
}
export function ecrireStockage(cle, valeur) {
  try { localStorage.setItem(cle, valeur); } catch { /* tant pis */ }
}

export function dateCourte(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return date.toLocaleDateString("fr-FR") + " " + date.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

export const LIBELLES_EXECUTION = {
  en_attente: "en attente", en_cours: "en cours", termine: "terminé",
  echec: "échec", annule: "annulé", interrompu: "interrompu",
};
export const EXECUTION_ACTIVE = new Set(["en_attente", "en_cours"]);

// Fenêtre modale simple : contenu + boutons ; retourne une promesse résolue
// avec la valeur du bouton choisi (null si fermée).
export function dialogue(titre, contenu, boutons = [{ libelle: "OK", valeur: true, principal: true }]) {
  return new Promise((resoudre) => {
    const fond = el("div", { class: "dialogue-fond" });
    const fermer = (valeur) => { fond.remove(); document.removeEventListener("keydown", touche); resoudre(valeur); };
    const touche = (e) => { if (e.key === "Escape") fermer(null); };
    fond.append(el("div", { class: "dialogue carte", role: "dialog", "aria-modal": "true" },
      el("h2", {}, titre),
      typeof contenu === "string" ? el("p", {}, contenu) : contenu,
      el("div", { class: "dialogue-boutons" }, boutons.map((b) => el("button", {
        class: b.principal ? "principal" : b.danger ? "danger" : "", onclick: () => fermer(b.valeur),
      }, b.libelle)))));
    fond.addEventListener("pointerdown", (e) => { if (e.target === fond) fermer(null); });
    document.addEventListener("keydown", touche);
    document.body.append(fond);
    fond.querySelector("button.principal, button")?.focus();
  });
}

// Fond de couleur d'une encre ("#rrggbb") lisible pour une pastille
// Taille du dessin (sortie du nœud Taille du dessin), en texte
export function texteTaille(meta) {
  if (!meta) return "";
  const valeur = String(meta.taille_valeur).replace(".", ",");
  return { largeur_mm: `${valeur} mm de large`, hauteur_mm: `${valeur} mm de haut`,
           mm_par_px: `${valeur} mm par pixel` }[meta.taille_mode] || "";
}

// Vue 3D (sortie du nœud Vue 3D), en texte
export function texteVue(meta) {
  if (!meta) return "";
  const n = (v) => String(Math.round(v * 10) / 10).replace(".", ",");
  return `tourner ${n(meta.azimut)}° · incliner ${n(meta.elevation)}° · pencher ${n(meta.roulis)}°`
    + (meta.lumiere ? " · lumière partagée" : "");
}

export function pastille(hex) {
  return el("span", { class: "pastille", style: { background: hex || "transparent" } });
}
