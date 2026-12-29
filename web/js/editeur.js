// Éditeur d'une toile : barre d'outils, plan, inspecteur, menu contextuel.
// Chaque modification passe par `modifier()` : elle est annulable, la toile
// est redessinée puis enregistrée automatiquement (avec son numéro de
// révision : si un autre appareil l'a enregistrée entre-temps, on demande
// quoi faire). Le flux d'évènements du serveur apporte le journal, l'état
// de l'exécution et des nœuds, et les enregistrements faits ailleurs.

import { $, el, notifier, dialogue, lireStockage, ecrireStockage, LIBELLES_EXECUTION, EXECUTION_ACTIVE } from "./outils.js";
import { api } from "./api.js";
import { typeNoeud, sortiesDuNoeud, reglagesDesSorties, nombreDeCouleurs } from "./catalogue.js";
import { Plan, cleLien } from "./plan.js";
import { choisirType, choisirModele, demanderNomModele } from "./fenetres.js";
import { contenuInspecteur, resultatsNoeud, badgeEtatNoeud } from "./inspecteur.js";
import { confirmerPaiement, ligneCompteVenice, oublierCompte } from "./venice.js";
import { estImage, fichiersColles, versUnChamp, envoyerImageCollee } from "./coller.js";

const HISTORIQUE_MAX = 100;
const CLE_PRESSE_PAPIERS = "img2svg2gcode.presse_papiers";

const separer = (cle) => [cle.slice(0, cle.indexOf(":")), cle.slice(cle.indexOf(":") + 1)];
const copie = (objet) => JSON.parse(JSON.stringify(objet));

export class Editeur {
  constructor(racine) {
    this.racine = racine;
    this.id = null;
    this.toile = null;
    this.etats = {};
    this.execution = null;
    this.position = null;
    this.ancien = [];
    this.historique = [];
    this.avenir = [];
    this.modifie = false;
    this.enregistrement = null;
    this.flux = null;

    const bouton = (libelle, titre, action, classe = "") =>
      el("button", { class: `outil ${classe}`, title: titre, "aria-label": titre, onclick: action }, libelle);
    this.boutons = {
      tout: bouton("▶ Tout exécuter", "Tout exécuter", () => this.executer(), "principal"),
      annulerCalcul: bouton("■ Arrêter", "Arrêter le calcul", () => this.annulerCalcul(), "danger"),
      annuler: bouton("↶", "Annuler (Ctrl+Z)", () => this.annuler()),
      retablir: bouton("↷", "Rétablir (Ctrl+Maj+Z)", () => this.retablir()),
      ajouter: bouton("＋", "Ajouter un nœud", () => this.ajouterNoeud()),
      branche: bouton("＋ Branche", "Ajouter une branche (un modèle : CMJN, Couleurs, les tiens)", () => this.ajouterBranche()),
      selection: bouton("⬚", "Mode sélection : glisser sur le fond sélectionne plusieurs éléments",
                        () => this.basculerModeSelection()),
      ajuster: bouton("⤢", "Voir toute la toile", () => this.plan.ajuster()),
      panneau: bouton("☰", "Panneau des réglages", () => this.basculerPanneau()),
    };
    this.nom = el("span", { class: "nom-toile" });
    this.badge = el("button", { class: "badge", title: "état du calcul : afficher le journal",
                                onclick: () => this.plan.selectionner([]) });
    this.etatEnregistrement = el("span", { class: "etat-enregistrement discret" });
    const planElement = el("div", { class: "plan", tabindex: "0" });
    this.inspecteur = el("aside", { class: "inspecteur" });
    this.bandeau = el("div", { class: "bandeau-connexion", hidden: true });
    this.menu = el("div", { class: "menu-contextuel", hidden: true, role: "menu" });
    this.journal = el("pre", { class: "journal" });
    racine.replaceChildren(
      el("div", { class: "barre-outils" },
        el("a", { href: "#/", class: "outil retour", title: "Toutes les toiles" }, "←"),
        this.nom, this.badge, this.etatEnregistrement,
        el("span", { class: "espace" }),
        this.boutons.tout, this.boutons.annulerCalcul,
        el("span", { class: "groupe-outils" }, this.boutons.annuler, this.boutons.retablir),
        el("span", { class: "groupe-outils" }, this.boutons.branche, this.boutons.ajouter, this.boutons.selection,
          this.boutons.ajuster),
        this.boutons.panneau),
      el("div", { class: "espace-travail" }, planElement, this.inspecteur),
      this.bandeau, this.menu);

    this.plan = new Plan(planElement, {
      selection: () => this.selectionChangee(),
      deplacer: (positions) => this.deplacer(positions),
      redimensionner: (cle, taille) => this.redimensionner(cle, taille),
      connecter: (sortie, entree) => this.connecter(sortie, entree),
      ajouter: (position, connexion) => this.ajouterNoeud(position, connexion),
      menu: (contexte) => this.ouvrirMenu(contexte),
      connexion: (connexion) => this.afficherBandeau(connexion),
      vueChangee: (vue) => this.sauverVue(vue),
      ouvrir: (cle) => { this.plan.selectionner([cle]); this.ouvrirPanneau(true); },
    });
    document.addEventListener("keydown", (e) => this.clavier(e));
    document.addEventListener("paste", (e) => this.collerDuPressePapiers(e));
    document.addEventListener("pointerdown", (e) => {
      if (!this.menu.hidden && !this.menu.contains(e.target)) this.menu.hidden = true;
    }, true);
  }

