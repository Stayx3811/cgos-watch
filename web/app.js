import { $, $$, h, ic, lien, lire, agir, dire, avecBouton, euros, nombre, ilya, etat } from "./base.js";

const PAS = 60;
let limite = PAS;
let rubriques = [];
let actif = false;
let signature = "";

function offre(o) {
  const url = lien(o.url);
  const jour = Date.now() / 1000 - 86400;
  const baisse = o.prix_avant != null && o.prix < o.prix_avant;
  const complet = o.complet ? `<span class="marque pleine">${ic("circle-x")}${o.complet === 2 ? "Inscriptions closes" : "Complet"}</span>` : "";
  const marque = o.retiree ? `<span class="marque pleine">${ic("eye-off")}Retirée du site</span>`
    : o.libre_le > jour && !o.complet ? `<span class="marque baisse">${ic("plus")}Place libérée</span>`
    : o.change_le > jour && baisse ? `<span class="marque baisse">${ic("trending-down")}Baisse</span>`
    : o.vue_le > jour && !o.reference ? `<span class="marque">${ic("plus")}Nouvelle</span>` : "";
  const texte = o.texte.replace(/(voir l.offre|voir|réserver)$/i, "")
    .replace(/(à partir de|dès)?\s*\d[\d\s.,]*(€|EUR\b|euros?\b)/gi, " ").trim();
  return `<li data-cle="${h(o.cle)}"><div>
      <h3>${url ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${h(o.titre)}</a>` : h(o.titre)}${complet}${marque}</h3>
      <p class="texte">${h(texte.length > 220 ? `${texte.slice(0, 220).replace(/\s+\S*$/, "")}…` : texte)}</p>
      <p class="infos">${h(o.rubrique)} · vue la première fois ${ilya(o.vue_le)}</p>
    </div><div class="prix"><b>${euros(o.prix)}</b>${o.prix_avant != null ? `<s>${euros(o.prix_avant)}</s>` : ""}
      <div class="outils">
        <button class="bouton carre" type="button" data-champ="gardee" aria-pressed="${o.gardee ? "true" : "false"}" aria-label="Garder cette offre" title="Garder">${ic("star")}</button>
        <button class="bouton carre" type="button" data-champ="masquee" aria-label="Masquer cette offre" title="Masquer">${ic("eye-off")}</button>
      </div></div></li>`;
}

async function chargerOffres() {
  const champs = new URLSearchParams(new FormData($("#filtres")));
  champs.set("limite", limite);
  const { total, offres } = await lire(`/api/offres?${champs}`);
  const filtre = ["texte", "rubrique", "gardees", "libres"].some((c) => champs.get(c));
  $("#compte").textContent = total ? `${nombre(total)} offre${total > 1 ? "s" : ""}` : "";
  $("#offres").innerHTML = offres.length ? offres.map(offre).join("")
    : `<div class="vide"><h2>${filtre ? "Aucune offre avec ces filtres" : "Aucune offre pour l'instant"}</h2><p>${filtre ? "Élargissez la recherche." : rubriques.length ? "Cliquez sur « Lire maintenant » pour une première lecture." : "Ajoutez une rubrique : connectez-vous au site dans un autre onglet, réglez les filtres, puis copiez l'adresse de la page de résultats."}</p></div>`;
  $("#plus").hidden = total <= offres.length;
}

function dessinerRubriques(derniers) {
  $("#rubriques").innerHTML = rubriques.map((r, i) => {
    const d = derniers[r.nom];
    const bilan = !d ? "pas encore lue" : [ilya(d.le), d.offres != null ? `${d.offres} offres` : "", d.note].filter(Boolean).join(", ");
    return `<li data-i="${i}"><span><b>${h(r.nom)}</b><span class="discret">toutes les ${r.minutes} min · ${h(bilan)}</span></span>
      <button class="bouton carre" type="button" aria-label="Supprimer la rubrique ${h(r.nom)}">${ic("trash-2")}</button></li>`;
  }).join("") || `<li><span class="discret">Aucune rubrique.</span></li>`;
  const choix = $("#filtres").rubrique, valeur = choix.value;
  choix.innerHTML = `<option value="">Toutes</option>${rubriques.map((r) => `<option>${h(r.nom)}</option>`).join("")}`;
  choix.value = rubriques.some((r) => r.nom === valeur) ? valeur : "";
}

async function chargerEtat() {
  let e;
  try { e = await lire("/api/etat"); } catch (err) { $("#etat").innerHTML = etat("grave", err.message); return; }
  actif = e.actif;
  $("#demo").hidden = !e.demo;
  $("#manque").hidden = e.identifiants;
  $("#reessayer").hidden = !e.bloque;
  $("#etat").innerHTML = e.erreur ? etat(e.actif ? "alerte" : "grave", e.erreur)
    : e.en_cours ? etat("neutre", "Lecture en cours") : e.actif ? etat("bon", "Surveillance active") : etat("neutre", "En pause");
  const marche = $("#marche");
  marche.innerHTML = actif ? `${ic("square")}Arrêter` : `${ic("play")}Surveiller`;
  marche.classList.toggle("plein", !actif);
  $("#passage").disabled = e.en_cours;
  for (const c of ["total", "libres", "nouvelles", "baisses"]) $(`#c-${c}`).textContent = nombre(e[c]);
  $("#c-dernier").textContent = ilya(e.dernier);
  $("#canaux").innerHTML = [["Discord", "discord"], ["Téléphone (ntfy)", "ntfy"], ["Mail", "mail"], ...("site" in e.canaux ? [["Votre site", "site"]] : [])]
    .map(([nom, c]) => `<li><span>${nom}</span>${e.canaux[c] ? etat("bon", "configuré") : etat("neutre", "non configuré")}</li>`).join("");
  const journal = $("#journal");
  const enBas = journal.scrollHeight - journal.scrollTop - journal.clientHeight < 30;
  journal.textContent = e.journal.join("\n") || "Rien pour l'instant.";
  if (enBas) journal.scrollTop = journal.scrollHeight;
  rubriques = e.rubriques;
  dessinerRubriques(e.derniers);
  const nouvelle = JSON.stringify([e.dernier, e.total, e.libres, e.nouvelles, e.baisses]);
  if (nouvelle !== signature) { signature = nouvelle; await chargerOffres(); }
}

