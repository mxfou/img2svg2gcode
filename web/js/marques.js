// Détourage par marques et colorisation par taches : les fenêtres (voir
// peinture.js) où l'on peint les marques des nœuds « Détourage par marques »
// et « Colorisation par taches » (moteur/noeuds/marques.py), avec l'aperçu
// du résultat calculé dans le navigateur (propagation.js) à chaque geste.

import { el, notifier } from "./outils.js";
import { calquesRecus, canevas, ouvrirPeinture, pluriel, tracerOperation, unir } from "./peinture.js";

const COTE_APERCU = 1024;   // côté le plus long de l'image de l'aperçu (comme la vue « Medium » de G'MIC)
const ATTENTE_APERCU = 120; // ms après un geste avant de recalculer l'aperçu

// « 3 marques (2 à garder, 1 à enlever) »
export function resumeMarques(ops) {
  if (!ops.length) return "aucune marque";
  const garder = ops.filter((op) => op.effet === "garder").length;
  const enlever = ops.filter((op) => op.effet === "enlever").length;
  const gommes = ops.length - garder - enlever;
  return `${pluriel(ops.length, "marque")} (${garder} à garder, ${enlever} à enlever`
    + `${gommes ? `, ${pluriel(gommes, "coup")} de gomme` : ""})`;
}

// Couleurs des taches, dans l'ordre de leur première apparition (comme le moteur)
function couleursDesTaches(ops) {
  const couleurs = [];
  for (const op of ops) if (op.effet === "couleur" && !couleurs.includes(op.couleur)) couleurs.push(op.couleur);
  return couleurs;
}

// « 5 taches, 3 couleurs »
export function resumeTaches(ops) {
  if (!ops.length) return "aucune tache";
  return `${pluriel(ops.length, "tache")}, ${pluriel(couleursDesTaches(ops).length, "couleur")}`;
}

const rgb = (hex) => [1, 3, 5].map((k) => parseInt(hex.slice(k, k + 2), 16));

// --- aperçu : la propagation, dans un worker -------------------------------------------
// `etiqueter(ctx, l, h)` peint les marques sur un canevas de l'aperçu et rend
// les étiquettes (Uint8Array) ; `montrer(etiquettes, l, h, ms)` reçoit le résultat.
function apercu(image, mode, etiqueter, montrer, etat) {
  const echelle = Math.min(1, COTE_APERCU / Math.max(image.naturalWidth, image.naturalHeight));
  const l = Math.max(1, Math.round(image.naturalWidth * echelle));
  const h = Math.max(1, Math.round(image.naturalHeight * echelle));
  const source = canevas(l, h);
  const ctx = source.getContext("2d", { willReadFrequently: true });
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, l, h);
  ctx.drawImage(image, 0, 0, l, h);
  const pixels = ctx.getImageData(0, 0, l, h).data;
  const marques = canevas(l, h);
  const travail = new Worker(new URL("./propagation.js", import.meta.url));
  let pret = false, occupe = false, aRefaire = false, minuterie = null;
  travail.onmessage = (e) => {
    if (e.data.type === "pret") {
      pret = true;
      if (aRefaire) calculer();
    } else if (e.data.type === "propage") {
      occupe = false;
      montrer(e.data.etiquettes, l, h, e.data.ms);
      if (aRefaire) calculer();
    }
  };
  travail.onerror = (e) => { etat.textContent = `aperçu impossible : ${e.message}`; };
  travail.postMessage({ type: "image", jeton: 0, largeur: l, hauteur: h, pixels, mode }, [pixels.buffer]);
  const calculer = () => {
    aRefaire = false;
    if (!pret || occupe) { aRefaire = true; return; }
    const m = marques.getContext("2d", { willReadFrequently: true });
    m.setTransform(1, 0, 0, 1, 0, 0);
    m.globalCompositeOperation = "source-over";
    m.clearRect(0, 0, l, h);
    const etiquettes = etiqueter(m, l, h);
    if (!etiquettes) { montrer(null, l, h, 0); return; }
    occupe = true;
    etat.textContent = "aperçu : calcul…";
    travail.postMessage({ type: "propager", jeton: 0, etiquettes }, [etiquettes.buffer]);
  };
  return {
    demander: () => { clearTimeout(minuterie); minuterie = setTimeout(calculer, ATTENTE_APERCU); },
    fermer: () => { clearTimeout(minuterie); travail.terminate(); },
  };
}

