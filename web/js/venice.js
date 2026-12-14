// Nœuds Venice (appels payants) : réglages proposés d'après le catalogue des
// modèles du serveur (/api/venice : formats, résolutions, qualités et tarifs
// de chaque modèle), et confirmation du coût avant de lancer un calcul.

import { el, dialogue } from "./outils.js";
import { api } from "./api.js";
import { controleReglage } from "./formulaires.js";

let etatVenice = null;
let dateEtat = 0;
let compteVenice = null;
let dateCompte = 0;

// État de Venice (clé, crédit, dépense du jour, modèles), gardé une minute
export async function chargerVenice(rafraichir = false) {
  if (!etatVenice || rafraichir || Date.now() - dateEtat > 60_000) {
    etatVenice = await api("/api/venice");
    dateEtat = Date.now();
  }
  return etatVenice;
}

// Crédit restant chez Venice seul (sans les modèles), gardé 30 secondes
export async function chargerCompte(rafraichir = false) {
  if (!compteVenice || rafraichir || Date.now() - dateCompte > 30_000) {
    const promesse = api("/api/venice/compte");
    compteVenice = promesse;
    dateCompte = Date.now();
    promesse.catch(() => { if (compteVenice === promesse) compteVenice = null; });
  }
  return compteVenice;
}

// Après un calcul ou un paiement : crédit et dépense à relire
export function oublierCompte() {
  dateEtat = dateCompte = 0;
}

// 0,03 · 0,026 · 0,29 : trois décimales sous 0,1 $ seulement si la dernière compte
function montant(x) {
  if (x === 0) return "0";
  let texte = x.toFixed(x < 0.1 ? 3 : 2);
  if (x < 0.1 && texte.endsWith("0")) texte = texte.slice(0, -1);
  return texte.replace(".", ",");
}

export const dollars = (x) => `${montant(x)} $`;

// Prix d'une image rendue, comme Modele.prix côté serveur
function prix(m, { resolution = "", qualite = "", images = 1 } = {}) {
  const res = resolution || m.resolution_defaut;
  const q = qualite || m.qualite_defaut;
  let base = m.prix_base || 0;
  if (res && q && m.prix_qualites?.[res]?.[q] !== undefined) base = m.prix_qualites[res][q];
  else if (res && m.prix_resolutions?.[res] !== undefined) base = m.prix_resolutions[res];
  return base + Math.max(0, images - m.images_incluses) * m.prix_image_supp;
}

// Prix possibles d'une image avec ce modèle (toutes résolutions et qualités)
function prixPossibles(m) {
  const valeurs = [];
  const resolutions = new Set([...Object.keys(m.prix_resolutions || {}), ...Object.keys(m.prix_qualites || {})]);
  for (const r of resolutions) {
    const parQualite = Object.values(m.prix_qualites?.[r] || {});
    if (parQualite.length) valeurs.push(...parQualite);
    else if (m.prix_resolutions?.[r] !== undefined) valeurs.push(m.prix_resolutions[r]);
  }
  if (!valeurs.length && m.prix_base !== null && m.prix_base !== undefined) valeurs.push(m.prix_base);
  // modèle d'édition qui fait payer l'image de base comme une image en plus
  const supplement = Math.max(0, 1 - (m.images_incluses ?? 1)) * (m.prix_image_supp || 0);
  return valeurs.map((v) => v + supplement);
}

// « 0,03 $ », ou « 0,02 à 0,84 $ » si le prix dépend de la résolution ou de la qualité
function etiquettePrix(m) {
  const valeurs = prixPossibles(m);
  if (!valeurs.length) return "";
  const min = Math.min(...valeurs), max = Math.max(...valeurs);
  return min === max ? dollars(min) : `${montant(min)} à ${dollars(max)}`;
}

// Confidentialité d'un modèle, d'après Venice : libellé court dans la liste,
// explication sous le choix
const CONFIDENTIALITE = {
  private: ["🔒 privé", "Privé", "calculé par Venice, qui ne garde ni la consigne ni les images."],
  anonymized: ["anonymisé", "Anonymisé", "Venice transmet la consigne et les images à l'entreprise qui fait "
    + "ce modèle, sans dire de quel compte elles viennent ; cette entreprise peut les garder selon ses propres règles."],
};

