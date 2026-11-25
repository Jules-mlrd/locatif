"""Send phone alerts via ntfy. Never talks to ScrapingBot."""

from __future__ import annotations

import os
import time
from email.header import Header

import requests
from dotenv import load_dotenv


def ntfy_config() -> tuple[str, str]:
    load_dotenv()
    server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        raise SystemExit("NTFY_TOPIC is missing in .env")
    return server, topic


def send_ntfy(
    message: str,
    *,
    title: str = "Locatif",
    click: str | None = None,
    tags: str = "house",
    # High: the phone shows it as a pop-up and rings, as for a new flat.
    priority: str = "high",
) -> None:
    server, topic = ntfy_config()
    headers = {
        # Headers are Latin-1: the title goes RFC 2047-encoded, which ntfy
        # decodes, so "rétablie" and "—" arrive intact.
        "Title": Header(title, "utf-8").encode(),
        "Tags": tags,
        "Priority": priority,
    }
    if click:
        headers["Click"] = click
    response = requests.post(
        f"{server}/{topic}",
        data=message.encode("utf-8"),
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()


def furnished_label(item: dict) -> str | None:
    return {True: "meublé", False: "non meublé"}.get(item.get("furnished"))


# An ad found later than this after it went online says how old it is: an
# agency pushing an old ad again, or the watch catching up after the PC was
# offline. Found within minutes otherwise.
FRESH_FOR = 30 * 60


def age_label(published: float | None, now: float | None = None) -> str | None:
    """"en ligne depuis 3 h", "en ligne depuis le 16/06"; None when fresh or unknown."""
    if not published:
        return None
    minutes = ((now or time.time()) - published) / 60
    if minutes < FRESH_FOR / 60:
        return None
    if minutes < 60:
        return f"en ligne depuis {minutes:.0f} min"
    if minutes < 24 * 60:
        return f"en ligne depuis {minutes // 60:.0f} h"
    return f"en ligne depuis le {time.strftime('%d/%m', time.localtime(published))}"


# From this many flats found at once (a catch-up after the PC was offline),
# one grouped notification instead of one each.
GROUP_FROM = 6


def notify_listing(item: dict, published: float | None = None, site_url: str | None = None) -> None:
    """One flat, tapping it opens its ad."""
    price = f"{item.get('price')} €" if item.get("price") else "prix n/c"
    bits = [item.get("location") or "Lieu non précisé", price]
    if furnished_label(item):
        bits.append(furnished_label(item))
    if item.get("surface"):
        bits.append(str(item["surface"]))
    if item.get("rooms"):
        bits.append(str(item["rooms"]))
    if age := age_label(published):
        bits.append(age)
    send_ntfy(
        " · ".join(bits),
        title="Nouvelle location",
        click=item.get("url") or site_url,
        tags="house,tada",
    )


def notify_new_listings(
    listings: list[dict], site_url: str | None = None, published: dict[str, float] | None = None
) -> None:
    """`published`: listing id -> when its site says it went online, if known."""
    if not listings:
        return
    published = published or {}
    if len(listings) == 1:
        notify_listing(listings[0], published.get(listings[0]["id"]), site_url)
        return

    lines = []
    for item in listings[:8]:
        price = f"{item.get('price')}€" if item.get("price") else "?"
        line = f"{price} — {item.get('location') or item.get('title') or '?'}"
        if furnished_label(item):
            line += f" · {furnished_label(item)}"
        if age := age_label(published.get(item["id"])):
            line += f" · {age}"
        lines.append(line)
    extra = len(listings) - len(lines)
    if extra > 0:
        lines.append(f"+ {extra} autre(s)")
    send_ntfy(
        "\n".join(lines),
        title=f"{len(listings)} nouvelles locations",
        click=site_url or listings[0].get("url"),
        tags="house",
    )


def notify_outages(down: list[tuple[str, float, str]], back: list[str]) -> None:
    """down: (site, last answer as a timestamp, why); back: sites answering again."""
    lines = [
        f"{name} : plus lu depuis le {time.strftime('%d/%m à %H:%M', time.localtime(since))} ({why})"
        for name, since, why in down
    ]
    lines += [f"{name} : de nouveau lu" for name in back]
    send_ntfy(
        "\n".join(lines),
        title="Locatif : source en panne" if down else "Locatif : source rétablie",
        tags="warning" if down else "white_check_mark",
    )


def notify_offline(since: float, until: float, wifi: str | None = None) -> None:
    """The watch had no network from `since` to `until` (timestamps)."""
    start, end = (time.strftime("%d/%m %H:%M", time.localtime(t)) for t in (since, until))
    if start[:5] == end[:5]:
        end = end[6:]
    message = (
        f"Pas d'internet sur le PC du {start} à {end} : aucune annonce lue pendant ce temps. "
        "Celles qui arrivent maintenant ont peut-être déjà trouvé preneur."
    )
    if wifi:
        message += f" ({wifi})"
    send_ntfy(message, title="Locatif : veille interrompue", tags="warning")


def main() -> None:
    send_ntfy(
        "Si tu lis ceci sur ton téléphone, ntfy est branché.",
        title="Locatif — test",
        tags="white_check_mark",
    )
    print("Notification de test envoyée.")


if __name__ == "__main__":
    main()
