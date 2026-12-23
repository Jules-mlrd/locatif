<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.webp"><img src=".github/assets/banner-light.webp" alt="Locatif, a rental-listing watcher for Paris" width="100%"></picture>
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> ·
  <a href="#reading-sites-politely">Reading sites politely</a> ·
  <a href="README.fr.md">Documentation en français</a>
</p>

**Locatif** watches the Paris rental market for me. Every few minutes it reads the public search pages of about
twenty listing sites, keeps the flats that match my search, sends an alert to my phone as soon as a new one appears,
and files everything on a web board I can open from my phone or my computer.

Current search: studios and small flats in Paris (75001 to 75020), up to €1,050 including charges, furnished or not,
no flat-sharing.

<table>
<tr>
<td width="74%"><picture><source media="(prefers-color-scheme: dark)" srcset=".github/assets/board-dark.webp"><img src=".github/assets/board-light.webp" alt="The board on a computer: filters, listing cards and a map"></picture></td>
<td width="26%"><picture><source media="(prefers-color-scheme: dark)" srcset=".github/assets/board-mobile-dark.webp"><img src=".github/assets/board-mobile-light.webp" alt="The board on a phone"></picture></td>
</tr>
</table>

<sub>Screenshots taken with fictional listings.</sub>

## How it works

```mermaid
flowchart LR
  subgraph pc["Home PC · scheduled task every 3 min"]
    W["watch.py"]
  end
  S["Public search pages<br/>PAP, Bien'ici, Zimo, agencies…"] --> W
  M["Leboncoin alert e-mails<br/>(read-only IMAP)"] --> W
  W -->|"filter: criteria.py"| DB[("Supabase<br/>Postgres")]
  W -->|"new flat"| N["ntfy alert<br/>on the phone"]
  DB --> B["Flask board on Vercel<br/>filters · map · favourites"]
```

- **The watcher runs on a home PC**, not on a server: several sites refuse requests from hosting providers, while a
  plain GET from a home connection works.
- **The board runs on Vercel** and reads the same database, so it stays available when the PC is off.
- **Alerts go through [ntfy](https://ntfy.sh)**: one notification per new flat (district, price, furnished, surface,
  age of the ad), a grouped one when six or more arrive at once, and warnings when a source has been failing for six
  hours or when the watcher was offline.
- **Duplicates are merged**: the same flat seen on several sites appears once, with links to every site.

## Reading sites politely

Locatif only reads **public pages with simple GET requests**, like a browser. It does not get around any anti-bot
protection, uses no private API and never changes its IP address; a site that blocks it is simply no longer read.
Leboncoin is never visited directly, only its alert e-mails.

- 1.5 s between two pages of the same site.
- Sites sorted by date are read only until the first page with nothing new.
- A 403 or 429 response pauses the site for 30 minutes, then longer and longer (up to 4 hours); the next pass
  catches up, so no listing is lost.

This is a personal tool: listings are not republished anywhere.

## Tech stack

| Part | Tools |
|---|---|
| Watcher | Python, requests, Beautiful Soup, IMAP, Windows scheduled task |
| Data | PostgreSQL on Supabase (psycopg), duplicate detection |
| Board | Flask, Jinja templates, vanilla JavaScript, Leaflet with OpenStreetMap tiles, hosted on Vercel |
| Alerts | ntfy |

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env    # database URL, ntfy topic, search criteria
python watch.py         # one pass of the watcher
python app.py           # the board on http://127.0.0.1:8765
```

Installation, the scheduled task, the database schema and how to change the search are described step by step in
[README.fr.md](README.fr.md).

<details>
<summary>🇫🇷 En bref</summary>

Locatif surveille les annonces de location à Paris : toutes les quelques minutes, il lit les pages de recherche
publiques d'une vingtaine de sites, garde les appartements qui correspondent à ma recherche, m'envoie une alerte sur le
téléphone et range tout sur un tableau web avec une carte. Lecture polie (pages publiques, rythme lent, pause en cas de
refus) et usage personnel : les annonces ne sont pas republiées. Documentation complète : [README.fr.md](README.fr.md).

</details>
