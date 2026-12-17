// Retouche à la main : une fenêtre où l'on gomme l'image reçue par un nœud
// « Retouche à la main ». Chaque coup de gomme est une opération du réglage
// `operations` (voir moteur/noeuds/retouche.py et le type `retouche` de
// moteur/registre.py), ajoutée à la toile par `ed.modifier` : Annuler et
// Rétablir de la toile la défont, l'enregistrement suit.
//
// Ce qui est montré : les calques reçus, superposés dans leurs couleurs
// d'encre comme des encres qui se mélangent, avec du blanc là où ils sont
// effacés ; les zones effacées du calque visé sont hachurées de rouge.

import { el, notifier } from "./outils.js";
import { fenetre, ouvrir } from "./fenetres.js";
import { urlFichier } from "./api.js";

const UNITE = 10000;          // coordonnées en dix-millièmes de l'image (comme le moteur)
const COTE_TRAVAIL = 2000;    // côté le plus long des images montrées (px)
const POINTS_MAX = 40000;     // comme RETOUCHE_POINTS_MAX du moteur
const OPERATIONS_MAX = 3000;  // comme RETOUCHE_OPERATIONS_MAX
const TOUS = "";              // calque visé : tous
let tailleRetenue = null;     // taille de la gomme (px), d'une ouverture à l'autre

const OUTILS = [
  { id: "gomme", libelle: "Gomme", aide: "efface où tu passes" },
  { id: "restaurer", libelle: "Restaurer", aide: "rend ce qui était effacé, où tu passes" },
  { id: "lasso_effacer", libelle: "Lasso : effacer", aide: "efface la zone entourée" },
  { id: "lasso_garder", libelle: "Lasso : rendre", aide: "rend ce qui était effacé dans la zone entourée" },
  { id: "ne_garder_que", libelle: "Ne garder que", aide: "efface tout sauf les zones entourées (une ou plusieurs)" },
  { id: "deplacer", libelle: "Déplacer", aide: "glisse pour déplacer l'image ; molette ou deux doigts : zoom" },
];

const operations = (ed, id) => ed.toile.noeuds[id]?.reglages?.operations || [];
const nombrePoints = (ops) => ops.reduce((n, op) => n + (op.points ? op.points.length / 2 : 0), 0);
const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

// Calques reçus sur l'entrée du nœud, d'après les résultats des nœuds
// branchés : {calques: [{nom, url, hex}], perimes} ; {manquant} si un nœud
// d'avant n'a jamais été calculé ; {} sans flèche branchée.
export function calquesRecus(ed, id) {
  const liens = ed.toile.noeuds[id]?.entrees?.images || [];
  if (!liens.length) return {};
  const calques = [];
  const noms = new Set();
  let perimes = false;
  for (const lien of liens) {
    const etat = ed.etats[lien.noeud];
    const resultat = etat?.resultat;
    const sortie = resultat?.sorties?.[lien.port];
    if (!sortie) return { manquant: lien.noeud };
    if (etat.etat !== "a_jour") perimes = true;
    for (const calque of sortie) {
      // deux flèches qui apportent le même nom : renommé comme le fait le moteur (image, image_2…)
      let nom = calque.nom;
      for (let k = 2; noms.has(nom); k++) nom = `${calque.nom}_${k}`;
      noms.add(nom);
      calques.push({ nom, url: urlFichier(ed.id, lien.noeud, resultat.empreinte, calque.fichier),
                     hex: calque.meta?.encre?.hex || null });
    }
  }
  return { calques, perimes };
}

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
  if (op.forme === "tout") {
    ctx.fillRect(0, 0, largeur, hauteur);
    return;
  }
  const p = op.points;
  const x = (k) => (p[k] * largeur) / UNITE;
  const y = (k) => (p[k + 1] * hauteur) / UNITE;
  ctx.beginPath();
  if (op.forme === "zone") {
    ctx.moveTo(x(0), y(0));
    for (let k = 2; k < p.length; k += 2) ctx.lineTo(x(k), y(k));
    ctx.closePath();
    ctx.fill("evenodd");
    return;
  }
  const epaisseur = Math.max(1, (op.taille * largeur) / UNITE);
  if (p.length === 2) {
    ctx.arc(x(0), y(0), epaisseur / 2, 0, 2 * Math.PI);
    ctx.fill();
    return;
  }
  ctx.lineWidth = epaisseur;
  ctx.lineCap = ctx.lineJoin = "round";
  ctx.moveTo(x(0), y(0));
  for (let k = 2; k < p.length; k += 2) ctx.lineTo(x(k), y(k));
  ctx.stroke();
}

