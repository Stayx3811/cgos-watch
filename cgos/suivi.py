"""Mémoire du programme : offres vues, changements de prix, réglages."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .site import SITE, Offre

_SCHEMA = """
CREATE TABLE IF NOT EXISTS offres (
    cle TEXT PRIMARY KEY, rubrique TEXT NOT NULL, titre TEXT NOT NULL, url TEXT NOT NULL,
    prix REAL, prix_avant REAL, texte TEXT NOT NULL, vue_le REAL NOT NULL, revue_le REAL NOT NULL,
    change_le REAL, reference INTEGER NOT NULL, gardee INTEGER NOT NULL DEFAULT 0, masquee INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS i_offres_vue ON offres(vue_le);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY, le REAL NOT NULL, rubrique TEXT NOT NULL, offres INTEGER, nouvelles INTEGER, note TEXT NOT NULL
);
"""
TRIS = {"recent": "MAX(vue_le, COALESCE(change_le, 0)) DESC", "prix": "prix IS NULL, prix ASC", "titre": "titre COLLATE NOCASE"}


class Suivi:
    def __init__(self, dossier: Path, cfg: dict):
        dossier.mkdir(parents=True, exist_ok=True)
        self.cfg, self.chemin, self.fichier = cfg, dossier / "offres.db", dossier / "rubriques.json"
        self.site = (cfg.get("site") or {}).get("adresse") or SITE
        with self._base() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)

    def _base(self) -> "_Base":
        return _Base(self.chemin)

    # --- Rubriques --------------------------------------------------------

    def rubriques(self) -> list[dict]:
        """Celles choisies dans la page, sinon celles de config.toml."""
        try:
            return json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._propres(self.cfg.get("rubriques") or [])

    def enregistrer(self, brut) -> list[dict]:
        propres = self._propres(brut)
        provisoire = self.fichier.with_suffix(".tmp")
        provisoire.write_text(json.dumps(propres, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(provisoire, self.fichier)
        return propres

    def _propres(self, brut) -> list[dict]:
        if not isinstance(brut, list) or len(brut) > 20:
            raise ValueError("20 rubriques au maximum.")
        propres, noms = [], set()
        for r in brut:
            nom = " ".join(str(r.get("nom", "")).split())[:60]
            url = urljoin(self.site + "/", str(r.get("url", "")).strip())
            if not nom:
                raise ValueError("Donnez un nom à la rubrique.")
            if nom.lower() in noms:
                raise ValueError(f"« {nom} » existe déjà.")
            if urlparse(url).netloc != urlparse(self.site).netloc or urlparse(url).scheme not in ("http", "https"):
                raise ValueError(f"L'adresse doit commencer par {self.site}/")
            if not urlparse(url).path.strip("/"):
                raise ValueError("Copiez l'adresse complète de la page de résultats, filtres compris.")
            try:
                minutes = int(r.get("minutes") or 10)
            except (TypeError, ValueError):
                raise ValueError("L'intervalle est un nombre de minutes.") from None
            if not 5 <= minutes <= 1440:
                raise ValueError("L'intervalle va de 5 minutes à 24 heures.")
            noms.add(nom.lower())
            propres.append({"nom": nom, "url": url, "minutes": minutes})
        return propres

    # --- Offres -----------------------------------------------------------

    def connait(self, rubrique: str) -> bool:
        """Faux tant qu'aucune offre de cette rubrique n'a été enregistrée."""
        with self._base() as db:
            return db.execute("SELECT 1 FROM offres WHERE rubrique=? LIMIT 1", (rubrique,)).fetchone() is not None

    def comparer(self, rubrique: str, offres: list[Offre], *, reference: bool) -> tuple[list[Offre], list[tuple[Offre, float]]]:
        """Enregistre les offres vues. Renvoie (nouvelles, [(offre, ancien prix)]).

        Seuls le prix et le nom comptent : un texte d'ambiance modifié n'est
        pas un changement.
        """
        maintenant = time.time()
        nouvelles, changees = [], []
        with self._base() as db:
            for o in offres:
                avant = db.execute("SELECT prix FROM offres WHERE cle=?", (o.cle,)).fetchone()
                if avant is None:
                    db.execute("INSERT INTO offres (cle, rubrique, titre, url, prix, texte, vue_le, revue_le, reference)"
                               " VALUES (?,?,?,?,?,?,?,?,?)",
                               (o.cle, rubrique, o.titre, o.url, o.prix, o.texte, maintenant, maintenant, int(reference)))
                    nouvelles.append(o)
                    continue
                db.execute("UPDATE offres SET titre=?, url=?, texte=?, revue_le=? WHERE cle=?",
                           (o.titre, o.url, o.texte, maintenant, o.cle))
                if o.prix is not None and o.prix != avant["prix"]:
                    db.execute("UPDATE offres SET prix=?, prix_avant=?, change_le=? WHERE cle=?",
                               (o.prix, avant["prix"], maintenant, o.cle))
                    if avant["prix"] is not None:
                        changees.append((o, avant["prix"]))
        return nouvelles, changees

    def noter(self, rubrique: str, offres: int | None, nouvelles: int, note: str) -> None:
        with self._base() as db:
            db.execute("INSERT INTO passages (le, rubrique, offres, nouvelles, note) VALUES (?,?,?,?,?)",
                       (time.time(), rubrique, offres, nouvelles, note))
            db.execute("DELETE FROM passages WHERE le<?", (time.time() - 30 * 86400,))

    def offres(self, *, tri: str, rubrique: str, texte: str, gardees: bool, limite: int) -> dict:
        ou, valeurs = ["masquee=0"], []
        if rubrique:
            ou.append("rubrique=?")
            valeurs.append(rubrique)
        if gardees:
            ou.append("gardee=1")
        for mot in texte.split()[:6]:
            ou.append("(titre LIKE ? ESCAPE '\\' OR texte LIKE ? ESCAPE '\\')")
            valeurs += ["%" + mot.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"] * 2
        clause = " AND ".join(ou)
        with self._base() as db:
            total = db.execute(f"SELECT COUNT(*) FROM offres WHERE {clause}", valeurs).fetchone()[0]
            lignes = db.execute(f"SELECT * FROM offres WHERE {clause} ORDER BY {TRIS.get(tri, TRIS['recent'])} LIMIT ?",
                                [*valeurs, limite]).fetchall()
        return {"total": total, "offres": [dict(l) for l in lignes]}

    def marquer(self, cle: str, champ: str, valeur: bool) -> bool:
        if champ not in ("gardee", "masquee"):
            raise ValueError("Action inconnue.")
        with self._base() as db:
            return db.execute(f"UPDATE offres SET {champ}=? WHERE cle=?", (int(valeur), cle)).rowcount == 1

    def resume(self) -> dict:
        jour = time.time() - 86400
        with self._base() as db:
            total, nouvelles, baisses, gardees = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(vue_le>=? AND reference=0),0),"
                " COALESCE(SUM(change_le>=? AND prix<prix_avant),0), COALESCE(SUM(gardee),0) FROM offres WHERE masquee=0",
                (jour, jour)).fetchone()
            derniers = {l["rubrique"]: dict(l) for l in db.execute(
                "SELECT rubrique, le, offres, nouvelles, note FROM passages WHERE id IN (SELECT MAX(id) FROM passages GROUP BY rubrique)")}
        return {"total": total, "nouvelles": nouvelles, "baisses": baisses, "gardees": gardees, "derniers": derniers}


class _Base:
    """Connexion courte, toujours refermée : indispensable sous Windows."""

    def __init__(self, chemin: Path):
        self.db = sqlite3.connect(chemin, timeout=15)
        self.db.row_factory = sqlite3.Row

    def __enter__(self) -> sqlite3.Connection:
        return self.db

    def __exit__(self, genre, *_) -> None:
        try:
            self.db.commit() if genre is None else self.db.rollback()
        finally:
            self.db.close()
