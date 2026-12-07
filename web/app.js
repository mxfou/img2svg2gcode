// Interface web de img2svg2gcode : JavaScript sans dépendance ni étape de build.
// Le serveur (web.py) expose l'API JSON sous /api ; cette page n'en est qu'un client.

const $ = (selecteur, racine = document) => racine.querySelector(selecteur);

const LIBELLES_ETAT = {
  en_attente: "en attente", en_cours: "en cours", termine: "terminé",
  echec: "échec", annule: "annulé", interrompu: "interrompu",
};
const ETATS_ACTIFS = new Set(["en_attente", "en_cours"]);
const NOMS_COULEURS = { cyan: "cyan", magenta: "magenta", yellow: "jaune", black: "noir" };
const CANAUX_1_CMYK = ["cyan", "magenta", "yellow", "black"]; // image_000000 … 000003
const CLE_COTE_MAX = "img2svg2gcode.cote_max";   // choix de réduction, mémorisé par navigateur
const COTE_MAX_DEFAUT = "2000";
const CLE_MODE = "img2svg2gcode.mode";           // mode des nouveaux travaux, mémorisé par navigateur
// Mode couleurs : fichiers "couleur<n>_<rrggbb>.<ext>" (numéro du stylo, couleur en hexadécimal)
const MOTIF_COULEUR = /^couleur(\d+)_([0-9a-f]{6})\./;
// Étapes finales, communes aux deux modes : leurs fichiers ne sont pas des images d'étape
const ETAPES_FINALES = new Set(["redimensionner", "gcode", "previsualiser"]);
// Cartes du choix du mode à l'accueil : titre, explication et dessin (encre sur papier blanc,
// lisible dans les deux thèmes). Un mode absent d'ici a une carte avec son seul libellé.
const PRESENTATION_MODES = {
  cmjn: {
    titre: "CMJN",
    description: "Quatre encres superposées (cyan, magenta, jaune, noir), comme en imprimerie : "
      + "les teintes naissent de leur mélange.",
    dessin: `<svg viewBox="0 0 96 64" aria-hidden="true">
      <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
      <g class="melange">
        <circle cx="39" cy="25" r="15" fill="#00aeef"/>
        <circle cx="57" cy="25" r="15" fill="#ec008c"/>
        <circle cx="48" cy="40" r="15" fill="#fff200"/>
      </g></svg>`,
  },
  couleurs: {
    titre: "Couleurs",
    description: "L'image est découpée en aplats, un par stylo de la palette (trouvée "
      + "automatiquement ou imposée) : chaque couleur est tracée telle quelle.",
    dessin: `<svg viewBox="0 0 96 64" aria-hidden="true">
      <rect class="papier" x="0.5" y="0.5" width="95" height="63" rx="6"/>
      <path d="M1 7a6 6 0 0 1 6-6h82a6 6 0 0 1 6 6v39H1z" fill="#7cc0ea"/>
      <circle cx="70" cy="18" r="9" fill="#f5a623"/>
      <path d="M1 40c14-13 30-17 46-8s32 3 48-6v24H1z" fill="#3f9a5a"/>
      <path d="M1 44c20-6 46-6 94 0v13a6 6 0 0 1-6 6H7a6 6 0 0 1-6-6z" fill="#b5523b"/>
    </svg>`,
  },
};

let config = null;          // réponse de /api/parametres (dont la version de la page chargée)
let travail = null;         // travail ouvert (réponse de /api/travaux/<id>)
let flux = null;            // EventSource du journal
let valeurs = {};           // paramètres affichés dans le formulaire
let controles = {};         // clé -> fonction qui affiche une valeur dans le formulaire

// ---------------------------------------------------------------------------
// Utilitaires
// ---------------------------------------------------------------------------
async function api(chemin, options = {}) {
  const reponse = await fetch(chemin, options);
  if (!reponse.ok) {
    let message = `erreur ${reponse.status}`;
    try { message = (await reponse.json()).erreur || message; } catch { /* pas de JSON */ }
    throw new Error(message);
  }
  return reponse.status === 204 ? null : reponse.json();
}

let minuterieNotification = null;
function notifier(message, erreur = false) {
  const boite = $("#notification");
  boite.textContent = message;
  boite.classList.toggle("erreur", erreur);
  boite.hidden = false;
  clearTimeout(minuterieNotification);
  minuterieNotification = setTimeout(() => { boite.hidden = true; }, erreur ? 6000 : 3000);
}

