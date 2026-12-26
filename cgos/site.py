"""Lecture du site : une session, une page à la fois, aucune réservation.

Les pages de résultats du site sont vides à l'ouverture : elles rappellent
ensuite la même adresse avec « json=true » pour recevoir les offres. Le
programme fait cette seule demande, sans images ni scripts.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

SITE = "https://vacances.cgos.info"
CONNEXION = "/connexion"
AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
log = logging.getLogger("cgos")


class Ralentir(Exception):
    """Le serveur demande de ralentir (429 ou 503)."""


class SessionFinie(Exception):
    """La page demandée a renvoyé vers le formulaire de connexion."""


class ConnexionRefusee(Exception):
    """Identifiants refusés. Aucune nouvelle tentative sans accord."""


# --- Offres ---------------------------------------------------------------

@dataclass
class Offre:
    cle: str
    titre: str
    url: str
    prix: float | None
    texte: str
    complet: int = 0  # 0 : réservable, COMPLET ou CLOSE
    fiche: dict = field(default_factory=dict)  # photo, dates, description entière et liens d'inscription
    etait: int = 0  # valeur de « complet » avant qu'une place se libère


COMPLET, CLOSE = 1, 2


MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")
# Adresses de détail relevées dans le code du site.
MOTIFS_OFFRE = (
    re.compile(r"/recherche/offre-selectionne\b.*\bproduit=", re.I),
    re.compile(r"/recherche/libre-evasion\b.*\bvoyagiste=", re.I),
    re.compile(r"/(offre|offres|sejour|sejours|produit|produits)/[^/?#]+", re.I),
)
MOTIF_PRIX = re.compile(r"(\d[\d\s.,]{0,10})\s*(?:€|EUR\b|euros?\b)", re.I)
MOTIF_CARTE = re.compile(r"card|offre|item|produit|result|tile|vignette", re.I)
# Libellés de bouton : le nom de l'offre est alors dans le titre de la carte.
MOTIF_BOUTON = re.compile(
    r"^(voir|voir l.offre|voir le s[eé]jour|voir plus|d[eé]tails?|en savoir plus|r[eé]server|je r[eé]serve|"
    r"plus d.infos?|d[eé]couvrir|consulter|suivant|pr[eé]c[eé]dent|[+<>«»]|\d+)$", re.I)
SANS_INTERET = {"page", "json", "tri", "sort", "order", "_token", "utm_source", "utm_medium", "utm_campaign"}


def nombre(texte: str) -> float | None:
    """« 1 234,50 » -> 1234.5"""
    propre = re.sub(r"\s", "", texte).strip(".,")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", propre):   # 1.234,50
        propre = propre.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", propre):  # 1,234.50
        propre = propre.replace(",", "")
    try:
        return float(propre.replace(",", "."))
    except ValueError:
        return None


def cle(url: str) -> str:
    """Identité d'une offre : son chemin et ses paramètres utiles.

    Sans le tri ni le numéro de page, sinon la même offre vue en page 2
    passerait pour une nouveauté.
    """
    u = urlparse(url)
    gardes = sorted((k, v) for k, v in parse_qsl(u.query) if k.lower() not in SANS_INTERET)
    return urlunparse(("", "", u.path.rstrip("/"), "", urlencode(gardes), ""))


def _carte(lien):
    """Remonte jusqu'au bloc qui contient toute l'offre."""
    noeud = lien
    for _ in range(4):
        parent = noeud.parent
        if parent is None or parent.name in ("body", "html", "[document]"):
            break
        noeud = parent
        if MOTIF_CARTE.search(" ".join(noeud.get("class") or [])):
            return noeud
    return noeud if noeud is not lien else None


def _titre(lien, carte) -> str:
    candidats = []
    if carte is not None and (entete := carte.find(["h1", "h2", "h3", "h4", "h5"])):
        candidats.append(entete.get_text(" ", strip=True))
    image = lien.find("img")
    candidats += [lien.get_text(" ", strip=True), lien.get("title"), lien.get("aria-label"),
                  image.get("alt") if image else ""]
    for brut in candidats:
        valeur = re.sub(r"\s+", " ", brut or "").strip()
        if len(valeur) >= 3 and not MOTIF_BOUTON.match(valeur):
            return valeur[:200]
    return "Offre sans titre"


def _net(valeur) -> str:
    """Texte lisible : le site code ses textes pour le HTML, parfois deux fois."""
    sans_balises = re.sub(r"<[^>]*>", " ", html.unescape(str(valeur or "")))
    return re.sub(r"\s+", " ", html.unescape(sans_balises)).strip()


def _paragraphes(valeur) -> str:
    """Description entière, avec ses retours à la ligne."""
    avec_lignes = re.sub(r"(?i)<br\s*/?>|</(p|li|div|h\d)>", "\n", html.unescape(str(valeur or "")))
    texte = html.unescape(re.sub(r"<[^>]*>", " ", avec_lignes))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(re.sub(r"\s+", " ", l).strip() for l in texte.split("\n"))).strip()[:6000]


def _jour(o: dict, nom: str) -> str:
    """Date d'inscription « 2026-09-14 », ou rien si le site ne l'affiche pas.

    Il la donne en UTC pour minuit à Paris, soit la veille à 22 h ou 23 h :
    deux heures de plus tombent toujours le bon jour.
    """
    if str(o.get({"date_debut_inscription": "date_debut_oblig"}.get(nom, "date_limite_oblig"))) not in ("1", "True"):
        return ""
    try:
        return (datetime.fromisoformat(str(o.get(nom))[:19]) + timedelta(hours=2)).date().isoformat()
    except ValueError:
        return ""


def _liens(o: dict) -> list[list[str]]:
    """Liens d'inscription : un par date dans la description, puis celui du voyagiste."""
    trouves = [[_net(a.get_text(" "))[:120], a["href"].strip()]
               for a in BeautifulSoup(html.unescape(str(o.get("descriptif") or "")), "html.parser").find_all("a", href=True)]
    direct = html.unescape(str(o.get("url_reservation") or "")).strip()
    trouves.append(["Brochure (PDF)" if urlparse(direct).path.lower().endswith(".pdf") else "Page du voyagiste", direct])
    return [[nom or "Lien", url] for nom, url in trouves if re.match(r"https?://\S+$", url)][:12]