  // --- ouverture -------------------------------------------------------------
  async ouvrir(id) {
    this.fermer();
    this.id = id;
    const donnees = await api(`/api/toiles/${id}`);
    this.charger(donnees);
    this.historique = [];
    this.avenir = [];
    this.plan.selection.clear();
    this.plan.annulerConnexion();
    this.journal.textContent = "";
    this.rendre();
    this.selectionChangee();
    const vue = lireStockage(`img2svg2gcode.vue.${id}`);
    requestAnimationFrame(() => {
      if (vue) {
        try { this.plan.vue = JSON.parse(vue); this.plan.appliquerVue(); } catch { this.plan.ajuster(); }
      } else {
        this.plan.ajuster();
      }
      this.plan.dessinerLiens();
    });
    this.ouvrirFlux();
    this.ouvrirPanneau(matchMedia("(min-width: 901px)").matches);
  }

  charger(donnees) {
    this.toile = donnees.toile;
    this.revision = donnees.toile.revision;
    this.etats = donnees.etats;
    this.execution = donnees.execution;
    this.position = donnees.position;
    this.ancien = donnees.ancien || [];
    this.modifie = false;
  }

  fermer() {
    this.flux?.close();
    this.flux = null;
    if (this.modifie) this.enregistrer();
    this.menu.hidden = true;
  }

  // Le nœud de départ de la toile (le nœud Image de son image…) : ni
  // supprimé, ni changé de source
  estNoeudDeDepart(id) {
    const noeud = this.toile.noeuds[id];
    const source = SOURCES[noeud?.type];
    return !!source && id === source[0] && noeud.reglages?.[source[1]] === this.id;
  }

  // Identifiant du nœud de départ de la toile (null sans source)
  noeudDeDepart() {
    return Object.keys(this.toile.noeuds).find((id) => this.estNoeudDeDepart(id)) || null;
  }

  get actif() {
    return !!this.execution && EXECUTION_ACTIVE.has(this.execution.etat);
  }

  // --- affichage ---------------------------------------------------------------
  rendre() {
    document.title = `${this.toile.nom || "toile"} · img2svg2gcode`;
    this.nom.textContent = this.toile.nom || "toile sans nom";
    this.plan.afficher(this.toile, this.etats, this.execution, this.id);
    this.rendreBarre();
  }

  rendreBarre() {
    const ex = this.execution;
    const etat = ex?.etat;
    let texte = etat ? LIBELLES_EXECUTION[etat] : "pas encore calculée";
    if (etat === "en_cours" && ex.plan?.length) texte += ` ${ex.faits.length}/${ex.plan.length}`;
    if (etat === "en_attente" && this.position) texte += ` (n° ${this.position})`;
    this.badge.textContent = texte;
    this.badge.className = `badge ${etat || ""}`;
    this.boutons.annulerCalcul.hidden = !this.actif;
    this.boutons.tout.disabled = this.actif;
    this.boutons.annuler.disabled = !this.historique.length;
    this.boutons.retablir.disabled = !this.avenir.length;
    this.boutons.selection.classList.toggle("actif", this.plan.modeSelection);
  }

  // État des nœuds ou de l'exécution changé : plan, barre, résultats affichés
  rendreEtats() {
    this.plan.afficher(this.toile, this.etats, this.execution, this.id);
    this.rendreBarre();
    const section = this.inspecteur.querySelector("[data-resultats]");
    if (section) section.replaceWith(resultatsNoeud(this, section.dataset.resultats));
    const badge = this.inspecteur.querySelector("[data-etat-noeud]");
    if (badge) badge.replaceWith(badgeEtatNoeud(this.etats[badge.dataset.etatNoeud], badge.dataset.etatNoeud));
    const execution = this.inspecteur.querySelector("[data-execution]");
    if (execution) execution.replaceWith(this.blocExecution());
  }

  blocExecution() {
    const ex = this.execution;
    return el("div", { class: "bloc-execution", dataset: { execution: "1" } },
      ex ? el("p", {}, el("span", { class: `badge ${ex.etat}` }, LIBELLES_EXECUTION[ex.etat]),
        ex.cible ? ` jusqu'au nœud ${ex.cible}` : " toute la toile",
        ex.fin ? el("span", { class: "discret" }, ` · fini à ${ex.fin.slice(11, 16)}`) : null) :
        el("p", { class: "discret" }, "Pas encore calculée."),
      ex?.erreur ? el("p", { class: "erreur" }, ex.erreur) : null,
      ex?.ignores?.length ? el("p", { class: "discret" },
        `Ignorés : ${ex.ignores.map(([n, raison]) => `${n} (${raison})`).join(", ")}`) : null);
  }

  selectionChangee() {
    this.menu.hidden = true;
    this.inspecteur.replaceChildren(contenuInspecteur(this));
    if (this.plan.selection.size && matchMedia("(max-width: 900px)").matches) this.ouvrirPanneau(true);
  }

  basculerPanneau() {
    this.ouvrirPanneau(!this.racine.classList.contains("panneau-ouvert"));
  }

  ouvrirPanneau(ouvert) {
    this.racine.classList.toggle("panneau-ouvert", ouvert);
    this.boutons.panneau.classList.toggle("actif", ouvert);
    requestAnimationFrame(() => this.plan.dessinerLiens());
  }

  basculerModeSelection() {
    this.plan.modeSelection = !this.plan.modeSelection;
    this.rendreBarre();
    notifier(this.plan.modeSelection ? "Mode sélection : glisser sur le fond pour entourer, toucher pour ajouter ou retirer"
                                     : "Mode sélection terminé");
  }

