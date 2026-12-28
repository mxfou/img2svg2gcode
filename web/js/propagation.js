// Aperçu du détourage et de la colorisation, calculé dans le navigateur (un
// « worker », hors du fil de la page) : la propagation des marques de G'MIC
// (watershed), sur l'image réduite. Le nœud refait le calcul avec G'MIC, à
// pleine résolution (voir moteur/noeuds/marques.py) ; l'aperçu suit les mêmes
// règles, à peu près (la photo en noir et blanc saute la normalisation locale).
//
// Messages reçus :
//   {type: "image", jeton, largeur, hauteur, pixels (RGBA), mode: "detourage" | "trait" | "photo"}
//   {type: "propager", jeton, etiquettes (Uint8Array, 0 : rien)}
// Réponses : {type: "pret", jeton} ; {type: "propage", jeton, etiquettes, ms}.

let image = null;   // {largeur, hauteur, mode, potentiel}

self.onmessage = (e) => {
  const m = e.data;
  if (m.type === "image") {
    image = { largeur: m.largeur, hauteur: m.hauteur, mode: m.mode,
              potentiel: potentiel(m.pixels, m.largeur, m.hauteur, m.mode) };
    self.postMessage({ type: "pret", jeton: m.jeton });
  } else if (m.type === "propager" && image) {
    const debut = performance.now();
    const etiquettes = propager(m.etiquettes);
    self.postMessage({ type: "propage", jeton: m.jeton, etiquettes, ms: Math.round(performance.now() - debut) },
                     [etiquettes.buffer]);
  }
};

// --- outils sur les images en nombres (Float32Array, une valeur par pixel) ---

// Flou gaussien d'écart type `sigma` (px), bords prolongés
function flou(valeurs, l, h, sigma) {
  if (sigma < 0.3) return valeurs.slice();
  const rayon = Math.ceil(3 * sigma);
  const noyau = new Float32Array(2 * rayon + 1);
  let somme = 0;
  for (let k = -rayon; k <= rayon; k++) somme += (noyau[k + rayon] = Math.exp(-(k * k) / (2 * sigma * sigma)));
  for (let k = 0; k < noyau.length; k++) noyau[k] /= somme;
  const tampon = new Float32Array(l * h);
  const sortie = new Float32Array(l * h);
  for (let y = 0; y < h; y++) {
    const ligne = y * l;
    for (let x = 0; x < l; x++) {
      let s = 0;
      for (let k = -rayon; k <= rayon; k++) {
        const xx = x + k < 0 ? 0 : x + k >= l ? l - 1 : x + k;
        s += valeurs[ligne + xx] * noyau[k + rayon];
      }
      tampon[ligne + x] = s;
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < l; x++) {
      let s = 0;
      for (let k = -rayon; k <= rayon; k++) {
        const yy = y + k < 0 ? 0 : y + k >= h ? h - 1 : y + k;
        s += tampon[yy * l + x] * noyau[k + rayon];
      }
      sortie[y * l + x] = s;
    }
  }
  return sortie;
}

// Carré de la norme du gradient (différences centrées), cumulé sur les canaux
function gradientCarre(canaux, l, h) {
  const g = new Float32Array(l * h);
  for (const c of canaux) {
    for (let y = 0; y < h; y++) {
      const haut = (y > 0 ? y - 1 : 0) * l, bas = (y < h - 1 ? y + 1 : h - 1) * l, ligne = y * l;
      for (let x = 0; x < l; x++) {
        const gx = (c[ligne + (x < l - 1 ? x + 1 : x)] - c[ligne + (x > 0 ? x - 1 : 0)]) / 2;
        const gy = (c[bas + x] - c[haut + x]) / 2;
        g[ligne + x] += gx * gx + gy * gy;
      }
    }
  }
  return g;
}

// Valeurs ramenées entre `bas` et `haut` (comme `normalize` de G'MIC)
function normaliser(valeurs, bas, haut) {
  let min = Infinity, max = -Infinity;
  for (const v of valeurs) { if (v < min) min = v; if (v > max) max = v; }
  const echelle = max > min ? (haut - bas) / (max - min) : 0;
  for (let k = 0; k < valeurs.length; k++) valeurs[k] = max > min ? bas + (valeurs[k] - min) * echelle : bas;
  return valeurs;
}

function potentiel(pixels, l, h, mode) {
  const n = l * h;
  const cote = Math.max(l, h);
  if (mode === "detourage") {
    // x_segment : b 0.2% gradient_norm f 1/(1+i^2)
    const canaux = [0, 1, 2].map((c) => {
      const v = new Float32Array(n);
      for (let k = 0; k < n; k++) v[k] = pixels[4 * k + c];
      return flou(v, l, h, 0.002 * cote);
    });
    const g = gradientCarre(canaux, l, h);
    for (let k = 0; k < n; k++) g[k] = 1 / (1 + g[k]);
    return g;
  }
  const gris = new Float32Array(n);
  for (let k = 0; k < n; k++) gris[k] = 0.2126 * pixels[4 * k] + 0.7152 * pixels[4 * k + 1] + 0.0722 * pixels[4 * k + 2];
  if (mode === "trait") {
    // __x_colorize (dessin au trait) : n 0,1 ^5 repeat 4 { +b 0.5% min }
    let p = normaliser(gris, 0, 1);
    for (let k = 0; k < n; k++) p[k] = p[k] ** 5;
    for (let r = 0; r < 4; r++) {
      const b = flou(p, l, h, 0.005 * cote);
      for (let k = 0; k < n; k++) if (b[k] < p[k]) p[k] = b[k];
    }
    return p;
  }
  // photo : gradient_norm n 0,255 (normalize_local sautée) *-1 n 0,255 b 0.05% n 0,1 sqr +b 0.5% n 0,1 min
  const g = gradientCarre([gris], l, h);
  for (let k = 0; k < n; k++) g[k] = -Math.sqrt(g[k]);
  let p = normaliser(flou(normaliser(g, 0, 255), l, h, 0.0005 * cote), 0, 1);
  for (let k = 0; k < n; k++) p[k] *= p[k];
  const b = normaliser(flou(p, l, h, 0.005 * cote), 0, 1);
  p = normaliser(p, 0, 1);
  for (let k = 0; k < n; k++) if (b[k] < p[k]) p[k] = b[k];
  return p;
}

