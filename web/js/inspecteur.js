// Panneau de l'élément sélectionné : réglages, entrées et résultats d'un
// nœud ; texte d'une note ; titre d'un cadre ; flèche ; ou, sans sélection,
// la toile elle-même (nom, calcul, journal, anciens résultats).

import { el, pastille, texteTaille, texteVue, notifier, dialogue } from "./outils.js";
import { api, envoyerTextures, urlFichier, urlMiniature, urlVignette, urlApercuObjet } from "./api.js";
import { typeNoeud, valeurReglage, libelleTypeDonnees, sortiesDuNoeud } from "./catalogue.js";
import { controleReglage } from "./formulaires.js";
import { choisirImage, choisirObjet3d, mesPalettes, ouvrirVisionneuse, pastillesStylos, pipette } from "./fenetres.js";
import { zoneCollage } from "./coller.js";
import { formulaireVenice, dollars, ligneCompteVenice } from "./venice.js";
import { calquesRecus, ouvrirRetouche, resumeRetouche } from "./retouche.js";
import { ouvrirColorisation, ouvrirDetourage, resumeMarques, resumeTaches } from "./marques.js";
import { apercuRecu, cibleVue, noeudApercu, noeudsDeLaVue, ouvrirOrienter } from "./orienter.js";

const LIBELLES_ETAT = { a_jour: "à jour", perime: "périmé", jamais: "jamais calculé", incomplet: "incomplet" };
const COULEURS_NOTES = ["#fff3b0", "#ffd6e0", "#cfe8ff", "#d4f5d0", "#e9e4dc"];

const separer = (cle) => [cle.slice(0, cle.indexOf(":")), cle.slice(cle.indexOf(":") + 1)];

// Traceur n°5 configuré sur le serveur ? (lu une fois)
let traceurConfigure = null;
const lireTraceur = () => (traceurConfigure ??= api("/api/traceur").catch(() => ({ configure: false })));