// el("div", {class: "x", onclick: f}, enfant1, "texte", …)
function el(balise, attributs = {}, ...enfants) {
  const noeud = document.createElement(balise);
  for (const [cle, valeur] of Object.entries(attributs)) {
    if (valeur === undefined || valeur === null || valeur === false) continue;
    if (cle.startsWith("on")) noeud.addEventListener(cle.slice(2), valeur);
    else if (cle === "class") noeud.className = valeur;
    else if (valeur === true) noeud.setAttribute(cle, "");
    else noeud.setAttribute(cle, valeur);
  }
  noeud.append(...enfants.flat().filter((e) => e !== null && e !== undefined && e !== false));
  return noeud;
}

function formaterDate(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}

function arrondir(x, decimales) {
  const f = 10 ** decimales;
  return Math.round(x * f) / f;
}

function estActif(execution) {
  return Boolean(execution && ETATS_ACTIFS.has(execution.etat));
}

// Configuration du mode du travail ouvert : ses étapes et ses paramètres
function modeTravail() { return config.modes[travail.mode] || config.modes[config.mode_defaut]; }
function etapes() { return modeTravail().etapes; }
function parametres() { return modeTravail().parametres; }
function dossierDe(commande) { return etapes().find((e) => e.commande === commande).dossier; }
const memeValeur = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function lireStockage(cle) {
  try { return localStorage.getItem(cle); } catch { return null; }  // stockage indisponible
}
function ecrireStockage(cle, valeur) {
  try { localStorage.setItem(cle, valeur); } catch { /* tant pis */ }
}

// Les fichiers gardent le même nom d'une exécution à l'autre : on ajoute la
// date de fin de la dernière exécution pour que le navigateur les recharge.
function version() {
  return encodeURIComponent(travail.execution?.fin || travail.execution?.debut || travail.cree);
}
function urlFichier(dossier, nom, telecharger = false) {
  return `/api/travaux/${travail.id}/fichiers/${dossier}/${nom}?v=${version()}${telecharger ? "&telecharger" : ""}`;
}
function urlMiniature(dossier, nom, px) {
  return `/api/travaux/${travail.id}/miniatures/${dossier}/${nom}?taille=${px}&v=${version()}`;
}

// ---------------------------------------------------------------------------
// Mise à jour de l'interface : une page restée ouverte pendant une mise à
// jour du serveur ne doit pas continuer avec l'ancien code (par exemple
// envoyer une image sans l'option de réduction qu'elle ne connaît pas).
// ---------------------------------------------------------------------------
async function pageObsolete() {
  try {
    const { version } = await api("/api/version");
    return version !== config.version;
  } catch {
    return false;  // serveur injoignable : on ne recharge pas à l'aveugle
  }
}

async function verifierVersion() {
  if (!(await pageObsolete())) return;
  if (document.querySelector("#vue-travail:not([hidden]) .modifie")) {
    // des réglages non lancés seraient perdus : on prévient au lieu de recharger
    notifier("Nouvelle version de l'interface disponible : recharge la page quand tu auras lancé tes réglages.");
  } else {
    location.reload();
  }
}

