import asyncio
import json
import sys
import re
from pathlib import Path

# from collections.abc import Coroutine
from typing import Coroutine
from typing import Any, Awaitable, Callable, Literal
from datetime import datetime
from dataclasses import dataclass, asdict
from urllib.parse import urlparse

import aiofiles
from playwright.async_api import Page, Response
from camoufox.async_api import AsyncCamoufox
from rich.console import Console

# from rich.progress import Progress, SpinnerColumn, TextColumn
# from rich.panel import Panel
# from rich.table import Table

console = Console()
OUTPUT_DIR = Path("scraped_data")
NUM_WORKERS = 5
BATCH_SIZE = 50
MIN_FILE_SIZE = 1500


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
    session_dir: Path,
):
    write_buffer: list[tuple[DownloadTask, bytes]] = []

    while True:
        task: DownloadTask | None = await queue.get()
        if task is None:
            queue.task_done()
            if write_buffer:
                await _flush_buffer(write_buffer, captured_files)
            break

        try:
            # Body is already bytes, no need to await
            write_buffer.append((task, task.body))
            queue.task_done()

            if len(write_buffer) >= BATCH_SIZE:
                await _flush_buffer(write_buffer, captured_files)
                write_buffer = []
        except Exception as e:
            # console.print(f"[dim red]Failed to process {task.filename}:[/dim red] {e}")
            queue.task_done()


async def _flush_buffer(
    buffer: list[tuple[DownloadTask, bytes]],
    captured_files: dict[str, list[dict[str, Any]]],
):
    """Write all buffered files to disk concurrently."""
    if not buffer:
        return

    # Write all files in parallel
    await asyncio.gather(
        *[_write_file(task, body, captured_files) for task, body in buffer]
    )

    console.print(
        f"[dim green]Flushed buffer:[/dim green] {len(buffer)} files written to disk"
    )


