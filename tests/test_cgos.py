"""Extraction, session, surveillance, réglages et serveur local, sur un faux site."""
from __future__ import annotations

import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cgos.demo import CODE, NUMERO, RUBRIQUES, FauxSite  # noqa: E402
from cgos.robot import Robot  # noqa: E402
from cgos.site import ConnexionRefusee, Ralentir, Session, _motif, cle, extraire, lire_offres, nombre, page_n  # noqa: E402
from cgos.suivi import Suivi  # noqa: E402
from cgos.tableau import charger_env, construire, lire_config  # noqa: E402

PAGE = "https://site.test/recherche/offre-selectionne?produit=x"


class Extraction(unittest.TestCase):
    def test_nombres(self):
        for texte, attendu in (("1 234,50", 1234.5), ("1.234,50", 1234.5), ("1,234.50", 1234.5), ("1.234", 1234),
                               ("99", 99), ("259,90", 259.9), ("1\u202f150", 1150), ("...", None)):
            with self.subTest(texte):
                self.assertEqual(nombre(texte), attendu)

    def test_cartes(self):
        offres = extraire("""
          <div class="card"><h3>Chalet</h3><p>dès 310 €</p><a href="/offre/12?page=2">Voir l'offre</a></div>
          <div class="card"><img alt=""><a href="/offre/13"><img alt="Camping de la Dune"></a> 1 150,00 EUR</div>
          <div class="card"><a href="/offre/12?tri=prix">Chalet</a></div>
          <div class="card"><a href="/sejour/9">Réserver</a></div>
          <a href="/recherche/offre-selectionne?produit=x&page=2">2</a> <a href="https://ailleurs.test/offre/1">Pub</a>
          <a href="/_files/produit/2026/PROGRAMME.pdf">Brochure</a> <a href="/contact">Contact</a> <a href="mailto:a">Mail</a>""", PAGE)
        self.assertEqual([(o.titre, o.prix) for o in offres],
                         [("Chalet", 310), ("Camping de la Dune", 1150), ("Offre sans titre", None)])

    def test_cle_ignore_tri_et_page(self):
        self.assertEqual(cle("/a/1?page=3&x=2&tri=prix"), cle("https://b.test/a/1/?x=2"))
        self.assertNotEqual(cle("/a/1?x=2"), cle("/a/1?x=3"))


class Json(unittest.TestCase):
    """Forme relevée sur le vrai site le 26 décembre 2026, avec des valeurs inventées."""

    def test_sejours(self):
        offres, derniere = lire_offres(json.dumps({"current_page": 1, "last_page": 3, "data": [
            {"id": 41, "titre_offre": "Bois d&#039;en Haut", "soustitre_offre": "Week end", "prix": "157  ", "complet": 1,
             "duree": "8 jours/7nuits", "periode": ["1", "2"], "villes": [{"nom": "Bois-d'en-Haut"}],
             "region": {"nom": "C&ocirc;te d&#039;azur"}, "descriptif": "&lt;p&gt;&lt;strong&gt;Entr&amp;eacute;e &agrave; 13 €&lt;/strong&gt;&lt;/p&gt;"},
            {"id": 42, "titre_offre": "", "prix": "", "complet": 0, "villes": None, "region": None, "periode": None},
            {"id": 43, "titre_offre": "Londres", "prix": "1 140,50 &euro;"}, {"id": 44, "prix": "nous consulter"}, {"id": 45, "prix": 99}]}), PAGE)
        self.assertEqual(derniere, 3)
        self.assertEqual([o.prix for o in offres[2:]], [1140.5, None, 99])
        premiere, vide = offres[:2]
        self.assertEqual((premiere.titre, premiere.prix, premiere.complet), ("Bois d'en Haut", 157, True))
        self.assertEqual(premiere.texte, "Week end · Bois-d'en-Haut, Côte d'azur · 8 jours/7nuits · janvier, février · Entrée à 13 €")
        self.assertEqual(premiere.url, "https://site.test/recherche/offre-selectionne?produit=41")
        self.assertEqual((vide.titre, vide.prix, vide.complet), ("Offre sans titre", None, False))
        self.assertNotEqual(premiere.cle, vide.cle)

    def test_libre_evasion_et_reponses_inattendues(self):
        (o,), derniere = lire_offres('{"last_page": 1, "data": [{"id": 7, "nom_TO": "Voyages Dupré", "reduction_max": "-28%"}]}', PAGE)
        self.assertEqual((o.titre, o.prix, o.texte, derniere), ("Voyages Dupré", None, "remise jusqu'à 28%", 1))
        self.assertEqual(lire_offres('{"data": []}', PAGE), ([], 1))
        for autre in ("[]", "null", '{"message": "erreur"}', "<p>rien</p>", ""):
            self.assertEqual(lire_offres(autre, PAGE), ([], None))

    def test_adresse_demandee(self):
        copiee = "https://site.test/recherche/offre-selectionne?page=1&filtreCible=Adultes%20et%20Famille&filtreOffre[]=Prix%20Mini"
        self.assertEqual(page_n(copiee, 3), "https://site.test/recherche/offre-selectionne?filtreCible=Adultes+et+Famille"
                                            "&filtreOffre%5B%5D=Prix+Mini&page=3&json=true")


