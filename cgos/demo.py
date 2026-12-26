"""Faux site pour la démonstration et les tests.

Il imite le vrai : formulaire de connexion avec jeton, session par cookie,
page de résultats vide que complète une réponse JSON, offres rangées de la plus
ancienne à la plus récente, dix par page. Le programme s'y connecte par le même chemin que pour le
site réel. Les offres, les prix et les identifiants sont inventés.
"""
from __future__ import annotations

import json
import random
import secrets
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

NUMERO, CODE = "00000000", "demonstration"
LIEUX = [
    ("Village vacances face au lac", "Haute-Savoie"), ("Résidence les Pins", "Landes"), ("Camping de la Dune", "Vendée"),
    ("Chalet du Grand Pré", "Jura"), ("Appartement vieux port", "Charente-Maritime"), ("Mobil-home les Oliviers", "Var"),
    ("Gîte des Volcans", "Puy-de-Dôme"), ("Résidence plein sud", "Hérault"), ("Village club la Falaise", "Finistère"),
    ("Studio pied des pistes", "Savoie"), ("Camping la Rivière", "Dordogne"), ("Maison de la Baie", "Côtes-d'Armor"),
    ("Résidence des Thermes", "Landes"), ("Chalet les Myrtilles", "Vosges"), ("Village vacances la Garrigue", "Gard"),
    ("Mobil-home bord de plage", "Aude"), ("Appartement vue mer", "Calvados"), ("Gîte de la Forêt", "Aveyron"),
]
DUREES = ["8 jours/7 nuits", "3 jours / 2 nuits", "15 jours/14 nuits"]


def _rubrique(nom: str, filtre: str, minutes: int) -> dict:
    champs = {"page": 1, "filtreCible": "Adultes et Famille", "filtreOffre[]": filtre}
    return {"nom": nom, "url": "/recherche/offre-selectionne?" + urlencode(champs), "minutes": minutes}


RUBRIQUES = [_rubrique("Prix mini", "Séjours Prix Mini", 5), _rubrique("Coups de cœur", "Coups de coeur de votre région", 10),
             _rubrique("Prix réduits", "Offres à prix réduit", 30)]
PAR_PAGE = 10


class FauxSite:
    def __init__(self, *, evolue: bool = True, graine: int = 11):
        self.alea = random.Random(graine)
        self.evolue = evolue
        self.connexions = self.pages_lues = 0
        self.panne: int | None = None
        self.jeton, self.sessions = secrets.token_hex(8), set()
        self.numero = 100
        self.catalogue = {parse_qs(r["url"])["filtreOffre[]"][0]: [self.offre() for _ in range(n)]
                          for r, n in zip(RUBRIQUES, (12, 5, 9))}
        self.lectures: dict[str, int] = {}
        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), self._gestionnaire())
        self.adresse = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()

    def fermer(self) -> None:
        self.serveur.shutdown()
        self.serveur.server_close()

    def offre(self, complet: int | None = None) -> dict:
        lieu, departement = self.alea.choice(LIEUX)
        self.numero += 1
        return {"id": self.numero, "titre_offre": lieu, "soustitre_offre": self.alea.choice(["Location", "Pension complète", "Demi-pension"]),
                "villes": [], "region": {"nom": departement}, "duree": self.alea.choice(DUREES), "periode": [str(self.alea.randrange(1, 13))],
                "prix": self.alea.randrange(180, 940, 5), "complet": int(self.alea.random() < 0.4) if complet is None else complet,
                "descriptif": f"&lt;p&gt;Pour {self.alea.choice([2, 4, 5, 6])} personnes, linge compris.&lt;/p&gt;"}

    def _evoluer(self, nom: str) -> None:
        """Une lecture sur deux apporte une nouveauté, une baisse de prix ou une place."""
        self.lectures[nom] = self.lectures.get(nom, 0) + 1
        if not self.evolue or self.lectures[nom] == 1:
            return
        offres = self.catalogue[nom]
        if self.alea.random() < 0.45:
            offres.append(self.offre(complet=0))
            del offres[:-24]
        if self.alea.random() < 0.35:
            o = self.alea.choice(offres)
            o["prix"] = max(90, round(o["prix"] * self.alea.uniform(0.75, 0.92) / 5) * 5)
        if self.alea.random() < 0.3 and (pleines := [o for o in offres if o["complet"]]):
            self.alea.choice(pleines)["complet"] = 0

    def _liste(self, nom: str, page: int) -> str:
        offres = self.catalogue[nom]
        lot = [{**o, "prix": str(o["prix"])} for o in offres[(page - 1) * PAR_PAGE:page * PAR_PAGE]]
        return json.dumps({"current_page": page, "last_page": max(1, -(-len(offres) // PAR_PAGE)), "total": len(offres), "data": lot})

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
                champs = {k: v[0] for k, v in parse_qs(u.query).items()}
                nom, page = champs.get("filtreOffre[]"), int(champs.get("page", 1))
                if not u.path.startswith("/recherche/") or nom not in site.catalogue:
                    return self.envoyer(404)
                if champs.get("json") != "true":
                    return self.envoyer(200, "<html><body><h1>Vacances</h1><div id=primary></div></body></html>")
                site.pages_lues += 1
                if page == 1:
                    site._evoluer(nom)
                corps = site._liste(nom, page)
                empreinte = f'"{hash(corps)}"'
                if self.headers.get("If-None-Match") == empreinte:
                    return self.envoyer(304)
                self.envoyer(200, corps, ETag=empreinte)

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
