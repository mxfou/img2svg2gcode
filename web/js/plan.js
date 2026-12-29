// La toile infinie : nœuds, notes et cadres posés sur un plan qu'on déplace
// et qu'on zoome, flèches entre les nœuds. Souris et doigts passent par les
// mêmes évènements « pointer » :
// - glisser le fond : déplacer la vue (en mode sélection ou avec Maj : rectangle) ;
// - deux doigts : zoomer et déplacer ; molette : zoomer (pavé tactile : déplacer) ;
// - toucher un élément : le sélectionner ; le glisser : le déplacer ;
// - appui long ou clic droit : menu ; double-toucher le fond : ajouter un nœud ;
// - toucher une sortie puis une entrée (ou l'inverse) : brancher une flèche,
//   ou glisser de l'une à l'autre ; lâcher sur le fond : ajouter un nœud branché.
// Le plan ne modifie pas la toile : il appelle les `rappels` de l'éditeur.

import { el, elSvg, pastille, texteTaille, texteVue } from "./outils.js";
import { typeNoeud, sortiesDuNoeud } from "./catalogue.js";
import { urlFichier, urlMiniature, urlVignette, urlApercuObjet } from "./api.js";

const ZOOM_MIN = 0.12;
const ZOOM_MAX = 2.5;
const SEUIL_GLISSE = 6;          // px à l'écran avant qu'un appui devienne un glissé
const DELAI_APPUI_LONG = 550;    // ms
const DELAI_DOUBLE_TOUCHER = 350;
const TAILLE_NOEUD = { l: 210, h: 170 };  // pour cadrer la vue

const LIBELLES_ETAT = {
  a_jour: "à jour", perime: "périmé : réglages ou entrées changés depuis le calcul",
  garde: "entrées modifiées : le résultat payant reste utilisé",
  jamais: "jamais calculé", incomplet: "ne peut pas s'exécuter",
  calcul: "calcul en cours", prevu: "prévu dans le calcul en cours", echoue: "a échoué",
};

const borner = (z) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z));
const milieu = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });

function courbe(a, b) {
  const dx = Math.max(40, Math.abs(b.x - a.x) / 2);
  return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`;
}

export function cleLien(source, portSource, cible, portCible) {
  return JSON.stringify([source, portSource, cible, portCible]);
}

export class Plan {
  constructor(conteneur, rappels) {
    this.conteneur = conteneur;
    this.rappels = rappels;
    this.vue = { x: 60, y: 60, zoom: 1 };
    this.selection = new Set();   // "noeud:<id>", "note:<id>", "cadre:<id>", "lien:<clé>"
    this.modeSelection = false;
    this.connexion = null;        // {cote, noeud, port, type} : branchement commencé au toucher
    this.pointeurs = new Map();
    this.geste = null;
    this.pincement = null;
    this.dernierToucher = null;
    this.dernierTypePointeur = "mouse";
    this.toile = null;
    this.etats = {};
    this.execution = null;
    this.toileId = null;
    this.connecteurs = new Map(); // "nœud|entree|port" -> élément du connecteur

    this.monde = el("div", { class: "monde" });
    this.coucheCadres = el("div", { class: "couche-cadres" });
    this.liens = elSvg("svg", { class: "liens", width: "1", height: "1" });
    this.coucheNoeuds = el("div", { class: "couche-noeuds" });
    this.rectangle = el("div", { class: "rectangle-selection", hidden: true });
    this.monde.append(this.coucheCadres, this.liens, this.coucheNoeuds);
    conteneur.append(this.monde, this.rectangle);

    conteneur.addEventListener("pointerdown", (e) => this.appui(e));
    conteneur.addEventListener("pointermove", (e) => this.mouvement(e));
    conteneur.addEventListener("pointerup", (e) => this.relache(e, false));
    conteneur.addEventListener("pointercancel", (e) => this.relache(e, true));
    conteneur.addEventListener("wheel", (e) => this.molette(e), { passive: false });
    conteneur.addEventListener("contextmenu", (e) => this.menuContextuel(e));
    conteneur.addEventListener("dblclick", (e) => {
      if (this.dernierTypePointeur === "touch") return;  // géré par le double-toucher
      const element = e.target.closest("[data-element]");
      if (!element && !e.target.closest(".port, .lien-zone")) this.rappels.ajouter(this.versMonde(e.clientX, e.clientY));
      else if (element) this.rappels.ouvrir?.(`${element.dataset.element}:${element.dataset.id}`);
    });
    this.appliquerVue();
  }

  // --- coordonnées et vue ----------------------------------------------------
  versMonde(cx, cy) {
    const b = this.conteneur.getBoundingClientRect();
    return { x: (cx - b.left - this.vue.x) / this.vue.zoom, y: (cy - b.top - this.vue.y) / this.vue.zoom };
  }

  appliquerVue() {
    const { x, y, zoom } = this.vue;
    this.monde.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    // quadrillage de points du fond, qui suit la vue
    this.conteneur.style.backgroundSize = `${24 * zoom}px ${24 * zoom}px`;
    this.conteneur.style.backgroundPosition = `${x}px ${y}px`;
    this.conteneur.style.setProperty("--zoom", zoom);
    this.conteneur.classList.toggle("zoom-faible", zoom < 0.4);
  }

  zoomer(facteur, cx, cy) {
    const b = this.conteneur.getBoundingClientRect();
    const zoom = borner(this.vue.zoom * facteur);
    const mx = (cx - b.left - this.vue.x) / this.vue.zoom;
    const my = (cy - b.top - this.vue.y) / this.vue.zoom;
    this.vue = { x: cx - b.left - mx * zoom, y: cy - b.top - my * zoom, zoom };
    this.appliquerVue();
    this.rappels.vueChangee?.(this.vue);
  }

  zoomerAuCentre(facteur) {
    const b = this.conteneur.getBoundingClientRect();
    this.zoomer(facteur, b.left + b.width / 2, b.top + b.height / 2);
  }

  // Cadre la vue sur tout le contenu (ou sur les éléments `cles`)
  ajuster(cles = null) {
    const boites = [];
    const prendre = (cle, position, taille) => {
      if (!cles || cles.has(cle)) boites.push([position[0], position[1], position[0] + taille[0], position[1] + taille[1]]);
    };
    for (const [id, n] of Object.entries(this.toile?.noeuds || {})) prendre(`noeud:${id}`, n.position, [TAILLE_NOEUD.l, TAILLE_NOEUD.h]);
    for (const [id, n] of Object.entries(this.toile?.notes || {})) prendre(`note:${id}`, n.position, n.taille);
    for (const [id, c] of Object.entries(this.toile?.cadres || {})) prendre(`cadre:${id}`, c.position, c.taille);
    const b = this.conteneur.getBoundingClientRect();
    if (!boites.length || !b.width) {
      this.vue = { x: 60, y: 60, zoom: 1 };
    } else {
      const x0 = Math.min(...boites.map((v) => v[0])), y0 = Math.min(...boites.map((v) => v[1]));
      const x1 = Math.max(...boites.map((v) => v[2])), y1 = Math.max(...boites.map((v) => v[3]));
      const marge = 40;
      const zoom = borner(Math.min(1, (b.width - 2 * marge) / (x1 - x0), (b.height - 2 * marge) / (y1 - y0)));
      this.vue = { zoom, x: (b.width - (x1 - x0) * zoom) / 2 - x0 * zoom, y: (b.height - (y1 - y0) * zoom) / 2 - y0 * zoom };
    }
    this.appliquerVue();
    this.rappels.vueChangee?.(this.vue);
  }

  // --- affichage ---------------------------------------------------------------
  afficher(toile, etats, execution, toileId) {
    this.toile = toile;
    this.etats = etats || {};
    this.execution = execution;
    this.toileId = toileId;
    this.connecteurs.clear();
    this.coucheCadres.replaceChildren(...Object.entries(toile.cadres || {}).map(([id, c]) => this.elementCadre(id, c)));
    this.coucheNoeuds.replaceChildren(
      ...Object.entries(toile.notes || {}).map(([id, n]) => this.elementNote(id, n)),
      ...Object.entries(toile.noeuds).map(([id, n]) => this.elementNoeud(id, n)));
    for (const cle of [...this.selection]) if (!this.existe(cle)) this.selection.delete(cle);
    this.appliquerSelection();
    this.marquerConnexion();
    this.dessinerLiens();
  }

  existe(cle) {
    const [genre, id] = [cle.slice(0, cle.indexOf(":")), cle.slice(cle.indexOf(":") + 1)];
    if (genre === "noeud") return id in this.toile.noeuds;
    if (genre === "note") return id in (this.toile.notes || {});
    if (genre === "cadre") return id in (this.toile.cadres || {});
    if (genre === "lien") {
      const [source, portSource, cible, portCible] = JSON.parse(id);
      return (this.toile.noeuds[cible]?.entrees?.[portCible] || []).some((l) => l.noeud === source && l.port === portSource);
    }
    return false;
  }

  etatAffiche(id) {
    const ex = this.execution;
    const actif = ex && (ex.etat === "en_cours" || ex.etat === "en_attente");
    // plusieurs nœuds indépendants calculent en même temps (ancien format : en_cours seul)
    if (actif && (ex.actifs ?? [ex.en_cours]).includes(id)) return "calcul";
    if (actif && ex.plan?.includes(id) && !ex.faits?.includes(id)) return "prevu";
    if (ex && ex.etat === "echec" && ex.en_cours === id) return "echoue";
    return this.etats[id]?.etat || "jamais";
  }

  elementNoeud(id, noeud) {
    const type = typeNoeud(noeud.type);
    const etat = this.etatAffiche(id);
    const element = el("div", {
      class: `noeud etat-${etat}${type?.payant ? " payant" : ""}`, dataset: { element: "noeud", id },
      style: { left: `${noeud.position[0]}px`, top: `${noeud.position[1]}px` },
    });
    if (!type) {
      element.append(el("div", { class: "noeud-entete" }, el("span", { class: "noeud-titre" }, noeud.type)),
        el("div", { class: "noeud-erreur" }, "type de nœud inconnu"));
      return element;
    }
    const resultat = this.etats[id]?.resultat;
    const port = (cote, p) => {
      const connecteur = el("span", { class: "connecteur" });
      this.connecteurs.set(`${id}|${cote}|${p.nom}`, connecteur);
      const nom = el("span", { class: "port-nom" }, p.libelle);
      // sortie d'une couleur ou d'une encre : sa couleur, une fois calculée
      const encres = new Set((p.detail && resultat?.sorties?.[p.nom] || []).map((c) => c.meta?.encre?.hex));
      const teinte = encres.size === 1 && [...encres][0] ? pastille([...encres][0]) : null;
      return el("div", {
        class: `port ${cote} type-${p.type}${p.detail ? " detail" : ""}`, title: p.libelle,
        dataset: { noeud: id, port: p.nom, type: p.type, cote, multiple: p.multiple ? "1" : "" },
      }, cote === "entree" ? [connecteur, nom] : [teinte, nom, connecteur].filter(Boolean));
    };
    element.append(...[
      el("div", { class: "noeud-entete", title: type.description },
        el("span", { class: "noeud-titre" }, noeud.titre || type.titre),
        el("span", { class: "noeud-indicateur", title: LIBELLES_ETAT[this.etats[id]?.garde && etat === "perime" ? "garde" : etat] })),
      el("div", { class: "noeud-ports" },
        el("div", { class: "ports-entree" }, type.entrees.map((p) => port("entree", p))),
        el("div", { class: "ports-sortie" }, sortiesDuNoeud(type, noeud, this.toile.noeuds).map((p) => port("sortie", p)))),
      this.vignette(id, noeud, type),
      this.etats[id]?.etat === "incomplet" ? el("div", { class: "noeud-erreur" }, this.etats[id].erreur) : null,
    ].filter(Boolean));
    return element;
  }

  // Petite image du résultat (ou de l'image choisie, pour un nœud Image)
  vignette(id, noeud, type) {
    if (type.sorties[0]?.type === "palette") {
      // ses couleurs (celles du réglage, sinon celles tirées de l'image au dernier calcul)
      const couleurs = (noeud.reglages?.couleurs?.length ? noeud.reglages.couleurs
        : this.etats[id]?.resultat?.sorties?.palette?.[0]?.meta?.couleurs) || [];
      if (!couleurs.length) return null;
      return el("div", { class: "noeud-vignette noeud-palette" }, couleurs.map((c) => {
        const teinte = pastille(c.hex);
        teinte.title = c.stylo ? `${c.stylo} (${c.hex})` : c.hex;
        return teinte;
      }));
    }
    let source = null;
    let legende = "";
    if (noeud.type === "image" && noeud.reglages?.image) source = urlVignette(noeud.reglages.image);
    if (noeud.type === "objet3d" && noeud.reglages?.objet) source = urlApercuObjet(noeud.reglages.objet);
    const resultat = this.etats[id]?.resultat;
    if (resultat) {
      const premiere = resultat.sorties?.[type.sorties[0]?.nom] || [];
      if (type.sorties[0]?.type === "taille") legende = texteTaille(premiere[0]?.meta);
      else if (type.sorties[0]?.type === "vue") legende = texteVue(premiere[0]?.meta);
      else if (type.sorties[0]?.type === "objet3d" && premiere[0]?.meta?.triangles) {
        legende = `${premiere[0].meta.triangles.toLocaleString("fr-FR")} triangles`;
      }
      else if (premiere.length > 1 || type.sorties[0]?.type === "gcode") {
        legende = type.sorties[0].type === "gcode" ? `${premiere.length} G-code` : `${premiere.length} calques`;
      }
      // première sortie qui se montre en image (le G-code se montre par son tracé)
      for (const sortie of source ? [] : type.sorties) {
        const calques = resultat.sorties?.[sortie.nom] || [];
        if (!calques.length || ["gcode", "taille", "palette", "objet3d", "vue"].includes(sortie.type)) continue;
        source = sortie.type === "traces" || sortie.type === "dessin"
          ? urlFichier(this.toileId, id, resultat.empreinte, calques[0].fichier)
          : urlMiniature(this.toileId, id, resultat.empreinte, calques[0].fichier, 240);
        break;
      }
    }
    if (!source && !legende) return null;
    return el("div", { class: "noeud-vignette" },
      source ? el("img", { src: source, alt: "", loading: "lazy", draggable: "false" }) : null,
      legende ? el("span", { class: "noeud-legende" }, legende) : null);
  }

  elementNote(id, note) {
    return el("div", {
      class: "note", dataset: { element: "note", id },
      style: {
        left: `${note.position[0]}px`, top: `${note.position[1]}px`,
        width: `${note.taille[0]}px`, height: `${note.taille[1]}px`,
        ...(note.couleur ? { background: note.couleur } : {}),
      },
    }, el("div", { class: "note-texte" }, note.texte || "…"), el("span", { class: "poignee-taille" }));
  }

  elementCadre(id, cadre) {
    return el("div", {
      class: "cadre", dataset: { element: "cadre", id },
      style: {
        left: `${cadre.position[0]}px`, top: `${cadre.position[1]}px`,
        width: `${cadre.taille[0]}px`, height: `${cadre.taille[1]}px`,
        ...(cadre.couleur ? { "--couleur-cadre": cadre.couleur } : {}),
      },
    }, el("div", { class: "cadre-titre" }, cadre.titre || "cadre"), el("span", { class: "poignee-taille" }));
  }

  centre(element) {
    const r = element.getBoundingClientRect();
    return this.versMonde(r.left + r.width / 2, r.top + r.height / 2);
  }

  dessinerLiens() {
    if (!this.toile) return;
    const elements = [];
    for (const [id, noeud] of Object.entries(this.toile.noeuds)) {
      for (const [port, liens] of Object.entries(noeud.entrees || {})) {
        liens.forEach((lien, rang) => {
          const a = this.connecteurs.get(`${lien.noeud}|sortie|${lien.port}`);
          const b = this.connecteurs.get(`${id}|entree|${port}`);
          if (!a || !b) return;
          const p1 = this.centre(a), p2 = this.centre(b);
          const cle = cleLien(lien.noeud, lien.port, id, port);
          const type = b.parentElement.dataset.type;
          const d = courbe(p1, p2);
          elements.push(
            elSvg("path", { d, class: `lien type-${type}${this.selection.has(`lien:${cle}`) ? " selectionne" : ""}` }),
            elSvg("path", { d, class: "lien-zone", dataset: { lien: cle } }));
          if (liens.length > 1) {
            elements.push(elSvg("text", { x: p2.x - 16, y: p2.y - 7, class: "lien-rang" }, String(rang + 1)));
          }
        });
      }
    }
    const g = this.geste;
    if (g?.type === "tirer" && g.fin) {
      const depart = this.centre(g.connecteur);
      const [a, b] = g.source.cote === "sortie" ? [depart, g.fin] : [g.fin, depart];
      elements.push(elSvg("path", { d: courbe(a, b), class: `lien provisoire type-${g.source.type}` }));
    }
    this.liens.replaceChildren(...elements);
  }

  // --- sélection et branchement --------------------------------------------------
  selectionner(cles, prevenir = true) {
    this.selection = new Set(cles);
    this.appliquerSelection();
    this.dessinerLiens();
    if (prevenir) this.rappels.selection([...this.selection]);
  }

  appliquerSelection() {
    for (const element of this.monde.querySelectorAll("[data-element]")) {
      element.classList.toggle("selectionne", this.selection.has(`${element.dataset.element}:${element.dataset.id}`));
    }
  }

  commencerConnexion(port) {
    this.connexion = { ...port };
    this.marquerConnexion();
    this.rappels.connexion?.(this.connexion);
  }

  annulerConnexion() {
    if (!this.connexion) return;
    this.connexion = null;
    this.marquerConnexion();
    this.rappels.connexion?.(null);
  }

  static compatibles(a, b) {
    return a && b && a.cote !== b.cote && a.type === b.type && a.noeud !== b.noeud;
  }

  marquerConnexion(source = this.connexion) {
    this.conteneur.classList.toggle("connexion-en-cours", !!source);
    for (const port of this.monde.querySelectorAll(".port")) {
      const d = port.dataset;
      port.classList.toggle("source", !!source && d.noeud === source.noeud && d.port === source.port && d.cote === source.cote);
      port.classList.toggle("compatible", !!source && Plan.compatibles(source, d));
    }
  }

  relier(a, b) {
    const [sortie, entree] = a.cote === "sortie" ? [a, b] : [b, a];
    this.rappels.connecter({ noeud: sortie.noeud, port: sortie.port }, { noeud: entree.noeud, port: entree.port });
  }

  // --- gestes ----------------------------------------------------------------------
  appui(e) {
    if (e.button !== 0 && e.pointerType === "mouse") return;  // clic droit : menu contextuel
    this.dernierTypePointeur = e.pointerType;
    if (e.target.closest("input, textarea, select, button, a")) return;
    this.pointeurs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try { this.conteneur.setPointerCapture(e.pointerId); } catch { /* pointeur déjà relâché */ }
    if (this.pointeurs.size === 2) {
      this.debutPincement();
      return;
    }
    if (this.pointeurs.size > 2) return;
    const base = { depart: { x: e.clientX, y: e.clientY }, deplace: false, pointeur: e.pointerId,
                   ajout: e.shiftKey || e.ctrlKey || e.metaKey || this.modeSelection };
    const port = e.target.closest(".port");
    const zone = e.target.closest(".lien-zone");
    const element = e.target.closest("[data-element]");
    if (port) {
      this.geste = { ...base, type: "port", port: { ...port.dataset }, connecteur: port.querySelector(".connecteur") };
    } else if (zone) {
      this.geste = { ...base, type: "lien", cle: `lien:${zone.dataset.lien}` };
    } else if (element) {
      const cle = `${element.dataset.element}:${element.dataset.id}`;
      const redimensionner = !!e.target.closest(".poignee-taille");
      this.geste = { ...base, type: redimensionner ? "taille" : "element", cle, element };
      this.geste.minuterie = setTimeout(() => this.appuiLong(), DELAI_APPUI_LONG);
    } else {
      this.geste = { ...base, type: "fond", vue0: { ...this.vue } };
      if (e.pointerType !== "mouse") this.geste.minuterie = setTimeout(() => this.appuiLong(), DELAI_APPUI_LONG);
    }
  }

  appuiLong() {
    const g = this.geste;
    if (!g || g.deplace) return;
    g.appuiLong = true;
    navigator.vibrate?.(12);
    this.rappels.menu({ cle: g.cle || null, x: g.depart.x, y: g.depart.y, monde: this.versMonde(g.depart.x, g.depart.y) });
  }

  menuContextuel(e) {
    e.preventDefault();
    if (this.dernierTypePointeur === "touch") return;  // l'appui long s'en charge
    const element = e.target.closest("[data-element]");
    const zone = e.target.closest(".lien-zone");
    const cle = element ? `${element.dataset.element}:${element.dataset.id}` : zone ? `lien:${zone.dataset.lien}` : null;
    if (cle && !this.selection.has(cle)) this.selectionner([cle]);
    this.rappels.menu({ cle, x: e.clientX, y: e.clientY, monde: this.versMonde(e.clientX, e.clientY) });
  }

  mouvement(e) {
    if (!this.pointeurs.has(e.pointerId)) return;
    this.pointeurs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (this.pincement) {
      this.suivrePincement();
      return;
    }
    const g = this.geste;
    if (!g || g.pointeur !== e.pointerId || g.appuiLong) return;
    const dx = e.clientX - g.depart.x, dy = e.clientY - g.depart.y;
    if (!g.deplace) {
      if (Math.hypot(dx, dy) < SEUIL_GLISSE) return;
      g.deplace = true;
      clearTimeout(g.minuterie);
      this.debutGlisse(g, e);
    }
    const z = this.vue.zoom;
    if (g.type === "fond" && g.rectangle) {
      const b = this.conteneur.getBoundingClientRect();
      const x0 = Math.min(g.depart.x, e.clientX) - b.left, y0 = Math.min(g.depart.y, e.clientY) - b.top;
      Object.assign(this.rectangle.style, { left: `${x0}px`, top: `${y0}px`,
        width: `${Math.abs(dx)}px`, height: `${Math.abs(dy)}px` });
    } else if (g.type === "fond") {
      this.vue = { ...this.vue, x: g.vue0.x + dx, y: g.vue0.y + dy };
      this.appliquerVue();
    } else if (g.type === "element") {
      for (const [cle, depart] of g.deplaces) {
        const element = this.elementDe(cle);
        if (!element) continue;
        element.style.left = `${depart[0] + dx / z}px`;
        element.style.top = `${depart[1] + dy / z}px`;
      }
      this.dessinerLiens();
    } else if (g.type === "taille") {
      g.element.style.width = `${Math.max(120, g.taille0[0] + dx / z)}px`;
      g.element.style.height = `${Math.max(60, g.taille0[1] + dy / z)}px`;
    } else if (g.type === "tirer") {
      g.fin = this.versMonde(e.clientX, e.clientY);
      const sous = document.elementFromPoint(e.clientX, e.clientY)?.closest(".port");
      for (const p of this.monde.querySelectorAll(".port.vise")) p.classList.remove("vise");
      if (sous && Plan.compatibles(g.source, sous.dataset)) sous.classList.add("vise");
      this.dessinerLiens();
    }
  }

  // Nœuds et notes que le cadre `id` contient entièrement (sa branche)
  contenuDuCadre(id) {
    const cadre = this.toile.cadres[id];
    const [x0, y0] = cadre.position, [x1, y1] = [x0 + cadre.taille[0], y0 + cadre.taille[1]];
    const cles = [];
    for (const [ident, n] of Object.entries(this.toile.noeuds)) {
      const [x, y] = n.position;
      if (x >= x0 && y >= y0 && x + TAILLE_NOEUD.l <= x1 && y + 60 <= y1) cles.push(`noeud:${ident}`);
    }
    for (const [ident, n] of Object.entries(this.toile.notes || {})) {
      const [x, y] = n.position;
      if (x >= x0 && y >= y0 && x + n.taille[0] <= x1 && y + n.taille[1] <= y1) cles.push(`note:${ident}`);
    }
    return cles;
  }

  elementDe(cle) {
    const [genre, id] = [cle.slice(0, cle.indexOf(":")), cle.slice(cle.indexOf(":") + 1)];
    return this.monde.querySelector(`[data-element="${genre}"][data-id="${CSS.escape(id)}"]`);
  }

  positionDe(cle) {
    const [genre, id] = [cle.slice(0, cle.indexOf(":")), cle.slice(cle.indexOf(":") + 1)];
    const collection = { noeud: this.toile.noeuds, note: this.toile.notes, cadre: this.toile.cadres }[genre];
    return collection?.[id]?.position;
  }

  debutGlisse(g, e) {
    if (g.type === "fond") {
      g.rectangle = g.ajout;
      if (g.rectangle) this.rectangle.hidden = false;
    } else if (g.type === "element") {
      if (!this.selection.has(g.cle)) this.selectionner(g.ajout ? [...this.selection, g.cle] : [g.cle]);
      // un cadre emporte les nœuds et notes qu'il contient entièrement
      const cles = new Set([...this.selection].filter((c) => !c.startsWith("lien:")));
      for (const cle of [...cles]) {
        if (cle.startsWith("cadre:")) for (const c of this.contenuDuCadre(cle.slice(6))) cles.add(c);
      }
      g.deplaces = [...cles].map((cle) => [cle, [...(this.positionDe(cle) || [0, 0])]]);
    } else if (g.type === "taille") {
      g.taille0 = [g.element.offsetWidth, g.element.offsetHeight];
    } else if (g.type === "port") {
      this.annulerConnexion();
      g.type = "tirer";
      g.source = g.port;
      g.fin = this.versMonde(e.clientX, e.clientY);
      this.marquerConnexion(g.source);
    }
  }

  relache(e, annule) {
    const avait = this.pointeurs.delete(e.pointerId);
    if (this.pincement) {
      if (this.pointeurs.size < 2) {
        this.pincement = null;
        this.rappels.vueChangee?.(this.vue);
      }
      this.geste = null;
      return;
    }
    const g = this.geste;
    if (!avait || !g || g.pointeur !== e.pointerId) return;
    this.geste = null;
    clearTimeout(g.minuterie);
    this.rectangle.hidden = true;
    for (const p of this.monde.querySelectorAll(".port.vise")) p.classList.remove("vise");
    if (annule || g.appuiLong) {
      if (g.type === "tirer") this.marquerConnexion();
      if (g.deplace && g.type !== "fond") this.afficher(this.toile, this.etats, this.execution, this.toileId);
      return;
    }
    if (!g.deplace) return this.toucher(g, e);
    if (g.type === "fond" && g.rectangle) {
      const a = this.versMonde(g.depart.x, g.depart.y), b = this.versMonde(e.clientX, e.clientY);
      const [x0, x1] = [Math.min(a.x, b.x), Math.max(a.x, b.x)], [y0, y1] = [Math.min(a.y, b.y), Math.max(a.y, b.y)];
      const pris = [];
      for (const element of this.monde.querySelectorAll("[data-element]")) {
        const cle = `${element.dataset.element}:${element.dataset.id}`;
        const p = this.positionDe(cle);
        if (p && p[0] >= x0 && p[1] >= y0 && p[0] + element.offsetWidth <= x1 && p[1] + element.offsetHeight <= y1) pris.push(cle);
      }
      this.selectionner(g.ajout && !this.modeSelection ? [...this.selection, ...pris] : pris);
    } else if (g.type === "fond") {
      this.rappels.vueChangee?.(this.vue);
    } else if (g.type === "element") {
      const z = this.vue.zoom;
      const dx = (e.clientX - g.depart.x) / z, dy = (e.clientY - g.depart.y) / z;
      this.rappels.deplacer(Object.fromEntries(g.deplaces.map(([cle, p]) => [cle, [Math.round(p[0] + dx), Math.round(p[1] + dy)]])));
    } else if (g.type === "taille") {
      this.rappels.redimensionner(g.cle, [Math.round(g.element.offsetWidth), Math.round(g.element.offsetHeight)]);
    } else if (g.type === "tirer") {
      const sous = document.elementFromPoint(e.clientX, e.clientY);
      const port = sous?.closest(".port");
      this.marquerConnexion();
      this.dessinerLiens();
      if (port && Plan.compatibles(g.source, port.dataset)) this.relier(g.source, port.dataset);
      else if (!sous?.closest("[data-element]") && this.conteneur.contains(sous)) {
        this.rappels.ajouter(this.versMonde(e.clientX, e.clientY), g.source);
      }
    }
  }

  toucher(g, e) {
    if (g.type === "port") {
      const port = g.port;
      if (this.connexion && Plan.compatibles(this.connexion, port)) {
        const source = this.connexion;
        this.annulerConnexion();
        this.relier(source, port);
      } else if (this.connexion && this.connexion.noeud === port.noeud && this.connexion.port === port.port
                 && this.connexion.cote === port.cote) {
        this.annulerConnexion();
      } else {
        this.commencerConnexion(port);
      }
    } else if (g.type === "lien") {
      this.selectionner([g.cle]);
    } else if (g.type === "element" || g.type === "taille") {
      if (g.ajout) {
        const cles = new Set(this.selection);
        cles.has(g.cle) ? cles.delete(g.cle) : cles.add(g.cle);
        this.selectionner([...cles]);
      } else {
        this.selectionner([g.cle]);
      }
    } else if (g.type === "fond") {
      const maintenant = Date.now();
      const precedent = this.dernierToucher;
      this.dernierToucher = { t: maintenant, x: e.clientX, y: e.clientY };
      if (e.pointerType !== "mouse" && precedent && maintenant - precedent.t < DELAI_DOUBLE_TOUCHER
          && Math.hypot(precedent.x - e.clientX, precedent.y - e.clientY) < 30) {
        this.dernierToucher = null;
        this.rappels.ajouter(this.versMonde(e.clientX, e.clientY), this.connexion);
        return;
      }
      if (this.connexion) this.annulerConnexion();
      else if (this.selection.size && !this.modeSelection) this.selectionner([]);
    }
  }

  debutPincement() {
    const g = this.geste;
    if (g) {
      clearTimeout(g.minuterie);
      if (g.deplace && g.type !== "fond") this.afficher(this.toile, this.etats, this.execution, this.toileId);
      this.rectangle.hidden = true;
      this.marquerConnexion();
    }
    this.geste = null;
    const [a, b] = [...this.pointeurs.values()];
    this.pincement = { distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), centre: milieu(a, b), vue: { ...this.vue } };
  }

  suivrePincement() {
    const [a, b] = [...this.pointeurs.values()];
    const p = this.pincement;
    const zoom = borner(p.vue.zoom * Math.hypot(a.x - b.x, a.y - b.y) / p.distance);
    const r = this.conteneur.getBoundingClientRect();
    const c = milieu(a, b);
    const mx = (p.centre.x - r.left - p.vue.x) / p.vue.zoom;
    const my = (p.centre.y - r.top - p.vue.y) / p.vue.zoom;
    this.vue = { x: c.x - r.left - mx * zoom, y: c.y - r.top - my * zoom, zoom };
    this.appliquerVue();
  }

  molette(e) {
    e.preventDefault();
    // Molette de souris (crans) ou pincement du pavé tactile (Ctrl) : zoom ;
    // défilement à deux doigts sur le pavé : déplacement.
    const souris = e.deltaMode !== 0 || (e.deltaX === 0 && Number.isInteger(e.deltaY) && Math.abs(e.deltaY) >= 40);
    if (e.ctrlKey || souris) {
      const pas = e.deltaMode === 1 ? e.deltaY * 0.05 : e.deltaY * (e.ctrlKey ? 0.01 : 0.0015);
      this.zoomer(Math.exp(-pas), e.clientX, e.clientY);
    } else {
      this.vue = { ...this.vue, x: this.vue.x - e.deltaX, y: this.vue.y - e.deltaY };
      this.appliquerVue();
      this.rappels.vueChangee?.(this.vue);
    }
  }
}
