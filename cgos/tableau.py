"""Tableau de bord local : surveille les rubriques et montre les offres.

    python -m cgos.tableau            # site réel, identifiants dans .env
    python -m cgos.tableau --demo     # faux site, sans compte ni Internet
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tomllib
from collections import deque
from pathlib import Path

from . import alertes
from .demo import CODE, NUMERO, RUBRIQUES, FauxSite
from .relais import Relais
from .robot import Robot
from .serveur import Erreur, Tableau
from .site import SITE, Session
from .suivi import Suivi

RACINE = Path(__file__).resolve().parent.parent
log = logging.getLogger("cgos")


def charger_env(chemin: Path) -> None:
    """Lit un fichier .env simple. Une variable déjà définie garde sa valeur."""
    if not chemin.is_file():
        return
    for ligne in chemin.read_text(encoding="utf-8-sig").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            nom, _, valeur = ligne.partition("=")
            os.environ.setdefault(nom.strip(), valeur.strip().strip("\"'"))


def lire_config(chemin: Path) -> dict:
    try:
        return tomllib.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"Configuration absente : {chemin}\nCopiez config.example.toml en config.toml, ou lancez lancer.py.")
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"{chemin.name} est mal écrit : {e}")


class Journal(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lignes: deque[str] = deque(maxlen=200)
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.lignes.append(self.format(record))


def construire(cfg: dict, dossier: Path, *, demo: FauxSite | None = None) -> tuple[Tableau, Robot]:
    journal = Journal()
    logging.getLogger().addHandler(journal)
    if demo:
        cfg = {**cfg, "site": {"adresse": demo.adresse}, "rubriques": RUBRIQUES}
    suivi = Suivi(dossier, cfg)

    def identifiants() -> tuple[str, str]:
        return (NUMERO, CODE) if demo else (
            (os.getenv("CGOS_NUMERO_USAGER") or "").strip(), (os.getenv("CGOS_CODE_PIN") or "").strip())

    robot = Robot(suivi, lambda: Session(*identifiants(), dossier, site=suivi.site), cfg.get("rythme"),
                  pause=0.2 if demo else 2.0, avertir=not demo)
    if demo:
        robot.acceleration = 40.0  # une minute de démonstration vaut quarante minutes

    def pour_le_relais() -> tuple[dict, list[dict]]:
        # Ni journal ni identifiants : seulement ce que la page distante affiche.
        # Les offres complètes ou closes restent ici, surveillées.
        etat = {c: getattr(robot, c) for c in ("actif", "en_cours", "erreur", "bloque", "dernier", "prochain")}
        liste = suivi.offres(tri="recent", rubrique="", texte="", gardees=False, libres=True, limite=300)["offres"]
        sans = ("revue_le", "masquee", "gardee")  # changent à chaque lecture ou ne concernent que cette page
        return ({**etat, "rubriques": suivi.rubriques(), **suivi.resume()},
                [{c: v for c, v in o.items() if c not in sans} for o in liste])

    alertes.relais = None
    if not demo and (adresse := (os.getenv("RELAIS_URL") or "").strip()):
        try:
            alertes.relais = Relais(adresse, (os.getenv("RELAIS_SECRET") or "").strip(), dossier, pour_le_relais)
        except ValueError as e:
            sys.exit(f".env : {e}")
        robot.apres = alertes.relais.reveiller

    def etat(_: dict) -> dict:
        return {
            "demo": bool(demo), "actif": robot.actif, "en_cours": robot.en_cours, "erreur": robot.erreur,
            "bloque": robot.bloque, "dernier": robot.dernier, "prochain": robot.prochain,
            "identifiants": all(identifiants()), "rubriques": suivi.rubriques(), "site": SITE,
            "canaux": {k: False for k in alertes.configures()} if demo else alertes.configures(),
            "journal": list(journal.lignes)[-60:], **suivi.resume(),
        }

    def offres(a: dict) -> dict:
        try:
            limite = max(1, min(300, int(a.get("limite") or 60)))
        except ValueError:
            raise Erreur("Filtre illisible.") from None
        return suivi.offres(tri=a.get("tri", "recent"), rubrique=a.get("rubrique", ""), texte=a.get("texte", ""),
                            gardees=a.get("gardees") == "1", libres=a.get("libres") == "1", limite=limite)

    def verifier() -> None:
        if not suivi.rubriques():
            raise Erreur("Ajoutez d'abord une rubrique à surveiller.")
        if not all(identifiants()):
            raise Erreur("Remplissez CGOS_NUMERO_USAGER et CGOS_CODE_PIN dans .env, puis relancez.")
        if robot.bloque:
            raise Erreur("Le site a refusé la connexion. Corrigez .env, relancez, puis cliquez sur « Réessayer ».")

    def demarrer(_: dict) -> dict:
        verifier()
        robot.demarrer()
        return {"message": "Surveillance lancée."}

    def passage(_: dict) -> dict:
        verifier()
        robot.demarrer(boucle=False)
        return {"message": "Lecture lancée."}

    def arreter(_: dict) -> dict:
        robot.arreter()
        return {"message": "Surveillance arrêtée."}

    def reessayer(_: dict) -> dict:
        (dossier / "CONNEXION_REFUSEE").unlink(missing_ok=True)
        robot.bloque, robot.erreur = False, ""
        return {"message": "Une nouvelle tentative de connexion est autorisée."}

    def rubriques(a: dict) -> dict:
        try:
            return {"rubriques": suivi.enregistrer(a.get("rubriques")), "message": "Rubriques enregistrées."}
        except (ValueError, AttributeError) as e:
            raise Erreur(str(e)) from None

    def marquer(a: dict) -> dict:
        try:
            trouve = suivi.marquer(str(a.get("cle")), str(a.get("champ")), bool(a.get("valeur")))
        except ValueError as e:
            raise Erreur(str(e)) from None
        if not trouve:
            raise Erreur("Cette offre n'existe plus.", 404)
        return {}

    def tester(_: dict) -> dict:
        if demo:
            raise Erreur("Pas d'alerte en mode démonstration.")
        resultats = alertes.envoyer("Test de cgos-watch", [("Résidence fictive", "Si vous lisez ceci, le canal fonctionne.", "")])
        if not resultats:
            raise Erreur("Aucun canal configuré : remplissez .env, puis relancez.")
        return {"resultats": resultats}

    tableau = Tableau(RACINE / "web", lire={"/api/etat": etat, "/api/offres": offres}, agir={
        "/api/demarrer": demarrer, "/api/passage": passage, "/api/arreter": arreter, "/api/reessayer": reessayer,
        "/api/rubriques": rubriques, "/api/marquer": marquer, "/api/tester": tester})
    return tableau, robot


def main() -> None:
    p = argparse.ArgumentParser(description="Surveillance des offres vacances du C.G.O.S")
    p.add_argument("--demo", action="store_true", help="faux site, sans compte ni Internet")
    p.add_argument("--auto", action="store_true", help="lance la surveillance dès l'ouverture")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--hote", default="127.0.0.1", help="adresse d'écoute (cette machine seule par défaut)")
    p.add_argument("--sans-navigateur", action="store_true", help="n'ouvre pas le navigateur")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    site, dossier = None, RACINE / "data"
    if a.demo:
        site, dossier, cfg = FauxSite(), dossier / "demo", {"rythme": {"de": "00:00", "a": "23:59"}}
        dossier.mkdir(parents=True, exist_ok=True)
        for reste in dossier.glob("*"):  # la démonstration repart de zéro
            reste.unlink()
    else:
        charger_env(RACINE / ".env")
        cfg = lire_config(RACINE / "config.toml")

    tableau, robot = construire(cfg, dossier, demo=site)
    robot.persister = a.auto
    if a.demo or a.auto:
        robot.demarrer()
    if alertes.relais:
        alertes.relais.demarrer()
    try:
        tableau.servir(a.hote, a.port, navigateur=not a.sans_navigateur)
    finally:
        robot.arreter()
        robot.attendre(10)
        if site:
            site.fermer()


if __name__ == "__main__":
    main()
