// Retouche à la main : une fenêtre (voir peinture.js) où l'on gomme l'image
// reçue par un nœud « Retouche à la main ». Chaque coup de gomme est une
// opération du réglage `operations` (voir moteur/noeuds/retouche.py et le
// type `retouche` de moteur/registre.py).
//
// Ce qui est montré : les calques reçus, superposés dans leurs couleurs
// d'encre comme des encres qui se mélangent, avec du blanc là où ils sont
// effacés ; les zones effacées du calque visé sont hachurées de rouge.

import { el, notifier } from "./outils.js";
import { calquesRecus, canevas, ouvrirPeinture, pluriel, tracerOperation, unir } from "./peinture.js";

export { calquesRecus };

const TOUS = "";              // calque visé : tous

const OUTILS = [
  { id: "gomme", libelle: "Gomme", aide: "efface où tu passes", geste: "trait", couleur: "#c2334d" },
  { id: "restaurer", libelle: "Restaurer", aide: "rend ce qui était effacé, où tu passes", geste: "trait", couleur: "#2e7d4f" },
  { id: "lasso_effacer", libelle: "Lasso : effacer", aide: "efface la zone entourée", geste: "lasso" },
  { id: "lasso_garder", libelle: "Lasso : rendre", aide: "rend ce qui était effacé dans la zone entourée", geste: "lasso" },
  { id: "ne_garder_que", libelle: "Ne garder que", aide: "efface tout sauf les zones entourées (une ou plusieurs)", geste: "lasso" },
  { id: "deplacer", libelle: "Déplacer", aide: "glisse pour déplacer l'image ; molette ou deux doigts : zoom", geste: "deplacer" },
];

// « 3 retouches (2 sur toutes les couches, 1 sur couleur2_1f4e9a) »
export function resumeRetouche(ops) {
  if (!ops.length) return "aucune retouche";
  const parCalque = new Map();
  for (const op of ops) parCalque.set(op.calque, (parCalque.get(op.calque) || 0) + 1);
  if (parCalque.size === 1 && parCalque.has(TOUS)) return pluriel(ops.length, "retouche");
  const detail = [...parCalque].map(([calque, n]) => `${n} sur ${calque === TOUS ? "toutes les couches" : calque}`);
  return `${pluriel(ops.length, "retouche")} (${detail.join(", ")})`;
}

// --- dessin d'une opération sur un masque (blanc opaque : effacé) ------------------
function dessinerOperation(ctx, op, largeur, hauteur) {
  ctx.globalCompositeOperation = op.effet === "effacer" ? "source-over" : "destination-out";
  ctx.fillStyle = ctx.strokeStyle = "#fff";
  tracerOperation(ctx, op, largeur, hauteur);
}

// Hachures rouges, dessinées dans l'espace de l'écran
function motifHachures(ctx) {
  const motif = canevas(10, 10);
  const c = motif.getContext("2d");
  c.fillStyle = "rgb(220 30 50 / 18%)";
  c.fillRect(0, 0, 10, 10);
  c.strokeStyle = "rgb(220 30 50 / 85%)";
  c.lineWidth = 2;
  c.beginPath();
  c.moveTo(-2, 12); c.lineTo(12, -2);
  c.moveTo(-2, 2); c.lineTo(2, -2);
  c.moveTo(8, 12); c.lineTo(12, 8);
  c.stroke();
  return ctx.createPattern(motif, "repeat");
}

