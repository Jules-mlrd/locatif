"""Collect structured listing data from ScrapingBot's Real Estate API."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

ENDPOINT = "https://api.scraping-bot.io/scrape/real-estate"
DEFAULT_OPTIONS = {
    "useChrome": False,
    "premiumProxy": True,
}


def load_credentials() -> tuple[str, str]:
    load_dotenv()
    username = os.getenv("SCRAPING_BOT_USERNAME", "").strip()
    api_key = os.getenv("SCRAPING_BOT_API_KEY", "").strip()
    if not username or not api_key:
        raise SystemExit(
            "Missing credentials. Set SCRAPING_BOT_USERNAME and "
            "SCRAPING_BOT_API_KEY in .env (username is in the ScrapingBot dashboard)."
        )
    return username, api_key


def scrape_listing(
    session: requests.Session,
    url: str,
    *,
    timeout: int = 120,
) -> dict[str, Any]:
    response = session.post(
        ENDPOINT,
        json={"url": url, "options": DEFAULT_OPTIONS},
        timeout=timeout,
    )
    try:
        payload = response.json()
    except ValueError:
        payload = {"raw": response.text}

    if response.status_code == 401:
        raise SystemExit(
            "401 Unauthorized. Check SCRAPING_BOT_USERNAME and SCRAPING_BOT_API_KEY."
        )
    if response.status_code == 402:
        raise SystemExit("402 Quota exceeded. Monthly ScrapingBot credits are used up.")
    if response.status_code == 429:
        raise RuntimeError("429 Rate limited")
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {payload}")

    return {
        "collectedAt": datetime.now(timezone.utc).isoformat(),
        "requestedUrl": url,
        "httpStatus": response.status_code,
        "result": payload,
    }


def read_urls(path: Path) -> list[str]:
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            urls.append(value)
    return urls


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="POST public listing URLs to ScrapingBot Real Estate and save JSON."
    )
    parser.add_argument(
        "url",
        nargs="?",
        help="Single public listing URL (https://...).",
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="Text file with one listing URL per line.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("data/listings.jsonl"),
        help="JSONL output path (default: data/listings.jsonl).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Seconds to wait between requests (default: 2).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    urls: list[str] = []
    if args.url:
        urls.append(args.url)
    if args.file:
        urls.extend(read_urls(args.file))
    if not urls:
        raise SystemExit("Provide a listing URL or --file urls.txt")

    username, api_key = load_credentials()
    session = requests.Session()
    session.auth = (username, api_key)
    session.headers.update({"Content-Type": "application/json", "Accept": "application/json"})

    for index, url in enumerate(urls):
        if not url.startswith("https://"):
            print(f"skip (needs https://): {url}", file=sys.stderr)
            continue

        print(f"[{index + 1}/{len(urls)}] {url}")
        for attempt in range(3):
            try:
                record = scrape_listing(session, url)
                break
            except RuntimeError as exc:
                if "429" in str(exc) and attempt < 2:
                    wait = 15 * (attempt + 1)
                    print(f"rate limited, retry in {wait}s", file=sys.stderr)
                    time.sleep(wait)
                    continue
                raise
        else:
            continue

        append_jsonl(args.out, record)
        result = record["result"]
        data = result.get("data") if isinstance(result, dict) else None
        if isinstance(data, dict) and data.get("title"):
            print(f"  -> {data.get('title')}")
        elif isinstance(result, dict) and result.get("error"):
            print(f"  -> scrape error: {result['error']}", file=sys.stderr)
        else:
            print(f"  -> saved HTTP {record['httpStatus']}")

        if index < len(urls) - 1:
            time.sleep(args.delay)

    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
