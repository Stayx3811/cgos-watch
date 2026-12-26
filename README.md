# cgos-watch

[![Tests](https://github.com/Stayx3811/cgos-watch/actions/workflows/tests.yml/badge.svg)](https://github.com/Stayx3811/cgos-watch/actions/workflows/tests.yml)

Surveille les offres vacances du C.G.O.S et prévient quand une offre apparaît, quand un prix baisse ou quand une place se libère dans un séjour complet. Les séjours à prix réduit ont peu de places et partent vite : le programme relit les pages à votre place et envoie une alerte sur Discord, sur le téléphone ou par mail.

Fonctionne sous Linux, macOS et Windows. Projet personnel, sans lien avec le C.G.O.S.

![Tableau de bord : chiffres clés, liste des offres et rubriques surveillées](docs/tableau.webp)

## Lancer

Il faut [Python 3.11](https://www.python.org/downloads/) ou plus récent.

```sh
git clone https://github.com/Stayx3811/cgos-watch.git
cd cgos-watch
```

| Système | Démonstration, sans compte | Votre compte |
|---|---|---|
| Linux | `./lancer.sh --demo` | `./lancer.sh` |
| macOS | `./lancer.sh --demo` | `./lancer.sh`, ou double-clic sur `lancer.command` |
| Windows | `lancer.bat --demo` | `lancer.bat`, ou double-clic dessus |

La page s'ouvre sur `http://127.0.0.1:8770/`. Ctrl+C dans le terminal arrête tout.

La démonstration démarre un faux site sur votre ordinateur, avec un formulaire de connexion et des offres inventées. Le programme s'y connecte de la même façon que sur le vrai.

Le premier lancement crée un dossier `.venv` avec deux dépendances, `requests` et `beautifulsoup4`, puis les fichiers `.env` et `config.toml`. Pour désinstaller, supprimez le dossier.

## Utiliser avec son compte

1. Connectez-vous à l'[espace agent](https://eagent.cgos.info/) et ouvrez « Mes services en ligne » : le « code d'accès prestataires » y est affiché.
2. Remplissez `CGOS_NUMERO_USAGER` et `CGOS_CODE_PIN` dans `.env`, puis relancez le programme.
3. Dans votre navigateur, connectez-vous à [vacances.cgos.info](https://vacances.cgos.info), choisissez une rubrique et réglez les filtres.
4. Copiez l'adresse complète de la page de résultats dans « Rubriques ». Les filtres sont dans l'adresse : seules les offres correspondantes seront suivies.
5. Cliquez sur « Surveiller ».

Le C.G.O.S donne deux codes, faciles à confondre :

| Code | Longueur | Sert à |
|---|---|---|
| Mot de passe de l'espace agent | 6 chiffres | ouvrir l'espace agent |
| Code d'accès prestataires | 4 chiffres, à changer tous les 6 mois | ouvrir les offres vacances, et remplir `CGOS_CODE_PIN` |

La première lecture d'une rubrique sert de référence et n'envoie aucune alerte. Ensuite, trois événements en déclenchent une : une nouvelle offre avec des places, un prix en baisse, une place libérée. Les hausses de prix et les changements sur un séjour complet sont enregistrés sans alerte. Un séjour dont la date limite d'inscription est passée compte comme indisponible, même si le site ne l'affiche pas complet.

La réservation reste à faire vous-même, auprès de l'opérateur de tourisme : le programme ne réserve rien.

## Alertes

Dans `.env`, puis bouton « Tester » dans la page :

| Canal | À remplir |
|---|---|
| Discord | `DISCORD_WEBHOOK_URL`, créé dans Paramètres du salon > Intégrations > Webhooks |
| Téléphone | `NTFY_URL`, l'adresse d'un sujet [ntfy](https://ntfy.sh) au nom long et imprévisible |
| Mail | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_TO` |

## Ménager le site et son compte

- un seul essai de connexion : si le site refuse, le programme s'arrête et attend que vous cliquiez sur « Réessayer », car répéter un mauvais code peut bloquer un compte
- la session est gardée d'un lancement à l'autre, pour ne pas se reconnecter à chaque fois
- une page à la fois, avec une pause entre deux, 5 minutes au minimum entre deux lectures d'une rubrique, et 30 minutes la nuit
- si le site répond qu'il est saturé, l'attente double à chaque fois ; après 5 échecs de suite, la surveillance s'arrête et vous prévient (sauf avec `--auto`, voir « Sur un serveur »)

Les horaires se règlent dans `config.toml`. Vérifiez que les conditions d'utilisation du site permettent cet usage.

## Démarrage automatique

`services/cgos-watch.service` sous Linux, `services/cgos-watch.plist` sous macOS, avec le mode d'emploi en tête de fichier. Sous Windows, dans le dossier du projet :

```bat
schtasks /Create /TN cgos-watch /SC ONLOGON /TR "\"%CD%\lancer.bat\" --sans-navigateur --auto"
```

## Sur un serveur

`services/cgos-watch-serveur.service` fait tourner le programme en continu sous Linux, avec le mode d'emploi en tête de fichier. Avec `--auto`, une panne du site n'arrête plus la surveillance : elle prévient après 5 échecs, puis réessaie toutes les heures. Un refus de connexion l'arrête toujours.

Pour lire les offres sur votre propre site, remplissez `RELAIS_URL` et `RELAIS_SECRET` dans `.env`. Le programme y envoie chaque minute, en `POST` et en JSON :

| Champ | Contenu |
|---|---|
| `etat` | surveillance active ou non, dernière lecture, compteurs, rubriques |
| `offres` | les offres réservables, seulement quand la liste a changé ; `fiche` contient la photo, le lieu, les dates, la description et les liens d'inscription |
| `alertes` | les alertes que votre site n'a pas encore confirmées, avec leur `id` ; chaque ligne donne le nom, le détail, le lien et la fiche de l'offre |

L'en-tête `X-Relais-Signature` contient le HMAC-SHA256 de `X-Relais-Horodatage`, d'un point, puis du corps. Votre site répond `{"ok": true, "recues": ["id", ...], "offres": true}` : les alertes confirmées ne repartent plus, et `"offres": false` redemande la liste. Aucun port n'est à ouvrir sur le serveur.

## Données

Tout reste sur votre ordinateur, sauf si vous réglez `RELAIS_URL` : les identifiants dans `.env`, les offres et la session dans `data/`. Git ignore ces fichiers. La page n'écoute que sur la machine et refuse les requêtes venant d'un autre site ouvert dans le navigateur.

## Limites

Le programme lit la liste d'offres que la page de résultats demande au site. Ce format n'est pas documenté : s'il change, une rubrique affichera « aucune offre reconnue ». Dans ce cas, ouvrez un ticket en décrivant la page, sans y joindre vos identifiants.

## Télécharger sans Git

Le `.zip` de la [dernière version](https://github.com/Stayx3811/cgos-watch/releases/latest) contient tout le projet. La version 1.2 a été analysée par VirusTotal, sans aucune détection : [voir le rapport](https://www.virustotal.com/gui/file/f5d4839c0e39feffa25349cc449233e7afe064f31217d8cb41ed4965443d2ac6).

Le système peut quand même demander une confirmation, car les lanceurs ne sont pas signés :

- Windows : « Informations complémentaires », puis « Exécuter quand même »
- macOS : ouvrir le Terminal dans le dossier et taper `./lancer.sh`

## Développement

```sh
.venv/bin/python -m unittest discover -s tests
```

GitHub rejoue les tests sous Linux, macOS et Windows avec Python 3.11 et 3.13, puis démarre le vrai lanceur de chaque système.

```text
cgos/site.py       connexion, demande et lecture des listes d'offres
cgos/robot.py      quand lire quoi, et quand s'arrêter
cgos/suivi.py      offres et prix, dans une base SQLite
cgos/alertes.py    Discord, ntfy, mail
cgos/relais.py     envoi signé vers votre propre site
cgos/demo.py       le faux site
cgos/tableau.py    serveur local de la page
web/               la page
```

## Licence

Code sous licence [MIT](LICENSE). Polices sous licence OFL et icônes Lucide sous licence ISC, voir `web/licences/`.
