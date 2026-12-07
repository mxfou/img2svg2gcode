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
