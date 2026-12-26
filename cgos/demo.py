"""Faux site pour la démonstration et les tests.

Il imite le vrai : formulaire de connexion avec jeton, session par cookie,
pages de résultats. Le programme s'y connecte par le même chemin que pour le
site réel. Les offres, les prix et les identifiants sont inventés.
"""
from __future__ import annotations

import html
import random
import secrets
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

NUMERO, CODE = "00000000", "demonstration"
LIEUX = [
    ("Village vacances face au lac", "Haute-Savoie"), ("Résidence les Pins", "Landes"), ("Camping de la Dune", "Vendée"),
    ("Chalet du Grand Pré", "Jura"), ("Appartement vieux port", "Charente-Maritime"), ("Mobil-home les Oliviers", "Var"),
    ("Gîte des Volcans", "Puy-de-Dôme"), ("Résidence plein sud", "Hérault"), ("Village club la Falaise", "Finistère"),
    ("Studio pied des pistes", "Savoie"), ("Camping la Rivière", "Dordogne"), ("Maison de la Baie", "Côtes-d'Armor"),
    ("Résidence des Thermes", "Landes"), ("Chalet les Myrtilles", "Vosges"), ("Village vacances la Garrigue", "Gard"),
    ("Mobil-home bord de plage", "Aude"), ("Appartement vue mer", "Calvados"), ("Gîte de la Forêt", "Aveyron"),
]
DATES = ["du 3 au 10 avril", "du 1er au 8 mai", "du 5 au 12 juin", "du 4 au 11 juillet", "du 22 au 29 août", "du 12 au 19 septembre"]
RUBRIQUES = [
    {"nom": "Prix réduits", "url": "/recherche/offre-selectionne?produit=prix-reduits", "minutes": 5},
    {"nom": "Coups de cœur", "url": "/recherche/offre-selectionne?produit=coups-de-coeur", "minutes": 10},
    {"nom": "Libre évasion", "url": "/recherche/libre-evasion?pour=familles", "minutes": 30},
]


class FauxSite:
    def __init__(self, *, evolue: bool = True, graine: int = 11):
        self.alea = random.Random(graine)
        self.evolue = evolue
        self.connexions = self.pages_lues = 0
        self.panne: int | None = None
        self.jeton, self.sessions = secrets.token_hex(8), set()
        self.numero = 100
        self.catalogue = {r["url"].split("=")[-1]: [self.offre() for _ in range(n)] for r, n in zip(RUBRIQUES, (6, 5, 9))}
        self.lectures: dict[str, int] = {}
        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), self._gestionnaire())
        self.adresse = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()

    def fermer(self) -> None:
        self.serveur.shutdown()
        self.serveur.server_close()

    def offre(self) -> dict:
        lieu, departement = self.alea.choice(LIEUX)
        self.numero += 1
        return {"id": self.numero, "titre": lieu, "departement": departement, "dates": self.alea.choice(DATES),
                "prix": self.alea.randrange(180, 940, 5), "places": self.alea.choice([2, 4, 5, 6])}

    def _evoluer(self, nom: str) -> None:
        """Une lecture sur deux apporte une nouveauté ou une baisse de prix."""
        self.lectures[nom] = self.lectures.get(nom, 0) + 1
        if not self.evolue or self.lectures[nom] == 1:
            return
        if self.alea.random() < 0.45:
            self.catalogue[nom].insert(0, self.offre())
            del self.catalogue[nom][14:]
        if self.alea.random() < 0.35:
            o = self.alea.choice(self.catalogue[nom])
            o["prix"] = max(90, round(o["prix"] * self.alea.uniform(0.75, 0.92) / 5) * 5)

    def _page(self, nom: str, chemin: str) -> str:
        cartes = "".join(
            f'<div class="card-offre"><h3>{html.escape(o["titre"])}</h3><p>{html.escape(o["departement"])}, {o["dates"]}, '
            f'{o["places"]} personnes</p><p class="tarif">À partir de {o["prix"]} €</p>'
            f'<a href="/offre/{o["id"]}">Voir l\'offre</a></div>' for o in self.catalogue[nom])
        return (f"<html><body><h1>Résultats</h1>{cartes}<nav><a href=\"{html.escape(chemin)}&amp;tri=prix\">Trier par prix</a>"
                f"<a href=\"https://example.com/offre/1\">Partenaire</a></nav></body></html>")

    def _gestionnaire(self):
        site = self

        class G(BaseHTTPRequestHandler):
            def envoyer(self, code: int, corps: str = "", **entetes: str) -> None:
                donnees = corps.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(donnees)))
                for nom, valeur in entetes.items():
                    self.send_header(nom.replace("_", "-"), valeur)
                self.end_headers()
                self.wfile.write(donnees)

            def connecte(self) -> bool:
                c = SimpleCookie(self.headers.get("Cookie", "")).get("session_demo")
                return bool(c and c.value in site.sessions)

            def formulaire(self, erreur: str = "") -> str:
                alerte = f'<div class="alert">{erreur}</div>' if erreur else ""
                return f'<form method="post">{alerte}<input name="_token" value="{site.jeton}"></form>'

            def do_GET(self) -> None:  # noqa: N802
                u = urlsplit(self.path)
                if site.panne:
                    return self.envoyer(site.panne)
                if u.path == "/connexion":
                    return self.envoyer(200, self.formulaire())
                if not self.connecte():
                    return self.envoyer(302, Location="/connexion")
                if u.path == "/":
                    return self.envoyer(200, "<h1>Accueil</h1>")
                nom = u.query.split("&")[0].split("=")[-1]
                if not u.path.startswith("/recherche/") or nom not in site.catalogue:
                    return self.envoyer(404)
                site.pages_lues += 1
                if int(parse_qs(u.query).get("page", ["1"])[0]) > 1:
                    return self.envoyer(200, "<p>Aucun autre résultat</p>")
                site._evoluer(nom)
                page = site._page(nom, self.path)
                empreinte = f'"{hash(page)}"'
                if self.headers.get("If-None-Match") == empreinte:
                    return self.envoyer(304)
                self.envoyer(200, page, ETag=empreinte)

            def do_POST(self) -> None:  # noqa: N802
                champs = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
                site.connexions += 1
                if champs.get("_token") != [site.jeton]:
                    return self.envoyer(419)
                if (champs.get("numeroUsager"), champs.get("codePin")) != ([NUMERO], [CODE]):
                    return self.envoyer(200, self.formulaire("Numéro ou code incorrect."))
                s = secrets.token_hex(12)
                site.sessions.add(s)
                self.envoyer(302, Location="/", Set_Cookie=f"session_demo={s}; Path=/; HttpOnly")

            def log_message(self, *_) -> None:
                pass

        return G