// « 4 min 10 s · 5,0 m écrits » d'après le bilan d'un G-code du traceur
function resumeBilan(bilan) {
  if (!bilan) return "";
  const s = Math.round(bilan.duree_s || 0);
  const duree = s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`
    : s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
  return `${duree} · ${((bilan.ecrit_mm || 0) / 1000).toFixed(1).replace(".", ",")} m écrits`;
}

function boutonTraceur(ed, id, calques) {
  const bouton = el("button", { hidden: true }, "Envoyer au traceur");
  lireTraceur().then((t) => {
    bouton.hidden = !t.configure;
    if (t.hote) bouton.title = `page du traceur sur ${t.hote}`;
  });
  bouton.addEventListener("click", async () => {
    bouton.disabled = true;
    try {
      const { envois } = await api(`/api/toiles/${ed.id}/traceur`, { methode: "POST", corps: { noeud: id } });
      notifier(`${envois.length} G-code envoyé${envois.length > 1 ? "s" : ""} au traceur : `
        + "dans sa page, groupe « G-code prêts pour le traceur »");
    } catch (e) {
      const ratés = (e.donnees?.envois || []).filter((x) => !x.ok).map((x) => `${x.nom} : ${x.erreur}`);
      notifier(ratés.length ? `Envoi au traceur : ${ratés.join(" ; ")}` : e.message, true);
    } finally {
      bouton.disabled = false;
    }
  });
  return calques.length ? bouton : null;
}

export function contenuInspecteur(ed) {
  const cles = [...ed.plan.selection];
  if (!cles.length) return panneauToile(ed);
  if (cles.length > 1) return panneauMultiple(ed, cles);
  const [genre, id] = separer(cles[0]);
  if (genre === "noeud") return panneauNoeud(ed, id);
  if (genre === "note") return panneauNote(ed, id);
  if (genre === "cadre") return panneauCadre(ed, id);
  return panneauLien(ed, id);
}

function poignee(ed) {
  return el("button", { class: "poignee-panneau", "aria-label": "fermer le panneau", onclick: () => ed.ouvrirPanneau(false) });
}

// --- la toile ---------------------------------------------------------------------
function panneauToile(ed) {
  const nom = el("input", { type: "text", value: ed.toile.nom || "", maxlength: 120, "aria-label": "nom de la toile" });
  nom.addEventListener("change", () => ed.modifier((t) => { t.nom = nom.value.trim(); }));
  const ancien = ed.ancien.length ? el("details", { class: "section" },
    el("summary", {}, "Résultats de l'ancienne interface"),
    el("p", { class: "discret" }, "G-code et aperçu produits avant la conversion en toile, gardés tels quels."),
    ed.ancien.includes("compose.png") ? el("img", { class: "apercu-ancien", src: `/api/toiles/${ed.id}/ancien/compose.png`,
                                                     alt: "ancien aperçu" }) : null,
    el("ul", { class: "telechargements" }, ed.ancien.filter((f) => f !== "compose.png").map((f) =>
      el("li", {}, el("a", { href: `/api/toiles/${ed.id}/ancien/${encodeURIComponent(f)}?telecharger` }, f))))) : null;
  return el("div", { class: "panneau" }, poignee(ed),
    el("h2", {}, "Toile"),
    el("label", { class: "reglage" }, "nom", nom),
    ed.blocExecution(),
    ligneCompteVenice(),
    el("div", { class: "actions" }, el("button", { onclick: () => ed.ajouterBranche({ surImage: true }) },
      "＋ Ajouter une branche…")),
    el("details", { class: "section", open: true },
      el("summary", {}, "Journal ",
        el("a", { href: `/api/toiles/${ed.id}/journal.txt`, target: "_blank", class: "discret" }, "(fichier complet)")),
      ed.journal),
    ancien,
    el("details", { class: "section aide" }, el("summary", {}, "Mode d'emploi"),
      el("ul", {},
        el("li", {}, "Ajouter une branche (CMJN, Couleurs, tes modèles) : bouton ＋ Branche. Elle se branche sur le "
                    + "nœud sélectionné, sinon sur le nœud de départ, et arrive dans un cadre à son nom (repris dans le nom des G-code)."),
        el("li", {}, "Créer un modèle : sélectionner des nœuds (ou un cadre), puis « Enregistrer comme modèle… » dans "
                    + "le menu."),
        el("li", {}, "Ajouter un nœud : bouton ＋, double-clic (ou double-toucher) sur le fond, touche A."),
        el("li", {}, "Brancher : toucher une sortie puis une entrée de la même couleur, ou glisser de l'une à l'autre. "
                    + "Lâcher sur le fond ajoute un nœud déjà branché."),
        el("li", {}, "Déplacer la vue : glisser le fond, deux doigts ou la molette pour zoomer ; ⤢ ou F pour tout voir."),
        el("li", {}, "Menu : clic droit ou appui long. Plusieurs éléments : Maj + clic, ou le mode sélection ⬚."),
        el("li", {}, "Ctrl+Z / Ctrl+Maj+Z : annuler / rétablir ; Ctrl+C, Ctrl+V, Ctrl+D ; Suppr."))));
}

// --- un nœud ----------------------------------------------------------------------
function panneauNoeud(ed, id) {
  const noeud = ed.toile.noeuds[id];
  const type = typeNoeud(noeud.type);
  const principal = ed.estNoeudDeDepart(id);
  if (!type) return el("div", { class: "panneau" }, poignee(ed), el("h2", {}, noeud.type),
    el("p", { class: "erreur" }, "Type de nœud inconnu de ce serveur."),
    el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer"));
  const etat = ed.etats[id] || {};
  const titre = el("input", { type: "text", value: noeud.titre || "", placeholder: type.titre, maxlength: 80,
                              "aria-label": "titre du nœud" });
  titre.addEventListener("change", () => ed.modifier((t) => {
    if (titre.value.trim()) t.noeuds[id].titre = titre.value.trim();
    else delete t.noeuds[id].titre;
  }));
  // couleurs trouvées dans l'image (séparation automatique, palette tirée de l'image)
  const paletteTrouvee = (etat.resultat?.infos?.palette?.couleurs || []).filter((c) => "reference" in c || c.part > 0)
    .map((c) => c.hex);
  const reglages = type.reglages.map((r) => griserSiRemplace(ed.toile, noeud, type, r, controleReglage(r, valeurReglage(noeud, r),
    (valeur) => ed.changerReglage(id, r.cle, valeur), {
      paletteTrouvee,
      pipette: { source: imageEntree(ed, id, type), ouvrir: (palette) => pipette({ source: imageEntree(ed, id, type), palette }) },
      imageBranchee: !!(noeud.entrees?.[type.entrees[0]?.nom] || []).length,
      mesPalettes: (couleurs) => mesPalettes({ couleurs }),
      calquesEntree: calquesEntree(ed, id, type),
      peinture: PEINTURES[r.type] ? optionsPeinture(ed, id, type, r) : null,
      valeurs: Object.fromEntries(type.reglages.map((x) => [x.cle, valeurReglage(noeud, x)])),
      choixImage: (valeur, changer) => choixImage(valeur, changer, principal),
      choixObjet: (valeur, changer) => choixObjet(valeur, changer, principal, ed),
      reinitialiser: () => { ed.changerReglage(id, r.cle, r.defaut); ed.selectionChangee(); },
    })));
  return el("div", { class: "panneau" }, poignee(ed),
    el("div", { class: "entete-panneau" }, el("h2", {}, type.titre), badgeEtatNoeud(etat, id)),
    el("p", { class: "discret categorie" }, `${type.categorie} · ${id}`),
    etat.erreur ? el("p", { class: etat.attend?.length ? "discret" : "erreur" }, etat.erreur) : null,
    etat.garde ? el("p", { class: "discret" }, "Réglages ou entrées changés depuis l'appel payant : son résultat "
      + "reste utilisé tant que tu ne le relances pas.") : null,
    el("div", { class: "actions" },
      el("button", { class: "principal", disabled: ed.actif || etat.etat === "incomplet",
                     onclick: () => ed.executer(id) }, type.payant ? "▶ Exécuter (payant)" : "▶ Exécuter jusqu'ici"),
      el("button", { disabled: ed.actif || etat.etat === "incomplet", title: "recalculer ce nœud même s'il est à jour",
                     onclick: () => ed.executer(id, true) }, "⟳"),
      el("button", { onclick: () => ed.dupliquer() }, "Dupliquer"),
      principal ? null : el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer")),
    principal ? el("p", { class: "discret" }, noeud.type === "image"
      ? "L'image de départ de la toile : elle reste, et ses branches en partent."
      : "Le nœud de départ de la toile : il reste, et ses branches en partent.") : null,
    type.description ? el("details", { class: "section" }, el("summary", {}, "À quoi sert ce nœud"),
      el("p", {}, type.description)) : null,
    el("label", { class: "reglage" }, "titre affiché", titre),
    type.payant ? formulaireVenice(ed, id, type)
      : reglages.length ? el("section", { class: "section reglages" }, el("h3", {}, "Réglages"),
        TYPES_VUE_3D.includes(noeud.type) ? blocOrienter(ed, id) : null, reglages) : null,
    type.entrees.length ? sectionEntrees(ed, id, type) : null,
    resultatsNoeud(ed, id));
}

// Réglage remplacé par une entrée branchée (la taille du G-code par le nœud
// Taille du dessin) : grisé, avec l'entrée qui le donne. « entrée:réglage » :
// seulement si ce réglage (booléen) du nœud branché est vrai (la lumière d'une
// Vue 3D, quand elle la partage).
function griserSiRemplace(toile, noeud, type, r, element) {
  const [entree, condition] = (r.remplace_par || "").split(":");
  const lien = (noeud.entrees?.[entree] || [])[0];
  if (!entree || !lien) return element;
  if (condition) {
    const source = toile.noeuds[lien.noeud];
    const defaut = typeNoeud(source?.type)?.reglages.find((x) => x.cle === condition)?.defaut;
    if (!(source?.reglages?.[condition] ?? defaut)) return element;
  }
  element.classList.add("remplace");
  element.querySelectorAll("input, select, textarea, button").forEach((c) => { c.disabled = true; });
  const port = type.entrees.find((p) => p.nom === entree);
  element.append(el("small", { class: "discret" }, `donné par l'entrée « ${port?.libelle || entree} »`));
  return element;
}