// Distance euclidienne de chaque pixel au plus proche pixel marqué
// (Felzenszwalb et Huttenlocher, une ligne puis une colonne)
function distances(etiquettes, l, h) {
  const INF = 1e20;
  const d = new Float32Array(l * h);
  for (let k = 0; k < d.length; k++) d[k] = etiquettes[k] ? 0 : INF;
  const cote = Math.max(l, h);
  const f = new Float32Array(cote), z = new Float32Array(cote + 1), res = new Float32Array(cote);
  const v = new Int32Array(cote);
  const passe = (longueur) => {
    const intersection = (q, r) => ((f[q] + q * q) - (f[r] + r * r)) / (2 * q - 2 * r);
    let k = 0;
    v[0] = 0; z[0] = -Infinity; z[1] = Infinity;
    for (let q = 1; q < longueur; q++) {
      let s = intersection(q, v[k]);
      while (s <= z[k]) { k--; s = intersection(q, v[k]); }   // z[0] = -∞ : k reste positif
      k++;
      v[k] = q; z[k] = s; z[k + 1] = Infinity;
    }
    k = 0;
    for (let q = 0; q < longueur; q++) {
      while (z[k + 1] < q) k++;
      res[q] = (q - v[k]) * (q - v[k]) + f[v[k]];
    }
  };
  for (let x = 0; x < l; x++) {
    for (let y = 0; y < h; y++) f[y] = d[y * l + x];
    passe(h);
    for (let y = 0; y < h; y++) d[y * l + x] = res[y];
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < l; x++) f[x] = d[y * l + x];
    passe(l);
    for (let x = 0; x < l; x++) d[y * l + x] = Math.sqrt(res[x]);
  }
  return d;
}

// Propagation des étiquettes, la plus forte priorité d'abord (watershed)
function propager(etiquettes) {
  const { largeur: l, hauteur: h, mode } = image;
  const n = l * h;
  let priorite = image.potentiel;
  if (mode !== "detourage") {
    // x_colorize : près d'une tache, la propagation passe d'abord
    const d = distances(etiquettes, l, h);
    priorite = new Float32Array(n);
    for (let k = 0; k < n; k++) priorite[k] = image.potentiel[k] + 1 / (1 + 0.02 * d[k]);
  }
  const lab = etiquettes;
  const enFile = new Uint8Array(n);
  // tas binaire (maximum en tête) : priorité, pixel, étiquette
  const tp = new Float32Array(n), tk = new Int32Array(n), te = new Uint8Array(n);
  let taille = 0;
  const pousser = (k, e) => {
    let i = taille++;
    const pr = priorite[k];
    while (i > 0) {
      const parent = (i - 1) >> 1;
      if (tp[parent] >= pr) break;
      tp[i] = tp[parent]; tk[i] = tk[parent]; te[i] = te[parent];
      i = parent;
    }
    tp[i] = pr; tk[i] = k; te[i] = e;
  };
  const voisins = (k, e) => {
    const x = k % l;
    if (x > 0 && !lab[k - 1] && !enFile[k - 1]) { enFile[k - 1] = 1; pousser(k - 1, e); }
    if (x < l - 1 && !lab[k + 1] && !enFile[k + 1]) { enFile[k + 1] = 1; pousser(k + 1, e); }
    if (k >= l && !lab[k - l] && !enFile[k - l]) { enFile[k - l] = 1; pousser(k - l, e); }
    if (k < n - l && !lab[k + l] && !enFile[k + l]) { enFile[k + l] = 1; pousser(k + l, e); }
  };
  for (let k = 0; k < n; k++) if (lab[k]) voisins(k, lab[k]);
  while (taille) {
    const k = tk[0], e = te[0];
    // retire la tête
    taille--;
    const pr = tp[taille], kk = tk[taille], ee = te[taille];
    let i = 0;
    while (true) {
      let enfant = 2 * i + 1;
      if (enfant >= taille) break;
      if (enfant + 1 < taille && tp[enfant + 1] > tp[enfant]) enfant++;
      if (tp[enfant] <= pr) break;
      tp[i] = tp[enfant]; tk[i] = tk[enfant]; te[i] = te[enfant];
      i = enfant;
    }
    tp[i] = pr; tk[i] = kk; te[i] = ee;
    if (!lab[k]) {
      lab[k] = e;
      voisins(k, e);
    }
  }
  return lab;
}
