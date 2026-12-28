// Catalogue des types de nœuds et des modèles, chargé une fois depuis le serveur.

import { api } from "./api.js";

let catalogue = null;
const parId = new Map();

export async function chargerCatalogue() {
  if (!catalogue) {
    catalogue = await api("/api/catalogue");
    for (const type of catalogue.types) parId.set(type.id, type);
  }
  return catalogue;
}

export const typeNoeud = (id) => parId.get(id);
export const tousLesTypes = () => catalogue.types;
export const modeles = () => catalogue.modeles;
export const libelleTypeDonnees = (type) => catalogue.types_donnees[type] || type;

// Valeur d'un réglage d'un nœud (sa valeur par défaut s'il n'est pas défini)
export function valeurReglage(noeud, reglage) {
  const valeur = noeud.reglages?.[reglage.cle];
  return valeur === undefined ? reglage.defaut : valeur;
}

function valeurDe(type, noeud, cle) {
  const reglage = type.reglages.find((r) => r.cle === cle);
  return reglage ? valeurReglage(noeud, reglage) : undefined;
}

// Nombre de couleurs de la palette que produit un nœud (null s'il n'en
// produit pas) : ses couleurs, ou le nombre à tirer de l'image
export function nombreDeCouleurs(noeud) {
  const type = noeud && typeNoeud(noeud.type);
  if (!type || type.sorties[0]?.type !== "palette") return null;
  return (valeurDe(type, noeud, "couleurs") || []).length || Number(valeurDe(type, noeud, "nombre")) || 0;
}

// Sorties d'un nœud selon ses réglages : une sortie répétée devient nom1,
// nom2…, une par élément du réglage liste (la palette) ou, s'il est vide,
// selon le réglage nombre ; avec une palette branchée sur son entrée
// `repetition.entree`, une par couleur de cette palette (`noeuds` : ceux de
// la toile). Comme TypeNoeud.sorties_du_noeud côté serveur.
export function sortiesDuNoeud(type, noeud, noeuds = {}) {
  const sorties = [];
  for (const p of type.sorties) {
    if (!p.repetition) {
      sorties.push(p);
      continue;
    }
    const lien = p.repetition.entree ? noeud.entrees?.[p.repetition.entree]?.[0] : null;
    const recus = lien ? nombreDeCouleurs(noeuds[lien.noeud]) : null;
    const n = recus ?? ((valeurDe(type, noeud, p.repetition.liste) || []).length
      || Number(valeurDe(type, noeud, p.repetition.nombre)) || 0);
    for (let k = 1; k <= n; k++) {
      sorties.push({ nom: `${p.nom}${k}`, type: p.type, libelle: `${p.libelle} ${k}`, detail: true });
    }
  }
  return sorties;
}

// Réglages dont dépend le nombre de sorties d'un type (palette, nombre de couleurs…)
export function reglagesDesSorties(type) {
  return new Set(type.sorties.flatMap((p) => (p.repetition ? [p.repetition.liste, p.repetition.nombre] : [])));
}