// Image reçue sur la première entrée d'un nœud (pour la pipette) : le
// résultat du nœud d'avant s'il est calculé, sinon l'image de la bibliothèque
// d'un nœud Image ; null sans flèche.
function imageEntree(ed, id, type) {
  const lien = ed.toile.noeuds[id].entrees?.[type.entrees[0]?.nom]?.[0];
  if (!lien) return null;
  const resultat = ed.etats[lien.noeud]?.resultat;
  const calque = resultat?.sorties?.[lien.port]?.[0];
  if (calque) return urlFichier(ed.id, lien.noeud, resultat.empreinte, calque.fichier);
  const source = ed.toile.noeuds[lien.noeud];
  return source?.type === "image" && source.reglages?.image ? `/api/bibliotheque/${source.reglages.image}/image` : null;
}

// Réglages peints dans une fenêtre (retouche, marques du détourage, taches de
// la colorisation) : résumé, et la fenêtre si l'image reçue est calculée
const PEINTURES = {
  retouche: { quoi: "retoucher", bouton: "✏️ Retoucher…", resume: resumeRetouche, ouvrir: ouvrirRetouche },
  marques: { quoi: "détourer", bouton: "✂️ Détourer…", resume: resumeMarques, ouvrir: ouvrirDetourage },
  taches: { quoi: "colorier", bouton: "🎨 Colorier…", resume: resumeTaches, ouvrir: ouvrirColorisation },
};
function optionsPeinture(ed, id, type, r) {
  const sorte = PEINTURES[r.type];
  const recus = calquesRecus(ed, id, type.entrees[0]?.nom);
  let message = null;
  if (!recus.calques) {
    message = recus.manquant ? `Calcule d'abord les nœuds d'avant : l'image à ${sorte.quoi} apparaîtra.`
                             : "Branche d'abord une image sur ce nœud.";
  } else if (recus.perimes) {
    message = "Les nœuds d'avant ont changé depuis leur dernier calcul : la fenêtre montrera l'ancienne image.";
  }
  return {
    resume: sorte.resume(ed.toile.noeuds[id].reglages?.[r.cle] || []),
    message,
    pret: !!recus.calques,
    bouton: sorte.bouton,
    ouvrir: () => sorte.ouvrir(ed, id),
    calculer: recus.manquant ? () => ed.executer(recus.manquant) : null,
  };
}