  afficherBandeau(connexion) {
    this.bandeau.hidden = !connexion;
    if (!connexion) return;
    const vers = connexion.cote === "sortie" ? "une entrée" : "une sortie";
    this.bandeau.replaceChildren(
      el("span", {}, `Touche ${vers} de même couleur pour brancher la flèche.`),
      el("button", { class: "petit", onclick: () => this.ajouterNoeud(null, connexion) }, "＋ nouveau nœud"),
      el("button", { class: "petit", onclick: () => this.plan.annulerConnexion() }, "Annuler"));
  }

  sauverVue(vue) {
    clearTimeout(this.minuterieVue);
    this.minuterieVue = setTimeout(() => ecrireStockage(`img2svg2gcode.vue.${this.id}`, JSON.stringify(vue)), 400);
  }

  // --- modifications ------------------------------------------------------------
  instantane() {
    return JSON.stringify({ nom: this.toile.nom, noeuds: this.toile.noeuds, notes: this.toile.notes,
                            cadres: this.toile.cadres });
  }

  restaurer(instantane) {
    Object.assign(this.toile, JSON.parse(instantane));
    this.modifie = true;
    this.rendre();
    this.selectionChangee();
    this.planifierEnregistrement();
  }

  // `fusion` : des modifications successives du même réglage (curseur)
  // ne font qu'une étape d'annulation ; `redessiner` : faux pour un réglage.
  modifier(action, { fusion = null, redessiner = true } = {}) {
    const avant = this.instantane();
    const maintenant = Date.now();
    if (!(fusion && fusion === this.derniereFusion && maintenant - this.dateFusion < 2000)) {
      this.historique.push(avant);
      if (this.historique.length > HISTORIQUE_MAX) this.historique.shift();
    }
    this.avenir = [];
    this.derniereFusion = fusion;
    this.dateFusion = maintenant;
    action(this.toile);
    this.modifie = true;
    if (redessiner) this.rendre();
    else this.rendreBarre();
    this.planifierEnregistrement();
  }

  annuler() {
    if (!this.historique.length) return;
    this.avenir.push(this.instantane());
    this.derniereFusion = null;
    this.restaurer(this.historique.pop());
  }

  retablir() {
    if (!this.avenir.length) return;
    this.historique.push(this.instantane());
    this.restaurer(this.avenir.pop());
  }

  planifierEnregistrement() {
    this.etatEnregistrement.textContent = "modifiée…";
    clearTimeout(this.minuterieEnregistrement);
    this.minuterieEnregistrement = setTimeout(() => this.enregistrer(), 700);
  }

  // Retourne une promesse : vrai si la toile est enregistrée
  enregistrer() {
    clearTimeout(this.minuterieEnregistrement);
    if (this.enregistrement) {
      this.aRefaire = true;
      return this.enregistrement;
    }
    if (!this.modifie) return Promise.resolve(true);
    this.modifie = false;
    this.etatEnregistrement.textContent = "enregistrement…";
    const id = this.id;
    this.enregistrement = api(`/api/toiles/${id}`, { methode: "PUT", corps: { toile: this.toile, revision: this.revision } })
      .then((reponse) => {
        if (id !== this.id) return true;
        this.revision = this.toile.revision = reponse.revision;
        this.etats = reponse.etats;
        this.etatEnregistrement.textContent = "enregistrée";
        this.rendreEtats();
        return true;
      })
      .catch(async (erreur) => {
        if (id !== this.id) return false;
        if (erreur.statut === 409) {
          await this.conflit();
        } else if (erreur.statut === 400) {
          this.etatEnregistrement.textContent = "";
          notifier(`Modification refusée : ${erreur.message}`, true);
          if (this.historique.length) this.restaurerSansHistorique(this.historique.pop());
        } else {
          this.modifie = true;
          this.etatEnregistrement.textContent = "non enregistrée";
          notifier(`Enregistrement impossible (${erreur.message}) : nouvel essai dans quelques secondes`, true);
          setTimeout(() => this.planifierEnregistrement(), 4000);
        }
        return false;
      })
      .finally(() => {
        this.enregistrement = null;
        if (this.aRefaire) {
          this.aRefaire = false;
          this.enregistrer();
        }
      });
    return this.enregistrement;
  }

  restaurerSansHistorique(instantane) {
    Object.assign(this.toile, JSON.parse(instantane));
    this.modifie = true;
    this.rendre();
    this.selectionChangee();
    this.planifierEnregistrement();
  }

  async conflit() {
    const choix = await dialogue("Toile modifiée ailleurs",
      "Cette toile a été enregistrée depuis un autre appareil ou une autre page pendant que tu la modifiais.",
      [{ libelle: "Remplacer par ma version", valeur: "remplacer" },
       { libelle: "Recharger la toile", valeur: "recharger", principal: true }]);
    if (choix === "remplacer") {
      try {  // enregistrée de nouveau à la fin de l'enregistrement refusé (qui nous appelle)
        this.revision = (await api(`/api/toiles/${this.id}`)).toile.revision;
        this.modifie = true;
        this.aRefaire = true;
      } catch (e) {
        notifier(e.message, true);
      }
    } else {
      await this.recharger();
    }
  }

  // États des nœuds relus (un objet 3D a changé de textures…), sans toucher à la toile
  async rafraichirEtats() {
    const donnees = await api(`/api/toiles/${this.id}`);
    this.etats = donnees.etats;
    this.rendreEtats();
    this.selectionChangee();
  }

  async recharger(message = null) {
    const selection = [...this.plan.selection];
    this.charger(await api(`/api/toiles/${this.id}`));
    this.historique = [];
    this.avenir = [];
    this.plan.selection = new Set(selection);
    this.rendre();
    this.selectionChangee();
    if (message) notifier(message);
  }