class AvecSite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dossier = Path(temp.name)
        self.site = FauxSite(evolue=False)
        self.addCleanup(self.site.fermer)
        self.suivi = Suivi(self.dossier, {"site": {"adresse": self.site.adresse}, "rubriques": RUBRIQUES})

    def session(self, code=CODE) -> Session:
        s = Session(NUMERO, code, self.dossier, site=self.site.adresse)
        self.addCleanup(s.fermer)
        return s

    def robot(self, code=CODE) -> Robot:
        r = Robot(self.suivi, lambda: self.session(code), {"de": "00:00", "a": "23:59"}, pause=0, avertir=False)
        self.addCleanup(r.attendre, 10)
        self.addCleanup(r.arreter)
        return r


class Connexion(AvecSite):
    def url(self, n=0):
        return page_n(self.site.adresse + RUBRIQUES[n]["url"], 1)

    def test_mot_de_passe_de_l_espace_agent(self):
        s = Session("123 4567a", "123456", self.dossier)
        self.addCleanup(s.fermer)
        s.http.get = s.http.post = lambda *_, **__: self.fail("rien ne doit partir vers le site")
        with self.assertRaises(ConnexionRefusee) as e:
            s.connecter()
        self.assertIn("4 chiffres", str(e.exception))
        self.assertEqual(s.numero, "1234567A")
        self.assertFalse((self.dossier / "CONNEXION_REFUSEE").exists())

    def test_session_reprise(self):
        self.assertIn("titre_offre", self.session().lire(self.url()))
        self.assertIn("titre_offre", self.session().lire(self.url(1)))  # nouveau lancement, même session
        self.assertEqual(self.site.connexions, 1)

    def test_session_expiree(self):
        s = self.session()
        s.lire(self.url())
        self.site.sessions.clear()
        self.assertIn("titre_offre", s.lire(self.url(1)))
        self.assertEqual(self.site.connexions, 2)

    def test_refus_une_seule_tentative(self):
        for _ in range(3):
            with self.assertRaises(ConnexionRefusee) as e:
                self.session("faux").lire(self.url())
            self.assertIn("incorrect", str(e.exception))
        self.assertEqual(self.site.connexions, 1)

    def test_motif_du_refus(self):
        avant = "<p>Connexion</p><form><label>Numéro</label></form>"
        for apres, attendu in (
            (avant + '<p class="note">Votre code est expiré.</p>', "Votre code est expiré."),   # bloc inconnu
            (avant + '<div class="alert"> Compte  bloqué </div><p>Autre</p>', "Compte  bloqué"),
            (avant + "<script>var x = 'caché'</script>", ""),
            (avant, ""),
        ):
            self.assertEqual(_motif(avant, apres), attendu)

    def test_identifiants_vides(self):
        with self.assertRaises(ConnexionRefusee):
            self.session("").lire(self.url())
        self.assertEqual(self.site.connexions, 0)

    def test_page_inchangee_et_site_sature(self):
        s = self.session()
        s.lire(self.url())
        self.assertIsNone(s.lire(self.url()))
        self.site.panne = 429
        with self.assertRaises(Ralentir):
            s.lire(self.url())