function liste(libelle, valeur, options, changer, aide = "") {
  const select = el("select", { onchange: (e) => changer(e.target.value) },
    options.map(([v, texte]) => el("option", { value: v, selected: v === valeur }, texte)));
  return el("div", { class: "reglage" }, el("label", {}, libelle), aide ? el("small", { class: "discret" }, aide) : null, select);
}

const connu = (x) => x !== null && x !== undefined;
const diem = (x) => `${x.toFixed(2).replace(".", ",")} DIEM`;

// Heure locale du prochain renouvellement des DIEM (« 01:00 »), ou ""
function heureRenouvellement(compte) {
  const date = compte.renouvellement_diem ? new Date(compte.renouvellement_diem) : null;
  return date && !Number.isNaN(date.getTime())
    ? date.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) : "";
}

// Crédit restant : les DIEM du jour (1 DIEM = 1 $, renouvelés chaque jour)
// et le crédit payant en dollars, qui ne se renouvelle pas
function texteCredit(compte) {
  if (!connu(compte.diem)) return "crédit Venice illisible pour l'instant";
  const heure = heureRenouvellement(compte);
  return `crédit Venice : ${diem(compte.diem)} pour aujourd'hui${heure ? ` (renouvelés à ${heure})` : ""}`
    + (connu(compte.usd) ? ` · ${dollars(compte.usd)} de crédit payant` : "");
}

function compte(venice) {
  const morceaux = [texteCredit(venice)];
  if (venice.depense_jour !== undefined) {
    morceaux.push(`dépensé aujourd'hui : ${dollars(venice.depense_jour)}`
      + (venice.plafond_jour >= 0 ? ` sur ${dollars(venice.plafond_jour)} autorisés` : ""));
  }
  return el("p", { class: "discret compte-venice" }, morceaux.join(" · "));
}

// Ligne du crédit et de la dépense du jour, remplie dès qu'ils sont lus ;
// vide sans clé d'API
export function ligneCompteVenice(rafraichir = false) {
  const ligne = el("div", { dataset: { compteVenice: "1" } });
  chargerCompte(rafraichir).then((c) => { if (c.disponible) ligne.replaceChildren(compte(c)); }).catch(() => {});
  return ligne;
}

// Crédit en bref pour l'en-tête de l'accueil (« Venice : 3,31 DIEM · 12,50 $ »),
// le détail en info-bulle ; null sans clé d'API
export async function creditEnBref() {
  const c = await chargerCompte(true);
  if (!c.disponible) return null;
  if (!connu(c.diem)) return { texte: "Venice : crédit illisible", detail: texteCredit(c) };
  return { texte: `Venice : ${diem(c.diem)}${connu(c.usd) && c.usd > 0 ? ` · ${dollars(c.usd)}` : ""}`,
           detail: compte(c).textContent };
}

