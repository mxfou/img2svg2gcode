// Fenêtre « Orienter… » des nœuds 3D en traits et Image d'un objet 3D : le fil de fer de l'objet reçu
// (apercu3d.bin, écrit par Objet 3D ou Relief 3D), qu'on fait tourner au doigt
// ou à la souris ; « Appliquer » écrit la vue dans les réglages du nœud.
//
// Glisser fait rouler l'objet comme une boule, autour de n'importe quel axe ;
// la rotation obtenue est ramenée aux trois angles du nœud (voir angles).
// « Garder l'objet droit » revient à tourner (de côté) puis incliner.
//
// La caméra est celle du moteur (moteur/maillage.py, camera et projeter) :
// R = Ry(roulis) · Rx(élévation) · Rz(azimut) ; après rotation, X va à droite,
// Y s'éloigne et Z monte ; à l'écran x = X, y = −Z ; en perspective (angle de
// champ φ), d = 1 / sin(φ / 2) et x, y sont multipliés par d / (d + Y).

import { el, notifier } from "./outils.js";
import { urlFichier } from "./api.js";
import { typeNoeud } from "./catalogue.js";
import { fenetre, ouvrir } from "./fenetres.js";

const DEGRE = Math.PI / 180;
const TYPES_VUE = ["traits3d", "image3d"];  // nœuds qui ont une vue (et reçoivent un objet)
const VUES = [
  ["Trois quarts", { azimut: 30, elevation: 25, roulis: 0 }],
  ["Face", { azimut: 0, elevation: 0, roulis: 0 }],
  ["Côté", { azimut: 90, elevation: 0, roulis: 0 }],
  ["Dessus", { azimut: 0, elevation: 90, roulis: 0 }],
];

export function camera(azimut, elevation, roulis = 0) {
  const [a, e, r] = [azimut * DEGRE, elevation * DEGRE, roulis * DEGRE];
  const rz = [[Math.cos(a), -Math.sin(a), 0], [Math.sin(a), Math.cos(a), 0], [0, 0, 1]];
  const rx = [[1, 0, 0], [0, Math.cos(e), -Math.sin(e)], [0, Math.sin(e), Math.cos(e)]];
  const ry = [[Math.cos(r), 0, Math.sin(r)], [0, 1, 0], [-Math.sin(r), 0, Math.cos(r)]];
  return produit(ry, produit(rx, rz));
}

// [x, y, proche] d'un point normalisé, comme maillage.projeter
export function projeter([px, py, pz], rotation, champ) {
  const [X, Y, Z] = rotation.map((l) => l[0] * px + l[1] * py + l[2] * pz);
  if (champ > 0) {
    const d = 1 / Math.sin((champ * DEGRE) / 2);
    const k = d / (d + Y);
    return [X * k, -Z * k, 1 / (d + Y)];
  }
  return [X, -Z, -Y];
}

const produit = (m, n) => m.map((ligne) => [0, 1, 2].map((j) => ligne.reduce((s, v, k) => s + v * n[k][j], 0)));

// Les angles (azimut, élévation, roulis) d'une rotation : l'inverse de camera.
// Élévation ±90° (vue de dessus ou de dessous) : l'azimut est gardé, le
// roulis prend le reste.
export function angles(R, azimutAvant = 0) {
  const sinE = Math.max(-1, Math.min(1, -R[1][2]));
  const elevation = Math.asin(sinE) / DEGRE;
  if (Math.hypot(R[1][0], R[1][1]) > 1e-9) {
    return { azimut: Math.atan2(R[1][0], R[1][1]) / DEGRE, elevation, roulis: Math.atan2(R[0][2], R[2][2]) / DEGRE };
  }
  const a = azimutAvant * DEGRE;
  const roulis = sinE > 0 ? Math.atan2(R[0][1], R[0][0]) + a : Math.atan2(-R[0][1], R[0][0]) - a;
  return { azimut: azimutAvant, elevation, roulis: roulis / DEGRE };
}