// Ramer-Douglas-Peucker sur une liste de points [x, y] : garde la forme à
// `tolerance` près (même unité que les points)
function simplifier(points, tolerance) {
  if (points.length < 3) return points;
  const garder = new Uint8Array(points.length);
  garder[0] = garder[points.length - 1] = 1;
  const pile = [[0, points.length - 1]];
  while (pile.length) {
    const [debut, fin] = pile.pop();
    const [ax, ay] = points[debut];
    const [bx, by] = points[fin];
    const longueur = Math.hypot(bx - ax, by - ay);
    let pire = -1;
    let ecart = tolerance;
    for (let k = debut + 1; k < fin; k++) {
      const [px, py] = points[k];
      // tracé refermé sur son départ (lasso) : la distance au point de départ
      const d = longueur > 1e-9 ? Math.abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / longueur
                                : Math.hypot(px - ax, py - ay);
      if (d > ecart) { ecart = d; pire = k; }
    }
    if (pire >= 0) {
      garder[pire] = 1;
      pile.push([debut, pire], [pire, fin]);
    }
  }
  return points.filter((_, k) => garder[k]);
}

// Plus petite boîte qui contient a (ou rien) et b
function unir(a, b) {
  return a ? { x0: Math.min(a.x0, b.x0), y0: Math.min(a.y0, b.y0), x1: Math.max(a.x1, b.x1), y1: Math.max(a.y1, b.y1) } : b;
}

function canevas(largeur, hauteur) {
  return el("canvas", { width: largeur, height: hauteur });
}

