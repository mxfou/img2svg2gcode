// Fenêtre de peinture commune à la retouche à la main, au détourage par
// marques et à la colorisation par taches : l'image reçue par le nœud, un
// pinceau et un lasso, le zoom (molette, deux doigts) et le déplacement.
// Chaque geste devient une ou plusieurs opérations du réglage `config.cle`
// (voir les types retouche, marques et taches de moteur/registre.py),
// ajoutées à la toile par `ed.modifier` : Annuler et Rétablir de la toile
// les défont, l'enregistrement suit.
//
// Ce que montre la fenêtre, et ce que deviennent les gestes, est propre à
// chaque nœud (`config`, voir ouvrirPeinture).

import { el, notifier } from "./outils.js";
import { fenetre, ouvrir } from "./fenetres.js";
import { urlFichier } from "./api.js";

export const UNITE = 10000;          // coordonnées en dix-millièmes de l'image (comme le moteur)
const COTE_TRAVAIL = 2000;           // côté le plus long des images montrées (px)
const POINTS_MAX = 40000;            // comme RETOUCHE_POINTS_MAX du moteur
const OPERATIONS_MAX = 3000;         // comme RETOUCHE_OPERATIONS_MAX
let tailleRetenue = null;            // taille du pinceau (px), d'une ouverture à l'autre

const nombrePoints = (ops) => ops.reduce((n, op) => n + (op.points ? op.points.length / 2 : 0), 0);
export const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