def _fiche(o: dict, lieu: str, mois: str) -> dict:
    def noms(champ: str) -> str:
        return ", ".join(filter(None, (_net(x.get("intitule")) for x in o.get(champ) or [] if isinstance(x, dict))))
    transport = _net(o.get("transport"))
    photo = html.unescape(str(o.get("photo") or "")).strip()
    fiche = {"photo": photo if photo.startswith("https://") else "", "soustitre": _net(o.get("soustitre_offre")), "lieu": lieu,
             "duree": _net(o.get("duree")), "mois": mois, "transport": "" if transport.upper() == "SANS" else transport,
             "hebergement": noms("hebergements"), "repas": noms("restaurations"), "des": str(o.get("a_partir_de")) in ("1", "True"),
             "debut": _jour(o, "date_debut_inscription"), "limite": _jour(o, "date_limite_inscription"),
             "detail": _paragraphes(o.get("descriptif")), "liens": _liens(o)}
    return {c: v for c, v in fiche.items() if v}


def _sejour(o: dict, page: str) -> Offre:
    url = urljoin(page, f"/recherche/offre-selectionne?produit={o['id']}")
    region = _net((o.get("region") or {}).get("nom"))
    if region == "Etranger":  # le pays en dit plus
        region = _net((o.get("pays") or {}).get("nom")) or region
    lieu = ", ".join(filter(None, [*(_net(v.get("nom")) for v in o.get("villes") or []), region]))
    mois = ", ".join(MOIS[int(m) - 1] for m in o.get("periode") or [] if str(m).isdigit() and 1 <= int(m) <= 12)
    # Le prix est saisi à la main sur le site : « 147 », « 157  » ou « 140 € ».
    prix = re.search(r"\d[\d\s.,]*", _net(o.get("prix")))
    details = [_net(o.get("soustitre_offre")), lieu, _net(o.get("duree")), mois, _net(o.get("descriptif"))]
    fiche = _fiche(o, lieu, mois)
    # Une fois la date limite passée, le site laisse l'offre en ligne sans la
    # marquer complète, alors que l'inscription est refusée.
    close = "limite" in fiche and date.fromisoformat(fiche["limite"]) < date.today()
    return Offre(cle(url), _net(o.get("titre_offre"))[:200] or "Offre sans titre", url, nombre(prix[0]) or None if prix else None,
                 " · ".join(filter(None, details))[:600], COMPLET if str(o.get("complet")) in ("1", "True") else CLOSE if close else 0, fiche)


