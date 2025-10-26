import asyncio
import json
import sys
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from datetime import datetime
from dataclasses import dataclass, asdict
from urllib.parse import urlparse

import aiofiles
from playwright.async_api import Page, Response
from camoufox.async_api import AsyncCamoufox
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.panel import Panel
from rich.table import Table

console = Console()
OUTPUT_DIR = Path("scraped_data")
NUM_WORKERS = 20


@dataclass
class DownloadTask:
    url: str
    filepath: Path
    body: bytes
    resource_type: str
    filename: str


async def download_worker(
    queue: asyncio.Queue,
    captured_files: dict[str, list[dict[str, Any]]],
):
    pass


def get_extension_from_content_type(
    content_type: str | None, resource_type: str
) -> str:
    if not content_type:
        return "png" if resource_type == "image" else "mp4"

    mime_to_ext = {
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/png": "png",
        "image/gif": "gif",
        "image/webp": "webp",
        "image/svg+xml": "svg",
        "image/avif": "avif",
        "image/bmp": "bmp",
        "image/x-icon": "ico",
        "video/mp4": "mp4",
        "video/webm": "webm",
        "video/ogg": "ogv",
        "video/quicktime": "mov",
        "video/x-msvideo": "avi",
        "video/x-matroska": "mkv",
    }
    main_type = content_type.split(";")[0].strip().lower()
    return mime_to_ext.get(main_type, "png" if resource_type == "image" else "mp4")



async def on_response(
    response: Response,
    download_queue: asyncio.Queue,
    seen_urls: set[str],
    session_dir: Path,
):
    pass


async def extract_images_and_videos(
    page: Page, url: str, timeout: int = 90000
) -> dict[str, Any]:
    pass


async def extract_text(page: Page) -> dict[str, Any]:
    console.print("[cyan]Extracting text content...[/cyan]")
    all_texts = await page.locator("body").all_inner_texts()
    cleaned_texts = [text.strip() for text in all_texts if text.strip()]
    return {"name": "extract_text", "data": cleaned_texts, "count": len(cleaned_texts)}


async def extract_metadata(page: Page) -> dict[str, Any]:
    console.print("[cyan]Extracting metadata...[/cyan]")
    title = await page.title()

    desc_elem = page.locator('meta[name="description"]')
    description = (
        await desc_elem.first.get_attribute("content")
        if await desc_elem.count() > 0
        else None
    )

    og_images = []
    og_count = await page.locator('meta[property="og:image"]').count()
    for i in range(og_count):
        content = (
            await page.locator('meta[property="og:image"]')
            .nth(i)
            .get_attribute("content")
        )
        if content:
            og_images.append(content)

    return {
        "name": "extract_metadata",
        "data": {
            "title": title,
            "description": description,
            "og_images": og_images,
            "og_image": og_images[0] if og_images else None,
        },
    }



type ProcessorType = list[Callable[[Page], Awaitable[dict[str, Any]]]]


@dataclass
class ScraperResult:
    url: str
    engine: str
    success: bool
    error: str | None
    duration_ms: float
    timestamp: str
    results: dict[str, dict[str, Any]]
    failed_processors: list[str]


async def scrape(
    url: str,
    processors: ProcessorType,
    engine: str = "camoufox",
    timeout: int = 60000,
    headless: bool | Literal["virtual"] = True,
    camoufox_options: dict[str, Any] | None = None,
) -> ScraperResult:
    pass


async def main(url: str, processors: ProcessorType):
    pass


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else None
    if not url:
        console.print("[bold red]Error:[/bold red] No URL provided")
        console.print("[yellow]Usage:[/yellow] python scraper_2nd_attempt.py <url>")
        console.print(
            "[yellow]Example:[/yellow] python scraper_2nd_attempt.py https://example.com"
        )
        sys.exit(1)

    extractors = [extract_images_and_videos, extract_text, extract_metadata]
    asyncio.run(main(url, extractors))