async def _write_file(
    task: DownloadTask,
    body: bytes,
    captured_files: dict[str, list[dict[str, Any]]],
):
    """Write a single file to disk."""
    try:
        async with aiofiles.open(task.filepath, "wb") as f:
            await f.write(body)

        file_info = {
            "url": task.url,
            "filename": task.filename,
            "saved_path": str(task.filepath),
            "size_bytes": len(body),
        }
        captured_files["images" if task.resource_type == "image" else "videos"].append(
            file_info
        )
    except Exception as e:
        console.print(f"[dim red]Failed to write {task.filename}:[/dim red] {e}")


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
    try:
        if not response.ok or response.url in seen_urls:
            return

        resource_type = response.request.resource_type
        if resource_type not in ("image", "media"):
            return

        url = response.url
        seen_urls.add(url)

        # Check Content-Length header to skip small files before fetching body
        content_length = response.headers.get("content-length")
        if content_length and int(content_length) < MIN_FILE_SIZE:
            # console.print(
            #     f"[dim yellow]Skipped {url.split('/')[-1]}:[/dim yellow] too small ({content_length} bytes)"
            # )
            return

        content_type = response.headers.get("content-type")
        ext = get_extension_from_content_type(content_type, resource_type)

        url_filename = url.split("/")[-1].split("?")[0]
        if url_filename and "." in url_filename:
            base_filename = url_filename.rsplit(".", 1)[0]
        else:
            base_filename = url_filename or f"{resource_type}_{hash(url)}"

        filename = f"{base_filename}.{ext}"
        output_dir = session_dir / ("images" if resource_type == "image" else "videos")
        filepath = output_dir / filename

        body = await response.body()

        if len(body) < MIN_FILE_SIZE:
            console.print(
                f"[dim yellow]Skipped {filename}:[/dim yellow] too small ({len(body)} bytes)"
            )
            return

        download_queue.put_nowait(
            DownloadTask(url, filepath, body, resource_type, filename)
        )
    except Exception as e:
        console.print(f"[dim red]Failed to capture {response.url}:[/dim red] {e}")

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
    timeout: int = 20000,
    headless: bool | Literal["virtual"] = True,
    camoufox_options: dict[str, Any] | None = None,
) -> dict[str, Any]:

    captured_files = {"images": [], "videos": []}
    camoufox_options = camoufox_options or {}

    seen_urls: set[str] = set()

    parsed_url = urlparse(url)
    domain = parsed_url.netloc or parsed_url.path
    domain = re.sub(r"[^\w\-.]", "_", domain)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_dir = OUTPUT_DIR / f"{domain}_{timestamp}"

    (session_dir / "images").mkdir(parents=True, exist_ok=True)
    (session_dir / "videos").mkdir(parents=True, exist_ok=True)

    download_queue: asyncio.Queue = asyncio.Queue()

    workers = [
        asyncio.create_task(
            download_worker(download_queue, captured_files, session_dir)
        )
        for _ in range(NUM_WORKERS)
    ]

    # Initialize variables for text/metadata extraction
    text_data = {"name": "extract_text", "data": [], "count": 0}
    metadata = {"name": "extract_metadata", "data": {}}
    screenshot_path = session_dir / "screenshot.png"

    async with AsyncCamoufox(headless=headless, **camoufox_options) as browser:

        page = await browser.new_page()

        page.on(
            "response",
            lambda r: asyncio.create_task(
                on_response(r, download_queue, seen_urls, session_dir)
            ),
        )

        try:
            console.print(f"[cyan]Starting navigation (timeout={timeout}ms)...[/cyan]")
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            # console.print("[dim green]✓ Navigation complete[/dim green]")

            scroll_percent = 0.50
            console.print(
                "[cyan]Scrolling to load lazy content (adaptive speed)...[/cyan]"
            )
            await page.evaluate(
                format("""
                async () => {
                    const totalHeight = document.scrollingElement.scrollHeight;
                    const viewportHeight = window.innerHeight;
                    const scrollableHeight = totalHeight - viewportHeight;
                    
                    // Scroll 5% of total height at a time, min 100px, max 500px
                    const scrollStep = Math.min(
                        Math.max(scrollableHeight * {scroll_percent}, 100),
                        500
                    );
                    
                    // Adaptive delay: 50ms for short pages, up to 150ms for very long pages
                    const delay = Math.min(50 + (scrollableHeight / 10000) * 50, 150);
                    
                    while (document.scrollingElement.scrollTop + window.innerHeight < document.scrollingElement.scrollHeight) {
                        document.scrollingElement.scrollBy(0, scrollStep);
                        await new Promise(resolve => setTimeout(resolve, delay));
                    }
                }
            """, str(scroll_percent))
            )
            console.print("[dim green]✓ Scroll complete[/dim green]")

            # console.print("[cyan]Instant scroll to bottom...[/cyan]")
            # await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            # console.print("[dim green]✓ Scrolled to bottom[/dim green]")

            # console.print("[cyan]Waiting for network idle (timeout=15000ms)...[/cyan]")
            await page.wait_for_load_state("networkidle", timeout=5000)
            console.print("[dim green]✓ Network idle reached[/dim green]")

            # Extract text and metadata in parallel with screenshot
            console.print("[cyan]Extracting page data...[/cyan]")
            screenshot_path = session_dir / "screenshot.png"

            text_data, metadata, _ = await asyncio.gather(
                extract_text(page),
                extract_metadata(page),
                page.screenshot(path=str(screenshot_path), full_page=True),
            )
            console.print("[dim green]✓ Page data extracted[/dim green]")

        except Exception as e:
            error_msg = str(e)
            console.print(f"[yellow]Warning during scraping: {e}[/yellow]")
            console.print("[yellow]Continuing to save captured media...[/yellow]")
            text_data = {
                "name": "extract_text",
                "data": [],
                "count": 0,
                "error": str(e),
            }
            metadata = {"name": "extract_metadata", "data": {}, "error": str(e)}
        finally:
            console.print("[cyan]Waiting for all downloads to complete...[/cyan]")
            await download_queue.join()

        for _ in range(NUM_WORKERS):
            await download_queue.put(None)
        await asyncio.gather(*workers)

    # Print summary
    total_count = len(captured_files["images"]) + len(captured_files["videos"])
    console.print(f"\n[bold green]✓ Download complete![/bold green]")
    console.print(f"[cyan]Total files:[/cyan] {total_count}")
    console.print(f"[cyan]Images:[/cyan] {len(captured_files['images'])}")
    console.print(f"[cyan]Videos:[/cyan] {len(captured_files['videos'])}")
    console.print(f"[cyan]Saved to:[/cyan] {session_dir}")

    # Save results to JSON
    result_data = {
        "url": url,
        "timestamp": timestamp,
        "session_dir": str(session_dir),
        "images": captured_files["images"],
        "videos": captured_files["videos"],
        "images_count": len(captured_files["images"]),
        "videos_count": len(captured_files["videos"]),
        "total_count": total_count,
        "text": text_data.get("data", []),
        "metadata": metadata.get("data", {}),
        "screenshot": str(screenshot_path) if screenshot_path.exists() else None,
    }

    result_json = session_dir / "scrape_result.json"
    async with aiofiles.open(result_json, "w") as f:
        await f.write(json.dumps(result_data, indent=2))

    console.print(f"[cyan]Results saved to:[/cyan] {result_json}")

    return result_data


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

    extractors = [extract_text, extract_metadata]
    asyncio.run(scrape(url))
