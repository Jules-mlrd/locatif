# Locatif

*[English version](README.md)*

Veille d'annonces de location : Locatif lit toutes les quelques minutes une vingtaine de sites d'annonces, garde les appartements qui correspondent à la recherche, envoie une alerte sur le téléphone dès qu'un nouveau apparaît et les range sur un tableau web consultable depuis le téléphone ou l'ordinateur.

Recherche actuelle : **studios et petits appartements dans Paris intramuros (75001 à 75020), jusqu'à 1050 € charges comprises, meublés ou non, sans colocation.**

---

## Sommaire

1. [Comment ça marche](#comment-ça-marche)
2. [Critères de recherche](#critères-de-recherche)
3. [Sites lus](#sites-lus)
4. [Le tableau](#le-tableau)
5. [Les alertes](#les-alertes)
6. [Installation](#installation)
7. [Lancer la veille](#lancer-la-veille)
8. [Déploiement du tableau](#déploiement-du-tableau)
9. [Base de données](#base-de-données)
10. [Lire les sites poliment](#lire-les-sites-poliment)
11. [Organisation du code](#organisation-du-code)
12. [Changer la recherche](#changer-la-recherche)
13. [Dépannage](#dépannage)

---

## Comment ça marche

```
 PC Windows (tâche planifiée, toutes les 3 min)
 └─ watch.py
     ├─ lit les pages de recherche publiques des sites ─┐
     ├─ lit les mails d'alerte Leboncoin (IMAP)         ├─► filtre (criteria.py + sources/__init__.py)
     └─ lit les pages Leboncoin enregistrées à la main ─┘          │
                                                                   ▼
                                                   Supabase (Postgres) : table listings
                                                     │                         │
                                     alerte ntfy ◄───┘                         └──► tableau Flask sur Vercel
                                     (téléphone)                                    (filtres, carte, favoris)
```

- **La veille tourne sur le PC**, pas sur un serveur : PAP et plusieurs autres sites refusent les adresses IP des hébergeurs (GitHub Actions, Vercel). Depuis une connexion de particulier, une simple requête GET passe.
- **Le tableau tourne sur Vercel** et lit la même base : il reste accessible depuis le téléphone même quand le PC est éteint.
- **Les alertes passent par [ntfy](https://ntfy.sh)** : une application gratuite qui reçoit des notifications sur un « sujet » (un nom secret).

## Critères de recherche

Définis dans `criteria.py`, surchargeables dans `.env` :

| Critère | Valeur | Où |
|---|---|---|
| Loyer maximum | 1050 € | `MAX_RENT` dans `.env` (et dans Vercel pour l'affichage) |
| Loyer minimum | 0 € | `MIN_RENT` |
| Zone | Paris intramuros | code postal 750xx ; une annonce sans code postal est gardée sauf si elle nomme une ville de banlieue |
| Colocation | exclue | mots-clés dans le titre ou la description |
| Annonces de recherche (« cherche studio… ») | exclues | idem |
| Parkings, caves, bureaux | exclus | sauf si l'annonce indique un nombre de pièces |

Une annonce dont le prix est inconnu est écartée ; une annonce sans surface ou sans code postal est gardée (mieux vaut une fausse alerte qu'un appartement raté).

**Doublons** : le même appartement publié sur plusieurs sites (même code postal, surface à 0,6 m² près, loyer à 3 % près, vu dans les 30 derniers jours) n'est affiché et signalé qu'une fois ; les autres copies y sont rattachées.

## Sites lus

| Site | Méthode | Fréquence |
|---|---|---|
| PAP | page de recherche, triée par date | chaque passage (3 min) |
| Bien'ici | JSON public de la page de recherche | chaque passage |
| Leboncoin | mails d'alerte reçus sur Gmail (lecture IMAP seule) | chaque passage |
| Leboncoin (pages) | pages de résultats enregistrées à la main dans `pages-leboncoin/` | chaque passage |
| Zimo | agrégateur (reprend notamment SeLoger et Logic-Immo) | toutes les heures |
| Century 21, LocService, ParuVendu, EntreParticuliers, LeSiteImmo, Orpi, Foncia, Citya, Laforêt, IAD, Immo-entre-particuliers, CA Immobilier, Safti, In'li, CDC Habitat, Sergic | pages de recherche HTML (`sources/html_sites.py`) | toutes les 15 min |
| Acheter-Louer | liste schema.org de la page de recherche | toutes les 15 min |

**Non lus** : SeLoger et Logic-Immo (protégés par DataDome depuis novembre 2026 ; leurs annonces arrivent via Zimo), FNAIM (ne répond pas), Guy Hoquet, Stéphane Plaza, ERA (pages construites en JavaScript). Leboncoin n'est jamais visité directement : seulement ses mails d'alerte et les pages que l'utilisateur enregistre lui-même.

Les sites les plus rapides (PAP, Bien'ici, Leboncoin) sont enregistrés et signalés en premier, sans attendre les plus lents.

## Le tableau

Adresse : le domaine Vercel du projet `locatif` (pas de mot de passe).

- **Liste** des 150 annonces les plus récentes vues dans les 7 derniers jours, triable par date, loyer, surface, prix au m² ou nombre de pièces.
- **Filtres** : loyer maximum, surface minimum, meublé/non meublé, arrondissement.
- **Carte** des arrondissements avec le nombre d'annonces ; survoler une annonce allume son arrondissement et son point.
- **★ Favoris** : l'étoile garde l'annonce sur le tableau au-delà des 7 jours. La veille enregistre une copie des photos et du texte dans la base, pour qu'ils restent visibles si l'annonce disparaît du site (`/annonce/<id>`). Lien direct : `?favoris=1`.
- **✎ Commentaires** : une note libre par annonce (visite, contact, impressions), synchronisée entre téléphone et ordinateur. Une annonce commentée reste sur le tableau. Lien direct : `?commentaires=1`.

## Les alertes

- Une notification par nouvel appartement : quartier, prix, meublé ou non, surface, ancienneté de l'annonce. Toucher la notification ouvre l'annonce.
- À partir de 6 nouveautés d'un coup, une seule notification groupée qui ouvre le tableau.
- **« Source en panne »** quand un site échoue depuis 6 h, puis « rétablie » quand il répond à nouveau.
- **« Veille interrompue »** au retour du réseau quand le PC est resté hors ligne (veille, perte du partage de connexion) : les annonces trouvées ensuite peuvent dater de plusieurs heures.
- Toutes les alertes sonnent (priorité haute).

Pour les recevoir : installer l'application ntfy sur le téléphone et s'abonner au sujet écrit dans `NTFY_TOPIC` (fichier `.env`). Le sujet sert de mot de passe : ne pas le publier.

## Installation

Prérequis : Windows, Python 3.12 ou plus récent, un projet Supabase, un compte ntfy (facultatif : ntfy.sh fonctionne sans compte).

```powershell
git clone https://github.com/Jules-mlrd/locatif.git
cd locatif
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # puis remplir .env
```

Variables de `.env` :

| Variable | Rôle |
|---|---|
| `DATABASE_URL` | connexion Postgres Supabase (pooler, port 6543, rôle `locatif_app`) |
| `NTFY_SERVER`, `NTFY_TOPIC` | serveur et sujet des alertes |
| `MIN_RENT`, `MAX_RENT` | fourchette de loyer |
| `SITE_URL` | adresse du tableau, ouverte par les alertes groupées |
| `SITE_HOST`, `SITE_PORT` | adresse du tableau en local |
| `LBC_IMAP_USER`, `LBC_IMAP_PASSWORD` | boîte Gmail qui reçoit les alertes Leboncoin (mot de passe d'application Google, révocable) |
| `LBC_IMAP_HOST`, `LBC_MAIL_DAYS` | facultatifs : serveur IMAP, nombre de jours de mails relus |

`.env` n'est jamais versionné (voir `.gitignore`).

**Leboncoin** : créer sur leboncoin.fr une recherche enregistrée (location, Paris, ≤ 1050 €) avec alerte par e-mail vers la boîte de `LBC_IMAP_USER`.

## Lancer la veille

```powershell
python watch.py                       # un passage, toutes les sources
python watch.py --no-notify           # un passage sans alertes (premier remplissage)
python watch.py --sources pap bienici # seulement ces sites
python watch.py --loop                # en continu, toutes les 3 min
python watch.py --log data\watch.log  # écrit la sortie dans un fichier
python app.py                         # tableau en local sur http://127.0.0.1:8765
python -m saved                       # enregistrer tout de suite la copie des nouveaux favoris
```

En production, la veille est une **tâche planifiée Windows** nommée `Locatif - veille annonces` :

- programme : `pythonw.exe` (sans fenêtre), arguments `watch.py --log data\watch.log`, dossier de travail : celui du projet ;
- déclencheur : toutes les 3 minutes, indéfiniment.

```powershell
Enable-ScheduledTask  -TaskName 'Locatif - veille annonces'   # démarrer
Disable-ScheduledTask -TaskName 'Locatif - veille annonces'   # arrêter
Get-ScheduledTaskInfo -TaskName 'Locatif - veille annonces'   # dernier passage, code retour
```

Quand le PC sort de veille sans réseau, `network.py` demande à Windows de se reconnecter aux Wi-Fi connus avant de lire les sites.

## Déploiement du tableau

Le projet Vercel `locatif` se déploie automatiquement à chaque push sur `main` (région Paris, `vercel.json`). Vercel détecte l'application Flask de `app.py` ; les fichiers de `public/` sont servis tels quels.

Variables d'environnement côté Vercel : `DATABASE_URL`, `MAX_RENT` (affiché dans le titre et les filtres).

## Base de données

Postgres sur Supabase (région eu-west-3). La veille et le tableau se connectent avec le rôle restreint `locatif_app`, qui ne peut pas supprimer d'annonces.

| Table | Contenu |
|---|---|
| `listings` | une ligne par annonce : site, lien, titre, description, prix, surface, pièces, code postal, meublé, photos, position, dates de première et dernière vue, alerte envoyée, doublon de, favori, commentaire |
| `saved_listings` | copie du texte des annonces mises en favori |
| `saved_photos` | copie des photos des favoris |

Les anciennes recherches sont archivées dans des schémas séparés, invisibles du tableau : `archive_boucle` (recherche Courbevoie / Colombes / Asnières de novembre–décembre 2026). Les projets Supabase gratuits se mettent en pause après environ 7 jours sans activité : les relancer depuis le tableau de bord Supabase.

## Lire les sites poliment

Locatif ne lit que des **pages publiques, avec une simple requête GET**, comme un navigateur. Il ne contourne aucune protection anti-robot, n'utilise pas d'API privée et ne change pas d'adresse IP. Un site qui bloque n'est plus lu.

Rythme (`sources/pacing.py`, état dans `data/pacing.json`) :

- 1,5 s entre deux pages d'un même site ;
- les sites triés par date ne sont lus que jusqu'à la première page sans nouveauté ; un passage complet de temps en temps rafraîchit le reste ;
- une réponse 403 ou 429 met le site en pause 30 min, puis de plus en plus longtemps (jusqu'à 4 h) s'il recommence ; le passage suivant rattrape le retard, aucune annonce n'est perdue.

## Organisation du code

```
watch.py              boucle de veille : lit, filtre, enregistre, alerte
criteria.py           critères (loyer, Paris intramuros, colocation)
store.py              accès à la base : enregistrement, doublons, requêtes du tableau
notify.py             alertes ntfy
network.py            détection et reprise du réseau après la veille du PC
saved.py              copie des favoris (texte et photos)
search.py             construction des URL de recherche
app.py                tableau Flask (liste, favoris, commentaires, copies)
templates/            pages HTML du tableau
public/static/        JS, CSS, contours des arrondissements (GeoJSON simplifié)
sources/
  __init__.py         liste des sites, fréquences, filtre commun matches()
  common.py           téléchargement, lecture des cartes d'annonce, expressions régulières
  pacing.py           rythme de lecture et pauses
  details.py          lit la page d'une annonce quand la carte ne dit pas si c'est meublé
  pap.py, bienici.py, zimo.py, acheter_louer.py
  html_sites.py       les sites à pages HTML (un HtmlSite par site)
  leboncoin_mail.py   alertes Leboncoin reçues par mail
  leboncoin_pages.py  pages Leboncoin enregistrées à la main
pages-leboncoin/      dépôt des pages Leboncoin enregistrées (non versionné)
data/                 état local : rythme, journal, archives (non versionné)
```

## Changer la recherche

- **Budget** : `MAX_RENT` dans `.env` et dans les variables Vercel.
- **Ajouter un site** : il faut une page de recherche publique rendue côté serveur. Ajouter un `HtmlSite` dans `sources/html_sites.py`, puis vérifier à sec (lecture + `sources.matches`, sans base) avant de l'activer :

  ```python
  import sources
  from criteria import Criteria
  c = Criteria.from_env()
  for name, items, err in sources.each_site(c, ["nouveau-site"]):
      print(name, len(items), sum(sources.matches(i, c) for i in items), err)
  ```

- **Changer de ville** : la recherche Paris est codée dans les URL des sources et dans le filtre « 750xx » de `sources/__init__.py`. Le commit `67b2076` montre une version qui cherchait dans une liste de communes (`zone.py`).

## Dépannage

| Symptôme | À regarder |
|---|---|
| Plus d'alertes | `Get-ScheduledTaskInfo` (tâche activée ? dernier code retour ?), puis les lignes « ÉCHEC » de `data\watch.log` |
| Un site toujours « en panne » | lancer `python watch.py --sources <site>` et lire l'erreur ; 403/429 = pause automatique, page changée = adapter `sources/` |
| Tableau vide ou en erreur | projet Supabase en pause ? déploiement Vercel en échec ? |
| Pas d'annonces Leboncoin | l'alerte Leboncoin arrive-t-elle bien dans la boîte de `LBC_IMAP_USER` ? mot de passe d'application toujours valide ? |
| Rien pendant la nuit | le PC était en veille sans réseau : une alerte « veille interrompue » le signale au retour |