// Section « Réglages » d'un nœud Venice ; se redessine à chaque changement
// (les choix proposés dépendent du modèle)
export function formulaireVenice(ed, id, type) {
  const conteneur = el("section", { class: "section reglages venice" }, el("h3", {}, "Réglages"),
    el("p", { class: "discret" }, "chargement du catalogue Venice…"));
  let venice = null;
  const reglage = (cle) => type.reglages.find((r) => r.cle === cle);
  // undefined pour un réglage que ce nœud n'a pas (« Modifier » n'a pas de
  // qualité : le prix d'une résolution prend alors la qualité par défaut)
  const valeur = (cle) => {
    const v = ed.toile.noeuds[id]?.reglages?.[cle];
    return v === undefined ? reglage(cle)?.defaut : v;
  };
  const changer = (valeurs) => {
    ed.changerReglages(id, valeurs);
    dessiner();
  };
  const generique = (cle, libelle) => controleReglage({ ...reglage(cle), libelle: libelle || reglage(cle).libelle },
    valeur(cle), (v) => changer({ [cle]: v }));
  // chaque modèle avec le prix d'une image (fourchette s'il dépend de la résolution ou de la qualité)
  const choixModele = (modeles, defaut, remise) => {
    const avecPrix = (m) => [m.nom + (m.recommande ? " ★" : ""), CONFIDENTIALITE[m.confidentialite]?.[0],
      etiquettePrix(m)].filter(Boolean).join(" · ");
    const modeleDefaut = modeles.find((m) => m.id === defaut);
    const choisi = modeles.find((m) => m.id === (valeur("modele") || defaut));
    const [, titre, explication] = CONFIDENTIALITE[choisi?.confidentialite] || [];
    const description = choisi?.description?.slice(0, 200);
    return liste("modèle (prix d'une image)", valeur("modele"),
      [["", `par défaut (${modeleDefaut ? avecPrix(modeleDefaut) : "aucun"})`],
        ...modeles.map((m) => [m.id, avecPrix(m)])], (v) => changer({ modele: v, ...remise }),
      explication || description
        ? [...(explication ? [el("strong", {}, `${titre} : `), explication] : []),
          explication && description ? " " : null, description]
        : "");
  };
  // résolutions et qualités avec leur prix, l'autre réglage restant celui choisi
  const choixResolution = (m, images = 1) => liste("résolution", valeur("resolution") || m.resolution_defaut || m.resolutions[0],
    m.resolutions.map((r) => [r, `${r} · ${dollars(prix(m, { resolution: r, qualite: valeur("qualite"), images }))}`]),
    (v) => changer({ resolution: v }));
  const choixQualite = (m) => liste("qualité", valeur("qualite") || m.qualite_defaut || m.qualites[0],
    m.qualites.map((q) => [q, `${q} · ${dollars(prix(m, {
      resolution: m.famille === "tier" ? valeur("resolution") : "", qualite: q }))}`]),
    (v) => changer({ qualite: v }));
  const cout = (texte) => el("p", { class: "cout-venice" }, texte, el("span", { class: "discret" }, " · confirmé au lancement"));

  const generer = () => {
    const ident = valeur("modele") || venice.generation_defaut;
    const m = venice.generation.find((x) => x.id === ident);
    const lignes = [choixModele(venice.generation, venice.generation_defaut,
      { taille: "", resolution: "", qualite: "", transparent: false })];
    if (!m) return [...lignes, el("p", { class: "erreur" }, `Modèle inconnu de Venice : ${ident}`)];
    lignes.push(generique("consigne", `consigne (${m.limite_consigne} caractères au plus)`));
    if (m.famille === "pixel") {
      lignes.push(liste("taille (px)", valeur("taille") || venice.tailles_pixel[0],
        venice.tailles_pixel.map((t) => [t, t.replace("x", " × ")]), (v) => changer({ taille: v })));
    } else {
      lignes.push(liste("format", valeur("taille") || m.ratio_defaut || m.ratios[0],
        m.ratios.map((r) => [r, r]), (v) => changer({ taille: v })));
    }
    if (m.famille === "tier") lignes.push(choixResolution(m));
    if (m.qualites.length) lignes.push(choixQualite(m));
    if (venice.styles.length) {
      lignes.push(liste("style", valeur("style"), [["", "aucun"], ...venice.styles.map((s) => [s, s])],
        (v) => changer({ style: v })));
    }
    lignes.push(generique("negatif"), generique("variantes"), generique("graine"));
    if (m.transparent) lignes.push(generique("transparent"));
    const unite = prix(m, { resolution: m.famille === "tier" ? valeur("resolution") : "", qualite: valeur("qualite") });
    lignes.push(cout(`Coût estimé : ${dollars(unite * valeur("variantes"))}`));
    return lignes;
  };

  const modifier = () => {
    const ident = valeur("modele") || venice.edition_defaut;
    const m = venice.edition.find((x) => x.id === ident);
    const lignes = [choixModele(venice.edition, venice.edition_defaut, { ratio: "", resolution: "", transparent: false })];
    if (!m) return [...lignes, el("p", { class: "erreur" }, `Modèle inconnu de Venice : ${ident}`)];
    lignes.push(generique("consigne", `consigne (${m.limite_consigne} caractères au plus)`));
    lignes.push(liste("format", valeur("ratio"), [["", "celui de l'image"],
      ...m.ratios.filter((r) => r !== "auto").map((r) => [r, r])], (v) => changer({ ratio: v })));
    const references = ed.toile.noeuds[id].entrees?.references?.length || 0;
    if (m.famille === "tier") lignes.push(choixResolution(m, 1 + references));
    lignes.push(generique("format"));
    if (m.transparent) lignes.push(generique("transparent"));
    const supplement = m.prix_image_supp > 0 ? `, ${dollars(m.prix_image_supp)} de plus chacune` : "";
    lignes.push(el("p", { class: "discret" }, m.max_images > 1
      ? `Références : ${m.max_images - 1} au plus avec ce modèle${supplement}.` : "Ce modèle n'accepte pas d'image de référence."));
    const unite = prix(m, { resolution: m.famille === "tier" ? valeur("resolution") : "", images: 1 + references });
    lignes.push(cout(`Coût estimé : ${dollars(unite)} par image à modifier`));
    return lignes;
  };

  const contenu = () => {
    const lignes = [];
    if (venice.erreur) lignes.push(el("p", { class: "erreur" }, venice.erreur));
    if (venice.disponible) lignes.push(compte(venice));
    if (type.id === "venice_agrandir") {
      const prixFacteur = venice.prix_agrandir?.[String(valeur("facteur"))];
      const facteurs = reglage("facteur").choix.map(([v, texte]) => [String(v), texte, v]);
      const choixFacteur = liste("agrandissement", String(valeur("facteur")), facteurs.map(([v, texte]) => {
        const p = venice.prix_agrandir?.[v];
        return [v, p !== undefined ? `${texte} · ${dollars(p)}` : texte];
      }), (v) => changer({ facteur: facteurs.find((f) => f[0] === v)[2] }));
      return [...lignes, choixFacteur, generique("creativite"),
        prixFacteur !== undefined ? cout(`Coût estimé : ${dollars(prixFacteur)} par image`) : null].filter(Boolean);
    }
    if (type.id === "venice_detourer") {
      return [...lignes, venice.prix_detourer !== undefined ? cout(`Coût estimé : ${dollars(venice.prix_detourer)} par image`) : null]
        .filter(Boolean);
    }
    if (!venice.generation) {  // catalogue indisponible : réglages bruts
      return [...lignes, ...type.reglages.map((r) => generique(r.cle))];
    }
    return [...lignes, ...(type.id === "venice_generer" ? generer() : modifier())];
  };

  const dessiner = () => {
    if (!ed.toile.noeuds[id] || !venice) return;
    conteneur.replaceChildren(el("h3", {}, "Réglages"), ...contenu());
  };
  chargerVenice().then((v) => { venice = v; dessiner(); }).catch((e) => {
    conteneur.replaceChildren(el("h3", {}, "Réglages"), el("p", { class: "erreur" }, e.message));
  });
  return conteneur;
}

