"""La surveillance : quand lire quelle rubrique, et quand s'arrêter."""
from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, time as heure

import requests

from . import alertes
from .site import ConnexionRefusee, Ralentir, Session, lire_offres, page_n
from .suivi import Suivi

log = logging.getLogger("cgos")
ERREURS_MAX = 5


def _heure(texte: str, defaut: heure) -> heure:
    try:
        return heure.fromisoformat(str(texte))
    except ValueError:
        return defaut


class Robot:
    def __init__(self, suivi: Suivi, ouvrir, rythme: dict | None = None, *, pause: float = 2.0, avertir: bool = True):
        """ouvrir : fonction qui crée la session au site, dans le fil du robot."""
        r = rythme or {}
        self.suivi, self.ouvrir, self.pause, self.avertir = suivi, ouvrir, pause, avertir
        self.debut, self.fin = _heure(r.get("de", "07:00"), heure(7)), _heure(r.get("a", "23:00"), heure(23))
        self.nuit = max(5, int(r.get("nuit_minutes", 30))) * 60
        self.pages = max(1, min(20, int(r.get("pages", 10))))
        self.acceleration = 1.0
        self.persister = False   # sur un serveur : une panne du site n'arrête pas la surveillance
        self.apres = lambda: None  # appelée après chaque lecture et à l'arrêt
        self.actif = self.en_cours = self.bloque = False
        self.erreur = ""
        self.dernier: float | None = None
        self.prochain: float | None = None
        self._echeances: dict[str, float] = {}
        self._dernieres: dict[str, int] = {}  # nombre de pages connu par rubrique
        self._reveil, self._verrou = threading.Event(), threading.Lock()
        self._fil: threading.Thread | None = None

    # --- Commandes --------------------------------------------------------

    def demarrer(self, *, boucle: bool = True) -> None:
        with self._verrou:
            if boucle:
                self.actif = True
            self._echeances.clear()
            if self._fil and self._fil.is_alive():
                self._reveil.set()
                return
            self.erreur, self.bloque = "", False
            self._fil = threading.Thread(target=self._tourner, name="robot", daemon=True)
            self._fil.start()

    def arreter(self) -> None:
        self.actif, self.prochain = False, None
        self._reveil.set()

    def attendre(self, delai: float) -> None:
        if self._fil:
            self._fil.join(delai)

    # --- Boucle -----------------------------------------------------------

    def de_jour(self) -> bool:
        t = datetime.now().time()
        return self.debut <= t <= self.fin if self.debut <= self.fin else t >= self.debut or t <= self.fin

    def _tourner(self) -> None:
        session = self.ouvrir()
        echecs = 0
        try:
            while True:
                rubriques = self.suivi.rubriques()
                dues = [r for r in rubriques if time.time() >= self._echeances.get(r["nom"], 0)]
                self.en_cours = bool(dues)
                for i, r in enumerate(dues):
                    if i:
                        self._reveil.wait(random.uniform(1, 2) * self.pause)
                    attente = r["minutes"] * 60 if self.de_jour() else max(r["minutes"] * 60, self.nuit)
                    # Un rythme trop régulier surcharge le site aux heures pile.
                    self._echeances[r["nom"]] = time.time() + attente * random.uniform(0.7, 1.3) / self.acceleration
                    try:
                        self.passer(session, r)
                        echecs, self.erreur = 0, ""
                    except ConnexionRefusee as e:
                        self._stopper(str(e))
                        self.bloque = True
                        return
                    except Exception as e:  # noqa: BLE001
                        if not isinstance(e, (Ralentir, requests.RequestException)):
                            if not self.persister:
                                raise
                            log.exception("lecture interrompue")
                        echecs += 1
                        self.erreur = (f"Le site demande de ralentir ({e})." if isinstance(e, Ralentir)
                                       else f"Site injoignable ({type(e).__name__})." if isinstance(e, requests.RequestException)
                                       else f"Erreur inattendue : {type(e).__name__}.")
                        log.warning("%s : %s", r["nom"], self.erreur)
                        self.suivi.noter(r["nom"], None, 0, self.erreur)
                        if echecs == ERREURS_MAX and self.persister and self.avertir:
                            alertes.envoyer("Lecture impossible", [("cgos-watch", f"{echecs} échecs de suite. {self.erreur} "
                                                                    "Le programme réessaie toutes les heures.", "")])
                        if echecs >= ERREURS_MAX and not self.persister:
                            self._stopper(f"{echecs} échecs de suite : surveillance arrêtée pour ne pas insister. {self.erreur}")
                            return
                        recul = time.time() + min(60 * 2 ** min(echecs, 6), 3600) / self.acceleration
                        for autre in rubriques:
                            self._echeances[autre["nom"]] = max(recul, self._echeances.get(autre["nom"], 0))
                        break
                self.en_cours, self.dernier = False, time.time() if dues else self.dernier
                if dues:
                    self.apres()
                if not self.actif:
                    return
                self.prochain = min((self._echeances[r["nom"]] for r in rubriques if r["nom"] in self._echeances), default=None)
                self._reveil.wait(max(0.5, min(30, (self.prochain or time.time() + 30) - time.time())))
                self._reveil.clear()
                if not self.actif:
                    return
        except Exception as e:  # noqa: BLE001 - montrer la panne dans la page plutôt que disparaître
            log.exception("surveillance interrompue")
            self._stopper(f"Erreur inattendue : {type(e).__name__}.")
        finally:
            self.en_cours, self.prochain = False, None
            session.fermer()
            self.apres()

    def _stopper(self, raison: str) -> None:
        self.actif, self.erreur = False, raison
        log.error(raison)
        if self.avertir:
            alertes.envoyer("Surveillance arrêtée", [("cgos-watch", raison, "")])

    def passer(self, session: Session, rubrique: dict) -> tuple[int, int, int]:
        """Lit une rubrique. Renvoie (nouvelles, baisses, places libérées)."""
        nom = rubrique["nom"]
        # Tout est nouveau la première fois : ces offres servent de référence,
        # sans alerte. C'est vrai pour chaque rubrique ajoutée ensuite.
        reference = not self.suivi.connait(nom)
        trouvees: dict = {}
        liste, inchangees, derniere = False, 0, None
        # Le site range les offres de la plus ancienne à la plus récente : les
        # nouveautés sont à la fin, il faut donc aller jusqu'à la dernière page.
        for n in range(1, self.pages + 1):
            if n > 1:
                time.sleep(random.uniform(0.75, 1.75) * self.pause)
            url = page_n(rubrique["url"], n)
            texte = session.lire(url)
            if texte is None:
                inchangees += 1
                derniere = self._dernieres.get(nom, 1)
            else:
                offres, total = lire_offres(texte, url)
                fraiches = {o.cle: o for o in offres if o.cle not in trouvees}
                trouvees.update(fraiches)
                liste = liste or total is not None
                # Sans numéro de dernière page, on avance tant qu'il y a du nouveau.
                derniere = total or (n + 1 if fraiches else n)
                self._dernieres[nom] = total or n
            if n >= derniere:
                break

        if not trouvees and (inchangees or not liste):
            note = "page inchangée" if inchangees else "aucune offre reconnue"
            self.suivi.noter(nom, None, 0, note)
            log.log(logging.INFO if inchangees else logging.WARNING, "%s : %s", nom, note)
            return 0, 0, 0
        entiere = liste and not inchangees and derniere <= self.pages
        nouvelles, changees, liberees = self.suivi.comparer(nom, list(trouvees.values()), reference=reference, entiere=entiere)
        manque = f"{self.pages} page{'s lues' if self.pages > 1 else ' lue'} sur {derniere}" if liste and derniere > self.pages else ""
        if reference:
            self.suivi.noter(nom, len(trouvees), 0, ", ".join(filter(None, ["première lecture", manque])))
            log.info("%s : %s offres enregistrées comme référence", nom, len(trouvees))
            return 0, 0, 0
        baisses = [(o, avant) for o, avant in changees if o.prix < avant]
        bilan = [f"{len(l)} {plusieurs if len(l) > 1 else une}" for l, une, plusieurs in (
            (baisses, "baisse", "baisses"), (liberees, "place libérée", "places libérées")) if l]
        self.suivi.noter(nom, len(trouvees), len(nouvelles), ", ".join(filter(None, [*bilan, manque])))
        log.info("%s : %s offres, %s nouvelle(s), %s baisse(s), %s place(s) libérée(s)",
                 nom, len(trouvees), len(nouvelles), len(baisses), len(liberees))
        if self.avertir:
            # Rien à réserver sur une offre complète : on attend qu'une place se libère.
            alertes.offres(nom, [o for o in nouvelles if not o.complet], [(o, p) for o, p in baisses if not o.complet], liberees)
        return len(nouvelles), len(baisses), len(liberees)