// Calques reçus sur la première entrée d'un nœud, d'après les résultats des
// nœuds branchés (null si l'un d'eux n'est pas encore calculé)
function calquesEntree(ed, id, type) {
  const liens = ed.toile.noeuds[id].entrees?.[type.entrees[0]?.nom] || [];
  const calques = [];
  const noms = new Set();
  for (const lien of liens) {
    const sortie = ed.etats[lien.noeud]?.resultat?.sorties?.[lien.port];
    if (!sortie) return null;
    for (const calque of sortie) {
      // deux flèches qui apportent le même nom : renommé comme le fait le moteur (image, image_2…)
      let nom = calque.nom;
      for (let k = 2; noms.has(nom); k++) nom = `${calque.nom}_${k}`;
      noms.add(nom);
      calques.push({ ...calque, nom });
    }
  }
  return liens.length ? calques : null;
}

export function badgeEtatNoeud(etat, id) {
  const code = etat?.etat || "jamais";
  return el("span", { class: `badge etat-${code}`, dataset: { etatNoeud: id } },
    etat?.garde ? "entrées modifiées" : LIBELLES_ETAT[code]);
}

// L'image d'un nœud Image : choisie dans la bibliothèque, ou collée du
// presse-papiers (aussi Ctrl+V sur la toile, le nœud sélectionné)
function choixImage(valeur, changer, fixe = false) {
  const conteneur = el("div", { class: "choix-image" });
  const prendre = (ident) => { changer(ident); dessiner(ident); };
  const collage = fixe ? null : zoneCollage((fiche) => prendre(fiche.id));
  const dessiner = (ident) => conteneur.replaceChildren(...[
    ident ? el("img", { src: urlVignette(ident), alt: "image choisie" }) : el("span", { class: "discret" }, "aucune image"),
    fixe ? null : el("button", { onclick: async () => {
      const choisie = await choisirImage();
      if (choisie) prendre(choisie);
    } }, ident ? "Changer d'image…" : "Choisir une image…"),
    collage].filter(Boolean));
  dessiner(valeur);
  return conteneur;
}