def _voyagiste(o: dict, page: str) -> Offre:
    """« Libre évasion » liste des voyagistes et leur remise, sans prix."""
    url = urljoin(page, f"/recherche/libre-evasion?voyagiste={o['id']}")
    remise = _net(o.get("reduction_max")).lstrip("-")
    details = [f"remise jusqu'à {remise}" if remise else "", _net(o.get("presentation_LE"))]
    return Offre(cle(url), _net(o.get("nom_TO"))[:200] or "Voyagiste sans nom", url, None, " · ".join(filter(None, details))[:600])


def lire_offres(texte: str, page: str) -> tuple[list[Offre], int | None]:
    """Offres d'une réponse du site, et numéro de la dernière page.

    Ce numéro vaut None si la réponse n'est pas la liste attendue.
    """
    try:
        recu = json.loads(texte)
    except ValueError:
        return extraire(texte, page), None
    lignes = recu.get("data") if isinstance(recu, dict) else None
    if not isinstance(lignes, list):
        return [], None
    offres = [_voyagiste(o, page) if "nom_TO" in o else _sejour(o, page) for o in lignes if isinstance(o, dict) and o.get("id")]
    return offres, max(1, int(recu.get("last_page") or 1))


def extraire(html: str, page: str) -> list[Offre]:
    """Offres d'une page HTML, si le site cesse de répondre en JSON.

    On part des liens de détail, plus stables que la mise en page, et on
    remonte au bloc qui les entoure pour le titre et le prix.
    """
    soupe = BeautifulSoup(html, "html.parser")
    hote, cle_page = urlparse(page).netloc, cle(page)
    offres: dict[str, Offre] = {}
    for lien in soupe.find_all("a", href=True):
        url = urljoin(page, lien["href"].strip())
        if urlparse(url).netloc != hote or not any(m.search(url) for m in MOTIFS_OFFRE):
            continue
        if urlparse(url).path.startswith("/_files/"):  # brochures et conditions en PDF
            continue
        k = cle(url)
        # La page de résultats ressemble elle-même à une offre : ses liens de
        # tri et de pagination retombent sur sa propre clé.
        if k in offres or k == cle_page:
            continue
        carte = _carte(lien)
        texte = re.sub(r"\s+", " ", (carte or lien).get_text(" ", strip=True))[:600]
        prix = [v for v in map(nombre, MOTIF_PRIX.findall(texte)) if v]
        titre = _titre(lien, carte)
        offres[k] = Offre(k, titre, url, prix[0] if prix else None, texte.removeprefix(titre).strip())
    return list(offres.values())


def page_n(url: str, n: int) -> str:
    """Adresse à demander pour la page n d'une rubrique."""
    u = urlparse(url)
    champs = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k not in ("page", "json")] + [("page", str(n))]
    if u.path.startswith("/recherche/"):
        champs.append(("json", "true"))
    return urlunparse(u._replace(query=urlencode(champs)))


# --- Session --------------------------------------------------------------

def _motif(avant: str, apres: str) -> str:
    """Message affiché par le site après un refus.

    On cherche les blocs d'erreur habituels, puis le texte apparu depuis
    l'affichage du formulaire : le site n'utilise pas toujours les mêmes blocs.
    """
    soupe = BeautifulSoup(apres, "html.parser")
    for bloc in soupe.select(".invalid-feedback, .alert, .error, .text-danger, [role=alert]"):
        if texte := bloc.get_text(" ", strip=True):
            return texte[:200]
    def lignes(html: str) -> list[str]:
        page = BeautifulSoup(html, "html.parser")
        for inutile in page(["script", "style", "noscript"]):
            inutile.decompose()
        return [re.sub(r"\s+", " ", x) for x in page.stripped_strings]
    connues = set(lignes(avant))
    return " ".join(x for x in lignes(apres) if x not in connues)[:200]