const enregistrer = async (liste, message) => { await agir("/api/rubriques", { rubriques: liste }); dire(message); await chargerEtat(); };

$("#marche").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => { dire((await agir(actif ? "/api/arreter" : "/api/demarrer")).message); await chargerEtat(); }));
$("#passage").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => { await agir("/api/passage"); await chargerEtat(); }));
$("#reessayer").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => { dire((await agir("/api/reessayer")).message); await chargerEtat(); }));
$("#tester").addEventListener("click", (ev) => avecBouton(ev.currentTarget, async () => {
  const { resultats } = await agir("/api/tester");
  for (const [canal, ok] of Object.entries(resultats)) dire(`${canal} : ${ok ? "message envoyé" : "échec, voir le journal"}`, !ok);
}));
$("#rubriques").addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  const i = +b.closest("li").dataset.i;
  avecBouton(b, () => enregistrer(rubriques.filter((_, j) => j !== i), `« ${rubriques[i].nom} » n'est plus surveillée.`));
});
$("#ajout").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target, d = Object.fromEntries(new FormData(f));
  avecBouton(ev.submitter, async () => { await enregistrer([...rubriques, d], "Rubrique ajoutée."); f.reset(); });
});
$("#offres").addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-champ]");
  if (!b) return;
  const { champ } = b.dataset;
  avecBouton(b, async () => {
    await agir("/api/marquer", { cle: b.closest("li").dataset.cle, champ, valeur: champ === "masquee" || b.getAttribute("aria-pressed") !== "true" });
    await chargerOffres();
    await chargerEtat();
  });
});
let attente;
$("#filtres").addEventListener("input", () => { clearTimeout(attente); limite = PAS; attente = setTimeout(() => chargerOffres().catch((e) => dire(e.message, true)), 200); });
$("#filtres").addEventListener("submit", (ev) => ev.preventDefault());
$("#plus").addEventListener("click", (ev) => { limite += PAS; avecBouton(ev.currentTarget, chargerOffres); });

await chargerEtat();
setInterval(() => { if (!document.hidden) chargerEtat(); }, 3000);