// Nœuds 3D en traits, Image d'un objet 3D et Vue 3D : la fenêtre « Orienter… »,
// une fois l'objet reçu calculé (pour une Vue 3D : celui d'un nœud qu'elle alimente)
function blocOrienter(ed, id) {
  const recu = apercuRecu(ed, noeudApercu(ed.toile, id));
  const vue = cibleVue(ed.toile, id);
  return el("div", { class: "champ-peinture" },
    el("span", {}, vue !== id ? `Vue donnée par le nœud « ${ed.toile.noeuds[vue].titre || "Vue 3D"} » (${vue}) : `
      + "« Orienter… » la change pour tous ses nœuds."
      : ed.toile.noeuds[id].type === "vue3d" ? `Vue partagée par ${pluriel(noeudsDeLaVue(ed.toile, id).length, "nœud")} : `
        + "tourne l'objet au doigt ou à la souris."
      : "Vue : tourne l'objet au doigt ou à la souris."),
    recu.url ? (recu.perime ? el("small", { class: "discret" }, "L'objet a changé : la fenêtre montrera l'ancien.") : null)
      : el("small", { class: "discret" }, recu.message),
    el("div", { class: "actions" },
      el("button", { disabled: !recu.url, onclick: () => ouvrirOrienter(ed, id) }, "🧭 Orienter…"),
      recu.manquant ? el("button", { onclick: () => ed.executer(recu.manquant) }, "▶ Calculer les nœuds d'avant") : null));
}

// Nœuds dont la vue se règle dans « Orienter… »
const TYPES_VUE_3D = ["traits3d", "image3d", "vue3d"];
const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

function choixObjet(valeur, changer, fixe = false, ed = null) {
  const conteneur = el("div", { class: "choix-image" });
  const textures = el("div", { class: "textures-objet" });
  const dessiner = (ident) => {
    conteneur.replaceChildren(...[
      ident ? el("img", { src: urlApercuObjet(ident), alt: "objet 3D choisi" }) : el("span", { class: "discret" }, "aucun objet 3D"),
      fixe ? null : el("button", { onclick: async () => {
        const choisi = await choisirObjet3d();
        if (choisi) { changer(choisi); dessiner(choisi); }
      } }, ident ? "Changer d'objet 3D…" : "Choisir un objet 3D…"),
      textures].filter(Boolean));
    textures.replaceChildren();
    if (ident) blocTextures(ident, textures, ed).catch(() => {});
  };
  dessiner(valeur);
  return conteneur;
}

// Textures d'un objet 3D : celles qu'il utilise, celles qui manquent ;
// « Ajouter la texture… » (son .mtl et ses images, ou un .zip), « Retirer la texture »
async function blocTextures(ident, zone, ed) {
  const fiche = await api(`/api/objets3d/${ident}`);
  const t = fiche.textures || {};
  const utilisees = t.utilisees || [], manquants = t.manquants || [];
  const texte = utilisees.length ? `Texture : ${utilisees.join(", ")}`
    : fiche.ext === "stl" ? "Un STL n'a ni couleur ni texture."
    : fiche.uv ? "Sans texture : cet objet a ses coordonnées de texture, ajoute son .mtl et ses images (ou un .zip)."
    : "Sans texture.";
  const champ = el("input", { type: "file", multiple: true, accept: ".mtl,.bin,.zip,image/*", hidden: true });
  const ajouter = el("button", { class: "petit", onclick: () => champ.click() }, "Ajouter la texture…");
  champ.addEventListener("change", async () => {
    const fichiers = [...champ.files];
    champ.value = "";
    if (!fichiers.length) return;
    try {
      const nouvelle = await envoyerTextures(ident, fichiers, (p) => { ajouter.textContent = `envoi… ${Math.round(p * 100)} %`; });
      const reste = nouvelle?.textures?.manquants || [];
      notifier(reste.length ? `Il manque encore : ${reste.join(", ")}.` : "Texture ajoutée : calcule les nœuds pour la voir.");
      if (ed) await ed.rafraichirEtats(); else blocTextures(ident, zone, ed);
    } catch (e) {
      notifier(e.message, true);
      ajouter.textContent = "Ajouter la texture…";
    }
  });
  const retirer = (t.fichiers || []).length ? el("button", { class: "petit danger", onclick: async () => {
    const ok = await dialogue("Retirer la texture ?", `Les fichiers de texture de « ${fiche.nom} » (${t.fichiers.join(", ")}) `
      + "seront effacés ; l'objet reste.", [{ libelle: "Annuler", valeur: false }, { libelle: "Retirer", valeur: true, danger: true }]);
    if (!ok) return;
    try {
      await api(`/api/objets3d/${ident}/textures`, { methode: "DELETE" });
      if (ed) await ed.rafraichirEtats(); else blocTextures(ident, zone, ed);
    } catch (e) { notifier(e.message, true); }
  } }, "Retirer la texture") : null;
  zone.replaceChildren(...[
    el("p", { class: "discret" }, texte),
    manquants.length ? el("p", { class: "erreur" }, `Manque : ${manquants.join(", ")}`) : null,
    fiche.ext === "stl" || fiche.ext === "glb" ? null : el("span", { class: "actions" }, ...[ajouter, retirer].filter(Boolean)),
    champ].filter(Boolean));
}