// La vue après un glissé de (dx, dy) pixels (y vers le bas), à `pas` degrés
// par pixel : l'objet roule autour de l'axe de l'écran perpendiculaire au
// geste (vers la droite : autour de la verticale, vers le bas : autour de
// l'horizontale), comme on fait tourner une boule.
export function tourner(vue, dx, dy, pas = 0.4) {
  const longueur = Math.hypot(dx, dy);
  if (!longueur) return { azimut: vue.azimut, elevation: vue.elevation, roulis: vue.roulis };
  const [ux, uz] = [dy / longueur, dx / longueur];  // axe dans le repère de la vue (Y s'éloigne)
  const t = longueur * pas * DEGRE, c = Math.cos(t), s = Math.sin(t), v = 1 - c;
  const delta = [[c + ux * ux * v, -uz * s, ux * uz * v],
                 [uz * s, c, -ux * s],
                 [ux * uz * v, ux * s, c + uz * uz * v]];
  return angles(produit(delta, camera(vue.azimut, vue.elevation, vue.roulis)), vue.azimut);
}

// Angle ramené entre −180 et 180°, au dixième
const angle = (v) => Math.round(((((v + 180) % 360) + 360) % 360 - 180) * 10) / 10;
const borne = (v, bas, haut) => Math.min(haut, Math.max(bas, v));

// Segments de apercu3d.bin : « A3D1 », un uint32, puis 6 float32 par segment
export function lireApercu(tampon) {
  const vue = new DataView(tampon);
  if (tampon.byteLength < 8 || String.fromCharCode(...new Uint8Array(tampon, 0, 4)) !== "A3D1") {
    throw new Error("aperçu 3D illisible");
  }
  const n = vue.getUint32(4, true);
  const valeurs = new Float32Array(n * 6);
  for (let i = 0; i < n * 6; i++) valeurs[i] = vue.getFloat32(8 + 4 * i, true);
  return valeurs;
}

// Les autres nœuds avec une vue qui reçoivent le même objet que `id` : [[id, nœud]]
export function memesObjets(toile, id) {
  const lien = toile.noeuds[id]?.entrees?.objet?.[0];
  if (!lien) return [];
  return Object.entries(toile.noeuds).filter(([autre, n]) => autre !== id && TYPES_VUE.includes(n.type)
    && n.entrees?.objet?.[0]?.noeud === lien.noeud && n.entrees?.objet?.[0]?.port === lien.port);
}

// Le nœud dont « Orienter… » règle la vue : la Vue 3D branchée sur `id`, ou `id` lui-même
export function cibleVue(toile, id) {
  const lien = toile.noeuds[id]?.entrees?.vue?.[0];
  return lien && toile.noeuds[lien.noeud]?.type === "vue3d" ? lien.noeud : id;
}

// Les nœuds alimentés par la Vue 3D `vue`
export function noeudsDeLaVue(toile, vue) {
  return Object.keys(toile.noeuds).filter((n) => toile.noeuds[n].entrees?.vue?.[0]?.noeud === vue);
}

// Le nœud dont l'objet sert d'aperçu : `id`, ou pour une Vue 3D le premier
// nœud qu'elle alimente qui reçoit un objet
export function noeudApercu(toile, id) {
  if (toile.noeuds[id]?.type !== "vue3d") return id;
  return noeudsDeLaVue(toile, id).find((n) => toile.noeuds[n].entrees?.objet?.length) ?? id;
}

// L'objet reçu par le nœud `id` : adresse de son aperçu (null s'il manque),
// et le nœud à calculer d'abord
export function apercuRecu(ed, id) {
  if (ed.toile.noeuds[id]?.type === "vue3d") {
    return { message: "Branche cette vue sur un nœud 3D (3D en traits, Image d'un objet 3D) : son objet apparaîtra." };
  }
  const lien = ed.toile.noeuds[id]?.entrees?.objet?.[0];
  if (!lien) return { message: "Branche d'abord un objet 3D (Objet 3D, Relief 3D) sur ce nœud." };
  const resultat = ed.etats[lien.noeud]?.resultat;
  const calque = resultat?.sorties?.[lien.port]?.[0];
  if (!calque?.meta?.apercu) return { manquant: lien.noeud, message: "Calcule d'abord les nœuds d'avant : l'objet apparaîtra." };
  return { url: urlFichier(ed.id, lien.noeud, resultat.empreinte, calque.meta.apercu),
           perime: ed.etats[lien.noeud].etat !== "a_jour" };
}