  // --- flux d'évènements ----------------------------------------------------------
  ouvrirFlux() {
    const id = this.id;
    this.flux = new EventSource(`/api/toiles/${id}/evenements`);
    this.flux.onmessage = (evenement) => { if (id === this.id) this.evenement(JSON.parse(evenement.data)); };
    this.flux.addEventListener("fin", () => {
      this.flux?.close();
      notifier("Cette toile a été supprimée", true);
      location.hash = "#/";
    });
  }

  evenement(message) {
    if (message.reinitialiser) this.journal.textContent = "";
    if (message.lignes?.length) {
      const bas = this.journal.scrollTop + this.journal.clientHeight >= this.journal.scrollHeight - 20;
      this.journal.append(message.lignes.join("\n") + "\n");
      if (bas) this.journal.scrollTop = this.journal.scrollHeight;
    }
    let changement = false;
    if ("execution" in message) {
      const etaitActif = this.actif;
      this.execution = message.execution;
      this.position = message.position;
      changement = true;
      if (etaitActif && !this.actif) this.calculFini();
    }
    if (message.etats) {
      this.etats = message.etats;
      changement = true;
    }
    if (message.revision !== undefined && message.revision > this.revision && !this.enregistrement && !this.modifie) {
      this.recharger("Toile mise à jour depuis un autre appareil");
      return;
    }
    if (changement) this.rendreEtats();
  }

  // --- exécution --------------------------------------------------------------------
  // Un calcul a pu payer Venice : crédit affiché à relire
  calculFini() {
    oublierCompte();
    const ligne = this.inspecteur.querySelector("[data-compte-venice]");
    if (ligne) ligne.replaceWith(ligneCompteVenice(true));
  }

  // Des appels payants sans confirmation : le serveur répond 409 avec leur
  // coût ; on le fait confirmer, puis on redemande avec les confirmations.
  async executer(noeud = null, forcer = false, confirmations = undefined) {
    if (!(await this.enregistrer())) return;
    try {
      const reponse = await api(`/api/toiles/${this.id}/executer`, { methode: "POST",
                                                                     corps: { noeud, forcer, confirmations } });
      this.execution = reponse.execution;
      this.position = reponse.position;
      this.rendreEtats();
    } catch (e) {
      if (e.statut === 409 && e.donnees?.a_confirmer && confirmations === undefined) {
        const confirmees = await confirmerPaiement(e.donnees.a_confirmer);
        if (confirmees) await this.executer(noeud, forcer, confirmees);
        return;
      }
      notifier(e.message, true);
    }
  }

  async annulerCalcul() {
    try {
      const reponse = await api(`/api/toiles/${this.id}/annuler`, { methode: "POST", corps: {} });
      this.execution = reponse.execution;
      this.rendreEtats();
    } catch (e) {
      notifier(e.message, true);
    }
  }

  // --- opérations sur la toile ----------------------------------------------------
  nouvelIdentifiant(base, existants) {
    base = base.replace(/^gmic:/, "").replace(/[^A-Za-z0-9_-]+/g, "_").slice(0, 32) || "noeud";
    let ident = base;
    for (let k = 2; ident in existants; k++) ident = `${base}_${k}`;
    return ident;
  }

  positionLibre() {
    const b = this.plan.conteneur.getBoundingClientRect();
    const centre = this.plan.versMonde(b.left + b.width / 2, b.top + b.height / 3);
    return { x: centre.x - 100, y: centre.y - 40 };
  }

  // Près du centre de la vue, à droite des nœuds qui y sont déjà (un nœud
  // Image et sa vignette : environ 210 × 230)
  placeLibre() {
    const p = this.positionLibre();
    const occupee = () => Object.values(this.toile.noeuds).some((n) => Math.abs(n.position[0] - p.x) < 230
      && Math.abs(n.position[1] - p.y) < 250);
    for (let k = 0; k < 40 && occupee(); k++) p.x += 240;
    return p;
  }

  async ajouterNoeud(position = null, connexion = this.plan.connexion) {
    const ident = await choisirType({ connexion });
    if (!ident) return;
    const type = typeNoeud(ident);
    position = position || this.positionLibre();
    const id = this.nouvelIdentifiant(ident, this.toile.noeuds);
    this.modifier((toile) => {
      toile.noeuds[id] = { type: ident, position: [Math.round(position.x), Math.round(position.y)], reglages: {}, entrees: {} };
      if (connexion) {
        const sorties = sortiesDuNoeud(type, toile.noeuds[id], toile.noeuds);
        const autre = (connexion.cote === "sortie" ? type.entrees : sorties).find((p) => p.type === connexion.type);
        if (autre && connexion.cote === "sortie") {
          toile.noeuds[id].entrees[autre.nom] = [{ noeud: connexion.noeud, port: connexion.port }];
        } else if (autre) {
          this.brancher(toile, { noeud: id, port: autre.nom }, { noeud: connexion.noeud, port: connexion.port });
        }
        this.retirerFlechesOrphelines(toile);
      }
    });
    this.plan.annulerConnexion();
    this.plan.selectionner([`noeud:${id}`]);
  }

  // Ajoute la flèche dans la toile ; une entrée à une seule flèche est remplacée
  brancher(toile, sortie, entree) {
    const type = typeNoeud(toile.noeuds[entree.noeud].type);
    const port = type.entrees.find((p) => p.nom === entree.port);
    const liens = toile.noeuds[entree.noeud].entrees[entree.port] || [];
    if (liens.some((l) => l.noeud === sortie.noeud && l.port === sortie.port)) return false;
    toile.noeuds[entree.noeud].entrees[entree.port] = port.multiple ? [...liens, sortie] : [sortie];
    return true;
  }