// Calques reçus sur l'entrée `port` du nœud, d'après les résultats des nœuds
// branchés : {calques: [{nom, url, hex}], perimes} ; {manquant} si un nœud
// d'avant n'a jamais été calculé ; {} sans flèche branchée.
export function calquesRecus(ed, id, port = "images") {
  const liens = ed.toile.noeuds[id]?.entrees?.[port] || [];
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

// Une opération peinte sur `ctx` (remplissage et mode de composition déjà
// choisis), pour une image de `largeur` × `hauteur`, comme le fait le moteur
export function tracerOperation(ctx, op, largeur, hauteur) {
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
export function unir(a, b) {
  return a ? { x0: Math.min(a.x0, b.x0), y0: Math.min(a.y0, b.y0), x1: Math.max(a.x1, b.x1), y1: Math.max(a.y1, b.y1) } : b;
}

export function canevas(largeur, hauteur) {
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

// --- la fenêtre ------------------------------------------------------------------------
// `config` :
//   titre, cle (réglage des opérations), calques ([{nom, url, hex}] à charger),
//   perimes (les nœuds d'avant ont changé : on montre l'ancienne image),
//   outils ([{id, libelle, aide, geste: "trait" | "lasso" | "pipette" | "deplacer",
//            couleur: du cercle du pinceau}]), outil (celui du départ),
//   barre(p), pied(p) : éléments ajoutés à la barre d'outils et au pied,
//   preparer(p, images) : après le chargement (p.largeur, p.hauteur : taille de travail),
//   trait(outil, points, taille) : l'opération d'un trait (points en unités),
//   lasso(outil, points) : les opérations d'une zone entourée,
//   pipette(point) : point de travail touché avec l'outil pipette,
//   appliquer(ops) : opérations dessinées sur les images du nœud → boîte à recomposer (null : tout),
//   refaire() : toutes les opérations redessinées (après Annuler…),
//   composer(ctx, x, y, l, h) : l'image montrée, dans cette boîte (ctx : celui de travail),
//   surcouche(ctx, p) : dessiné par-dessus, dans l'espace de l'écran (pixels de l'appareil),
//   resume(ops), change() : après chaque ajout ou retrait d'opérations,
//   trop : message quand les limites sont atteintes.
// `p` (passé aux fonctions) : largeur, hauteur, largeurReelle, vue, ratio, outil,
//   operations(), ajouter(ops), composer(boite), dessinerEcran(), boiteOperation(op), etat.
export async function ouvrirPeinture(ed, id, config) {
  const outils = config.outils;
  let outil = config.outil || outils[0].id;
  let faits = 0;     // modifications faites dans cette fenêtre (Annuler s'arrête là)
  let defaits = 0;   // annulées dans cette fenêtre (Rétablir les refait)
  const operations = () => ed.toile.noeuds[id]?.reglages?.[config.cle] || [];
  const outilCourant = () => outils.find((o) => o.id === outil);

  const p = {
    largeur: 0, hauteur: 0, largeurReelle: 1,
    vue: { zoom: 1, x: 0, y: 0 },
    get ratio() { return window.devicePixelRatio || 1; },
    get outil() { return outil; },
    operations,
  };

  // --- éléments ---
  const zone = el("div", { class: "peinture-zone" });
  const ecran = el("canvas", { class: "peinture-ecran", "aria-label": "image à peindre" });
  const etat = el("p", { class: "discret peinture-etat" }, "chargement des images…");
  p.etat = etat;
  zone.append(ecran);
  const boutonsOutils = outils.map((o) => el("button", {
    class: "outil-peinture", title: o.aide, "aria-pressed": String(o.id === outil),
    onclick: () => choisirOutil(o.id),
  }, o.libelle));
  const choisirOutil = (nouveau) => {
    outil = nouveau;
    boutonsOutils.forEach((b, k) => b.setAttribute("aria-pressed", String(outils[k].id === outil)));
    dessinerEcran();
  };
  p.choisirOutil = choisirOutil;
  const taille = el("input", { type: "range", min: 1, max: 100, step: 1, value: 20, "aria-label": "taille du pinceau" });
  const texteTaille = el("span", { class: "discret peinture-taille" });
  const boutonAnnuler = el("button", { title: "annuler le dernier geste (Ctrl+Z)", onclick: () => annuler() }, "↶ Annuler");
  const boutonRetablir = el("button", { title: "rétablir (Ctrl+Maj+Z)", onclick: () => retablir() }, "↷ Rétablir");
  const resume = el("span", { class: "discret" });
  const fond = fenetre("peinture", config.titre,
    el("div", { class: "peinture-barre" },
      el("div", { class: "peinture-groupe", role: "group", "aria-label": "outil" }, boutonsOutils),
      el("label", { class: "peinture-groupe" }, "taille", taille, texteTaille),
      ...(config.barre ? config.barre(p) : []),
      el("div", { class: "peinture-groupe" },
        el("button", { title: "toute l'image dans la fenêtre", onclick: () => { ajuster(); dessinerEcran(); } }, "⤢ Ajuster"))),
    zone,
    el("div", { class: "peinture-pied" },
      ...(config.pied ? config.pied(p) : []),
      resume, etat,
      el("div", { class: "peinture-fin" }, boutonAnnuler, boutonRetablir,
        el("button", { class: "principal", onclick: () => fond.fermer(null) }, "Fermer"))));

  // --- image de travail ---
  let compose = null;

  // Redessins regroupés à l'image suivante de l'écran. `composer(boite)` :
  // l'image est à recomposer dans cette boîte (coordonnées de travail), dans
  // toute l'image sans boîte ; `dessinerEcran` : la vue seulement. Un coup de
  // pinceau ne recompose que les environs du pinceau.
  let aComposer = null, prevu = false;
  const rafraichir = (boite) => {
    if (boite !== undefined) aComposer = unir(aComposer, boite || { x0: 0, y0: 0, x1: p.largeur, y1: p.hauteur });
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
  p.composer = composer;
  p.dessinerEcran = dessinerEcran;

  const composerMaintenant = (boite) => {
    if (!compose) return;
    const x = Math.max(0, Math.floor(boite.x0)), y = Math.max(0, Math.floor(boite.y0));
    const l = Math.min(p.largeur, Math.ceil(boite.x1)) - x, h = Math.min(p.hauteur, Math.ceil(boite.y1)) - y;
    if (l <= 0 || h <= 0) return;
    const ctx = compose.getContext("2d");
    ctx.save();
    config.composer(ctx, x, y, l, h);
    ctx.restore();
  };

  // Boîte (coordonnées de travail) d'une opération ; null : toute l'image
  const boiteOperation = (op) => {
    if (op.forme === "tout") return null;
    const marge = op.forme === "trait" ? Math.max(1, (op.taille * p.largeur) / UNITE) / 2 + 2 : 2;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let k = 0; k < op.points.length; k += 2) {
      const x = (op.points[k] * p.largeur) / UNITE, y = (op.points[k + 1] * p.hauteur) / UNITE;
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
    return { x0: x0 - marge, y0: y0 - marge, x1: x1 + marge, y1: y1 + marge };
  };
  p.boiteOperation = boiteOperation;

  // --- écran : image, surcouche du nœud, lasso en cours, pinceau ---
  let survol = null;   // point de l'écran sous la souris
  let lasso = null;    // points (coordonnées de travail) du lasso en cours
  const dessinerMaintenant = () => {
    const ratio = p.ratio, vue = p.vue;
    const ctx = ecran.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, ecran.width, ecran.height);
    if (!compose) return;
    ctx.setTransform(ratio * vue.zoom, 0, 0, ratio * vue.zoom, ratio * vue.x, ratio * vue.y);
    ctx.imageSmoothingEnabled = vue.zoom < 2;
    ctx.drawImage(compose, 0, 0);
    ctx.strokeStyle = "rgb(0 0 0 / 25%)";
    ctx.lineWidth = 1 / vue.zoom;
    ctx.strokeRect(0, 0, p.largeur, p.hauteur);
    if (config.surcouche) {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.save();
      config.surcouche(ctx, p);
      ctx.restore();
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const o = outilCourant();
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
    } else if (survol && o?.geste === "trait") {
      const rayon = Math.max(2, (epaisseurTravail() * vue.zoom) / 2);
      ctx.beginPath();
      ctx.arc(survol.x, survol.y, rayon, 0, 2 * Math.PI);
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#fff";
      ctx.stroke();
      ctx.lineWidth = 1;
      ctx.strokeStyle = (typeof o.couleur === "function" ? o.couleur() : o.couleur) || "#000";
      ctx.stroke();
    }
  };

  const redimensionner = () => {
    const ratio = p.ratio;
    const boite = zone.getBoundingClientRect();
    ecran.width = Math.max(1, Math.round(boite.width * ratio));
    ecran.height = Math.max(1, Math.round(boite.height * ratio));
    ecran.style.width = `${boite.width}px`;
    ecran.style.height = `${boite.height}px`;
  };
  const ajuster = () => {
    const boite = zone.getBoundingClientRect();
    p.vue.zoom = Math.min((boite.width - 24) / p.largeur, (boite.height - 24) / p.hauteur) || 1;
    p.vue.x = (boite.width - p.largeur * p.vue.zoom) / 2;
    p.vue.y = (boite.height - p.hauteur * p.vue.zoom) / 2;
  };

  // --- taille du pinceau : en pixels de l'image reçue ---
  const tailleUnites = () => Math.max(1, Math.round((Number(taille.value) / p.largeurReelle) * UNITE));
  const epaisseurTravail = () => Math.max(1, (tailleUnites() * p.largeur) / UNITE);
  const majTaille = () => { texteTaille.textContent = `${taille.value} px`; };
  taille.addEventListener("input", () => { tailleRetenue = Number(taille.value); majTaille(); dessinerEcran(); });

  // --- opérations ---
  const majBoutons = () => {
    boutonAnnuler.disabled = faits <= 0;
    boutonRetablir.disabled = defaits <= 0 || !ed.avenir.length;
    resume.textContent = config.resume(operations());
  };
  const tout = () => { config.refaire(); composer(); config.change?.(); majBoutons(); };
  // `dejaDessinees` : le trait est déjà sur les images du nœud (dessiné en le traçant)
  const ajouter = (nouvelles, dejaDessinees = false) => {
    const ops = operations();
    if (ops.length + nouvelles.length > OPERATIONS_MAX
        || nombrePoints(ops) + nombrePoints(nouvelles) > POINTS_MAX) {
      notifier(config.trop, true);
      tout();
      return;
    }
    ed.modifier((toile) => {
      const noeud = toile.noeuds[id];
      noeud.reglages = { ...noeud.reglages, [config.cle]: [...(noeud.reglages?.[config.cle] || []), ...nouvelles] };
    }, { redessiner: false });
    faits++;
    defaits = 0;
    if (!dejaDessinees) composer(config.appliquer(nouvelles));
    config.change?.();
    majBoutons();
  };
  p.ajouter = ajouter;
  // remplace toutes les opérations (une seule étape d'Annuler)
  p.remplacer = (ops) => {
    ed.modifier((toile) => {
      const noeud = toile.noeuds[id];
      noeud.reglages = { ...noeud.reglages, [config.cle]: ops };
    }, { redessiner: false });
    faits++;
    defaits = 0;
    tout();
  };
  const annuler = () => {
    if (faits <= 0) return;
    if (!ed.historique.length) { faits = 0; majBoutons(); return; }
    ed.annuler();
    faits--;
    defaits++;
    tout();
  };
  const retablir = () => {
    if (defaits <= 0 || !ed.avenir.length) return;
    ed.retablir();
    faits++;
    defaits--;
    tout();
  };

  // --- pointeurs : dessiner, entourer, prendre une couleur, déplacer, zoomer ---
  const pointeurs = new Map();   // pointerId -> {x, y} (écran)
  let geste = null;              // {type: "trait" | "lasso" | "deplacer" | "pincer", …}
  const local = (e) => {
    const boite = ecran.getBoundingClientRect();
    return { x: e.clientX - boite.left, y: e.clientY - boite.top };
  };
  const versTravail = ({ x, y }) => [(x - p.vue.x) / p.vue.zoom, (y - p.vue.y) / p.vue.zoom];
  const borne = (v) => Math.min(2 * UNITE, Math.max(-UNITE, Math.round(v)));  // bornes du serveur
  const enUnites = ([x, y]) => [borne((x / p.largeur) * UNITE), borne((y / p.hauteur) * UNITE)];

  const commencerPincement = () => {
    const [a, b] = [...pointeurs.values()];
    geste = { type: "pincer", distance: Math.hypot(b.x - a.x, b.y - a.y) || 1, zoom: p.vue.zoom,
              centre: versTravail({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }) };
  };
  const abandonnerTrait = () => {
    if (geste?.type === "trait") { config.refaire(); composer(); }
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
    const point = local(e);
    const o = outilCourant();
    if (e.button === 1 || e.button === 2 || o.geste === "deplacer" || espace) {
      geste = { type: "deplacer", depart: point, x: p.vue.x, y: p.vue.y };
      return;
    }
    if (e.button !== 0) return;
    const travail = versTravail(point);
    if (o.geste === "trait") {
      geste = { type: "trait", outil, points: [travail] };
      composer(config.appliquer([config.trait(outil, enUnites(travail), tailleUnites())]));
    } else if (o.geste === "lasso") {
      geste = { type: "lasso", outil };
      lasso = [travail];
      dessinerEcran();
    } else if (o.geste === "pipette") {
      geste = { type: "pipette" };
      config.pipette?.(travail);
    }
  });

  ecran.addEventListener("pointermove", (e) => {
    const point = local(e);
    if (e.pointerType === "mouse") survol = point;
    if (!pointeurs.has(e.pointerId)) { dessinerEcran(); return; }
    pointeurs.set(e.pointerId, point);
    if (geste?.type === "pincer" && pointeurs.size === 2) {
      const [a, b] = [...pointeurs.values()];
      p.vue.zoom = Math.min(40, Math.max(0.02, geste.zoom * (Math.hypot(b.x - a.x, b.y - a.y) / geste.distance)));
      const centre = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      p.vue.x = centre.x - geste.centre[0] * p.vue.zoom;
      p.vue.y = centre.y - geste.centre[1] * p.vue.zoom;
    } else if (geste?.type === "deplacer") {
      p.vue.x = geste.x + point.x - geste.depart.x;
      p.vue.y = geste.y + point.y - geste.depart.y;
    } else if (geste?.type === "trait") {
      const travail = versTravail(point);
      const dernier = geste.points[geste.points.length - 1];
      if (Math.hypot(travail[0] - dernier[0], travail[1] - dernier[1]) * p.vue.zoom < 1.5) return;
      geste.points.push(travail);
      // le morceau de trait, dessiné tout de suite ; l'opération entière est refaite au lâcher
      composer(config.appliquer([config.trait(geste.outil, [...enUnites(dernier), ...enUnites(travail)], tailleUnites())]));
      return;
    } else if (geste?.type === "lasso") {
      const travail = versTravail(point);
      const dernier = lasso[lasso.length - 1];
      if (Math.hypot(travail[0] - dernier[0], travail[1] - dernier[1]) * p.vue.zoom >= 3) lasso.push(travail);
    } else if (geste?.type === "pipette") {
      config.pipette?.(versTravail(point));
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
      ajouter([config.trait(fini.outil, points, tailleUnites())], true);
    } else if (fini.type === "lasso") {
      const points = simplifier(lasso, Math.max(0.5, 1 / p.vue.zoom));
      lasso = null;
      if (points.length < 3) { dessinerEcran(); return; }
      const ops = config.lasso(fini.outil, points.flatMap(enUnites));
      if (ops.length) ajouter(ops); else dessinerEcran();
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
    const point = local(e);
    const avant = versTravail(point);
    p.vue.zoom = Math.min(40, Math.max(0.02, p.vue.zoom * Math.pow(1.0015, -e.deltaY * (e.deltaMode ? 30 : 1))));
    p.vue.x = point.x - avant[0] * p.vue.zoom;
    p.vue.y = point.y - avant[1] * p.vue.zoom;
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
    config.fermer?.();
    ed.selectionChangee();  // le résumé du panneau
  });
  majBoutons();

  // --- chargement des calques ---
  try {
    const images = await Promise.all(config.calques.map((c) => chargerImage(c.url)));
    p.largeurReelle = images[0].naturalWidth;
    const echelle = Math.min(1, COTE_TRAVAIL / Math.max(images[0].naturalWidth, images[0].naturalHeight));
    p.largeur = Math.max(1, Math.round(images[0].naturalWidth * echelle));
    p.hauteur = Math.max(1, Math.round(images[0].naturalHeight * echelle));
    await config.preparer(p, images);
    compose = canevas(p.largeur, p.hauteur);
    taille.max = String(Math.max(20, Math.round(p.largeurReelle / 4)));
    taille.value = String(tailleRetenue || Math.max(2, Math.round(p.largeurReelle / 60)));
    majTaille();
    etat.textContent = config.perimes
      ? "Image du dernier calcul : les nœuds d'avant ont changé depuis, calcule-les pour peindre sur la nouvelle." : "";
    redimensionner();
    ajuster();
    config.refaire();
    composer();
    config.change?.();
    observateur.observe(zone);
  } catch (e) {
    etat.textContent = e.message;
    etat.classList.add("erreur");
  }
  return fermeture;
}