// ---------------------------------------------------------------------------
// Navigation : #/ (accueil) ou #/travail/<id>
// ---------------------------------------------------------------------------
function router() {
  const correspondance = location.hash.match(/^#\/travail\/([\w-]+)$/);
  if (correspondance) ouvrirTravail(correspondance[1]);
  else afficherAccueil();
}

// ---------------------------------------------------------------------------
// Accueil : envoi d'image et liste des travaux
// ---------------------------------------------------------------------------
async function afficherAccueil() {
  fermerFlux();
  travail = null;
  document.title = "img2svg2gcode";
  $("#vue-travail").hidden = true;
  $("#vue-accueil").hidden = false;
  let liste = [];
  try { liste = await api("/api/travaux"); } catch (e) { notifier(e.message, true); }
  $("#aucun-travail").hidden = liste.length > 0;
  $("#liste-travaux").replaceChildren(...liste.map(carteTravail));
}

function carteTravail(resume) {
  const execution = resume.execution;
  const image = resume.apercu
    ? `/api/travaux/${resume.id}/miniatures/${resume.dossier_apercu}/compose.png?taille=400&v=${encodeURIComponent(execution?.fin || "")}`
    : `/api/travaux/${resume.id}/miniatures/entree/entree.png?taille=400`;
  const supprimer = async (evenement) => {
    evenement.preventDefault();
    if (!confirm(`Supprimer le travail « ${resume.nom} » et tous ses fichiers ?`)) return;
    try {
      await api(`/api/travaux/${resume.id}`, { method: "DELETE" });
      afficherAccueil();
    } catch (e) { notifier(e.message, true); }
  };
  return el("li", { class: "carte" },
    el("a", { href: `#/travail/${resume.id}` },
      el("img", { src: image, alt: "", loading: "lazy" }),
      el("div", { class: "infos" },
        el("span", { class: "nom", title: resume.nom }, resume.nom),
        el("div", { class: "ligne" },
          el("span", { class: "discret" }, `${resume.largeur_px}×${resume.hauteur_px} px · ${formaterDate(resume.cree)}`
            + (resume.mode !== config.mode_defaut ? ` · ${resume.mode}` : "")),
          el("span", { class: `badge ${execution?.etat || ""}` }, execution ? LIBELLES_ETAT[execution.etat] : "nouveau")),
        el("div", { class: "ligne" },
          el("span"),
          el("button", { class: "petit danger", onclick: supprimer, disabled: estActif(execution) }, "Supprimer")))));
}

async function envoyer(fichier) {
  if (!fichier) return;
  if (await pageObsolete()) {
    notifier("L'interface vient d'être mise à jour : la page se recharge, renvoie ensuite ton image.");
    setTimeout(() => location.reload(), 2500);
    return;
  }
  if (fichier.size > config.limites.taille_max_envoi) {
    notifier(`Fichier trop gros (maximum ${Math.round(config.limites.taille_max_envoi / 2 ** 20)} Mo)`, true);
    return;
  }
  const barre = $("#progression-envoi");
  barre.hidden = false;
  barre.value = 0;
  const requete = new XMLHttpRequest();
  requete.open("POST", `/api/travaux?cote_max=${encodeURIComponent($("#cote-max").value)}`
    + `&mode=${encodeURIComponent(modeChoisi())}`);
  requete.setRequestHeader("X-Nom-Fichier", encodeURIComponent(fichier.name));
  requete.upload.onprogress = (e) => { if (e.lengthComputable) barre.value = e.loaded / e.total; };
  requete.onload = () => {
    barre.hidden = true;
    let reponse = {};
    try { reponse = JSON.parse(requete.responseText); } catch { /* réponse non JSON */ }
    if (requete.status === 201) location.hash = `#/travail/${reponse.id}`;
    else notifier(reponse.erreur || `envoi refusé (erreur ${requete.status})`, true);
  };
  requete.onerror = () => { barre.hidden = true; notifier("envoi impossible (réseau)", true); };
  requete.send(fichier);
}

// Mode des nouveaux travaux : une carte (bouton radio) par mode, le choix est mémorisé
function modeChoisi() {
  return $('#choix-mode input[name="mode"]:checked')?.value ?? config.mode_defaut;
}

function construireChoixMode() {
  const memorise = lireStockage(CLE_MODE);
  const choisi = Object.hasOwn(config.modes, memorise ?? "") ? memorise : config.mode_defaut;
  const cartes = Object.entries(config.modes).map(([cle, mode]) => {
    const presentation = PRESENTATION_MODES[cle] || {};
    const dessin = document.createElement("template");
    dessin.innerHTML = presentation.dessin || "";
    return el("label", { class: "carte-mode", title: mode.libelle },
      el("input", { type: "radio", name: "mode", value: cle, checked: cle === choisi,
                    onchange: () => ecrireStockage(CLE_MODE, cle) }),
      dessin.content,
      el("span", { class: "texte-mode" },
        el("strong", {}, presentation.titre || mode.libelle),
        presentation.description ? el("span", { class: "discret" }, presentation.description) : null));
  });
  $("#choix-mode").replaceChildren($("#choix-mode legend"), ...cartes);
}

function brancherEnvoi() {
  const zone = $("#zone-envoi");
  const champ = $("#champ-fichier");
  const reduction = $("#cote-max");
  reduction.value = lireStockage(CLE_COTE_MAX) ?? COTE_MAX_DEFAUT;
  if (!reduction.value) reduction.value = COTE_MAX_DEFAUT;  // valeur mémorisée inconnue
  reduction.addEventListener("change", () => ecrireStockage(CLE_COTE_MAX, reduction.value));
  construireChoixMode();
  champ.addEventListener("change", () => { envoyer(champ.files[0]); champ.value = ""; });
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); champ.click(); } });
  // glisser-déposer n'importe où sur l'accueil
  document.addEventListener("dragover", (e) => {
    if ($("#vue-accueil").hidden) return;
    e.preventDefault();
    zone.classList.add("survol");
  });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) zone.classList.remove("survol"); });
  document.addEventListener("drop", (e) => {
    if ($("#vue-accueil").hidden) return;
    e.preventDefault();
    zone.classList.remove("survol");
    envoyer(e.dataTransfer.files[0]);
  });
}

