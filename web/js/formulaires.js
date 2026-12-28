// Contrôles des réglages d'un nœud, générés d'après leur description
// (moteur/registre.py, Reglage) : `controleReglage(reglage, valeur, changer)`
// retourne un élément ; `changer(nouvelleValeur)` est appelé à chaque modification.

import { el, pastille } from "./outils.js";

const MOTIF_TEXTE_INTERDIT = /["$\\{}\u0000-\u001f]/;
const MOTIF_RANGS = /^\s*\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*\s*$/;

// Rangs d'un texte comme « 2, 4-6 », dans l'ordre et sans doublon (lire_rangs côté serveur)
function lireRangs(texte) {
  const rangs = [];
  for (const morceau of texte.split(",")) {
    const bornes = morceau.split("-").map(Number);
    const [debut, fin] = [bornes[0], bornes[bornes.length - 1]];
    const pas = fin >= debut ? 1 : -1;
    for (let rang = debut; rang !== fin + pas; rang += pas) if (!rangs.includes(rang)) rangs.push(rang);
  }
  return rangs;
}

function arrondir(valeur) {
  return Number.isInteger(valeur) ? valeur : Math.round(valeur * 10000) / 10000;
}

function pasCurseur(r) {
  if (r.pas) return r.pas;
  if (r.type === "entier") return 1;
  const etendue = r.max - r.min;
  const pas = 10 ** Math.floor(Math.log10(etendue / 200));
  return pas || 0.01;
}

function champNombre(r, valeur, changer) {
  const entier = r.type === "entier";
  const nombre = el("input", { type: "number", step: entier ? "1" : "any", value: arrondir(valeur),
                               min: r.min ?? undefined, max: r.max ?? undefined, inputmode: "decimal" });
  const bornes = r.min !== undefined && r.max !== undefined;
  const curseur = bornes ? el("input", { type: "range", min: r.min, max: r.max, step: pasCurseur(r), value: valeur,
                                         "aria-label": r.libelle }) : null;
  const appliquer = (brut, depuis) => {
    let v = Number(brut);
    if (!Number.isFinite(v)) return;
    if (entier) v = Math.round(v);
    if (r.min !== undefined) v = Math.max(r.min, v);
    if (r.max !== undefined) v = Math.min(r.max, v);
    if (depuis !== nombre) nombre.value = arrondir(v);
    if (curseur && depuis !== curseur) curseur.value = v;
    changer(v);
  };
  nombre.addEventListener("change", () => appliquer(nombre.value, nombre));
  curseur?.addEventListener("input", () => appliquer(curseur.value, curseur));
  return el("div", { class: "controle" }, curseur, nombre);
}

function champCouleur(r, valeur, changer) {
  const hexa = "#" + valeur.slice(0, 3).map((v) => v.toString(16).padStart(2, "0")).join("");
  const couleur = el("input", { type: "color", value: hexa, "aria-label": r.libelle });
  const alpha = r.alpha ? el("input", { type: "range", min: 0, max: 255, step: 1, value: valeur[3],
                                        title: "opacité", "aria-label": `${r.libelle} : opacité` }) : null;
  const envoyer = () => {
    const h = couleur.value;
    const rgb = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    changer(alpha ? [...rgb, Number(alpha.value)] : rgb);
  };
  couleur.addEventListener("input", envoyer);
  alpha?.addEventListener("input", envoyer);
  return el("div", { class: "controle" }, couleur, alpha);
}

function champPoint(r, valeur, changer) {
  const champs = valeur.map((v, i) => el("input", { type: "number", step: "any", value: arrondir(v),
                                                    "aria-label": `${r.libelle} ${i ? "y" : "x"}` }));
  for (const champ of champs) {
    champ.addEventListener("change", () => {
      const v = champs.map((c) => Number(c.value));
      if (v.every(Number.isFinite)) changer(v);
    });
  }
  return el("div", { class: "controle point" }, el("span", {}, "x"), champs[0], el("span", {}, "y"), champs[1]);
}

// Rangs de calques : un texte (« 2, 4-5 »), et une case par calque reçu
// quand les nœuds d'avant sont calculés (cocher ajoute le rang à la fin)
function champRangs(valeur, changer, calques) {
  const champ = el("input", { type: "text", value: valeur, maxlength: 200, spellcheck: "false",
                              "aria-label": "rangs des calques" });
  const valide = (texte) => MOTIF_RANGS.test(texte) && lireRangs(texte).every((r) => r >= 1 && r <= 999);
  const cases = [];
  const cocher = () => {
    const choisis = valide(champ.value) ? lireRangs(champ.value) : [];
    cases.forEach((c, i) => { c.checked = choisis.includes(i + 1); });
  };
  champ.addEventListener("change", () => {
    if (!valide(champ.value)) {
      champ.setCustomValidity("rangs de 1 à 999 : « 1 », « 2, 4-5 »…");
      champ.reportValidity();
      return;
    }
    champ.setCustomValidity("");
    changer(champ.value.trim());
    cocher();
  });
  if (!calques) {
    return el("div", { class: "champ-rangs" }, champ,
      el("small", { class: "discret" }, "Calcule les nœuds d'avant pour choisir dans la liste de leurs calques."));
  }
  const liste = calques.map((calque, i) => {
    const boite = el("input", { type: "checkbox" });
    boite.addEventListener("change", () => {
      let rangs = valide(champ.value) ? lireRangs(champ.value) : [];
      rangs = boite.checked ? [...rangs, i + 1] : rangs.filter((r) => r !== i + 1);
      if (!rangs.length) {  // il faut garder au moins un calque
        boite.checked = true;
        return;
      }
      champ.value = rangs.join(", ");
      champ.setCustomValidity("");
      changer(champ.value);
    });
    cases.push(boite);
    return el("label", { class: "case-calque" }, boite, el("span", { class: "rang" }, `${i + 1}`),
      calque.meta?.encre?.hex ? pastille(calque.meta.encre.hex) : null, el("span", {}, calque.nom));
  });
  cocher();
  return el("div", { class: "champ-rangs" }, champ, el("div", { class: "cases-calques" }, liste));
}

// Groupes de calques (« 1, 3, 7 ; 2, 4-5 ») : un texte, et pour chaque calque
// reçu (quand les nœuds d'avant sont calculés) la liste de son groupe
function champGroupes(valeur, changer, calques) {
  const champ = el("input", { type: "text", value: valeur, maxlength: 500, spellcheck: "false",
                              "aria-label": "groupes de calques" });
  const lire = (texte) => (texte.trim() ? texte.split(";").map(lireRangs) : []);
  const valide = (texte) => {
    if (!texte.trim()) return true;
    if (!texte.split(";").every((m) => MOTIF_RANGS.test(m))) return false;
    const rangs = lire(texte).flat();
    return rangs.every((r) => r >= 1 && r <= 999) && new Set(rangs).size === rangs.length;
  };
  const listes = [];
  const montrer = () => {  // listes d'après le texte
    const groupes = valide(champ.value) ? lire(champ.value) : [];
    listes.forEach((liste, i) => {
      const k = groupes.findIndex((g) => g.includes(i + 1));
      liste.value = String(k + 1);
    });
  };
  champ.addEventListener("change", () => {
    if (!valide(champ.value)) {
      champ.setCustomValidity("groupes de rangs de 1 à 999, chaque rang une fois : « 1, 3, 7 ; 2, 4-5 »");
      champ.reportValidity();
      return;
    }
    champ.setCustomValidity("");
    changer(champ.value.trim());
    montrer();
  });
  if (!calques) {
    return el("div", { class: "champ-rangs" }, champ,
      el("small", { class: "discret" }, "Calcule les nœuds d'avant pour former les groupes dans la liste de leurs calques."));
  }
  // listes → texte : un groupe par numéro choisi, ses calques dans l'ordre (le
  // premier donne son encre au calque fusionné)
  const ecrire = () => {
    const parGroupe = new Map();
    listes.forEach((liste, i) => {
      const g = Number(liste.value);
      if (g) parGroupe.set(g, [...(parGroupe.get(g) || []), i + 1]);
    });
    champ.value = [...parGroupe.keys()].sort((a, b) => a - b).map((g) => parGroupe.get(g).join(", ")).join(" ; ");
    champ.setCustomValidity("");
    changer(champ.value);
  };
  const nombreGroupes = Math.min(calques.length, 12);
  const lignes = calques.map((calque, i) => {
    const liste = el("select", { "aria-label": `groupe du calque ${i + 1}`, onchange: ecrire },
      el("option", { value: "0" }, "—"),
      Array.from({ length: nombreGroupes }, (_, g) => el("option", { value: String(g + 1) }, `groupe ${g + 1}`)));
    listes.push(liste);
    return el("div", { class: "case-calque" }, el("span", { class: "rang" }, `${i + 1}`),
      calque.meta?.encre?.hex ? pastille(calque.meta.encre.hex) : null, el("span", { class: "nom-calque" }, calque.nom), liste);
  });
  montrer();
  return el("div", { class: "champ-rangs" }, champ, el("div", { class: "cases-calques" }, lignes),
    el("small", { class: "discret" }, "« — » : le calque passe tel quel."));
}

function champTexte(r, valeur, changer) {
  const champ = el("input", { type: "text", value: valeur, maxlength: 500, spellcheck: "false" });
  champ.addEventListener("change", () => {
    if (MOTIF_TEXTE_INTERDIT.test(champ.value)) {
      champ.setCustomValidity("sans guillemets, $, accolades ni barre oblique inverse");
      champ.reportValidity();
      return;
    }
    champ.setCustomValidity("");
    changer(champ.value);
  });
  return champ;
}

function champCommande(r, valeur, changer) {
  const zone = el("textarea", { rows: 4, spellcheck: "false", class: "commande", maxlength: 4000 }, valeur);
  zone.addEventListener("change", () => changer(zone.value));
  return zone;
}

// Palette : liste de couleurs "#rrggbb" ; vide = trouvée automatiquement
function champPalette(r, valeur, changer, options) {
  const conteneur = el("div", { class: "palette" });
  const dessiner = (couleurs) => {
    const liste = el("div", { class: "palette-couleurs" }, couleurs.map((c, i) => el("span", { class: "couleur-palette" },
      el("input", { type: "color", value: c, "aria-label": `couleur ${i + 1}`,
                    oninput: (e) => { couleurs[i] = e.target.value; changer([...couleurs]); } }),
      el("button", { class: "petit", title: "retirer", "aria-label": `retirer la couleur ${i + 1}`,
                     onclick: () => { couleurs.splice(i, 1); changer([...couleurs]); dessiner(couleurs); } }, "✕"))));
    const boutons = el("div", { class: "boutons-palette" },
      couleurs.length < 12 ? el("button", { class: "petit", onclick: () => {
        couleurs.push("#000000"); changer([...couleurs]); dessiner(couleurs);
      } }, "+ couleur") : null,
      couleurs.length ? el("button", { class: "petit", onclick: () => { changer([]); dessiner([]); } },
        "vider (palette automatique)") : null,
      options.paletteTrouvee?.length ? el("button", { class: "petit", onclick: () => {
        const trouvee = [...options.paletteTrouvee];
        changer(trouvee); dessiner(trouvee);
      } }, "reprendre la palette trouvée") : null,
      options.pipette ? el("button", {
        class: "petit", disabled: !options.pipette.source,
        title: options.pipette.source ? "choisir les couleurs sur l'image reçue" : "branche d'abord une image sur ce nœud",
        onclick: async () => {
          const choisie = await options.pipette.ouvrir([...couleurs]);
          if (choisie) { changer(choisie); dessiner(choisie); }
        } }, "🎯 pipette sur l'image…") : null);
    conteneur.replaceChildren(
      couleurs.length ? liste : el("span", { class: "discret" }, "palette trouvée automatiquement"), boutons);
  };
  dessiner([...valeur]);
  return conteneur;
}

// Couleurs nommées du nœud Palette : [{hex, stylo}], 12 au plus, toutes
// différentes ; vide = tirées de l'image branchée. L'ordre est celui des
// sorties couleur1, couleur2… de la séparation.
function champStylos(r, valeur, changer, options) {
  const conteneur = el("div", { class: "palette stylos" });
  const nommes = (hexas, avant) => hexas.map((hex) => ({ hex, stylo: avant.find((c) => c.hex === hex)?.stylo || "" }));
  const appliquer = (couleurs) => { changer(couleurs.map((c) => ({ ...c }))); dessiner(couleurs); };
  const couleurLibre = (couleurs) => {
    for (const hex of ["#000000", "#d8322a", "#1f4ea8", "#2e9d4a", "#e8c547", "#7b3fa0", "#e8833a", "#795548",
                       "#e91e63", "#00a0b0", "#607d8b", "#9e9e9e"]) {
      if (!couleurs.some((c) => c.hex === hex)) return hex;
    }
    return "#000000";
  };
  const dessiner = (couleurs) => {
    const lignes = couleurs.map((c, i) => el("div", { class: "stylo-palette" },
      el("input", { type: "color", value: c.hex, "aria-label": `couleur ${i + 1}`, onchange: (e) => {
        const hex = e.target.value.toLowerCase();
        if (couleurs.some((autre, j) => j !== i && autre.hex === hex)) {
          e.target.value = c.hex;
          e.target.setCustomValidity("cette couleur est déjà dans la palette");
          e.target.reportValidity();
          return;
        }
        couleurs[i] = { ...c, hex };
        appliquer(couleurs);
      } }),
      el("input", { type: "text", value: c.stylo, maxlength: 60, placeholder: "nom du stylo (facultatif)",
                    "aria-label": `nom du stylo de la couleur ${i + 1}`, spellcheck: "false",
                    onchange: (e) => { couleurs[i] = { ...c, stylo: e.target.value.trim() }; changer(couleurs.map((x) => ({ ...x }))); } }),
      el("button", { class: "petit", title: "monter (l'ordre est celui des sorties de la séparation)",
                     "aria-label": `monter la couleur ${i + 1}`, disabled: i === 0,
                     onclick: () => { couleurs.splice(i - 1, 0, couleurs.splice(i, 1)[0]); appliquer(couleurs); } }, "↑"),
      el("button", { class: "petit", title: "retirer", "aria-label": `retirer la couleur ${i + 1}`,
                     onclick: () => { couleurs.splice(i, 1); appliquer(couleurs); } }, "✕")));
    const boutons = el("div", { class: "boutons-palette" },
      couleurs.length < 12 ? el("button", { class: "petit", onclick: () => {
        couleurs.push({ hex: couleurLibre(couleurs), stylo: "" }); appliquer(couleurs);
      } }, "+ couleur") : null,
      couleurs.length ? el("button", { class: "petit", onclick: () => appliquer([]) },
        options.imageBranchee ? "vider (tirer de l'image)" : "vider") : null,
      options.paletteTrouvee?.length && !couleurs.length ? el("button", { class: "petit",
        title: "copie les couleurs trouvées dans la palette, pour les nommer ou les retoucher",
        onclick: () => appliquer(nommes(options.paletteTrouvee, [])) }, "figer la palette trouvée") : null,
      options.pipette ? el("button", {
        class: "petit", disabled: !options.pipette.source,
        title: options.pipette.source ? "choisir les couleurs sur l'image reçue" : "branche d'abord une image sur ce nœud",
        onclick: async () => {
          const choisie = await options.pipette.ouvrir(couleurs.map((c) => c.hex));
          if (choisie) appliquer(nommes([...new Set(choisie.map((h) => h.toLowerCase()))], couleurs));
        } }, "🎯 pipette sur l'image…") : null,
      options.mesPalettes ? el("button", { class: "petit", onclick: async () => {
        const chargee = await options.mesPalettes(couleurs.map((c) => ({ ...c })));
        if (chargee) appliquer(chargee.map((c) => ({ hex: c.hex, stylo: c.stylo || "" })));
      } }, "🗂 Mes palettes…") : null);
    conteneur.replaceChildren(
      couleurs.length ? el("div", { class: "palette-couleurs" }, lignes)
        : el("span", { class: "discret" }, options.imageBranchee ? "couleurs tirées de l'image branchée"
                                                                 : "palette vide : ajoute des couleurs, ou branche une image"),
      boutons);
  };
  dessiner(structuredClone(valeur || []));
  return conteneur;
}

// Couleur et largeur du trait de chaque calque reçu (nœud Rendu) : seules
// les valeurs changées sont gardées ; ↺ rend celles par défaut.
function champStyles(valeur, changer, calques, largeurDefaut) {
  const styles = structuredClone(valeur || {});
  const envoyer = () => changer(Object.fromEntries(Object.entries(styles).filter(([, s]) => Object.keys(s).length)));
  const noms = calques ? calques.map((c) => c.nom) : Object.keys(styles);
  const lignes = noms.map((nom) => {
    const calque = calques?.find((c) => c.nom === nom);
    const hexDefaut = calque?.meta?.encre?.hex || "#000000";
    const style = styles[nom] || {};
    const couleur = el("input", { type: "color", value: style.couleur || hexDefaut, "aria-label": `couleur de ${nom}` });
    const largeur = el("input", { type: "number", min: 0.05, max: 3, step: 0.05, value: style.epaisseur ?? "",
                                  placeholder: largeurDefaut === undefined ? "défaut" : String(largeurDefaut),
                                  "aria-label": `largeur du trait de ${nom} (mm)` });
    couleur.addEventListener("change", () => {
      styles[nom] = { ...styles[nom], couleur: couleur.value.toLowerCase() };
      envoyer();
    });
    largeur.addEventListener("change", () => {
      const texte = largeur.value.trim();
      const nombre = Number(texte.replace(",", "."));
      if (texte && !(nombre >= 0.05 && nombre <= 3)) {
        largeur.setCustomValidity("de 0,05 à 3 mm");
        largeur.reportValidity();
        return;
      }
      largeur.setCustomValidity("");
      styles[nom] = { ...styles[nom] };
      if (texte) styles[nom].epaisseur = nombre; else delete styles[nom].epaisseur;
      envoyer();
    });
    const defaut = el("button", { class: "lien-discret", title: "couleur et largeur par défaut", onclick: () => {
      delete styles[nom];
      couleur.value = hexDefaut;
      largeur.value = "";
      envoyer();
    } }, "↺");
    return el("div", { class: "style-calque" }, couleur, el("span", { class: "nom" }, nom), largeur,
      el("small", { class: "discret" }, "mm"), defaut);
  });
  return el("div", { class: "champ-styles" }, lignes,
    calques ? null : el("small", { class: "discret" }, "Calcule les nœuds d'avant pour régler chaque G-code."));
}

// Retouche, marques du détourage, taches de la colorisation : leur résumé et
// la fenêtre où les peindre (options.peinture, préparé par l'inspecteur)
const PEINTS = { retouche: "retouches", marques: "marques", taches: "taches" };
function champPeinture(peinture, type) {
  if (!peinture) return el("span", { class: "discret" }, PEINTS[type]);
  return el("div", { class: "champ-peinture" },
    el("span", {}, peinture.resume),
    peinture.message ? el("small", { class: "discret" }, peinture.message) : null,
    el("div", { class: "actions" },
      el("button", { disabled: !peinture.pret, onclick: peinture.ouvrir }, peinture.bouton),
      peinture.calculer ? el("button", { onclick: peinture.calculer }, "▶ Calculer les nœuds d'avant") : null));
}

export function controleReglage(r, valeur, changer, options = {}) {
  let controle;
  switch (r.type) {
    case "reel":
    case "entier":
      controle = champNombre(r, valeur, changer);
      break;
    case "booleen": {
      const case_ = el("input", { type: "checkbox", checked: !!valeur, onchange: (e) => changer(e.target.checked) });
      return el("div", { class: "reglage booleen" }, el("label", {}, case_, r.libelle));
    }
    case "choix":
      controle = el("select", { onchange: (e) => changer(Number(e.target.value)) },
        r.choix.map((libelle, i) => el("option", { value: i, selected: i === valeur }, libelle)));
      break;
    case "option":
      controle = el("select", { onchange: (e) => changer(e.target.value) },
        r.choix.map(([v, libelle]) => el("option", { value: v, selected: v === valeur }, libelle)));
      break;
    case "couleur":
      controle = champCouleur(r, valeur, changer);
      break;
    case "point":
      controle = champPoint(r, valeur, changer);
      break;
    case "texte":
      controle = champTexte(r, valeur, changer);
      break;
    case "commande":
      controle = champCommande(r, valeur, changer);
      break;
    case "palette":
      controle = champPalette(r, valeur, changer, options);
      break;
    case "stylos":
      controle = champStylos(r, valeur, changer, options);
      break;
    case "image":
      controle = options.choixImage(valeur, changer);
      break;
    case "objet3d":
      controle = options.choixObjet(valeur, changer);
      break;
    case "rangs":
      controle = champRangs(valeur, changer, options.calquesEntree);
      break;
    case "styles":
      controle = champStyles(valeur, changer, options.calquesEntree, options.valeurs?.epaisseur_trait_mm);
      break;
    case "groupes":
      controle = champGroupes(valeur, changer, options.calquesEntree);
      break;
    case "retouche":
    case "marques":
    case "taches":
      controle = champPeinture(options.peinture, r.type);
      break;
    case "consigne": {
      controle = el("textarea", { rows: 4, maxlength: 4000, spellcheck: "true" });
      controle.value = valeur;
      controle.addEventListener("change", () => changer(controle.value));
      break;
    }
    case "identifiant": {
      controle = el("input", { type: "text", value: valeur, maxlength: 100, spellcheck: "false" });
      controle.addEventListener("change", () => {
        const ok = /^[A-Za-z0-9._:/+-]*$/.test(controle.value);
        controle.setCustomValidity(ok ? "" : "lettres, chiffres et . _ : / + - seulement");
        if (ok) changer(controle.value); else controle.reportValidity();
      });
      break;
    }
    default:
      controle = el("span", { class: "discret" }, `réglage non pris en charge (${r.type})`);
  }
  const modifie = JSON.stringify(valeur) !== JSON.stringify(r.defaut);
  return el("div", { class: `reglage${modifie ? " modifie" : ""}` },
    el("label", {}, r.libelle,
      modifie && r.type !== "image" && r.type !== "objet3d" && options.reinitialiser
        ? el("button", { class: "lien-discret", title: PEINTS[r.type] ? `retirer toutes les ${PEINTS[r.type]}`
                                                                       : `valeur par défaut : ${JSON.stringify(r.defaut)}`,
                         onclick: options.reinitialiser }, "↺") : null),
    r.aide ? el("small", { class: "discret" }, r.aide) : null,
    controle);
}