// Les opérations peintes sur un canevas, chacune de sa couleur ; la gomme efface
function peindre(ctx, ops, l, h, couleur) {
  for (const op of ops) {
    ctx.globalCompositeOperation = op.effet === "gommer" ? "destination-out" : "source-over";
    ctx.fillStyle = ctx.strokeStyle = op.effet === "gommer" ? "#000" : couleur(op);
    tracerOperation(ctx, op, l, h);
  }
}

// Les éléments communs aux deux fenêtres : image de fond, marques visibles,
// boîte à recomposer d'un ensemble d'opérations
function bases(p, images, ops, couleur) {
  const fond = canevas(p.largeur, p.hauteur);
  const f = fond.getContext("2d");
  f.fillStyle = "#fff";
  f.fillRect(0, 0, p.largeur, p.hauteur);
  f.drawImage(images[0], 0, 0, p.largeur, p.hauteur);
  const marques = canevas(p.largeur, p.hauteur);
  return {
    fond,
    marques,
    appliquer: (nouvelles) => {
      peindre(marques.getContext("2d"), nouvelles, p.largeur, p.hauteur, couleur);
      let boite;
      for (const op of nouvelles) {
        const b = p.boiteOperation(op);
        boite = boite === null || b === null ? null : unir(boite, b);
      }
      return boite ?? null;
    },
    refaire: () => {
      const m = marques.getContext("2d");
      m.globalCompositeOperation = "source-over";
      m.clearRect(0, 0, p.largeur, p.hauteur);
      peindre(m, ops(), p.largeur, p.hauteur, couleur);
    },
  };
}

function verifierEntree(ed, id, quoi) {
  const recus = calquesRecus(ed, id, "image");
  if (!recus.calques) {
    notifier(recus.manquant ? `Calcule d'abord les nœuds d'avant : l'image à ${quoi} n'existe pas encore.`
                            : "Branche d'abord une image sur ce nœud.", true);
    return null;
  }
  return recus;
}

// --- détourage ---------------------------------------------------------------------
const COULEUR_GARDER = "#1f9d55";
const COULEUR_ENLEVER = "#c2334d";