// ---------------------------------------------------------------------------
// Vue d'un travail
// ---------------------------------------------------------------------------
async function ouvrirTravail(id) {
  $("#vue-accueil").hidden = true;
  $("#vue-travail").hidden = false;
  try {
    travail = await api(`/api/travaux/${id}`);
  } catch (e) {
    notifier(e.message, true);
    location.hash = "#/";
    return;
  }
  document.title = `${travail.nom} · img2svg2gcode`;
  $("#nom-travail").textContent = travail.nom;
  $("#nom-travail").title = travail.nom;
  const [largeurOrigine, hauteurOrigine] = travail.taille_origine || [travail.largeur_px, travail.hauteur_px];
  $("#taille-travail").textContent = `${travail.largeur_px} × ${travail.hauteur_px} px` +
    (largeurOrigine !== travail.largeur_px ? ` (réduite, originale ${largeurOrigine} × ${hauteurOrigine})` : "") +
    ` · ${modeTravail().libelle}`;
  $("#vignette-entree").src = `/api/travaux/${id}/miniatures/entree/entree.png?taille=200`;
  $("#lien-journal").href = `/api/travaux/${id}/journal.txt`;
  valeurs = { ...travail.parametres };
  construireEtapes();
  afficherExecution();
  afficherResultats();
  ouvrirFlux();
}

async function rafraichirTravail() {
  if (!travail) return;
  const id = travail.id;
  try {
    const infos = await api(`/api/travaux/${id}`);
    if (travail?.id !== id) return;  // on a changé de travail entre-temps
    travail = { ...infos, parametres: travail.parametres };
  } catch { return; }
  afficherExecution();
  afficherResultats();
}

// --- formulaire des paramètres, une carte par étape ------------------------
function construireEtapes() {
  controles = {};
  const cartes = etapes().map((etape, i) => {
    const parametresEtape = parametres().filter((p) => p.etape === etape.commande);
    const corps = el("div", { class: "etape-corps" });
    if (etape.commande === "redimensionner") corps.append(champsTaille());
    for (const p of parametresEtape) {
      if (p.cle !== "redimensionner_facteur_echelle") corps.append(controleParametre(p));
    }
    const reglables = parametresEtape.filter((p) => p.cle !== "redimensionner_facteur_echelle");
    return el("section", { class: "carte etape" },
      el("div", { class: "etape-entete" },
        el("span", { class: "etape-numero" }, String(i + 1)),
        el("h3", {}, etape.libelle),
        reglables.length > 0 && el("button", {
          class: "petit secondaire", title: "valeurs par défaut de cette étape",
          onclick: () => reglables.forEach((p) => controles[p.cle](p.defaut)),
        }, "défaut"),
        el("button", {
          class: "petit bouton-executer", title: "exécuter seulement cette étape",
          onclick: () => executer(etape.commande),
        }, "▶")),
      corps);
  });
  $("#etapes").replaceChildren(...cartes);
}

function controleParametre(p) {
  const identifiant = `param-${p.cle}`;
  if (p.type === "palette") return controlePalette(p);
  if (p.type === "booleen") {
    const case_ = el("input", { type: "checkbox", id: identifiant });
    const afficher = (valeur) => {
      case_.checked = valeur;
      valeurs[p.cle] = valeur;
      case_.parentElement?.classList.toggle("modifie", valeur !== travail.parametres[p.cle]);
    };
    case_.addEventListener("change", () => afficher(case_.checked));
    controles[p.cle] = afficher;
    afficher(valeurs[p.cle]);
    return el("div", { class: "parametre booleen" }, el("label", {}, case_, p.libelle));
  }
  const bornes = { min: p.min, max: p.max, step: p.pas };
  const curseur = el("input", { type: "range", ...bornes, "aria-label": p.libelle });
  const nombre = el("input", { type: "number", id: identifiant, ...bornes });
  const afficher = (valeur) => {
    curseur.value = valeur;
    nombre.value = valeur;
    valeurs[p.cle] = valeur;
    nombre.classList.toggle("modifie", valeur !== travail.parametres[p.cle]);
  };
  const lire = (champ) => {
    const valeur = p.type === "entier" ? parseInt(champ.value, 10) : parseFloat(champ.value);
    if (!Number.isNaN(valeur)) afficher(valeur);
  };
  curseur.addEventListener("input", () => lire(curseur));
  nombre.addEventListener("change", () => lire(nombre));
  controles[p.cle] = afficher;
  afficher(valeurs[p.cle]);
  return el("div", { class: "parametre" },
    el("label", { for: identifiant }, p.libelle),
    el("div", { class: "controle" }, curseur, nombre));
}