class Surveillance(AvecSite):
    def test_reference_puis_nouveautes(self):
        robot, s, r = self.robot(), self.session(), self.suivi.rubriques()[0]
        catalogue = self.site.catalogue["Séjours Prix Mini"]
        for o in catalogue:
            o["complet"] = 0
        catalogue[5]["complet"] = 1
        self.assertEqual(robot.passer(s, r), (0, 0, 0))    # première lecture : référence
        self.assertEqual(self.suivi.resume()["total"], 12)  # deux pages
        self.assertEqual(robot.passer(s, r), (0, 0, 0))    # page inchangée
        catalogue.append(self.site.offre(complet=0))       # à la fin, donc en page 2, comme sur le vrai site
        self.assertEqual(robot.passer(s, r), (1, 0, 0))    # même si la page 1 n'a pas bougé
        catalogue[1]["prix"] -= 50
        catalogue[2]["prix"] += 50
        catalogue[3]["descriptif"] = "texte précisé"       # texte seul : pas une alerte
        catalogue[5]["complet"] = 0
        self.assertEqual(robot.passer(s, r), (0, 1, 1))
        resume = self.suivi.resume()
        self.assertEqual([resume[c] for c in ("total", "libres", "nouvelles", "baisses", "places")], [13, 13, 1, 1, 1])

    def test_offre_retiree(self):
        robot, s, r = self.robot(), self.session(), self.suivi.rubriques()[1]
        robot.passer(s, r)
        catalogue = self.site.catalogue["Coups de coeur de votre région"]
        partie = catalogue.pop()
        robot.passer(s, r)
        self.assertEqual(self.suivi.resume()["total"], 4)
        catalogue.append(partie)
        self.assertEqual(robot.passer(s, r)[0], 0)         # revenue : déjà connue
        self.assertEqual(self.suivi.resume()["total"], 5)

    def test_lecture_partielle_ne_retire_rien(self):
        robot, s, r = self.robot(), self.session(), self.suivi.rubriques()[0]
        robot.passer(s, r)
        robot.pages = 1
        self.site.catalogue["Séjours Prix Mini"][0]["prix"] += 5
        robot.passer(s, r)
        self.assertEqual(self.suivi.resume()["total"], 12)
        self.assertIn("1 page lue sur 2", self.suivi.resume()["derniers"][r["nom"]]["note"])

    def test_alertes_utiles(self):
        robot, s, r = self.robot(), self.session(), self.suivi.rubriques()[1]
        robot.passer(s, r)
        catalogue = self.site.catalogue["Coups de coeur de votre région"]
        catalogue += [self.site.offre(complet=0), self.site.offre(complet=1)]
        robot.avertir = True
        with mock.patch("cgos.alertes.envoyer") as envoi:
            self.assertEqual(robot.passer(s, r), (2, 0, 0))
            self.assertEqual(envoi.call_args.args[0], "Coups de cœur : 1 nouvelle")  # la complète est notée sans alerte
            catalogue[-1]["complet"] = 0
            robot.passer(s, r)
            self.assertEqual(envoi.call_args.args[0], "Coups de cœur : 1 place libérée")

    def test_rubrique_ajoutee_plus_tard_ne_deborde_pas(self):
        robot, s = self.robot(), self.session()
        premiere, deuxieme = self.suivi.rubriques()[:2]
        robot.passer(s, premiere)
        self.assertEqual(robot.passer(s, deuxieme), (0, 0, 0))
        self.assertEqual(self.suivi.resume()["nouvelles"], 0)

    def test_rubriques_qui_se_recouvrent_ou_vides(self):
        robot, s = self.robot(), self.session()
        a, b = self.suivi.rubriques()[:2]
        cat = self.site.catalogue
        cat["Coups de coeur de votre région"] = cat["Séjours Prix Mini"]
        robot.passer(s, a)
        robot.passer(s, b)
        cat["Séjours Prix Mini"].append(self.site.offre(complet=0))
        self.assertEqual(robot.passer(s, b)[0], 1)         # b ne contenait que des offres déjà rangées dans a
        vide = self.suivi.rubriques()[2]
        cat["Offres à prix réduit"].clear()
        robot.passer(s, vide)
        cat["Offres à prix réduit"].append(self.site.offre(complet=0))
        self.assertEqual(robot.passer(s, vide)[0], 1)

    def test_base_de_la_version_1_0(self):
        ancienne = self.dossier / "ancienne"
        ancienne.mkdir()
        db = sqlite3.connect(ancienne / "offres.db")
        db.execute("CREATE TABLE offres (cle TEXT PRIMARY KEY, rubrique TEXT NOT NULL, titre TEXT NOT NULL, url TEXT NOT NULL,"
                   " prix REAL, prix_avant REAL, texte TEXT NOT NULL, vue_le REAL NOT NULL, revue_le REAL NOT NULL, change_le REAL,"
                   " reference INTEGER NOT NULL, gardee INTEGER NOT NULL DEFAULT 0, masquee INTEGER NOT NULL DEFAULT 0)")
        db.execute("INSERT INTO offres (cle, rubrique, titre, url, texte, vue_le, revue_le, reference) VALUES ('a','b','c','d','e',1,1,1)")
        db.commit()
        db.close()
        for _ in range(2):
            self.assertEqual(Suivi(ancienne, {}).resume()["total"], 1)

    def test_tout_lire_une_fois(self):
        robot = self.robot()
        robot.demarrer(boucle=False)
        robot.attendre(20)
        self.assertEqual((robot.erreur, robot.actif, robot.bloque), ("", False, False))
        self.assertEqual(self.suivi.resume()["total"], 26)
        self.assertEqual(self.site.connexions, 1)

    def test_arret_sur_refus(self):
        robot = self.robot("faux")
        robot.demarrer()
        robot.attendre(20)
        self.assertTrue(robot.bloque)
        self.assertFalse(robot.actif)
        self.assertEqual(self.site.connexions, 1)

    def test_arret_apres_cinq_echecs(self):
        self.site.panne = 503
        robot = self.robot()
        robot.acceleration = 10_000
        robot.demarrer()
        robot.attendre(30)
        self.assertFalse(robot.actif)
        self.assertIn("5 échecs de suite", robot.erreur)