export async function ouvrirDetourage(ed, id) {
  const recus = verifierEntree(ed, id, "détourer");
  if (!recus) return;
  const operations = () => ed.toile.noeuds[id]?.reglages?.marques || [];
  const couleur = (op) => (op.effet === "garder" ? COULEUR_GARDER : COULEUR_ENLEVER);
  let voirApercu = true, voirMarques = true;
  let b = null, voile = null, calcul = null;
  return ouvrirPeinture(ed, id, {
    titre: "Détourage par marques",
    cle: "marques",
    calques: recus.calques.slice(0, 1),
    perimes: recus.perimes,
    outils: [
      { id: "garder", libelle: "Garder", aide: "peins sur ce qui est à garder (quelques traits suffisent)",
        geste: "trait", couleur: COULEUR_GARDER },
      { id: "enlever", libelle: "Enlever", aide: "peins sur ce qui est à enlever", geste: "trait", couleur: COULEUR_ENLEVER },
      { id: "lasso_garder", libelle: "Lasso : garder", aide: "marque toute la zone entourée à garder", geste: "lasso" },
      { id: "lasso_enlever", libelle: "Lasso : enlever", aide: "marque toute la zone entourée à enlever", geste: "lasso" },
      { id: "gommer", libelle: "Gomme à marques", aide: "efface les marques où tu passes", geste: "trait", couleur: "#555" },
      { id: "deplacer", libelle: "Déplacer", aide: "glisse pour déplacer l'image ; molette ou deux doigts : zoom", geste: "deplacer" },
    ],
    trop: "Marques trop détaillées pour un seul nœud : utilise plutôt le lasso pour les grandes zones.",
    resume: resumeMarques,
    barre: (p) => [el("div", { class: "peinture-groupe" },
      el("button", { title: "retire toutes les marques (Annuler les rend)", onclick: () => p.remplacer([]) },
        "Effacer les marques"))],
    pied: (p) => [
      el("label", {}, el("input", { type: "checkbox", checked: true,
        onchange: (e) => { voirApercu = e.target.checked; p.composer(); } }), " aperçu du détourage"),
      el("label", {}, el("input", { type: "checkbox", checked: true,
        onchange: (e) => { voirMarques = e.target.checked; p.composer(); } }), " voir les marques"),
    ],
    preparer: (p, images) => {
      b = bases(p, images, operations, couleur);
      calcul = apercu(images[0], "detourage", (ctx, l, h) => {
        const ops = operations();
        if (!ops.some((op) => op.effet === "garder")) return null;
        peindre(ctx, ops, l, h, (op) => (op.effet === "garder" ? "#00ff00" : "#ff0000"));
        const donnees = ctx.getImageData(0, 0, l, h).data;
        const etiquettes = new Uint8Array(l * h);
        for (let k = 0; k < etiquettes.length; k++) {
          if (donnees[4 * k + 3] >= 64) etiquettes[k] = donnees[4 * k + 1] >= donnees[4 * k] ? 2 : 1;
        }
        return etiquettes;
      }, (etiquettes, l, h, ms) => {
        // ce qui est enlevé, délavé de blanc (comme le papier)
        if (!etiquettes) {
          voile = null;
          p.etat.textContent = operations().length ? "aucune marque « garder » : tout est enlevé" : "";
        } else {
          voile = canevas(l, h);
          const v = voile.getContext("2d");
          const image = v.createImageData(l, h);
          let gardes = 0;
          for (let k = 0; k < etiquettes.length; k++) {
            if (etiquettes[k] === 2) { gardes++; continue; }
            image.data[4 * k] = image.data[4 * k + 1] = image.data[4 * k + 2] = 255;
            image.data[4 * k + 3] = 200;
          }
          v.putImageData(image, 0, 0);
          p.etat.textContent = `aperçu : ${Math.round((100 * gardes) / etiquettes.length)} % gardé (${ms} ms)`;
        }
        p.composer();
      }, p.etat);
    },
    trait: (outil, points, taille) => ({ effet: outil, forme: "trait", taille, points }),
    lasso: (outil, points) => [{ effet: outil === "lasso_garder" ? "garder" : "enlever", forme: "zone", points }],
    appliquer: (ops) => b.appliquer(ops),
    refaire: () => b.refaire(),
    change: () => calcul.demander(),
    composer: (ctx, x, y, l, h) => {
      ctx.globalCompositeOperation = "source-over";
      ctx.drawImage(b.fond, x, y, l, h, x, y, l, h);
      const tout = operations().length > 0 && !operations().some((op) => op.effet === "garder");
      if (voirApercu && (voile || tout)) {
        if (voile) {
          const ex = voile.width / b.fond.width, ey = voile.height / b.fond.height;
          ctx.drawImage(voile, x * ex, y * ey, l * ex, h * ey, x, y, l, h);
        } else {
          ctx.fillStyle = "rgb(255 255 255 / 78%)";
          ctx.fillRect(x, y, l, h);
        }
      }
      if (voirMarques) {
        ctx.globalAlpha = 0.6;
        ctx.drawImage(b.marques, x, y, l, h, x, y, l, h);
      }
    },
    fermer: () => calcul?.fermer(),
  });
}

// --- colorisation ------------------------------------------------------------------
let couleurRetenue = "#d8322a";   // couleur du pinceau, d'une ouverture à l'autre

// Couleurs [{hex, stylo}] du nœud Palette branché sur la colorisation : celles
// de son réglage, sinon celles tirées de l'image à son dernier calcul ([] s'il
// n'est pas calculé) ; null sans palette branchée
function paletteProposee(ed, id) {
  const lien = ed.toile.noeuds[id]?.entrees?.palette?.[0];
  if (!lien) return null;
  const source = ed.toile.noeuds[lien.noeud];
  if (source?.reglages?.couleurs?.length) return source.reglages.couleurs;
  return ed.etats[lien.noeud]?.resultat?.sorties?.[lien.port]?.[0]?.meta?.couleurs || [];
}