// Largeur, hauteur et facteur d'échelle se mettent à jour mutuellement,
// comme dans la GUI : facteur = mm par pixel de l'image d'entrée.
function champsTaille() {
  const largeur = el("input", { type: "number", min: 1, step: "any" });
  const hauteur = el("input", { type: "number", min: 1, step: "any" });
  const facteur = el("input", { type: "number", min: 0.001, max: 100, step: "any" });
  const cle = "redimensionner_facteur_echelle";
  const afficher = (f, source = null) => {
    valeurs[cle] = f;
    if (source !== largeur) largeur.value = arrondir(f * travail.largeur_px, 1);
    if (source !== hauteur) hauteur.value = arrondir(f * travail.hauteur_px, 1);
    if (source !== facteur) facteur.value = arrondir(f, 5);
    facteur.classList.toggle("modifie", f !== travail.parametres[cle]);
  };
  largeur.addEventListener("input", () => { const v = parseFloat(largeur.value); if (v > 0) afficher(v / travail.largeur_px, largeur); });
  hauteur.addEventListener("input", () => { const v = parseFloat(hauteur.value); if (v > 0) afficher(v / travail.hauteur_px, hauteur); });
  facteur.addEventListener("input", () => { const v = parseFloat(facteur.value); if (v > 0) afficher(v, facteur); });
  controles[cle] = afficher;
  afficher(valeurs[cle]);
  return el("div", { class: "parametre" },
    el("label", {}, "taille finale du dessin"),
    el("div", { class: "taille-dessin" },
      el("label", {}, "largeur (mm)", largeur),
      el("label", {}, "hauteur (mm)", hauteur),
      el("label", {}, "facteur (mm/px)", facteur)));
}

// Palette du mode couleurs : vide = trouvée par k-means ; sinon les couleurs
// des stylos, une par sélecteur. « Reprendre la palette trouvée » copie celle
// de la dernière séparation pour l'ajuster à ses stylos.
function controlePalette(p) {
  const liste = el("div", { class: "palette-couleurs" });
  const etat = el("span", { class: "discret" });
  const ajouter = el("button", { class: "petit secondaire", type: "button" }, "+ couleur");
  const reprendre = el("button", { class: "petit secondaire", type: "button" }, "reprendre la palette trouvée");
  const automatique = el("button", { class: "petit secondaire", type: "button" }, "automatique");
  const conteneur = el("div", { class: "parametre palette" },
    el("label", {}, p.libelle), etat, liste,
    el("div", { class: "boutons-palette" }, ajouter, reprendre, automatique));
  let couleurs = [];
  // Changer une couleur ne reconstruit pas la liste : le sélecteur ouvert
  // (dialogue natif) doit rester en place pendant qu'on choisit.
  const mettreAJour = () => {
    valeurs[p.cle] = [...couleurs];
    etat.textContent = couleurs.length
      ? `imposée : ${couleurs.length} couleur${couleurs.length > 1 ? "s" : ""} (le nombre de couleurs ci-dessous est ignoré)`
      : "automatique : couleurs trouvées dans l'image (k-means)";
    ajouter.disabled = couleurs.length >= p.max;
    automatique.disabled = couleurs.length === 0;
    conteneur.classList.toggle("modifie", !memeValeur(couleurs, travail.parametres[p.cle]));
  };
  const afficher = (valeur) => {
    couleurs = [...valeur];
    liste.replaceChildren(...couleurs.map((couleur, i) => {
      const selecteur = el("input", { type: "color", value: couleur, "aria-label": `couleur ${i + 1}` });
      selecteur.addEventListener("input", () => { couleurs[i] = selecteur.value; mettreAJour(); });
      return el("span", { class: "couleur-palette" }, selecteur,
        el("button", { class: "petit", type: "button", title: "retirer cette couleur",
                       onclick: () => afficher(couleurs.filter((_, j) => j !== i)) }, "×"));
    }));
    mettreAJour();
  };
  ajouter.addEventListener("click", () => afficher([...couleurs, couleurs.at(-1) || "#000000"]));
  automatique.addEventListener("click", () => afficher([]));
  reprendre.addEventListener("click", async () => {
    const dossier = dossierDe("separer");
    if (!(travail.fichiers[dossier] || []).includes("palette.json")) {
      notifier("Pas encore de palette trouvée : exécute d'abord l'étape 1.", true);
      return;
    }
    try {
      const palette = await api(urlFichier(dossier, "palette.json"));
      afficher(palette.couleurs.map((c) => c.hex).slice(0, p.max));
    } catch (e) { notifier(e.message, true); }
  });
  controles[p.cle] = afficher;
  afficher(valeurs[p.cle]);
  return conteneur;
}