  ancetres(id) {
    const vus = new Set();
    const pile = [id];
    while (pile.length) {
      for (const liens of Object.values(this.toile.noeuds[pile.pop()]?.entrees || {})) {
        for (const l of liens) if (!vus.has(l.noeud)) { vus.add(l.noeud); pile.push(l.noeud); }
      }
    }
    return vus;
  }

  connecter(sortie, entree) {
    if (sortie.noeud === entree.noeud || this.ancetres(sortie.noeud).has(entree.noeud)) {
      notifier("Cette flèche ferait une boucle", true);
      return;
    }
    const liens = this.toile.noeuds[entree.noeud].entrees?.[entree.port] || [];
    if (liens.some((l) => l.noeud === sortie.noeud && l.port === sortie.port)) {
      notifier("Cette flèche existe déjà");
      return;
    }
    let retirees = 0;
    this.modifier((toile) => {
      toile.noeuds[entree.noeud].entrees = toile.noeuds[entree.noeud].entrees || {};
      this.brancher(toile, sortie, entree);
      retirees = this.retirerFlechesOrphelines(toile);  // une palette branchée change les sorties
    });
    signalerRetirees(retirees);
  }

  deplacer(positions) {
    this.modifier((toile) => {
      for (const [cle, position] of Object.entries(positions)) {
        const [genre, id] = separer(cle);
        const collection = { noeud: toile.noeuds, note: toile.notes, cadre: toile.cadres }[genre];
        if (collection?.[id]) collection[id].position = position;
      }
    });
  }

  redimensionner(cle, taille) {
    const [genre, id] = separer(cle);
    this.modifier((toile) => {
      const collection = genre === "note" ? toile.notes : toile.cadres;
      if (collection?.[id]) collection[id].taille = taille;
    });
  }

  changerReglage(id, cle, valeur) {
    const type = typeNoeud(this.toile.noeuds[id].type);
    // nombre de couleurs, palette… : les sorties de ce nœud, ou celles des
    // nœuds qui reçoivent sa palette, en dépendent
    const sorties = !!type && (reglagesDesSorties(type).has(cle) || nombreDeCouleurs(this.toile.noeuds[id]) !== null);
    let retirees = 0;
    this.modifier((toile) => {
      toile.noeuds[id].reglages = { ...toile.noeuds[id].reglages, [cle]: valeur };
      if (sorties) retirees = this.retirerFlechesOrphelines(toile);
    }, { fusion: `${id}.${cle}`, redessiner: noeudAffichageDepend(cle) || sorties });
    signalerRetirees(retirees);
  }

  // Plusieurs réglages à la fois (nœud Venice : changer de modèle remet ses formats par défaut)
  changerReglages(id, valeurs) {
    this.modifier((toile) => {
      toile.noeuds[id].reglages = { ...toile.noeuds[id].reglages, ...valeurs };
    }, { fusion: `${id}.${Object.keys(valeurs).join(",")}`, redessiner: false });
  }

  signalerRetirees(retirees) {
    signalerRetirees(retirees);
  }

  // Retire les flèches qui partent d'une sortie disparue (moins de couleurs,
  // une palette débranchée…) ; retourne leur nombre
  retirerFlechesOrphelines(toile) {
    const noms = {};
    const sorties = (id) => {
      const noeud = toile.noeuds[id];
      const type = noeud && typeNoeud(noeud.type);
      noms[id] ??= new Set(type ? sortiesDuNoeud(type, noeud, toile.noeuds).map((p) => p.nom) : []);
      return noms[id];
    };
    let retirees = 0;
    for (const noeud of Object.values(toile.noeuds)) {
      for (const [port, liens] of Object.entries(noeud.entrees || {})) {
        const gardes = liens.filter((l) => !toile.noeuds[l.noeud] || !typeNoeud(toile.noeuds[l.noeud].type)
          || sorties(l.noeud).has(l.port));
        retirees += liens.length - gardes.length;
        noeud.entrees[port] = gardes;
      }
    }
    return retirees;
  }

  supprimerSelection() {
    const cles = [...this.plan.selection].filter((c) => !(c.startsWith("noeud:") && this.estNoeudDeDepart(separer(c)[1])));
    if (cles.length < this.plan.selection.size) notifier("L'image de départ reste : c'est l'image de la toile.");
    if (!cles.length) return;
    let retirees = 0;
    this.modifier((toile) => {
      for (const cle of cles) {
        const [genre, id] = separer(cle);
        if (genre === "noeud") delete toile.noeuds[id];
        else if (genre === "note") delete toile.notes[id];
        else if (genre === "cadre") delete toile.cadres[id];
        else if (genre === "lien") {
          const [source, portSource, cible, portCible] = JSON.parse(id);
          const liens = toile.noeuds[cible]?.entrees?.[portCible];
          if (liens) toile.noeuds[cible].entrees[portCible] = liens.filter((l) => !(l.noeud === source && l.port === portSource));
        }
      }
      // les flèches qui partaient des nœuds supprimés
      for (const noeud of Object.values(toile.noeuds)) {
        for (const [port, liens] of Object.entries(noeud.entrees || {})) {
          noeud.entrees[port] = liens.filter((l) => l.noeud in toile.noeuds);
        }
      }
      retirees = this.retirerFlechesOrphelines(toile);  // une palette débranchée change les sorties
    });
    signalerRetirees(retirees);
    this.plan.selectionner([]);
  }

