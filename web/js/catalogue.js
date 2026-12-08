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

// Sorties d'un nœud selon ses réglages : une sortie répétée devient nom1,
// nom2…, une par élément du réglage liste (la palette) ou, s'il est vide,
// selon le réglage nombre (comme TypeNoeud.sorties_du_noeud côté serveur).
export function sortiesDuNoeud(type, noeud) {
  const valeur = (cle) => {
    const reglage = type.reglages.find((r) => r.cle === cle);
    return reglage ? valeurReglage(noeud, reglage) : undefined;
  };
  const sorties = [];
  for (const p of type.sorties) {
    if (!p.repetition) {
      sorties.push(p);
      continue;
    }
    const n = (valeur(p.repetition.liste) || []).length || Number(valeur(p.repetition.nombre)) || 0;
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