function sectionEntrees(ed, id, type) {
  const noeud = ed.toile.noeuds[id];
  const deplacer = (port, i, sens) => ed.modifier((t) => {
    const liens = t.noeuds[id].entrees[port];
    [liens[i], liens[i + sens]] = [liens[i + sens], liens[i]];
  });
  const retirer = (port, i) => {
    let retirees = 0;
    ed.modifier((t) => {
      t.noeuds[id].entrees[port].splice(i, 1);
      retirees = ed.retirerFlechesOrphelines(t);  // une palette débranchée change les sorties
    });
    ed.signalerRetirees(retirees);
  };
  return el("section", { class: "section entrees" }, el("h3", {}, "Entrées"),
    type.entrees.map((p) => {
      const liens = noeud.entrees?.[p.nom] || [];
      return el("div", { class: "entree-panneau" },
        el("div", { class: "entree-titre" }, el("span", { class: `pastille-type type-${p.type}` }),
          el("strong", {}, p.libelle), el("span", { class: "discret" }, ` ${libelleTypeDonnees(p.type)}`),
          p.optionnel ? el("span", { class: "discret" }, " · facultative") : null),
        el("ol", {}, liens.map((lien, i) => {
          const source = ed.toile.noeuds[lien.noeud];
          const typeSource = typeNoeud(source?.type);
          const port = typeSource ? sortiesDuNoeud(typeSource, source, ed.toile.noeuds).find((s) => s.nom === lien.port) : null;
          return el("li", {},
            el("span", {}, `${source?.titre || typeSource?.titre || lien.noeud} · ${port?.libelle || lien.port}`),
            liens.length > 1 ? el("button", { class: "petit", title: "monter", disabled: i === 0,
                                              onclick: () => deplacer(p.nom, i, -1) }, "↑") : null,
            liens.length > 1 ? el("button", { class: "petit", title: "descendre", disabled: i === liens.length - 1,
                                              onclick: () => deplacer(p.nom, i, 1) }, "↓") : null,
            el("button", { class: "petit", title: "retirer la flèche", onclick: () => retirer(p.nom, i) }, "✕"));
        })),
        (p.multiple || !liens.length) ? el("button", { class: "petit", onclick: () => {
          ed.plan.commencerConnexion({ cote: "entree", noeud: id, port: p.nom, type: p.type });
          if (matchMedia("(max-width: 900px)").matches) ed.ouvrirPanneau(false);
        } }, liens.length ? "+ brancher une autre sortie" : "+ brancher…") : null);
    }));
}