  copier() {
    const cles = [...this.plan.selection];
    const garder = (genre) => cles.filter((c) => c.startsWith(`${genre}:`)).map((c) => separer(c)[1]);
    const noeuds = Object.fromEntries(garder("noeud").map((id) => [id, copie(this.toile.noeuds[id])]));
    if (!Object.keys(noeuds).length && !garder("note").length && !garder("cadre").length) return false;
    for (const noeud of Object.values(noeuds)) {
      for (const [port, liens] of Object.entries(noeud.entrees || {})) noeud.entrees[port] = liens.filter((l) => l.noeud in noeuds);
    }
    this.pressePapiers = {
      noeuds, notes: Object.fromEntries(garder("note").map((id) => [id, copie(this.toile.notes[id])])),
      cadres: Object.fromEntries(garder("cadre").map((id) => [id, copie(this.toile.cadres[id])])),
    };
    ecrireStockage(CLE_PRESSE_PAPIERS, JSON.stringify(this.pressePapiers));
    return true;
  }

  coller(position = null) {
    let contenu = this.pressePapiers;
    try { contenu = contenu || JSON.parse(lireStockage(CLE_PRESSE_PAPIERS) || "null"); } catch { contenu = null; }
    if (!contenu) return;
    const tous = [...Object.values(contenu.noeuds), ...Object.values(contenu.notes), ...Object.values(contenu.cadres)];
    if (!tous.length) return;
    const x0 = Math.min(...tous.map((e) => e.position[0])), y0 = Math.min(...tous.map((e) => e.position[1]));
    const [dx, dy] = position ? [position.x - x0, position.y - y0] : [40, 40];
    const nouvelles = [];
    this.modifier((toile) => {
      const correspondance = {};
      for (const [id, noeud] of Object.entries(contenu.noeuds)) {
        if (!typeNoeud(noeud.type)) continue;
        correspondance[id] = this.nouvelIdentifiant(id.replace(/_\d+$/, ""), { ...toile.noeuds, ...Object.fromEntries(
          Object.values(correspondance).map((n) => [n, 1])) });
      }
      for (const [id, noeud] of Object.entries(contenu.noeuds)) {
        if (!(id in correspondance)) continue;
        const neuf = copie(noeud);
        neuf.position = [noeud.position[0] + dx, noeud.position[1] + dy];
        for (const [port, liens] of Object.entries(neuf.entrees || {})) {
          neuf.entrees[port] = liens.filter((l) => l.noeud in correspondance).map((l) => ({ ...l, noeud: correspondance[l.noeud] }));
        }
        toile.noeuds[correspondance[id]] = neuf;
        nouvelles.push(`noeud:${correspondance[id]}`);
      }
      for (const [genre, collection] of [["note", "notes"], ["cadre", "cadres"]]) {
        toile[collection] = toile[collection] || {};
        for (const element of Object.values(contenu[collection])) {
          const id = this.nouvelIdentifiant(genre, toile[collection]);
          toile[collection][id] = { ...copie(element), position: [element.position[0] + dx, element.position[1] + dy] };
          nouvelles.push(`${genre}:${id}`);
        }
      }
    });
    this.plan.selectionner(nouvelles);
  }

  dupliquer() {
    if (this.copier()) this.coller();
  }

  // Ctrl+V (événement « paste ») : une image copiée va dans le nœud Image
  // sélectionné, ou dans un nouveau nœud Image ; sans image, les nœuds copiés
  collerDuPressePapiers(e) {
    if (!this.id || this.racine.hidden || document.querySelector(".fenetre-fond, .dialogue-fond") || versUnChamp(e)) return;
    clearTimeout(this.collageClavier);
    this.collageClavier = null;
    e.preventDefault();
    const image = fichiersColles(e).find(estImage);
    if (image) this.collerImage(image);
    else this.coller();
  }

  async collerImage(fichier) {
    const toile = this.id;
    const fiche = await envoyerImageCollee(fichier, (etat) => { if (etat) notifier(`Image collée : ${etat}`); });
    if (!fiche || this.id !== toile) return;
    const noeuds = [...this.plan.selection].filter((c) => c.startsWith("noeud:")).map((c) => separer(c)[1]);
    const choisi = noeuds.length === 1 && this.toile.noeuds[noeuds[0]]?.type === "image" ? noeuds[0] : null;
    if (choisi && !this.estNoeudDeDepart(choisi)) {
      this.changerReglage(choisi, "image", fiche.id);
      this.selectionChangee();
      notifier(`Image collée dans « ${this.toile.noeuds[choisi].titre || choisi} »`);
      return;
    }
    const position = this.placeLibre();
    const id = this.nouvelIdentifiant("image", this.toile.noeuds);
    this.modifier((t) => {
      t.noeuds[id] = { type: "image", position: [Math.round(position.x), Math.round(position.y)],
                       reglages: { image: fiche.id }, entrees: {} };
    });
    this.plan.selectionner([`noeud:${id}`]);
    notifier(choisi ? "L'image de départ de la toile ne change pas : l'image collée est dans un nouveau nœud Image"
      : `Image collée dans un nouveau nœud Image (${id})`);
  }

  ajouterNote(position = null) {
    position = position || this.positionLibre();
    const id = this.nouvelIdentifiant("note", this.toile.notes || {});
    this.modifier((toile) => {
      toile.notes = toile.notes || {};
      toile.notes[id] = { position: [Math.round(position.x), Math.round(position.y)], taille: [220, 120], texte: "" };
    });
    this.plan.selectionner([`note:${id}`]);
    this.ouvrirPanneau(true);
    requestAnimationFrame(() => this.inspecteur.querySelector("textarea")?.focus());
  }

