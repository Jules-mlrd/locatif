"""Send phone alerts via ntfy. Never talks to ScrapingBot."""

from __future__ import annotations

import os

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
    priority: str = "default",
) -> None:
    server, topic = ntfy_config()
    headers = {
        "Title": title.encode("latin-1", "replace").decode("latin-1"),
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


def notify_new_listings(listings: list[dict], site_url: str | None = None) -> None:
    if not listings:
        return
    if len(listings) == 1:
        item = listings[0]
        price = f"{item.get('price')} €" if item.get("price") else "prix n/c"
        bits = [item.get("location") or "Paris", price]
        if furnished_label(item):
            bits.append(furnished_label(item))
        if item.get("surface"):
            bits.append(str(item["surface"]))
        if item.get("rooms"):
            bits.append(str(item["rooms"]))
        send_ntfy(
            " · ".join(bits),
            title="Nouvelle location Paris",
            click=item.get("url") or site_url,
            tags="house,tada",
            priority="high",
        )
        return

    lines = []
    for item in listings[:8]:
        price = f"{item.get('price')}€" if item.get("price") else "?"
        line = f"{price} — {item.get('location') or item.get('title') or 'Paris'}"
        if furnished_label(item):
            line += f" · {furnished_label(item)}"
        lines.append(line)
    extra = len(listings) - len(lines)
    if extra > 0:
        lines.append(f"+ {extra} autre(s)")
    send_ntfy(
        "\n".join(lines),
        title=f"{len(listings)} nouvelles locations",
        click=site_url or listings[0].get("url"),
        tags="house",
        priority="high",
    )


def main() -> None:
    send_ntfy(
        "Si tu lis ceci sur ton téléphone, ntfy est branché.",
        title="Locatif — test",
        tags="white_check_mark",
    )
    print("Notification de test envoyée.")


if __name__ == "__main__":
    main()