export function resultatsNoeud(ed, id) {
  const section = el("section", { class: "section resultats", dataset: { resultats: id } });
  const noeud = ed.toile.noeuds[id];
  const type = typeNoeud(noeud?.type);
  const etat = ed.etats[id] || {};
  const r = etat.resultat;
  section.append(el("h3", {}, "Résultats"));
  if (!type || !r) {
    section.append(el("p", { class: "discret" }, "Pas encore calculé."));
    return section;
  }
  section.append(el("p", { class: "discret" },
    etat.etat === "perime" ? "Calculé avec d'anciens réglages ou d'anciennes entrées. " : "",
    `Calculé le ${r.fin.slice(8, 10)}/${r.fin.slice(5, 7)} à ${r.fin.slice(11, 16)} en ${r.duree} s.`));
  for (const message of r.avertissements || []) section.append(el("p", { class: "avertissement" }, `⚠️ ${message}`));
  const palette = r.infos?.palette;
  if (palette) {
    section.append(el("div", { class: "palette-trouvee" }, palette.couleurs.map((c) =>
      el("span", { title: `${c.hex} : ${(100 * c.part).toFixed(1)} %` }, pastille(c.hex), `${(100 * c.part).toFixed(0)} %`)),
      el("span", { class: "discret" }, `papier ${(100 * palette.papier).toFixed(0)} %`)));
  }
  if (r.infos?.cout_estime !== undefined) {
    section.append(el("p", { class: "discret" }, `Coût estimé : ${dollars(r.infos.cout_estime)} · images gardées dans la bibliothèque`));
  }
  if (r.infos?.facteur_mm) section.append(el("p", { class: "discret" }, `${r.infos.facteur_mm.toPrecision(4)} mm par unité du tracé`));
  // les sorties de détail (une couleur, une encre) reprennent des calques déjà montrés
  for (const sortie of type.sorties.filter((p) => !p.detail)) {
    const calques = r.sorties?.[sortie.nom] || [];
    section.append(el("h4", {}, `${sortie.libelle} `, el("span", { class: "discret" }, `(${calques.length})`)));
    if (sortie.type === "taille") {
      section.append(el("p", {}, texteTaille(calques[0]?.meta)));
      continue;
    }
    if (sortie.type === "vue") {
      section.append(el("p", {}, texteVue(calques[0]?.meta) || "—"));
      continue;
    }
    if (sortie.type === "objet3d") {
      const meta = calques[0]?.meta;
      const textures = new Set((meta?.textures || []).filter(Boolean)).size;
      section.append(el("p", {}, meta ? `${meta.triangles.toLocaleString("fr-FR")} triangles, `
        + `${meta.sommets.toLocaleString("fr-FR")} sommets`
        + (textures ? `, ${textures} texture${textures > 1 ? "s" : ""}` : meta.textures ? ", couleurs" : "") : "—"));
      continue;
    }
    if (sortie.type === "palette") {
      const couleurs = calques[0]?.meta?.couleurs || [];
      section.append(couleurs.length ? pastillesStylos(couleurs) : el("p", { class: "discret" }, "palette vide"));
      continue;
    }
    if (sortie.type === "gcode") {
      // téléchargés tels qu'ils partent au traceur : <dessin>_<couleur>_<vitesse>.gcode, source dans l'en-tête
      const exporte = (c) => `/api/toiles/${ed.id}/gcode?noeud=${encodeURIComponent(id)}&calque=${encodeURIComponent(c.nom)}`;
      section.append(el("ul", { class: "telechargements" }, calques.map((c) => el("li", {},
        pastille(c.meta?.encre?.hex),
        el("a", { href: exporte(c) }, c.meta?.encre?.nom || c.nom),
        c.meta?.encre?.stylo ? el("span", { title: "stylo écrit dans l'en-tête du G-code" }, ` · ✒️ ${c.meta.encre.stylo}`) : null,
        c.meta?.traceur?.bilan ? el("span", { class: "discret" }, ` · ${resumeBilan(c.meta.traceur.bilan)}`) : null))));
      if (calques.length) {
        section.append(el("div", { class: "actions" },
          el("a", { class: "bouton-lien", href: `/api/toiles/${ed.id}/gcode.zip?noeud=${encodeURIComponent(id)}` },
            "Télécharger tout le G-code (zip)"),
          boutonTraceur(ed, id, calques)));
      }
      if (r.infos?.feuille) {
        const f = r.infos.feuille;
        section.append(el("p", { class: "discret" },
          `Feuille ${f.format} ${f.orientation} (${f.largeur_mm} × ${f.hauteur_mm} mm), calée au coin avant gauche du traceur ; `
          + `dessin à ${f.marge_mm} mm de son coin bas gauche.`));
      }
      continue;
    }
    section.append(el("div", { class: "galerie" }, calques.map((c) => {
      const fichier = urlFichier(ed.id, id, r.empreinte, c.fichier);
      const source = sortie.type === "traces" || sortie.type === "dessin" ? fichier
        : urlMiniature(ed.id, id, r.empreinte, c.fichier, 300);
      return el("figure", {},
        el("button", { class: "vignette-resultat", title: c.nom, onclick: () => ouvrirVisionneuse({
          titre: `${type.titre} · ${c.nom}`, source: sortie.type === "luminosite" ? urlMiniature(ed.id, id, r.empreinte, c.fichier, 2000) : fichier,
          telechargement: `${fichier}?telecharger` }) },
          el("img", { src: source, alt: c.nom, loading: "lazy" })),
        el("figcaption", {}, c.meta?.encre ? pastille(c.meta.encre.hex) : null, el("span", {}, c.nom)));
    })));
    if (sortie.type === "dessin") {
      for (const c of calques) {
        section.append(el("a", { class: "bouton-lien", href: `${urlFichier(ed.id, id, r.empreinte, c.fichier)}?telecharger` },
          `Télécharger ${c.fichier}`));
      }
    }
  }
  return section;
}