function chargerImage(url) {
  return new Promise((resoudre, rejeter) => {
    const image = new Image();
    image.onload = () => resoudre(image);
    image.onerror = () => rejeter(new Error(`image illisible : ${url}`));
    image.src = url;
  });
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
  const plusieurs = calques.length > 1;
  let outil = "gomme";
  let cible = TOUS;
  let voirOriginal = false;
  let hachures = true;
  let faits = 0;     // modifications faites dans cette fenêtre (Annuler s'arrête là)
  let defaits = 0;   // annulées dans cette fenêtre (Rétablir les refait)

  // --- éléments ---
  const zone = el("div", { class: "retouche-zone" });
  const ecran = el("canvas", { class: "retouche-ecran", "aria-label": "image à retoucher" });
  const etat = el("p", { class: "discret retouche-etat" }, "chargement des images…");
  zone.append(ecran);
  const boutonsOutils = OUTILS.map((o) => el("button", {
    class: "outil-retouche", title: o.aide, "aria-pressed": String(o.id === outil),
    onclick: () => { outil = o.id; boutonsOutils.forEach((b, k) => b.setAttribute("aria-pressed", String(OUTILS[k].id === outil))); dessinerEcran(); },
  }, o.libelle));
  const taille = el("input", { type: "range", min: 1, max: 100, step: 1, value: 20, "aria-label": "taille de la gomme" });
  const texteTaille = el("span", { class: "discret retouche-taille" });
  const choixCible = el("select", { "aria-label": "couche retouchée", onchange: (e) => {
    cible = e.target.value;
    composer();
  } }, el("option", { value: TOUS }, "toutes les couches"),
  ...calques.map((c) => el("option", { value: c.nom }, c.nom)));
  const boutonAnnuler = el("button", { title: "annuler le dernier coup de gomme (Ctrl+Z)", onclick: () => annuler() }, "↶ Annuler");
  const boutonRetablir = el("button", { title: "rétablir (Ctrl+Maj+Z)", onclick: () => retablir() }, "↷ Rétablir");
  const caseHachures = el("input", { type: "checkbox", checked: true, onchange: (e) => { hachures = e.target.checked; dessinerEcran(); } });
  const caseOriginal = el("input", { type: "checkbox", onchange: (e) => { voirOriginal = e.target.checked; composer(); } });
  const resume = el("span", { class: "discret" });
  const fond = fenetre("retouche", "Retouche à la main",
    el("div", { class: "retouche-barre" },
      el("div", { class: "retouche-groupe", role: "group", "aria-label": "outil" }, boutonsOutils),
      el("label", { class: "retouche-groupe" }, "taille", taille, texteTaille),
      plusieurs ? el("label", { class: "retouche-groupe" }, "couche", choixCible) : null,
      el("div", { class: "retouche-groupe" },
        el("button", { title: "efface toute la couche visée (Annuler le défait)", onclick: () => ajouter([
          { effet: "effacer", forme: "tout", calque: cible }]) }, "Tout effacer"),
        el("button", { title: "rend toute la couche visée", onclick: () => ajouter([
          { effet: "garder", forme: "tout", calque: cible }]) }, "Tout rendre"),
        el("button", { title: "toute l'image dans la fenêtre", onclick: () => { ajuster(); dessinerEcran(); } }, "⤢ Ajuster"))),
    zone,
    el("div", { class: "retouche-pied" },
      el("label", {}, caseHachures, " zones effacées hachurées"),
      el("label", {}, caseOriginal, " voir sans la retouche"),
      resume, etat,
      el("div", { class: "retouche-fin" }, boutonAnnuler, boutonRetablir,
        el("button", { class: "principal", onclick: () => fond.fermer(null) }, "Fermer"))));

  // --- images de travail ---
  let largeur = 0, hauteur = 0, largeurReelle = 1;
  const teintes = new Map();   // calque -> canevas : le calque dans sa couleur d'encre, sur blanc
  const masques = new Map();   // TOUS et chaque calque -> canevas : blanc opaque là où c'est effacé
  let compose = null, temporaire = null, voile = null, motif = null;
  const vue = { zoom: 1, x: 0, y: 0 };

  const toutesLesCles = () => [TOUS, ...calques.map((c) => c.nom)];
  const clesVisees = (calque) => (calque === TOUS ? toutesLesCles() : [calque]);

  const refaireMasques = () => {
    for (const masque of masques.values()) masque.getContext("2d").clearRect(0, 0, largeur, hauteur);
    for (const op of operations(ed, id)) {
      for (const cle of clesVisees(op.calque)) {
        if (masques.has(cle)) dessinerOperation(masques.get(cle).getContext("2d"), op, largeur, hauteur);
      }
    }
  };

  // Redessins regroupés à l'image suivante de l'écran. `composer(boite)` :
  // les calques sont à recomposer dans cette boîte (coordonnées de travail),
  // dans toute l'image sans boîte ; `dessinerEcran` : la vue seulement. Un
  // coup de gomme ne recompose que les environs du pinceau.
  let aComposer = null, prevu = false;
  const rafraichir = (boite) => {
    if (boite !== undefined) aComposer = unir(aComposer, boite || { x0: 0, y0: 0, x1: largeur, y1: hauteur });
    if (prevu) return;
    prevu = true;
    requestAnimationFrame(() => {
      prevu = false;
      if (aComposer) { const b = aComposer; aComposer = null; composerMaintenant(b); }
      dessinerMaintenant();
    });
  };
  const composer = (boite = null) => rafraichir(boite);
  const dessinerEcran = () => rafraichir(undefined);

  // Les calques superposés, avec leurs retouches (blanc), multipliés sur du blanc
  const composerMaintenant = (boite) => {
    if (!compose) return;
    const x = Math.max(0, Math.floor(boite.x0)), y = Math.max(0, Math.floor(boite.y0));
    const l = Math.min(largeur, Math.ceil(boite.x1)) - x, h = Math.min(hauteur, Math.ceil(boite.y1)) - y;
    if (l <= 0 || h <= 0) return;
    const ctx = compose.getContext("2d");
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
    ctx.globalCompositeOperation = "source-over";
    ctx.globalAlpha = 1;
  };

  // Boîte (coordonnées de travail) d'une opération ; null : toute l'image
  const boiteOperation = (op) => {
    if (op.forme === "tout") return null;
    const marge = op.forme === "trait" ? Math.max(1, (op.taille * largeur) / UNITE) / 2 + 2 : 2;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let k = 0; k < op.points.length; k += 2) {
      const x = (op.points[k] * largeur) / UNITE, y = (op.points[k + 1] * hauteur) / UNITE;
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
    return { x0: x0 - marge, y0: y0 - marge, x1: x1 + marge, y1: y1 + marge };
  };
  // Opérations dessinées sur les masques qu'elles visent ; leur boîte commune
  const appliquer = (ops) => {
    let boite;
    for (const op of ops) {
      for (const cle of clesVisees(op.calque)) {
        if (masques.has(cle)) dessinerOperation(masques.get(cle).getContext("2d"), op, largeur, hauteur);
      }
      const b = boiteOperation(op);
      boite = boite === null || b === null ? null : unir(boite, b);
    }
    return boite ?? null;
  };

  // --- écran : image, hachures, trait ou lasso en cours, pinceau ---
  let survol = null;   // point de l'écran sous la souris
  let lasso = null;    // points (coordonnées de travail) du lasso en cours
  const dessinerMaintenant = () => {
    const ratio = window.devicePixelRatio || 1;
    const ctx = ecran.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, ecran.width, ecran.height);
    if (!compose) return;
    ctx.setTransform(ratio * vue.zoom, 0, 0, ratio * vue.zoom, ratio * vue.x, ratio * vue.y);
    ctx.imageSmoothingEnabled = vue.zoom < 2;
    ctx.drawImage(compose, 0, 0);
    ctx.strokeStyle = "rgb(0 0 0 / 25%)";
    ctx.lineWidth = 1 / vue.zoom;
    ctx.strokeRect(0, 0, largeur, hauteur);
    if (hachures) {
      const v = voile.getContext("2d");
      v.setTransform(1, 0, 0, 1, 0, 0);
      v.globalCompositeOperation = "source-over";
      v.clearRect(0, 0, voile.width, voile.height);
      v.setTransform(ratio * vue.zoom, 0, 0, ratio * vue.zoom, ratio * vue.x, ratio * vue.y);
      v.imageSmoothingEnabled = vue.zoom < 2;
      v.drawImage(masques.get(cible), 0, 0);
      v.setTransform(1, 0, 0, 1, 0, 0);
      v.globalCompositeOperation = "source-in";
      v.fillStyle = motif;
      v.fillRect(0, 0, voile.width, voile.height);
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.drawImage(voile, 0, 0);
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    if (lasso?.length > 1) {
      ctx.beginPath();
      lasso.forEach(([x, y], k) => (k ? ctx.lineTo : ctx.moveTo).call(ctx, x * vue.zoom + vue.x, y * vue.zoom + vue.y));
      ctx.closePath();
      ctx.setLineDash([6, 4]);
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#000";
      ctx.stroke();
      ctx.lineDashOffset = 5;
      ctx.strokeStyle = "#fff";
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.lineDashOffset = 0;
    } else if (survol && (outil === "gomme" || outil === "restaurer")) {
      const rayon = Math.max(2, (epaisseurTravail() * vue.zoom) / 2);
      ctx.beginPath();
      ctx.arc(survol.x, survol.y, rayon, 0, 2 * Math.PI);
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#fff";
      ctx.stroke();
      ctx.lineWidth = 1;
      ctx.strokeStyle = outil === "gomme" ? "#c2334d" : "#2e7d4f";
      ctx.stroke();
    }
  };

  const redimensionner = () => {
    const ratio = window.devicePixelRatio || 1;
    const boite = zone.getBoundingClientRect();
    ecran.width = voile.width = Math.max(1, Math.round(boite.width * ratio));
    ecran.height = voile.height = Math.max(1, Math.round(boite.height * ratio));
    ecran.style.width = `${boite.width}px`;
    ecran.style.height = `${boite.height}px`;
  };
  const ajuster = () => {
    const boite = zone.getBoundingClientRect();
    vue.zoom = Math.min((boite.width - 24) / largeur, (boite.height - 24) / hauteur) || 1;
    vue.x = (boite.width - largeur * vue.zoom) / 2;
    vue.y = (boite.height - hauteur * vue.zoom) / 2;
  };

  // --- taille de la gomme : en pixels de l'image reçue ---
  const tailleUnites = () => Math.max(1, Math.round((Number(taille.value) / largeurReelle) * UNITE));
  const epaisseurTravail = () => Math.max(1, (tailleUnites() * largeur) / UNITE);
  const majTaille = () => { texteTaille.textContent = `${taille.value} px`; };
  taille.addEventListener("input", () => { tailleRetenue = Number(taille.value); majTaille(); dessinerEcran(); });

  // --- opérations ---
  const majBoutons = () => {
    boutonAnnuler.disabled = faits <= 0;
    boutonRetablir.disabled = defaits <= 0 || !ed.avenir.length;
    const ops = operations(ed, id);
    resume.textContent = resumeRetouche(ops);
  };
  // `dejaDessinees` : le trait est déjà sur les masques (dessiné en le traçant)
  const ajouter = (nouvelles, dejaDessinees = false) => {
    const ops = operations(ed, id);
    if (ops.length + nouvelles.length > OPERATIONS_MAX
        || nombrePoints(ops) + nombrePoints(nouvelles) > POINTS_MAX) {
      notifier("Retouche trop détaillée pour un seul nœud : ajoute un autre nœud « Retouche à la main » après celui-ci.", true);
      refaireMasques();
      composer();
      return;
    }
    ed.modifier((toile) => {
      const noeud = toile.noeuds[id];
      noeud.reglages = { ...noeud.reglages, operations: [...(noeud.reglages?.operations || []), ...nouvelles] };
    }, { redessiner: false });
    faits++;
    defaits = 0;
    if (!dejaDessinees) composer(appliquer(nouvelles));
    majBoutons();
  };
  const annuler = () => {
    if (faits <= 0) return;
    if (!ed.historique.length) { faits = 0; majBoutons(); return; }
    ed.annuler();
    faits--;
    defaits++;
    refaireMasques();
    composer();
    majBoutons();
  };
  const retablir = () => {
    if (defaits <= 0 || !ed.avenir.length) return;
    ed.retablir();
    faits++;
    defaits--;
    refaireMasques();
    composer();
    majBoutons();
  };

  // --- pointeurs : dessiner, entourer, déplacer, zoomer ---
  const pointeurs = new Map();   // pointerId -> {x, y} (écran)
  let geste = null;              // {type: "trait" | "lasso" | "deplacer" | "pincer", …}
  const local = (e) => {
    const boite = ecran.getBoundingClientRect();
    return { x: e.clientX - boite.left, y: e.clientY - boite.top };
  };
  const versTravail = ({ x, y }) => [(x - vue.x) / vue.zoom, (y - vue.y) / vue.zoom];
  const borne = (v) => Math.min(2 * UNITE, Math.max(-UNITE, Math.round(v)));  // bornes du serveur
  const enUnites = ([x, y]) => [borne((x / largeur) * UNITE), borne((y / hauteur) * UNITE)];

  const commencerPincement = () => {
    const [a, b] = [...pointeurs.values()];
    geste = { type: "pincer", distance: Math.hypot(b.x - a.x, b.y - a.y) || 1, zoom: vue.zoom,
              centre: versTravail({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }) };
  };
  const abandonnerTrait = () => {
    if (geste?.type === "trait") { refaireMasques(); composer(); }
    lasso = null;
  };

  ecran.addEventListener("pointerdown", (e) => {
    if (!compose) return;
    ecran.setPointerCapture(e.pointerId);
    pointeurs.set(e.pointerId, local(e));
    if (pointeurs.size === 2) {   // deuxième doigt : on zoome, le trait commencé est abandonné
      abandonnerTrait();
      commencerPincement();
      return;
    }
    if (pointeurs.size > 2) return;
    const p = local(e);
    if (e.button === 1 || e.button === 2 || outil === "deplacer" || espace) {
      geste = { type: "deplacer", depart: p, x: vue.x, y: vue.y };
      return;
    }
    if (e.button !== 0) return;
    const point = versTravail(p);
    if (outil === "gomme" || outil === "restaurer") {
      const effet = outil === "gomme" ? "effacer" : "garder";
      geste = { type: "trait", effet, points: [point] };
      composer(appliquer([{ effet, forme: "trait", calque: cible, taille: tailleUnites(), points: enUnites(point) }]));
    } else {
      geste = { type: "lasso" };
      lasso = [point];
      dessinerEcran();
    }
  });

  ecran.addEventListener("pointermove", (e) => {
    const p = local(e);
    if (e.pointerType === "mouse") survol = p;
    if (!pointeurs.has(e.pointerId)) { dessinerEcran(); return; }
    pointeurs.set(e.pointerId, p);
    if (geste?.type === "pincer" && pointeurs.size === 2) {
      const [a, b] = [...pointeurs.values()];
      vue.zoom = Math.min(40, Math.max(0.02, geste.zoom * (Math.hypot(b.x - a.x, b.y - a.y) / geste.distance)));
      const centre = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      vue.x = centre.x - geste.centre[0] * vue.zoom;
      vue.y = centre.y - geste.centre[1] * vue.zoom;
    } else if (geste?.type === "deplacer") {
      vue.x = geste.x + p.x - geste.depart.x;
      vue.y = geste.y + p.y - geste.depart.y;
    } else if (geste?.type === "trait") {
      const point = versTravail(p);
      const dernier = geste.points[geste.points.length - 1];
      if (Math.hypot(point[0] - dernier[0], point[1] - dernier[1]) * vue.zoom < 1.5) return;
      geste.points.push(point);
      // le morceau de trait, dessiné tout de suite ; l'opération entière est refaite au lâcher
      composer(appliquer([{ effet: geste.effet, forme: "trait", calque: cible, taille: tailleUnites(),
                            points: [...enUnites(dernier), ...enUnites(point)] }]));
      return;
    } else if (geste?.type === "lasso") {
      const point = versTravail(p);
      const dernier = lasso[lasso.length - 1];
      if (Math.hypot(point[0] - dernier[0], point[1] - dernier[1]) * vue.zoom >= 3) lasso.push(point);
    }
    dessinerEcran();
  });

  const lacher = (e, garder) => {
    if (!pointeurs.has(e.pointerId)) return;
    pointeurs.delete(e.pointerId);
    if (geste?.type === "pincer") {
      // un doigt reste posé : il ne dessine pas
      geste = pointeurs.size ? { type: "attente" } : null;
      dessinerEcran();
      return;
    }
    const fini = geste;
    geste = null;
    if (!garder || !fini) { abandonnerTrait(); dessinerEcran(); return; }
    if (fini.type === "trait") {
      // points simplifiés à un huitième de l'épaisseur près
      const points = simplifier(fini.points, Math.max(0.5, epaisseurTravail() / 8)).flatMap(enUnites);
      ajouter([{ effet: fini.effet, forme: "trait", calque: cible, taille: tailleUnites(), points }], true);
    } else if (fini.type === "lasso") {
      const points = simplifier(lasso, Math.max(0.5, 1 / vue.zoom));
      lasso = null;
      if (points.length < 3) { dessinerEcran(); return; }
      const zoneEntouree = { forme: "zone", calque: cible, points: points.flatMap(enUnites) };
      if (outil === "lasso_effacer") ajouter([{ effet: "effacer", ...zoneEntouree }]);
      else if (outil === "lasso_garder") ajouter([{ effet: "garder", ...zoneEntouree }]);
      else {
        // ne garder que : tout effacer d'abord, la première fois, puis rendre la zone
        const dejaEfface = operations(ed, id).some((op) => op.effet === "effacer" && op.forme === "tout"
                                                          && op.calque === cible);
        ajouter([...(dejaEfface ? [] : [{ effet: "effacer", forme: "tout", calque: cible }]),
                 { effet: "garder", ...zoneEntouree }]);
      }
    } else {
      dessinerEcran();
    }
  };
  ecran.addEventListener("pointerup", (e) => lacher(e, true));
  ecran.addEventListener("pointercancel", (e) => lacher(e, false));
  ecran.addEventListener("pointerleave", (e) => {
    if (e.pointerType === "mouse") { survol = null; dessinerEcran(); }
  });
  ecran.addEventListener("contextmenu", (e) => e.preventDefault());
  ecran.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = local(e);
    const avant = versTravail(p);
    vue.zoom = Math.min(40, Math.max(0.02, vue.zoom * Math.pow(1.0015, -e.deltaY * (e.deltaMode ? 30 : 1))));
    vue.x = p.x - avant[0] * vue.zoom;
    vue.y = p.y - avant[1] * vue.zoom;
    dessinerEcran();
  }, { passive: false });

  // Ctrl+Z / Ctrl+Maj+Z, espace pour déplacer à la souris, [ et ] pour la taille
  let espace = false;
  const touches = (e) => {
    if (e.target instanceof Element && e.target.closest("input[type=text], textarea, select")) return;
    const ctrl = e.ctrlKey || e.metaKey;
    const touche = e.key.toLowerCase();
    if (ctrl && touche === "z" && !e.shiftKey) annuler();
    else if (ctrl && (touche === "y" || (touche === "z" && e.shiftKey))) retablir();
    else if (e.key === " ") espace = true;
    else if (e.key === "[" || e.key === "]") {
      const valeur = e.key === "[" ? Number(taille.value) / 1.25 : Number(taille.value) * 1.25 + 1;
      taille.value = String(Math.max(1, Math.round(valeur)));
      tailleRetenue = Number(taille.value);
      majTaille();
      dessinerEcran();
    }
    else return;
    e.preventDefault();
  };
  const relache = (e) => { if (e.key === " ") espace = false; };
  document.addEventListener("keydown", touches);
  document.addEventListener("keyup", relache);
  const observateur = new ResizeObserver(() => { if (compose) { redimensionner(); dessinerEcran(); } });

  const fermeture = ouvrir(fond, () => {
    document.removeEventListener("keydown", touches);
    document.removeEventListener("keyup", relache);
    observateur.disconnect();
    ed.selectionChangee();  // le résumé des retouches du panneau
  });
  majBoutons();

  // --- chargement des calques ---
  try {
    const images = await Promise.all(calques.map((c) => chargerImage(c.url)));
    largeurReelle = images[0].naturalWidth;
    const echelle = Math.min(1, COTE_TRAVAIL / Math.max(images[0].naturalWidth, images[0].naturalHeight));
    largeur = Math.max(1, Math.round(images[0].naturalWidth * echelle));
    hauteur = Math.max(1, Math.round(images[0].naturalHeight * echelle));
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
    compose = canevas(largeur, hauteur);
    temporaire = canevas(largeur, hauteur);
    voile = canevas(1, 1);
    motif = motifHachures(voile.getContext("2d"));
    taille.max = String(Math.max(20, Math.round(largeurReelle / 4)));
    taille.value = String(tailleRetenue || Math.max(2, Math.round(largeurReelle / 60)));
    majTaille();
    etat.textContent = recus.perimes
      ? "Image du dernier calcul : les nœuds d'avant ont changé depuis, calcule-les pour retoucher la nouvelle." : "";
    redimensionner();
    ajuster();
    refaireMasques();
    composer();
    observateur.observe(zone);
  } catch (e) {
    etat.textContent = e.message;
    etat.classList.add("erreur");
  }
  return fermeture;
}