// Fenêtre de confirmation des appels payants d'un calcul ; retourne les
// confirmations à renvoyer au serveur, ou null
export async function confirmerPaiement({ noeuds, depense_jour: depense, plafond_jour: plafond, diem }) {
  const erreurs = noeuds.filter((n) => n.erreur);
  const total = noeuds.reduce((somme, n) => somme + (n.cout || 0), 0);
  const situation = [];
  if (depense !== null && depense !== undefined) {
    situation.push(`Déjà dépensé aujourd'hui : ${dollars(depense)}${plafond >= 0 ? ` sur ${dollars(plafond)} autorisés` : ""}.`);
  }
  if (diem !== null && diem !== undefined) situation.push(`Quota Venice : ${diem.toFixed(2).replace(".", ",")} DIEM restants.`);
  const contenu = el("div", { class: "confirmation-paiement" },
    el("p", {}, "Ce calcul appelle Venice, un service payant :"),
    el("ul", {}, noeuds.map((n) => el("li", {}, el("strong", {}, n.titre), " ",
      n.erreur ? el("span", { class: "erreur" }, n.erreur)
               : el("span", {}, `${n.detail} : `, el("strong", {}, dollars(n.cout)))))),
    erreurs.length
      ? el("p", { class: "erreur" }, "Corrige d'abord les réglages signalés.")
      : el("p", {}, `Total : ${dollars(total)} au plus. Le calcul s'arrête avant tout appel qui dépasserait ce montant.`),
    situation.length ? el("p", { class: "discret" }, situation.join(" ")) : null,
    el("p", { class: "discret" }, "Les images reçues entrent dans la bibliothèque, même si tu annules ensuite."));
  const boutons = erreurs.length ? [{ libelle: "Fermer", valeur: false, principal: true }]
    : [{ libelle: "Annuler", valeur: false }, { libelle: `Payer et lancer (${dollars(total)})`, valeur: true, principal: true }];
  if (!(await dialogue("Appels payants", contenu, boutons))) return null;
  oublierCompte();  // crédit et dépense du jour à relire
  return Object.fromEntries(noeuds.map((n) => [n.noeud, { reglages: n.reglages, plafond: n.cout }]));
}
