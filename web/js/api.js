// Accès à l'API du serveur (web.py). Toute requête qui modifie quelque chose
// porte l'en-tête X-Atelier, sans lequel le serveur la refuse.

export class ErreurApi extends Error {
  constructor(message, statut, donnees) {
    super(message);
    this.statut = statut;
    this.donnees = donnees;
  }
}

export async function api(chemin, { methode = "GET", corps, signal } = {}) {
  const options = { method: methode, signal, headers: {} };
  if (methode !== "GET") options.headers["X-Atelier"] = "1";
  if (corps !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(corps);
  }
  const reponse = await fetch(chemin, options);
  let donnees = null;
  if (reponse.status !== 204) {
    try { donnees = await reponse.json(); } catch { /* pas de JSON */ }
  }
  if (!reponse.ok) {
    throw new ErreurApi((donnees && donnees.erreur) || `erreur ${reponse.status}`, reponse.status, donnees);
  }
  return donnees;
}

// Un fichier 3D (STL, OBJ), reconnu à son extension : son type MIME n'est pas fiable
export const estFichier3d = (fichier) => /\.(stl|obj)$/i.test(fichier?.name || "");

// Envoi d'une image à la bibliothèque (d'un fichier 3D aux objets 3D), avec
// progression (0 à 1) ; la fiche reçue dit `genre` : "image" ou "objet3d"
export async function envoyerFichier(fichier, progression = () => {}) {
  const objet = estFichier3d(fichier);
  const fiche = await envoyerImage(fichier, progression, objet ? "/api/objets3d" : "/api/bibliotheque");
  return { ...fiche, genre: objet ? "objet3d" : "image" };
}

// Envoi d'une image à la bibliothèque, avec progression (0 à 1)
export function envoyerImage(fichier, progression = () => {}, adresse = "/api/bibliotheque") {
  return new Promise((resoudre, rejeter) => {
    const requete = new XMLHttpRequest();
    requete.open("POST", adresse);
    requete.setRequestHeader("X-Atelier", "1");
    requete.setRequestHeader("X-Nom-Fichier", encodeURIComponent(fichier.name));
    requete.upload.onprogress = (e) => { if (e.lengthComputable) progression(e.loaded / e.total); };
    requete.onload = () => {
      let reponse = {};
      try { reponse = JSON.parse(requete.responseText); } catch { /* réponse non JSON */ }
      // 200 : image déjà dans la bibliothèque (sa fiche, avec "deja")
      if (requete.status === 201 || requete.status === 200) resoudre(reponse);
      else rejeter(new ErreurApi(reponse.erreur || `envoi refusé (erreur ${requete.status})`, requete.status, reponse));
    };
    requete.onerror = () => rejeter(new ErreurApi("envoi impossible (réseau)", 0, null));
    requete.send(fichier);
  });
}

// Adresses des fichiers produits
export const urlFichier = (toile, noeud, empreinte, fichier) =>
  `/api/toiles/${toile}/resultats/${noeud}/${empreinte}/${encodeURIComponent(fichier)}`;
export const urlMiniature = (toile, noeud, empreinte, fichier, taille = 400) =>
  `/api/toiles/${toile}/miniatures/${noeud}/${empreinte}/${encodeURIComponent(fichier)}?taille=${taille}`;
export const urlVignette = (image) => `/api/bibliotheque/${image}/vignette`;
export const urlApercuObjet = (objet) => `/api/objets3d/${objet}/apercu.svg`;
