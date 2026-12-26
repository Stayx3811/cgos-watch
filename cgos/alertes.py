"""Alertes sur Discord, sur le téléphone (ntfy), par mail et vers votre site."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

import requests

from .site import CLOSE, Offre

log = logging.getLogger("cgos")
relais = None  # rempli par tableau.py si RELAIS_URL est réglé (voir relais.py)
RAPPEL = "La réservation se fait directement auprès de l'opérateur de tourisme."


def _var(nom: str) -> str:
    return (os.getenv(nom) or "").strip()


def euros(v: float | None) -> str:
    if v is None:
        return "prix non indiqué"
    return f"{v:,.2f} €".replace(",", " ").replace(".", ",").replace(",00 €", " €")


def configures() -> dict[str, bool]:
    return {"discord": bool(_var("DISCORD_WEBHOOK_URL")), "ntfy": bool(_var("NTFY_URL")),
            "mail": bool(_var("SMTP_HOST") and _var("MAIL_TO")), **({"site": True} if relais else {})}


def envoyer(titre: str, lignes: list[tuple]) -> dict[str, bool]:
    """lignes : (nom, détail, lien) et, pour une offre, sa fiche. Renvoie {canal: envoyé}."""
    texte = "\n\n".join("\n".join(p for p in l[:3] if p) for l in lignes) + f"\n\n{RAPPEL}"
    canaux = {"discord": lambda: _discord(titre, lignes), "ntfy": lambda: _ntfy(titre, texte), "mail": lambda: _mail(titre, texte),
              "site": lambda: relais.alerter(titre, lignes)}
    resultats = {}
    for nom, actif in configures().items():
        if not actif:
            continue
        try:
            canaux[nom]()
            resultats[nom] = True
        except (requests.RequestException, smtplib.SMTPException, OSError, ValueError) as e:
            # L'adresse d'un webhook est un secret : le message d'erreur la
            # contient, on n'écrit donc que sa nature.
            log.error("alerte %s non envoyée (%s)", nom, type(e).__name__)
            resultats[nom] = False
    return resultats


def offres(rubrique: str, nouvelles: list[Offre], baisses: list[tuple[Offre, float]], liberees: list[Offre]) -> dict[str, bool]:
    lignes = [(o.titre, f"{'Inscriptions rouvertes' if o.etait == CLOSE else 'Place libérée'}, {euros(o.prix)}", o.url, o.fiche) for o in liberees]
    lignes += [(o.titre, f"Nouvelle offre, {euros(o.prix)}", o.url, o.fiche) for o in nouvelles]
    lignes += [(o.titre, f"Baisse : {euros(avant)} puis {euros(o.prix)}", o.url, o.fiche) for o, avant in baisses]
    if not lignes:
        return {}
    bilan = [f"{len(l)} {plusieurs if len(l) > 1 else une}" for l, une, plusieurs in (
        (liberees, "place libérée", "places libérées"), (nouvelles, "nouvelle", "nouvelles"), (baisses, "baisse", "baisses")) if l]
    return envoyer(f"{rubrique} : {', '.join(bilan)}", lignes)


def _discord(titre: str, lignes: list[tuple]) -> None:
    encarts = [{"title": n[:250], "url": u or None, "description": d[:300], "color": 0xE6F24A,
                **({"image": {"url": fiche[0]["photo"]}} if fiche and fiche[0].get("photo") else {})} for n, d, u, *fiche in lignes[:10]]
    if len(lignes) > 10:
        titre += f" (10 premières sur {len(lignes)})"
    requests.post(_var("DISCORD_WEBHOOK_URL"), json={"content": titre[:1900], "embeds": encarts}, timeout=15).raise_for_status()


def _ntfy(titre: str, texte: str) -> None:
    # Un en-tête HTTP accepte mal les accents : le titre part dans le corps.
    requests.post(_var("NTFY_URL"), data=f"{titre}\n\n{texte}".encode()[:4000],
                  headers={"Priority": "high"}, timeout=15).raise_for_status()


def _mail(titre: str, texte: str) -> None:
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = titre, _var("SMTP_USER") or _var("MAIL_TO"), _var("MAIL_TO")
    m.set_content(texte)
    with smtplib.SMTP(_var("SMTP_HOST"), int(_var("SMTP_PORT") or 587), timeout=20) as s:
        s.starttls()
        if _var("SMTP_USER"):
            s.login(_var("SMTP_USER"), _var("SMTP_PASSWORD"))
        s.send_message(m)