class Reglages(AvecSite):
    def test_refus(self):
        bonne = {"nom": "A", "url": "/recherche/x?a=1", "minutes": 5}
        for mauvais in ([{**bonne, "nom": " "}], [bonne, bonne], [{**bonne, "url": "https://ailleurs.test/x"}],
                        [{**bonne, "url": "javascript:alert(1)"}], [{**bonne, "url": "/"}], [{**bonne, "minutes": 1}],
                        [{**bonne, "minutes": "abc"}], "texte"):
            with self.subTest(mauvais), self.assertRaises(ValueError):
                self.suivi.enregistrer(mauvais)
        self.assertEqual(self.suivi.enregistrer([bonne])[0]["url"], self.site.adresse + "/recherche/x?a=1")

    def test_fichiers_fournis(self):
        self.assertEqual(lire_config(RACINE / "config.example.toml")["rythme"]["de"], "07:00")
        import os
        fichier = self.dossier / ".env"
        fichier.write_text('\ufeffCGOS_ESSAI_A="deux mots"\n# commentaire\nCGOS_ESSAI_B=a=b\n', encoding="utf-8")
        charger_env(fichier)
        self.assertEqual((os.environ.pop("CGOS_ESSAI_A"), os.environ.pop("CGOS_ESSAI_B")), ("deux mots", "a=b"))


class Page(AvecSite):
    def setUp(self):
        super().setUp()
        self.tableau, self.robot_page = construire({}, self.dossier, demo=self.site)
        self.serveur = self.tableau.ouvrir("127.0.0.1", 0)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.addCleanup(self.serveur.server_close)
        self.addCleanup(self.serveur.shutdown)
        self.addCleanup(self.robot_page.attendre, 10)
        self.addCleanup(self.robot_page.arreter)

    def appel(self, methode, chemin, corps=None, **entetes):
        c = http.client.HTTPConnection("127.0.0.1", self.serveur.server_address[1], timeout=10)
        c.request(methode, chemin, json.dumps(corps) if corps is not None else None, entetes)
        r = c.getresponse()
        contenu = r.read()
        c.close()
        return r.status, contenu

    def agir(self, chemin, corps=None):
        code, contenu = self.appel("POST", chemin, corps or {}, **{"X-Tableau": self.tableau.jeton})
        return code, json.loads(contenu)

    def test_parcours(self):
        self.assertEqual(self.appel("POST", "/api/passage", {})[0], 403)
        self.assertEqual(self.appel("GET", "/api/etat", Host="site-inconnu.test")[0], 421)
        for fichier in ("", "app.js", "app.css", "base.js", "icone.svg"):
            self.assertEqual(self.appel("GET", "/" + fichier)[0], 200)
        self.assertEqual(self.appel("GET", "/../.env.example")[0], 404)

        self.assertEqual(self.agir("/api/passage")[0], 200)
        self.robot_page.attendre(20)
        etat = json.loads(self.appel("GET", "/api/etat")[1])
        self.assertEqual((etat["total"], etat["erreur"]), (26, ""))
        self.assertNotIn(CODE, json.dumps({k: v for k, v in etat.items() if k != "journal"}))

        offres = json.loads(self.appel("GET", "/api/offres?tri=prix")[1])["offres"]
        self.assertEqual([o["prix"] for o in offres], sorted(o["prix"] for o in offres))
        choisie = offres[0]["cle"]
        self.assertEqual(self.agir("/api/marquer", {"cle": choisie, "champ": "gardee", "valeur": True})[0], 200)
        self.assertEqual(json.loads(self.appel("GET", "/api/offres?gardees=1")[1])["total"], 1)
        libres = json.loads(self.appel("GET", "/api/offres?libres=1")[1])
        self.assertEqual((libres["total"], {o["complet"] for o in libres["offres"]}), (etat["libres"], {0}))
        self.assertEqual(self.agir("/api/marquer", {"cle": choisie, "champ": "prix", "valeur": 1})[0], 400)
        self.assertEqual(self.agir("/api/rubriques", {"rubriques": [{"nom": "x", "url": "https://ailleurs.test/a"}]})[0], 400)
        self.assertEqual(self.agir("/api/rubriques", {"rubriques": []})[0], 200)
        self.assertEqual(self.agir("/api/passage")[0], 400)


if __name__ == "__main__":
    unittest.main()