// --- exécution ----------------------------------------------------------------
async function executer(commande) {
  const id = travail.id;
  try {
    const infos = await api(`/api/travaux/${id}/executer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ commande, parametres: valeurs }),
    });
    travail = infos;
  } catch (e) {
    notifier(e.message, true);
    return;
  }
  valeurs = { ...travail.parametres };
  Object.entries(valeurs).forEach(([cle, valeur]) => controles[cle]?.(valeur));  // efface les marques "modifié"
  $("#journal").textContent = "";
  afficherExecution();
  afficherResultats();
  ouvrirFlux();
}

async function annuler() {
  try {
    await api(`/api/travaux/${travail.id}/annuler`, { method: "POST" });
    notifier("annulation demandée");
  } catch (e) { notifier(e.message, true); }
}

function libelleCommande(commande) {
  if (commande === "tout") return "pipeline complet";
  const i = etapes().findIndex((e) => e.commande === commande);
  return i >= 0 ? `étape ${i + 1} : ${etapes()[i].libelle}` : commande;
}

function afficherExecution() {
  const execution = travail.execution;
  const actif = estActif(execution);
  const badge = $("#badge-etat");
  if (!execution) {
    badge.className = "badge";
    badge.textContent = "jamais exécuté";
  } else {
    badge.className = `badge ${execution.etat}`;
    let texte = `${LIBELLES_ETAT[execution.etat]} · ${libelleCommande(execution.commande)}`;
    if (execution.etat === "en_attente" && travail.position) texte += ` · n° ${travail.position} dans la file`;
    badge.textContent = texte;
    badge.title = [execution.debut && `début ${formaterDate(execution.debut)}`,
                   execution.fin && `fin ${formaterDate(execution.fin)}`].filter(Boolean).join(" · ");
  }
  $("#btn-annuler").hidden = !actif;
  document.querySelectorAll("#btn-tout, .bouton-executer").forEach((b) => { b.disabled = actif; });

  // Frise des étapes : faite = sortie présente sur disque ; active = en cours.
  const numeroActif = !execution ? null
    : execution.commande === "tout" ? execution.etape
    : etapes().findIndex((e) => e.commande === execution.commande) + 1;
  const segments = etapes().map((etape, i) => {
    const numero = i + 1;
    const classes = [];
    if ((travail.fichiers[etape.dossier] || []).length > 0) classes.push("faite");
    if (actif && execution.etat === "en_cours" && numero === numeroActif) classes.push("active");
    if (actif && execution.commande !== "tout" && numero === numeroActif) classes.push("ciblee");
    return el("li", { class: classes.join(" "), title: `${numero}. ${etape.libelle}` });
  });
  $("#frise").replaceChildren(...segments);
  $("#frise").style.gridTemplateColumns = `repeat(${segments.length}, 1fr)`;
}

function fermerFlux() {
  if (flux) { flux.close(); flux = null; }
}

// Journal en direct (SSE). Le serveur rejoue le journal depuis le début puis
// envoie les nouvelles lignes ; l'évènement "fin" clôt le flux.
function ouvrirFlux() {
  fermerFlux();
  const id = travail.id;
  const journal = $("#journal");
  journal.textContent = "";
  let etapeVue = null;
  const source = new EventSource(`/api/travaux/${id}/journal`);
  flux = source;
  source.onmessage = (evenement) => {
    if (travail?.id !== id) return;
    const message = JSON.parse(evenement.data);
    if (message.reinitialiser) journal.textContent = "";
    if (message.lignes.length) {
      const enBas = journal.scrollHeight - journal.scrollTop - journal.clientHeight < 30;
      journal.append(message.lignes.join("\n") + "\n");
      if (enBas) journal.scrollTop = journal.scrollHeight;
    }
    travail.execution = message.execution.etat ? message.execution : null;
    travail.position = message.position;
    afficherExecution();
    if (message.execution.etape !== etapeVue) {  // nouvelle étape : de nouveaux fichiers
      etapeVue = message.execution.etape;
      rafraichirTravail();
    }
  };
  source.addEventListener("fin", () => {
    source.close();
    if (flux === source) flux = null;
    rafraichirTravail();
  });
}

// --- résultats ------------------------------------------------------------------
function afficherResultats() {
  afficherApercu();
  afficherImagesEtapes();
  afficherTelechargements();
}

function afficherApercu() {
  const dossier = dossierDe("previsualiser");
  const fichiers = travail.fichiers[dossier] || [];
  const onglet = $("#onglet-apercu");
  if (!fichiers.includes("compose.png")) {
    const message = estActif(travail.execution)
      ? "Calcul en cours : l'aperçu s'affichera à la fin."
      : "Pas encore d'aperçu : lance « Tout exécuter ».";
    onglet.replaceChildren(el("p", { class: "vide" }, message));
    return;
  }
  const couleurs = fichiers.filter((n) => n.endsWith(".png") && n !== "compose.png" && legende(n).pastille);
  onglet.replaceChildren(
    el("a", { href: urlFichier(dossier, "compose.png"), target: "_blank", title: "ouvrir en pleine résolution" },
      el("img", { class: "apercu-principal", src: urlMiniature(dossier, "compose.png", 1600), alt: "aperçu des couleurs superposées" })),
    el("div", { class: "galerie" }, couleurs.map((nom) => {
      const { pastille, texte } = legende(nom);
      return el("figure", {},
        el("a", { href: urlFichier(dossier, nom), target: "_blank" },
          el("img", { src: urlMiniature(dossier, nom, 400), alt: texte, loading: "lazy" })),
        el("figcaption", {}, pastille, texte));
    })));
}

// Légende d'un fichier d'étape : {pastille (élément ou null), texte}
//   "image_cyan_40.png" -> pastille cyan, "cyan · +40 %"
//   "couleur2_49395d.png" -> pastille #49395d, "couleur 2"
function legende(nom) {
  const pastilleCmjn = (couleur) => el("span", { class: `pastille ${couleur}` });
  if (CANAUX_1_CMYK.includes(nom.split(".")[0])) {  // aperçu CMJN : "cyan.png"
    const couleur = nom.split(".")[0];
    return { pastille: pastilleCmjn(couleur), texte: NOMS_COULEURS[couleur] };
  }
  const canal = nom.match(/^image_00000(\d)\./);
  if (canal) {
    const couleur = CANAUX_1_CMYK[Number(canal[1])];
    return { pastille: pastilleCmjn(couleur), texte: NOMS_COULEURS[couleur] };
  }
  const couche = nom.match(/^image_(cyan|magenta|yellow|black)_(\d+)\./);
  if (couche) return { pastille: pastilleCmjn(couche[1]), texte: `${NOMS_COULEURS[couche[1]]} · +${couche[2]} %` };
  const stylo = nom.match(MOTIF_COULEUR);
  if (stylo) {
    return { pastille: el("span", { class: "pastille", style: `background: #${stylo[2]}`, title: `#${stylo[2]}` }),
             texte: `couleur ${stylo[1]}` };
  }
  if (nom === "aplats.png") return { pastille: null, texte: "aplats de la palette" };
  if (nom === "luminosite.png") return { pastille: null, texte: "luminosité (Lab)" };
  return { pastille: null, texte: nom };
}

