from __future__ import annotations

import asyncio
import csv
from pathlib import Path

import httpx2
from bs4 import BeautifulSoup
from httpx_limiter import Rate
from httpx_limiter.aiolimiter import AiolimiterAsyncLimiter
from httpx_limiter.httpx2 import AsyncRateLimitedTransport
from loguru import logger
from tenacity import RetryCallState, retry, retry_if_exception_type, stop_after_attempt, wait_exponential

BASE_URL = "https://psnprofiles.com"

# Run `navigator.userAgent` via Chrome DevTools:
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
}

SECONDS_PER_REQUEST = 2
OUTPUT_FILE = Path("guides.csv")


def log_retry(retry_state: RetryCallState) -> None:
    logger.warning(
        "Attempt {} for {} failed, retrying in {}s",
        retry_state.attempt_number,
        retry_state.args[1],
        retry_state.upcoming_sleep,
    )


@retry(
    retry=retry_if_exception_type(httpx2.HTTPError),
    wait=wait_exponential(multiplier=30, max=300),
    stop=stop_after_attempt(5),
    before_sleep=log_retry,
    reraise=True,
)
async def get_soup(client: httpx2.AsyncClient, url: str) -> BeautifulSoup:
    response = await client.get(url)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def get_stats(guide: BeautifulSoup) -> dict[str, str]:
    names = guide.select(".overview-info .typo-bottom")
    values = guide.select(".overview-info .typo-top")
    return {
        name.get_text(strip=True).removesuffix("s"): value.get_text(strip=True)
        for name, value in zip(names, values, strict=True)
    }


async def scrape(writer: csv.DictWriter[str]) -> None:
    limiter = AiolimiterAsyncLimiter.create(Rate.create(magnitude=1, duration=SECONDS_PER_REQUEST))
    transport = AsyncRateLimitedTransport.create(limiter=limiter)

    async with httpx2.AsyncClient(
        transport=transport, base_url=BASE_URL, headers=HEADERS, follow_redirects=True, timeout=30
    ) as client:
        page = 1
        while cards := (await get_soup(client, f"/guides?page={page}")).select(".guide-page-info > a"):
            logger.info("Page {}", page)

            titles = [card.select("h3")[0].get_text(strip=True) for card in cards]
            guides = [
                (title, str(card["href"]))
                for title, card in zip(titles, cards, strict=True)
                if "Trophy Guide" in title and "DLC" not in title
            ]

            soups = await asyncio.gather(*(get_soup(client, href) for _, href in guides))

            for (title, href), soup in zip(guides, soups, strict=True):
                stats = get_stats(soup)
                writer.writerow(
                    {
                        "title": title,
                        "link": f"{BASE_URL}{href}",
                        "difficulty": stats.get("Difficulty", "").split("/")[0],
                        "hours": stats.get("Hour", ""),
                    }
                )

            page += 1


def main() -> None:
    with OUTPUT_FILE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["title", "link", "difficulty", "hours"])
        writer.writeheader()
        asyncio.run(scrape(writer))


if __name__ == "__main__":
    main()