  ajouterCadre(position = null) {
    const membres = [...this.plan.selection].filter((c) => !c.startsWith("lien:"));
    let x0, y0, x1, y1;
    if (membres.length) {
      const boites = membres.map((cle) => {
        const element = this.plan.elementDe(cle);
        const p = this.plan.positionDe(cle);
        return [p[0], p[1], p[0] + element.offsetWidth, p[1] + element.offsetHeight];
      });
      [x0, y0] = [Math.min(...boites.map((b) => b[0])) - 30, Math.min(...boites.map((b) => b[1])) - 60];
      [x1, y1] = [Math.max(...boites.map((b) => b[2])) + 30, Math.max(...boites.map((b) => b[3])) + 30];
    } else {
      position = position || this.positionLibre();
      [x0, y0, x1, y1] = [position.x, position.y, position.x + 600, position.y + 400];
    }
    const id = this.nouvelIdentifiant("cadre", this.toile.cadres || {});
    this.modifier((toile) => {
      toile.cadres = toile.cadres || {};
      toile.cadres[id] = { position: [Math.round(x0), Math.round(y0)], taille: [Math.round(x1 - x0), Math.round(y1 - y0)],
                           titre: "Cadre" };
    });
    this.plan.selectionner([`cadre:${id}`]);
  }

  // --- branches et modèles ------------------------------------------------------------
  // Une branche tirée d'un modèle, branchée sur le nœud sélectionné (sinon
  // le nœud de départ) ; seuls les modèles qui reçoivent ce qu'il produit sont proposés
  async ajouterBranche({ surImage = false } = {}) {
    const noeuds = [...this.plan.selection].filter((c) => c.startsWith("noeud:")).map((c) => separer(c)[1]);
    const point = !surImage && noeuds.length === 1 && !this.estNoeudDeDepart(noeuds[0]) ? noeuds[0] : null;
    const attache = this.toile.noeuds[point || this.noeudDeDepart()];
    const typeAttache = attache && typeNoeud(attache.type);
    const types = typeAttache ? new Set(sortiesDuNoeud(typeAttache, attache, this.toile.noeuds).map((p) => p.type)) : null;
    const modele = await choisirModele({ point: point && (this.toile.noeuds[point].titre || point), types });
    if (!modele) return;
    try {
      const reponse = await api(`/api/toiles/${this.id}/branche`, { methode: "POST",
        corps: { modele, point, toile: this.toile } });
      const fusion = `branche:${Date.now()}`;  // un seul pas d'annulation avec l'ajustement du cadre
      this.modifier((toile) => {
        toile.noeuds = reponse.toile.noeuds;
        toile.notes = reponse.toile.notes;
        toile.cadres = reponse.toile.cadres;
      }, { fusion });
      const cles = reponse.noeuds.map((n) => `noeud:${n}`);
      if (reponse.cadre) this.ajusterCadre(reponse.cadre, cles, fusion);
      this.plan.selectionner(reponse.cadre ? [`cadre:${reponse.cadre}`] : cles);
      requestAnimationFrame(() => this.plan.ajuster());
      notifier(`Branche « ${reponse.cadre ? reponse.toile.cadres[reponse.cadre].titre : modele} » ajoutée`);
    } catch (e) {
      notifier(e.message, true);
    }
  }

  // Agrandit le cadre `id` pour qu'il contienne entièrement les éléments
  // `cles` tels qu'ils sont dessinés (le serveur ne connaît que leur taille approchée)
  ajusterCadre(id, cles, fusion) {
    const boites = cles.map((cle) => {
      const element = this.plan.elementDe(cle), p = this.plan.positionDe(cle);
      return element && p ? [p[0], p[1], p[0] + element.offsetWidth, p[1] + element.offsetHeight] : null;
    }).filter(Boolean);
    const cadre = this.toile.cadres[id];
    if (!boites.length || !cadre) return;
    const x1 = Math.max(...boites.map((b) => b[2])) + 30, y1 = Math.max(...boites.map((b) => b[3])) + 30;
    const taille = [Math.max(cadre.taille[0], Math.round(x1 - cadre.position[0])),
                    Math.max(cadre.taille[1], Math.round(y1 - cadre.position[1]))];
    if (taille[0] !== cadre.taille[0] || taille[1] !== cadre.taille[1]) {
      this.modifier((toile) => { toile.cadres[id].taille = taille; }, { fusion });
    }
  }

  // Les nœuds choisis (ceux de la sélection, ou d'un cadre) deviennent un
  // modèle de branche, proposé par « ＋ Branche » sur toutes les toiles
  async enregistrerModele(cles = [...this.plan.selection], titreParDefaut = "") {
    const garder = (genre) => cles.filter((c) => c.startsWith(`${genre}:`)).map((c) => separer(c)[1]);
    const noeuds = garder("noeud").filter((id) => !this.estNoeudDeDepart(id));
    const notes = garder("note");
    if (!noeuds.length) {
      notifier("Sélectionne d'abord les nœuds du modèle (Maj + clic, le mode sélection ⬚, ou un cadre).", true);
      return;
    }
    const titre = await demanderNomModele("Enregistrer comme modèle",
      `${noeuds.length} nœud${noeuds.length > 1 ? "s" : ""}, leurs réglages et les flèches entre eux, sans les `
      + "résultats ni l'image : « ＋ Branche » les ajoute ensuite à n'importe quelle toile.", titreParDefaut, "Enregistrer");
    if (!titre) return;
    const envoyer = (remplacer) => api("/api/modeles", { methode: "POST",
      corps: { toile: this.toile, noeuds, notes, titre, remplacer } });
    try {
      await envoyer(false);
    } catch (e) {
      if (e.statut !== 409) { notifier(e.message, true); return; }
      const remplacer = await dialogue("Remplacer le modèle ?",
        `Un modèle s'appelle déjà « ${titre} » : le remplacer par ces nœuds ?`,
        [{ libelle: "Annuler", valeur: false }, { libelle: "Remplacer", valeur: true, danger: true }]);
      if (!remplacer) return;
      try { await envoyer(true); } catch (e2) { notifier(e2.message, true); return; }
    }
    notifier(`Modèle « ${titre} » enregistré : « ＋ Branche » le propose.`);
  }