// Les SVG d'AutoTrace n'ont pas de viewBox : affichés dans un <img> réduit,
// ils seraient rognés au lieu d'être mis à l'échelle, avec un trait d'un
// pixel devenu invisible. On les redessine donc dans la page : viewBox
// ajoutée, trait d'épaisseur constante, seuls les attributs "d" sont repris.
const observateurSvg = new IntersectionObserver((entrees) => {
  for (const entree of entrees) {
    if (!entree.isIntersecting) continue;
    observateurSvg.unobserve(entree.target);
    dessinerSvg(entree.target);
  }
}, { rootMargin: "300px" });

async function dessinerSvg(conteneur) {
  try {
    const texte = await (await fetch(conteneur.dataset.src)).text();
    const source = new DOMParser().parseFromString(texte, "image/svg+xml").documentElement;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const largeur = parseFloat(source.getAttribute("width")) || 100;
    const hauteur = parseFloat(source.getAttribute("height")) || 100;
    svg.setAttribute("viewBox", source.getAttribute("viewBox") || `0 0 ${largeur} ${hauteur}`);
    for (const chemin of source.querySelectorAll("path")) {
      const trace = document.createElementNS(ns, "path");
      trace.setAttribute("d", chemin.getAttribute("d") || "");
      svg.append(trace);
    }
    conteneur.replaceChildren(svg);
  } catch {
    conteneur.textContent = "illisible";
  }
}