// --- la fenêtre ------------------------------------------------------------------------
export async function ouvrirRetouche(ed, id) {
  const recus = calquesRecus(ed, id);
  if (!recus.calques) {
    notifier(recus.manquant ? "Calcule d'abord les nœuds d'avant : l'image à retoucher n'existe pas encore."
                            : "Branche d'abord une image sur ce nœud.", true);
    return;
  }
  const calques = recus.calques;
  const operations = () => ed.toile.noeuds[id]?.reglages?.operations || [];
  let cible = TOUS;
  let voirOriginal = false;
  let hachures = true;
  let largeur = 0, hauteur = 0;
  const teintes = new Map();   // calque -> canevas : le calque dans sa couleur d'encre, sur blanc
  const masques = new Map();   // TOUS et chaque calque -> canevas : blanc opaque là où c'est effacé
  let temporaire = null, voile = null, motif = null;
  let peinture = null;

  const toutesLesCles = () => [TOUS, ...calques.map((c) => c.nom)];
  const clesVisees = (calque) => (calque === TOUS ? toutesLesCles() : [calque]);
  const choixCible = el("select", { "aria-label": "couche retouchée", onchange: (e) => {
    cible = e.target.value;
    peinture.composer();
  } }, el("option", { value: TOUS }, "toutes les couches"),
  ...calques.map((c) => el("option", { value: c.nom }, c.nom)));

  return ouvrirPeinture(ed, id, {
    titre: "Retouche à la main",
    cle: "operations",
    calques,
    perimes: recus.perimes,
    outils: OUTILS,
    trop: "Retouche trop détaillée pour un seul nœud : ajoute un autre nœud « Retouche à la main » après celui-ci.",
    resume: resumeRetouche,

    barre: (p) => {
      peinture = p;  // appelée la première, à la construction de la fenêtre
      return [
        calques.length > 1 ? el("label", { class: "peinture-groupe" }, "couche", choixCible) : null,
        el("div", { class: "peinture-groupe" },
          el("button", { title: "efface toute la couche visée (Annuler le défait)", onclick: () => p.ajouter([
            { effet: "effacer", forme: "tout", calque: cible }]) }, "Tout effacer"),
          el("button", { title: "rend toute la couche visée", onclick: () => p.ajouter([
            { effet: "garder", forme: "tout", calque: cible }]) }, "Tout rendre")),
      ];
    },
    pied: (p) => [
      el("label", {}, el("input", { type: "checkbox", checked: true,
        onchange: (e) => { hachures = e.target.checked; p.dessinerEcran(); } }), " zones effacées hachurées"),
      el("label", {}, el("input", { type: "checkbox",
        onchange: (e) => { voirOriginal = e.target.checked; p.composer(); } }), " voir sans la retouche"),
    ],

    preparer: (p, images) => {
      largeur = p.largeur;
      hauteur = p.hauteur;
      calques.forEach((c, k) => {
        // posé sur du blanc (le papier), puis teinté de son encre : le blanc reste blanc, le noir prend sa couleur
        const teinte = canevas(largeur, hauteur);
        const ctx = teinte.getContext("2d");
        ctx.fillStyle = "#fff";
        ctx.fillRect(0, 0, largeur, hauteur);
        ctx.drawImage(images[k], 0, 0, largeur, hauteur);
        if (c.hex) {
          ctx.globalCompositeOperation = "screen";
          ctx.fillStyle = c.hex;
          ctx.fillRect(0, 0, largeur, hauteur);
        }
        teintes.set(c.nom, teinte);
      });
      for (const cle of toutesLesCles()) masques.set(cle, canevas(largeur, hauteur));
      temporaire = canevas(largeur, hauteur);
      voile = canevas(1, 1);
      motif = motifHachures(voile.getContext("2d"));
    },

    trait: (outil, points, taille) => ({ effet: outil === "gomme" ? "effacer" : "garder", forme: "trait",
                                         calque: cible, taille, points }),
    lasso: (outil, points) => {
      const zoneEntouree = { forme: "zone", calque: cible, points };
      if (outil === "lasso_effacer") return [{ effet: "effacer", ...zoneEntouree }];
      if (outil === "lasso_garder") return [{ effet: "garder", ...zoneEntouree }];
      // ne garder que : tout effacer d'abord, la première fois, puis rendre la zone
      const dejaEfface = operations().some((op) => op.effet === "effacer" && op.forme === "tout" && op.calque === cible);
      return [...(dejaEfface ? [] : [{ effet: "effacer", forme: "tout", calque: cible }]),
              { effet: "garder", ...zoneEntouree }];
    },

    // opérations dessinées sur les masques qu'elles visent ; leur boîte commune
    appliquer: (ops) => {
      let boite;
      for (const op of ops) {
        for (const cle of clesVisees(op.calque)) {
          if (masques.has(cle)) dessinerOperation(masques.get(cle).getContext("2d"), op, largeur, hauteur);
        }
        const b = peinture.boiteOperation(op);
        boite = boite === null || b === null ? null : unir(boite, b);
      }
      return boite ?? null;
    },
    refaire: () => {
      for (const masque of masques.values()) masque.getContext("2d").clearRect(0, 0, largeur, hauteur);
      for (const op of operations()) {
        for (const cle of clesVisees(op.calque)) {
          if (masques.has(cle)) dessinerOperation(masques.get(cle).getContext("2d"), op, largeur, hauteur);
        }
      }
    },

    // les calques superposés, avec leurs retouches (blanc), multipliés sur du blanc
    composer: (ctx, x, y, l, h) => {
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 1;
      ctx.fillStyle = "#fff";
      ctx.fillRect(x, y, l, h);
      const tmp = temporaire.getContext("2d");
      for (const c of calques) {
        tmp.globalCompositeOperation = "source-over";
        tmp.drawImage(teintes.get(c.nom), x, y, l, h, x, y, l, h);
        if (!voirOriginal) tmp.drawImage(masques.get(c.nom), x, y, l, h, x, y, l, h);
        ctx.globalCompositeOperation = "multiply";
        // une couche visée : les autres pâlies
        ctx.globalAlpha = cible === TOUS || cible === c.nom ? 1 : 0.3;
        ctx.drawImage(temporaire, x, y, l, h, x, y, l, h);
      }
    },

    // les zones effacées de la couche visée, hachurées (motif fixe à l'écran)
    surcouche: (ctx, p) => {
      if (!hachures) return;
      const { zoom, x, y } = p.vue;
      const ratio = p.ratio;
      if (voile.width !== ctx.canvas.width || voile.height !== ctx.canvas.height) {
        voile.width = ctx.canvas.width;
        voile.height = ctx.canvas.height;
      }
      const v = voile.getContext("2d");
      v.setTransform(1, 0, 0, 1, 0, 0);
      v.globalCompositeOperation = "source-over";
      v.clearRect(0, 0, voile.width, voile.height);
      v.setTransform(ratio * zoom, 0, 0, ratio * zoom, ratio * x, ratio * y);
      v.imageSmoothingEnabled = zoom < 2;
      v.drawImage(masques.get(cible), 0, 0);
      v.setTransform(1, 0, 0, 1, 0, 0);
      v.globalCompositeOperation = "source-in";
      v.fillStyle = motif;
      v.fillRect(0, 0, voile.width, voile.height);
      ctx.drawImage(voile, 0, 0);
    },
  });
}
