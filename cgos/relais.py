"""Relais vers votre propre site : il reçoit les offres et les alertes.

Utile quand le programme tourne sur un serveur et que vous voulez lire les
offres ailleurs. C'est toujours lui qui appelle le site : aucun port à ouvrir.
Chaque envoi est signé (HMAC-SHA256 de « horodatage.corps ») et une alerte
reste en attente sur le disque tant que le site ne l'a pas confirmée.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import requests

log = logging.getLogger("cgos")
RYTHME = 60           # secondes entre deux signes de vie
ALERTES_MAX = 200     # au-delà, les plus anciennes sont abandonnées


class Relais:
    def __init__(self, adresse: str, secret: str, dossier: Path, lire: Callable[[], tuple[dict, list[dict]]]):
        """lire : fonction qui renvoie (état, offres)."""
        u = urlparse(adresse)
        if u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("RELAIS_URL doit commencer par https://")
        if len(secret) < 32:
            raise ValueError("RELAIS_SECRET doit faire au moins 32 caractères.")
        self.adresse, self.secret, self.lire, self.fichier = adresse, secret.encode(), lire, dossier / "relais.json"
        self.erreur = ""
        self._connues = ""  # empreinte des offres que le site possède déjà
        self._verrou, self._reveil, self._fin = threading.Lock(), threading.Event(), False
        try:
            self._attente = json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._attente = []

    def _garder(self, alertes: list[dict]) -> None:
        self._attente = alertes[-ALERTES_MAX:]
        provisoire = self.fichier.with_suffix(".tmp")
        provisoire.write_text(json.dumps(self._attente, ensure_ascii=False), encoding="utf-8")
        os.replace(provisoire, self.fichier)

    def alerter(self, titre: str, lignes: list[tuple]) -> None:
        with self._verrou:
            self._garder([*self._attente, {"id": uuid.uuid4().hex, "le": time.time(), "titre": titre, "lignes": lignes}])
        self.reveiller()

    def reveiller(self) -> None:
        self._reveil.set()

    def demarrer(self) -> None:
        threading.Thread(target=self._tourner, name="relais", daemon=True).start()

    def arreter(self) -> None:
        self._fin = True
        self.reveiller()

    def _tourner(self) -> None:
        while not self._fin:
            try:
                self.pousser()
            except Exception:  # noqa: BLE001 - un envoi raté ne doit pas arrêter les suivants
                log.exception("relais : envoi impossible")
            self._reveil.wait(RYTHME)
            self._reveil.clear()

    def pousser(self) -> bool:
        """Un envoi. Les offres ne partent que si elles ont changé."""
        etat, offres = self.lire()
        with self._verrou:
            alertes = list(self._attente)
        empreinte = hashlib.sha256(json.dumps(offres, sort_keys=True).encode()).hexdigest()
        envoi = {"etat": etat, "alertes": alertes}
        if empreinte != self._connues:
            envoi["offres"] = offres
        corps = json.dumps(envoi, ensure_ascii=False).encode()
        instant = str(int(time.time()))
        signature = hmac.new(self.secret, instant.encode() + b"." + corps, hashlib.sha256).hexdigest()
        try:
            r = requests.post(self.adresse, data=corps, timeout=30, allow_redirects=False, headers={
                "Content-Type": "application/json", "X-Relais-Horodatage": instant, "X-Relais-Signature": signature})
            recu = r.json() if r.status_code == 200 else {}
        except (requests.RequestException, ValueError) as e:
            return self._rater(type(e).__name__)
        if not isinstance(recu, dict) or not recu.get("ok"):
            return self._rater(f"HTTP {r.status_code}")
        self._connues = empreinte if recu.get("offres") else ""  # le site dit s'il a bien les offres
        confirmees = set(recu.get("recues") or [])
        if confirmees:
            with self._verrou:
                self._garder([a for a in self._attente if a["id"] not in confirmees])
        if self.erreur:
            log.info("relais : le site répond de nouveau")
        self.erreur = ""
        return True

    def _rater(self, raison: str) -> bool:
        if raison != self.erreur:  # une ligne par panne, pas une par minute
            log.warning("relais : le site n'a pas pris l'envoi (%s), nouvel essai chaque minute", raison)
        self.erreur = raison
        return False