class Session:
    def __init__(self, numero: str, code: str, dossier: Path, *, site: str = SITE):
        self.site, self.code = site.rstrip("/"), code
        self.numero = re.sub(r"\s", "", numero).upper()
        self.cookies = dossier / "session.json"
        self.verrou = dossier / "CONNEXION_REFUSEE"
        self.http = requests.Session()
        self.http.headers.update({
            "User-Agent": AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9",
        })
        # Si le serveur donne une empreinte de la page, il répond ensuite
        # « inchangée » sans la renvoyer.
        self._empreintes: dict[str, dict[str, str]] = {}
        self._reprendre()

    def fermer(self) -> None:
        self.http.close()

    def _reprendre(self) -> None:
        try:
            for c in json.loads(self.cookies.read_text(encoding="utf-8")):
                self.http.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _garder(self) -> None:
        """Garde la session pour le prochain lancement : une connexion de moins."""
        contenu = json.dumps([{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                              for c in self.http.cookies])
        self.cookies.parent.mkdir(parents=True, exist_ok=True)
        self.cookies.touch(mode=0o600, exist_ok=True)
        self.cookies.write_text(contenu, encoding="utf-8")

    def _sur_connexion(self, url: str) -> bool:
        return urlparse(url).path.rstrip("/") == CONNEXION

    def connecter(self) -> None:
        """Une seule tentative. Un refus pose un verrou, car répéter un mauvais
        code est le meilleur moyen de faire bloquer un compte."""
        if self.site == SITE and re.fullmatch(r"\d{6}", self.code):
            # Confusion facile, et chaque refus compte : on n'envoie rien.
            raise ConnexionRefusee("CGOS_CODE_PIN contient 6 chiffres, comme le mot de passe de l'espace agent. Il faut le code "
                                   "d'accès prestataires, à 4 chiffres : espace agent, rubrique « Mes services en ligne ».")
        if self.verrou.exists():
            raise ConnexionRefusee(self.verrou.read_text(encoding="utf-8").strip())
        if not self.numero or not self.code:
            raise ConnexionRefusee("CGOS_NUMERO_USAGER et CGOS_CODE_PIN sont vides dans .env.")

        page = self.http.get(self.site + CONNEXION, timeout=30)
        page.raise_for_status()
        jeton = BeautifulSoup(page.text, "html.parser").select_one('input[name="_token"]')
        if not jeton or not jeton.get("value"):
            raise ConnexionRefusee("Le formulaire de connexion a changé : le programme doit être mis à jour.")
        reponse = self.http.post(
            self.site + CONNEXION, timeout=30,
            data={"_token": jeton["value"], "numeroUsager": self.numero, "codePin": self.code},
            headers={"Origin": self.site, "Referer": self.site + CONNEXION},
        )
        if reponse.status_code >= 500 or reponse.status_code == 429:
            raise Ralentir(f"HTTP {reponse.status_code} à la connexion")
        if reponse.status_code >= 400 or self._sur_connexion(reponse.url):
            motif = _motif(page.text, reponse.text) or (
                "aucune raison donnée. Vérifiez le code d'accès prestataires, à 4 chiffres et à changer tous les 6 mois."
                if reponse.status_code < 400 else f"HTTP {reponse.status_code}")
            self.verrou.parent.mkdir(parents=True, exist_ok=True)
            self.verrou.write_text(f"Connexion refusée par le site : {motif}", encoding="utf-8")
            raise ConnexionRefusee(self.verrou.read_text(encoding="utf-8"))
        self._garder()
        log.info("connecté au site")

    def _demander(self, url: str) -> str | None:
        r = self.http.get(url, headers=self._empreintes.get(url), timeout=30)
        if r.status_code in (429, 503):
            raise Ralentir(f"HTTP {r.status_code}")
        if self._sur_connexion(r.url):
            raise SessionFinie(url)
        if r.status_code == 304:
            return None
        r.raise_for_status()
        self._empreintes[url] = {
            nom: r.headers[source]
            for nom, source in (("If-None-Match", "ETag"), ("If-Modified-Since", "Last-Modified")) if source in r.headers
        }
        return r.text

    def lire(self, url: str) -> str | None:
        """Réponse du site, ou None si elle n'a pas changé depuis la dernière fois."""
        if not self.http.cookies:
            self.connecter()
        try:
            return self._demander(url)
        except SessionFinie:
            log.info("session expirée, nouvelle connexion")
            self._empreintes.pop(url, None)
            self.connecter()
            time.sleep(1)
            return self._demander(url)