// --- notes, cadres, flèches, sélection multiple ------------------------------------
function choixCouleur(actuelle, changer) {
  return el("div", { class: "choix-couleurs" }, COULEURS_NOTES.map((c) => el("button", {
    class: `pastille-bouton${c === actuelle ? " choisie" : ""}`, style: { background: c }, "aria-label": `couleur ${c}`,
    onclick: (e) => {
      changer(c);
      for (const b of e.target.parentElement.children) b.classList.toggle("choisie", b === e.target);
    },
  })));
}

function panneauNote(ed, id) {
  const note = ed.toile.notes[id];
  const texte = el("textarea", { rows: 6, maxlength: 5000, "aria-label": "texte de la note" }, note.texte || "");
  texte.addEventListener("input", () => ed.modifier((t) => { t.notes[id].texte = texte.value; }, { fusion: `note.${id}` }));
  return el("div", { class: "panneau" }, poignee(ed), el("h2", {}, "Note"),
    el("label", { class: "reglage" }, "texte", texte),
    el("div", { class: "reglage" }, el("label", {}, "couleur"),
      choixCouleur(note.couleur || COULEURS_NOTES[0], (c) => ed.modifier((t) => { t.notes[id].couleur = c; }))),
    el("div", { class: "actions" }, el("button", { onclick: () => ed.dupliquer() }, "Dupliquer"),
      el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer")));
}

function panneauCadre(ed, id) {
  const cadre = ed.toile.cadres[id];
  const titre = el("input", { type: "text", value: cadre.titre || "", maxlength: 120, "aria-label": "titre du cadre" });
  titre.addEventListener("input", () => ed.modifier((t) => { t.cadres[id].titre = titre.value; }, { fusion: `cadre.${id}` }));
  return el("div", { class: "panneau" }, poignee(ed), el("h2", {}, "Cadre"),
    el("p", { class: "discret" }, "Déplacer le cadre emporte les nœuds et les notes qu'il contient entièrement. "
      + "Son titre est le nom de la branche : il entre dans le nom des fichiers G-code des nœuds qu'il contient."),
    el("label", { class: "reglage" }, "titre", titre),
    el("div", { class: "reglage" }, el("label", {}, "couleur"),
      choixCouleur(cadre.couleur, (c) => ed.modifier((t) => { t.cadres[id].couleur = c; }))),
    el("div", { class: "actions" },
      el("button", { onclick: () => ed.enregistrerModele(ed.plan.contenuDuCadre(id), cadre.titre) },
        "Enregistrer la branche comme modèle…"),
      el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer le cadre")));
}

function panneauLien(ed, cle) {
  const [source, portSource, cible, portCible] = JSON.parse(cle);
  const decrire = (id, port, cote) => {
    const noeud = ed.toile.noeuds[id];
    const type = typeNoeud(noeud?.type);
    const p = type?.[cote].find((x) => x.nom === port);
    return `${noeud?.titre || type?.titre || id} · ${p?.libelle || port}`;
  };
  return el("div", { class: "panneau" }, poignee(ed), el("h2", {}, "Flèche"),
    el("p", {}, el("span", { class: "discret" }, "de "), decrire(source, portSource, "sorties")),
    el("p", {}, el("span", { class: "discret" }, "vers "), decrire(cible, portCible, "entrees")),
    el("div", { class: "actions" }, el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer la flèche")));
}

function panneauMultiple(ed, cles) {
  return el("div", { class: "panneau" }, poignee(ed), el("h2", {}, `${cles.length} éléments sélectionnés`),
    el("div", { class: "actions" },
      cles.some((c) => c.startsWith("noeud:"))
        ? el("button", { onclick: () => ed.enregistrerModele() }, "Enregistrer comme modèle…") : null,
      el("button", { onclick: () => ed.dupliquer() }, "Dupliquer"),
      el("button", { onclick: () => ed.copier() }, "Copier"),
      el("button", { onclick: () => ed.ajouterCadre() }, "Entourer d'un cadre"),
      el("button", { class: "danger", onclick: () => ed.supprimerSelection() }, "Supprimer")));
}
