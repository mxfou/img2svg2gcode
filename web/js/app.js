// Interface web d'img2svg2gcode : routeur des deux vues (accueil, toile) et
// détection des mises à jour de la page. Sans dépendance ni étape de build.

import { $, notifier } from "./outils.js";
import { api } from "./api.js";
import { chargerCatalogue } from "./catalogue.js";
import { afficherAccueil } from "./accueil.js";
import { Editeur } from "./editeur.js";

let editeur = null;
let version = null;

// La page a-t-elle changé sur le serveur depuis son chargement ? Si oui, on
// recharge (après avoir enregistré la toile ouverte).
async function verifierVersion() {
  try {
    const { version: actuelle } = await api("/api/version");
    if (version === null) version = actuelle;
    if (actuelle === version) return;
    if (editeur?.modifie) await editeur.enregistrer();
    notifier("L'interface vient d'être mise à jour : rechargement…");
    setTimeout(() => location.reload(), 1200);
  } catch { /* serveur injoignable : on réessaiera */ }
}

async function router() {
  verifierVersion();
  const correspondance = location.hash.match(/^#\/toile\/([\w-]+)$/);
  if (correspondance) {
    document.body.classList.add("mode-toile");
    $("#vue-accueil").hidden = true;
    $("#vue-toile").hidden = false;
    editeur ??= new Editeur($("#vue-toile"));
    try {
      await editeur.ouvrir(correspondance[1]);
    } catch (e) {
      notifier(e.message, true);
      location.hash = "#/";
    }
    return;
  }
  editeur?.fermer();
  if (editeur) editeur.id = null;
  document.body.classList.remove("mode-toile");
  document.title = "img2svg2gcode";
  $("#vue-toile").hidden = true;
  $("#vue-accueil").hidden = false;
  await afficherAccueil($("#vue-accueil"));
}

async function demarrer() {
  try {
    await chargerCatalogue();
  } catch (e) {
    notifier(`Serveur injoignable : ${e.message}`, true);
    return;
  }
  window.addEventListener("hashchange", router);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) verifierVersion(); });
  setInterval(verifierVersion, 5 * 60 * 1000);
  window.addEventListener("beforeunload", () => { if (editeur?.modifie) editeur.enregistrer(); });
  router();
}

demarrer();