export async function ouvrirOrienter(ed, id) {
  // la vue réglée est celle de `cible` (la Vue 3D partagée, s'il y en a une) ; l'objet montré, celui de `apercu`
  const cible = cibleVue(ed.toile, id), apercu = noeudApercu(ed.toile, id);
  const partagee = ed.toile.noeuds[cible].type === "vue3d";
  const recu = apercuRecu(ed, apercu);
  if (!recu.url) { notifier(recu.message, true); return; }
  let segments;
  try {
    const reponse = await fetch(recu.url);
    if (!reponse.ok) throw new Error(`aperçu introuvable (${reponse.status})`);
    segments = lireApercu(await reponse.arrayBuffer());
  } catch (e) {
    notifier(e.message, true);
    return;
  }
  const reglages = ed.toile.noeuds[cible].reglages || {};
  const vue = { azimut: reglages.azimut ?? 30, elevation: reglages.elevation ?? 25, roulis: reglages.roulis ?? 0,
                perspective: reglages.perspective ?? 25 };
  let zoom = 1;
  const droit = el("input", { type: "checkbox" });
  droit.checked = localStorage.getItem("orienter.droit") === "1";
  droit.addEventListener("change", () => localStorage.setItem("orienter.droit", droit.checked ? "1" : "0"));
  const canevas = el("canvas", { class: "orienter-canevas", "aria-label": "objet 3D à faire tourner" });
  const valeurs = el("span", { class: "discret orienter-valeurs" });
  const champ = el("input", { type: "range", min: 0, max: 120, step: 1, value: vue.perspective,
                              "aria-label": "perspective (angle de champ)" });
  const libelleChamp = el("span", { class: "discret" });
  champ.addEventListener("input", () => { vue.perspective = Number(champ.value); dessiner(); });

  const dessiner = () => {
    const ratio = window.devicePixelRatio || 1;
    const largeur = canevas.clientWidth, hauteur = canevas.clientHeight;
    if (!largeur || !hauteur) return;
    canevas.width = Math.round(largeur * ratio);
    canevas.height = Math.round(hauteur * ratio);
    const ctx = canevas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, largeur, hauteur);
    const rotation = camera(vue.azimut, vue.elevation, vue.roulis);
    const n = segments.length / 6;
    const points = new Float64Array(n * 6);
    let xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity, qmin = Infinity, qmax = -Infinity;
    for (let i = 0; i < n * 2; i++) {
      const [x, y, q] = projeter([segments[3 * i], segments[3 * i + 1], segments[3 * i + 2]], rotation, vue.perspective);
      points[3 * i] = x; points[3 * i + 1] = y; points[3 * i + 2] = q;
      xmin = Math.min(xmin, x); xmax = Math.max(xmax, x); ymin = Math.min(ymin, y); ymax = Math.max(ymax, y);
      qmin = Math.min(qmin, q); qmax = Math.max(qmax, q);
    }
    // le cadre du tracé (comme maillage.cadrage), mis dans le canevas
    const echelle = zoom * 0.94 * Math.min(largeur / Math.max(xmax - xmin, 1e-9), hauteur / Math.max(ymax - ymin, 1e-9));
    const dx = largeur / 2 - ((xmin + xmax) / 2) * echelle, dy = hauteur / 2 - ((ymin + ymax) / 2) * echelle;
    ctx.strokeStyle = "rgba(127, 127, 127, 0.5)";
    ctx.setLineDash([4, 4]);
    ctx.strokeRect(xmin * echelle + dx, ymin * echelle + dy, (xmax - xmin) * echelle, (ymax - ymin) * echelle);
    ctx.setLineDash([]);
    // trois tons, du loin (clair) au près (foncé)
    const tranches = [[], [], []];
    for (let i = 0; i < n; i++) {
      const q = (points[6 * i + 2] + points[6 * i + 5]) / 2;
      tranches[Math.min(2, Math.floor((3 * (q - qmin)) / Math.max(qmax - qmin, 1e-9)))].push(i);
    }
    const encre = getComputedStyle(canevas).color || "#222";
    tranches.forEach((liste, rang) => {
      ctx.globalAlpha = [0.25, 0.55, 1][rang];
      ctx.strokeStyle = encre;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (const i of liste) {
        ctx.moveTo(points[6 * i] * echelle + dx, points[6 * i + 1] * echelle + dy);
        ctx.lineTo(points[6 * i + 3] * echelle + dx, points[6 * i + 4] * echelle + dy);
      }
      ctx.stroke();
    });
    ctx.globalAlpha = 1;
    valeurs.textContent = `tourner ${angle(vue.azimut)}° · incliner ${borne(Math.round(vue.elevation * 10) / 10, -90, 90)}° · `
      + `pencher ${angle(vue.roulis)}°`;
    libelleChamp.textContent = vue.perspective ? `perspective ${vue.perspective}°` : "vue parallèle";
  };

  // gestes : un doigt (ou la souris) tourne, deux doigts penchent et zooment
  const pointeurs = new Map();
  let geste = null;
  const etatDeux = () => {
    const [a, b] = [...pointeurs.values()];
    return { distance: Math.hypot(b.x - a.x, b.y - a.y), angle: Math.atan2(b.y - a.y, b.x - a.x) };
  };
  canevas.addEventListener("pointerdown", (e) => {
    canevas.setPointerCapture(e.pointerId);
    pointeurs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    geste = pointeurs.size >= 2 ? { deux: etatDeux(), vue: { ...vue }, zoom } : { x: e.clientX, y: e.clientY, vue: { ...vue } };
  });
  canevas.addEventListener("pointermove", (e) => {
    if (!pointeurs.has(e.pointerId) || !geste) return;
    pointeurs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (geste.deux && pointeurs.size >= 2) {
      const maintenant = etatDeux();
      zoom = borne(geste.zoom * maintenant.distance / Math.max(geste.deux.distance, 1), 0.2, 8);
      vue.roulis = geste.vue.roulis - (maintenant.angle - geste.deux.angle) / DEGRE;
    } else if (!geste.deux) {
      const pas = e.shiftKey ? 0.04 : 0.4;  // Maj : dix fois plus fin
      const [dx, dy] = [e.clientX - geste.x, e.clientY - geste.y];
      geste.x = e.clientX; geste.y = e.clientY;
      if (droit.checked) {
        vue.azimut += dx * pas;
        vue.elevation = borne(vue.elevation + dy * pas, -90, 90);
      } else {
        Object.assign(vue, tourner(vue, dx, dy, pas));
      }
    }
    dessiner();
  });
  const lever = (e) => {
    pointeurs.delete(e.pointerId);
    geste = pointeurs.size === 1 ? { ...[...pointeurs.values()][0], vue: { ...vue } } : null;
  };
  canevas.addEventListener("pointerup", lever);
  canevas.addEventListener("pointercancel", lever);
  canevas.addEventListener("wheel", (e) => {
    e.preventDefault();
    zoom = borne(zoom * Math.exp(-e.deltaY / 500), 0.2, 8);
    dessiner();
  }, { passive: false });

  // les autres nœuds du même objet : partager la vue avec eux (une Vue 3D les alimente
  // tous), ou les brancher aussi sur la vue déjà partagée ; ils restent superposés
  const deja = new Set(partagee ? noeudsDeLaVue(ed.toile, cible) : [id]);
  const candidats = [apercu, ...memesObjets(ed.toile, apercu).map(([autre]) => autre)].filter((n) => !deja.has(n));
  const freres = candidats.map((autre) => {
    const n = ed.toile.noeuds[autre];
    const caseFrere = el("input", { type: "checkbox" });
    const nom = `« ${n.titre || typeNoeud(n.type)?.titre || n.type} » (${autre})`;
    return { id: autre, caseFrere, libelle: el("label", { class: "orienter-droit" }, caseFrere,
      partagee ? `brancher aussi ${nom} sur cette vue` : `partager la vue avec ${nom}`) };
  });
  const appliquer = () => {
    const valeurs = { azimut: angle(vue.azimut), elevation: borne(Math.round(vue.elevation * 10) / 10, -90, 90),
                      roulis: angle(vue.roulis), perspective: vue.perspective };
    const coches = freres.filter((f) => f.caseFrere.checked).map((f) => f.id);
    let nouvelle = null;
    ed.modifier((toile) => {
      const brancher = (n, vueId) => {
        toile.noeuds[n].entrees = { ...toile.noeuds[n].entrees, vue: [{ noeud: vueId, port: "vue" }] };
      };
      if (!partagee && coches.length) {
        // une Vue 3D, avec cette vue et la lumière du nœud, en haut à gauche des nœuds qu'elle alimente
        const source = toile.noeuds[id];
        const groupe = [id, ...coches].map((n) => toile.noeuds[n].position || [0, 0]);
        nouvelle = ed.nouvelIdentifiant("vue3d", toile.noeuds);
        toile.noeuds[nouvelle] = {
          type: "vue3d", entrees: {},
          position: [Math.min(...groupe.map((p) => p[0])) - 260, Math.min(...groupe.map((p) => p[1])) - 200],
          reglages: { ...valeurs, lumiere: true, lumiere_azimut: source.reglages?.lumiere_azimut ?? -45,
                      lumiere_hauteur: source.reglages?.lumiere_hauteur ?? 45 } };
        for (const n of [id, ...coches]) brancher(n, nouvelle);
      } else {
        toile.noeuds[cible].reglages = { ...toile.noeuds[cible].reglages, ...valeurs };
        for (const n of coches) brancher(n, cible);
      }
    }, { redessiner: coches.length > 0 });
    ed.selectionChangee?.();  // l'inspecteur montre les nouveaux angles
    fond.fermer(true);
    const nombre = noeudsDeLaVue(ed.toile, nouvelle || cible).length;
    notifier((nouvelle ? `Vue partagée par ${nombre} nœuds (nœud « Vue 3D », ${nouvelle})`
      : partagee ? `Vue appliquée aux ${nombre} nœuds qui la partagent` : "Vue appliquée")
      + " : calcule pour voir le résultat (Ctrl+Z l'annule).");
  };
  const fond = fenetre("orienter", "Orienter l'objet",
    el("p", { class: "discret orienter-aide" }, "Glisse pour faire rouler l'objet dans tous les sens (Maj : dix fois plus "
      + "fin) ; deux doigts pour le pencher et zoomer, la molette pour zoomer. Le cadre pointillé est celui du dessin ; "
      + "les traits cachés ne sont retirés qu'au calcul du nœud."
      + (recu.perime ? " L'objet a changé depuis son dernier calcul : c'est l'ancien qui est montré." : "")),
    canevas,
    el("div", { class: "orienter-barre" },
      el("span", { class: "actions" }, VUES.map(([nom, valeurs_]) => el("button", { class: "petit", onclick: () => {
        Object.assign(vue, valeurs_);
        dessiner();
      } }, nom))),
      el("label", { class: "orienter-droit", title: "glisser le tourne de côté et l'incline seulement, sans le pencher" },
        droit, "garder l'objet droit"),
      el("label", { class: "orienter-champ" }, libelleChamp, champ)),
    freres.length ? el("div", { class: "orienter-freres" }, freres.map((f) => f.libelle)) : null,
    el("div", { class: "orienter-pied" }, valeurs,
      el("span", { class: "actions" },
        el("button", { onclick: () => fond.fermer(false) }, "Annuler"),
        el("button", { class: "principal", onclick: appliquer }, "Appliquer"))));
  const observateur = new ResizeObserver(() => dessiner());
  const promesse = ouvrir(fond, () => observateur.disconnect());
  observateur.observe(canevas);
  requestAnimationFrame(dessiner);
  return promesse;
}