export async function ouvrirColorisation(ed, id) {
  const recus = verifierEntree(ed, id, "colorier");
  if (!recus) return;
  const operations = () => ed.toile.noeuds[id]?.reglages?.taches || [];
  const mode = ed.toile.noeuds[id]?.reglages?.entree === "photo" ? "photo" : "trait";
  const proposees = paletteProposee(ed, id);
  if (proposees?.length && !proposees.some((c) => c.hex === couleurRetenue)) couleurRetenue = proposees[0].hex;
  let couleur = couleurRetenue;
  let voirApercu = true, voirTaches = true;
  let b = null, teinte = null, etiquettesApercu = null, palette = [], calcul = null, peinture = null;

  const choixCouleur = el("input", { type: "color", value: couleur, "aria-label": "couleur du pinceau",
    oninput: (e) => changerCouleur(e.target.value, false) });
  const nuancier = el("span", { class: "peinture-nuancier" });
  const changerCouleur = (nouvelle, choisirPinceau = true) => {
    couleur = couleurRetenue = nouvelle;
    choixCouleur.value = nouvelle;
    majNuancier();
    if (choisirPinceau && !["pinceau", "lasso"].includes(peinture.outil)) peinture.choisirOutil("pinceau");
    peinture.dessinerEcran();
  };
  // les couleurs de la palette branchée d'abord, puis les autres déjà posées
  const majNuancier = () => {
    const bouton = (c, stylo = "") => el("button", {
      class: `pastille-bouton${c === couleur ? " choisie" : ""}`, title: stylo ? `${stylo} (${c})` : c,
      style: `background:${c}`, "aria-label": `couleur ${stylo || c}`, onclick: () => changerCouleur(c),
    });
    const dansLaPalette = new Set((proposees || []).map((c) => c.hex));
    const autres = couleursDesTaches(operations()).filter((c) => !dansLaPalette.has(c));
    nuancier.replaceChildren(...[
      ...(proposees || []).map((c) => bouton(c.hex, c.stylo)),
      proposees?.length && autres.length ? el("span", { class: "separation-nuancier", "aria-hidden": "true" }) : null,
      ...autres.map((c) => bouton(c)),
      proposees && !proposees.length
        ? el("small", { class: "discret" }, "calcule la palette branchée pour voir ses couleurs") : null,
    ].filter(Boolean));
  };

  return ouvrirPeinture(ed, id, {
    titre: "Colorisation par taches",
    cle: "taches",
    calques: recus.calques.slice(0, 1),
    perimes: recus.perimes,
    outils: [
      { id: "pinceau", libelle: "Pinceau", aide: "pose une tache de la couleur choisie (elle s'étend jusqu'aux traits)",
        geste: "trait", couleur: () => couleur },
      { id: "lasso", libelle: "Lasso", aide: "remplit la zone entourée de la couleur choisie", geste: "lasso" },
      { id: "gommer", libelle: "Gomme à taches", aide: "efface les taches où tu passes", geste: "trait", couleur: "#555" },
      { id: "pipette", libelle: "Pipette", aide: "prend la couleur d'un endroit de l'aperçu", geste: "pipette" },
      { id: "deplacer", libelle: "Déplacer", aide: "glisse pour déplacer l'image ; molette ou deux doigts : zoom", geste: "deplacer" },
    ],
    trop: "Taches trop détaillées pour un seul nœud : utilise plutôt le lasso pour les grandes zones.",
    resume: resumeTaches,
    barre: (p) => {
      peinture = p;  // appelée la première, à la construction de la fenêtre
      return [
        el("div", { class: "peinture-groupe" }, choixCouleur, nuancier),
        el("div", { class: "peinture-groupe" },
          el("button", { title: "retire toutes les taches (Annuler les rend)", onclick: () => p.remplacer([]) },
            "Effacer les taches")),
      ];
    },
    pied: (p) => [
      el("label", {}, el("input", { type: "checkbox", checked: true,
        onchange: (e) => { voirApercu = e.target.checked; p.composer(); } }), " aperçu des couleurs"),
      el("label", {}, el("input", { type: "checkbox", checked: true,
        onchange: (e) => { voirTaches = e.target.checked; p.composer(); } }), " voir les taches"),
    ],
    preparer: (p, images) => {
      b = bases(p, images, operations, (op) => op.couleur);
      calcul = apercu(images[0], mode, (ctx, l, h) => {
        const ops = operations();
        palette = couleursDesTaches(ops);
        if (!palette.length) return null;
        peindre(ctx, ops, l, h, (op) => op.couleur);
        const donnees = ctx.getImageData(0, 0, l, h).data;
        const etiquettes = new Uint8Array(l * h);
        const valeurs = palette.map(rgb);
        const exactes = new Map(valeurs.map(([r, g, bl], k) => [(r << 16) | (g << 8) | bl, k + 1]));
        let marque = false;
        for (let k = 0; k < etiquettes.length; k++) {
          if (donnees[4 * k + 3] < 64) continue;
          const r = donnees[4 * k], g = donnees[4 * k + 1], bl = donnees[4 * k + 2];
          let e = exactes.get((r << 16) | (g << 8) | bl);
          if (!e) {   // bord anticrénelé : la couleur la plus proche
            let meilleur = Infinity;
            valeurs.forEach(([vr, vg, vb], j) => {
              const d = (vr - r) ** 2 + (vg - g) ** 2 + (vb - bl) ** 2;
              if (d < meilleur) { meilleur = d; e = j + 1; }
            });
          }
          etiquettes[k] = e;
          marque = true;
        }
        return marque ? etiquettes : null;
      }, (etiquettes, l, h, ms) => {
        etiquettesApercu = etiquettes ? { etiquettes, l, h } : null;
        if (!etiquettes) {
          teinte = null;
          p.etat.textContent = "";
        } else {
          teinte = canevas(l, h);
          const t = teinte.getContext("2d");
          const image = t.createImageData(l, h);
          const valeurs = [[255, 255, 255], ...palette.map(rgb)];
          for (let k = 0; k < etiquettes.length; k++) {
            const [r, g, bl] = valeurs[etiquettes[k]] || valeurs[0];
            image.data[4 * k] = r; image.data[4 * k + 1] = g; image.data[4 * k + 2] = bl; image.data[4 * k + 3] = 255;
          }
          t.putImageData(image, 0, 0);
          p.etat.textContent = `aperçu : ${pluriel(palette.length, "couleur")} (${ms} ms)`;
        }
        p.composer();
      }, p.etat);
      majNuancier();
    },
    trait: (outil, points, taille) => (outil === "gommer" ? { effet: "gommer", forme: "trait", taille, points }
                                                          : { effet: "couleur", couleur, forme: "trait", taille, points }),
    lasso: (_outil, points) => [{ effet: "couleur", couleur, forme: "zone", points }],
    pipette: ([x, y]) => {
      if (!etiquettesApercu) return;
      const { etiquettes, l, h } = etiquettesApercu;
      const px = Math.floor((x / b.fond.width) * l), py = Math.floor((y / b.fond.height) * h);
      if (px < 0 || py < 0 || px >= l || py >= h) return;
      const e = etiquettes[py * l + px];
      if (e && palette[e - 1]) changerCouleur(palette[e - 1]);
    },
    appliquer: (ops) => b.appliquer(ops),
    refaire: () => b.refaire(),
    change: () => { majNuancier(); calcul.demander(); },
    composer: (ctx, x, y, l, h) => {
      ctx.globalCompositeOperation = "source-over";
      ctx.drawImage(b.fond, x, y, l, h, x, y, l, h);
      if (voirApercu && teinte) {
        // le dessin posé sur ses couleurs ; la photo garde sa luminosité
        ctx.globalCompositeOperation = mode === "photo" ? "color" : "multiply";
        const ex = teinte.width / b.fond.width, ey = teinte.height / b.fond.height;
        ctx.drawImage(teinte, x * ex, y * ey, l * ex, h * ey, x, y, l, h);
        ctx.globalCompositeOperation = "source-over";
      }
      if (voirTaches) ctx.drawImage(b.marques, x, y, l, h, x, y, l, h);
    },
    fermer: () => calcul?.fermer(),
  });
}