  // --- menu contextuel et clavier --------------------------------------------------
  ouvrirMenu({ cle, x, y, monde }) {
    const items = [];
    const item = (libelle, action, classe = "") => items.push(el("button", { class: classe, role: "menuitem", onclick: () => {
      this.menu.hidden = true;
      action();
    } }, libelle));
    const selection = [...this.plan.selection];
    if (cle && !this.plan.selection.has(cle)) this.plan.selectionner([cle]);
    const multiple = this.plan.selection.size > 1;
    const [genre, id] = cle ? separer(cle) : [null, null];
    if (genre === "noeud" && !multiple) {
      item("▶ Exécuter jusqu'ici", () => this.executer(id));
      item("⟳ Recalculer ce nœud", () => this.executer(id, true));
      item("Réglages", () => this.ouvrirPanneau(true));
    }
    if (genre === "lien") {
      item("Supprimer la flèche", () => this.supprimerSelection(), "danger");
    } else if (cle) {
      const principal = genre === "noeud" && !multiple && this.estNoeudDeDepart(id);
      if (genre === "noeud" && !multiple && !principal) item("＋ Brancher une branche ici…", () => this.ajouterBranche());
      if (genre === "cadre" && !multiple) {
        item("Enregistrer la branche comme modèle…",
          () => this.enregistrerModele(this.plan.contenuDuCadre(id), this.toile.cadres[id].titre));
      } else if ([...this.plan.selection].some((c) => c.startsWith("noeud:")) && !principal) {
        item("Enregistrer comme modèle…", () => this.enregistrerModele());
      }
      item("Dupliquer", () => this.dupliquer());
      item("Copier", () => this.copier());
      if (multiple || genre === "noeud") item("Entourer d'un cadre", () => this.ajouterCadre());
      if (!principal) {
        item(multiple ? `Supprimer (${this.plan.selection.size})` : "Supprimer", () => this.supprimerSelection(), "danger");
      }
    } else {
      item("＋ Ajouter une branche…", () => this.ajouterBranche({ surImage: true }));
      item("＋ Ajouter un nœud…", () => this.ajouterNoeud(monde, null));
      item("Ajouter une note", () => this.ajouterNote(monde));
      item("Ajouter un cadre", () => this.ajouterCadre(monde));
      if (this.pressePapiers || lireStockage(CLE_PRESSE_PAPIERS)) item("Coller", () => this.coller(monde));
      if (selection.length) item("Supprimer la sélection", () => { this.plan.selectionner(selection); this.supprimerSelection(); }, "danger");
      item("Voir toute la toile", () => this.plan.ajuster());
    }
    this.menu.replaceChildren(...items);
    this.menu.hidden = false;
    const largeur = this.menu.offsetWidth, hauteur = this.menu.offsetHeight;
    this.menu.style.left = `${Math.min(x, innerWidth - largeur - 8)}px`;
    this.menu.style.top = `${Math.min(y, innerHeight - hauteur - 8)}px`;
  }

  clavier(e) {
    if (!this.id || this.racine.hidden || document.querySelector(".fenetre-fond, .dialogue-fond")) return;
    if (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable]")) return;
    const ctrl = e.ctrlKey || e.metaKey;
    const touche = e.key.toLowerCase();
    if (e.key === "Delete" || e.key === "Backspace") this.supprimerSelection();
    else if (ctrl && touche === "z" && !e.shiftKey) this.annuler();
    else if (ctrl && (touche === "y" || (touche === "z" && e.shiftKey))) this.retablir();
    else if (ctrl && touche === "c") this.copier();
    else if (ctrl && touche === "v") {
      // le collage se fait sur l'événement « paste » qui suit (il porte aussi les
      // images copiées) : pas de preventDefault, qui l'empêcherait. Un navigateur
      // qui ne l'envoie pas hors d'un champ colle quand même les nœuds copiés.
      clearTimeout(this.collageClavier);
      this.collageClavier = setTimeout(() => { this.collageClavier = null; this.coller(); }, 0);
      return;
    }
    else if (ctrl && touche === "d") this.dupliquer();
    else if (ctrl && touche === "a") this.plan.selectionner(Object.keys(this.toile.noeuds).map((id) => `noeud:${id}`));
    else if (e.key === "Escape") { this.menu.hidden = true; this.plan.annulerConnexion(); this.plan.selectionner([]); }
    else if (!ctrl && touche === "a") this.ajouterNoeud();
    else if (!ctrl && touche === "f") this.plan.ajuster();
    else if (!ctrl && (e.key === "+" || e.key === "=")) this.plan.zoomerAuCentre(1.2);
    else if (!ctrl && e.key === "-") this.plan.zoomerAuCentre(1 / 1.2);
    else return;
    e.preventDefault();
  }
}

// Réglages dont dépend l'affichage du nœud sur le plan (titre, vignette)
// Nœud de départ d'une toile, par type : [identifiant du nœud, réglage de la
// source] (moteur/toile.py, SOURCES)
const SOURCES = { image: ["image", "image"], objet3d: ["objet", "objet"] };

function signalerRetirees(retirees) {
  if (retirees) {
    notifier(retirees > 1 ? `${retirees} flèches retirées : leurs sorties n'existent plus`
                          : "1 flèche retirée : sa sortie n'existe plus");
  }
}

function noeudAffichageDepend(cle) {
  return cle === "image" || cle === "objet";
}

export { cleLien };