function afficherImagesEtapes() {
  const svgADessiner = [];
  const groupes = etapes().filter((e) => !ETAPES_FINALES.has(e.commande)).map((etape, i) => {
    const fichiers = (travail.fichiers[etape.dossier] || []).filter((n) => /\.(png|svg)$/.test(n));
    if (!fichiers.length) return null;
    return el("div", { class: "groupe-etape" },
      el("h3", {}, `${i + 1}. ${etape.libelle}`),
      el("div", { class: "galerie" }, fichiers.map((nom) => {
        const { pastille, texte } = legende(nom);
        let apercu;
        if (nom.endsWith(".png")) {
          apercu = el("img", { src: urlMiniature(etape.dossier, nom, 300), alt: nom, loading: "lazy" });
        } else {
          apercu = el("div", { class: "svg-miniature", "data-src": urlFichier(etape.dossier, nom), role: "img", "aria-label": nom });
          svgADessiner.push(apercu);
        }
        return el("figure", {},
          el("a", { href: urlFichier(etape.dossier, nom), target: "_blank" }, apercu),
          el("figcaption", {}, pastille, texte));
      })));
  }).filter(Boolean);
  $("#onglet-etapes-images").replaceChildren(
    ...(groupes.length ? groupes : [el("p", { class: "vide" }, "Aucune étape exécutée pour l'instant.")]));
  svgADessiner.forEach((conteneur) => observateurSvg.observe(conteneur));
}

function afficherTelechargements() {
  const dossierGcode = dossierDe("gcode");
  const dossierSvg = dossierDe("redimensionner");
  const gcodes = travail.fichiers[dossierGcode] || [];
  const svgs = (travail.fichiers[dossierSvg] || []).filter((n) => n.endsWith(".svg"));
  const onglet = $("#onglet-telechargements");
  if (!gcodes.length && !svgs.length) {
    const numero = etapes().findIndex((e) => e.commande === "gcode") + 1;
    onglet.replaceChildren(el("p", { class: "vide" }, `Rien à télécharger : le G-code est produit à l'étape ${numero}.`));
    return;
  }
  const lien = (dossier, nom, ...description) => el("li", {},
    el("a", { href: urlFichier(dossier, nom, true) }, nom), el("span", { class: "discret" }, ...description));
  const stylo = (nom) => {
    const { pastille, texte } = legende(nom.replace(".gcode", ".png"));
    return [pastille, ` stylo ${texte}`];
  };
  onglet.replaceChildren(
    gcodes.length > 0 && el("a", { class: "bouton-lien", href: `/api/travaux/${travail.id}/gcode.zip` },
      "⬇ Tout le G-code (zip)"),
    el("ul", { class: "telechargements" },
      gcodes.map((n) => lien(dossierGcode, n, ...stylo(n))),
      svgs.map((n) => lien(dossierSvg, n, "tracé optimisé (SVG, volumineux)"))));
}

function brancherOnglets() {
  document.querySelectorAll(".onglets button").forEach((bouton) => {
    bouton.addEventListener("click", () => {
      document.querySelectorAll(".onglets button").forEach((b) => b.setAttribute("aria-selected", String(b === bouton)));
      document.querySelectorAll(".onglet").forEach((o) => { o.hidden = o.id !== `onglet-${bouton.dataset.onglet}`; });
    });
  });
}

// ---------------------------------------------------------------------------
// Démarrage
// ---------------------------------------------------------------------------
async function demarrer() {
  try {
    config = await api("/api/parametres");
  } catch (e) {
    notifier(`serveur injoignable : ${e.message}`, true);
    return;
  }
  brancherEnvoi();
  brancherOnglets();
  $("#btn-tout").addEventListener("click", () => executer("tout"));
  $("#btn-annuler").addEventListener("click", annuler);
  $("#btn-defaut-tout").addEventListener("click", () => {
    for (const p of parametres()) {
      if (p.cle !== "redimensionner_facteur_echelle") controles[p.cle]?.(p.defaut);
    }
  });
  window.addEventListener("hashchange", () => { verifierVersion(); router(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) verifierVersion(); });
  setInterval(verifierVersion, 5 * 60 * 1000);
  router();
}

demarrer();
