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
    while True:
        task: DownloadTask | None = await queue.get()
        if task is None:
            queue.task_done()
            break
        try:
            async with aiofiles.open(task.filepath, "wb") as f:
                await f.write(task.body)

            file_info = {
                "url": task.url,
                "filename": task.filename,
                "saved_path": str(task.filepath),
                "size_bytes": len(task.body),
            }
            captured_files[
                "images" if task.resource_type == "image" else "videos"
            ].append(file_info)
            console.print(
                f"[dim green]Saved {task.resource_type}:[/dim green] {task.filename} ({len(task.body)} bytes)"
            )
        except Exception as e:
            console.print(f"[dim red]Failed to save {task.filename}:[/dim red] {e}")
        finally:
            queue.task_done()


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
    captured_files: dict[str, list[dict[str, Any]]],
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

        if filepath.exists():
            console.print(f"[dim yellow]Skipped (exists):[/dim yellow] {filename}")
            file_info = {
                "url": url,
                "filename": filename,
                "saved_path": str(filepath),
                "size_bytes": filepath.stat().st_size,
            }
            captured_files["images" if resource_type == "image" else "videos"].append(
                file_info
            )
            return

        body = await response.body()
        download_queue.put_nowait(
            DownloadTask(url, filepath, body, resource_type, filename)
        )
        console.print(
            f"[dim cyan]Queued {resource_type}:[/dim cyan] {filename} ({len(body)} bytes)"
        )
    except Exception as e:
        console.print(f"[dim red]Failed to capture {response.url}:[/dim red] {e}")


async def extract_images_and_videos(
    page: Page, url: str, timeout: int = 90000
) -> dict[str, Any]:
    captured_files = {"images": [], "videos": []}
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
        asyncio.create_task(download_worker(download_queue, captured_files))
        for _ in range(5)
    ]

    page.on(
        "response",
        lambda r: asyncio.create_task(
            on_response(r, download_queue, captured_files, seen_urls, session_dir)
        ),
    )

    screenshot_path = session_dir / "screenshot.png"
    error_msg = None

    try:
        console.print("[cyan]Starting navigation...[/cyan]")
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout)

        console.print("[cyan]Scrolling to load lazy content...[/cyan]")
        await page.evaluate(
            """
            async () => {
                for (let i = 0; i <= 15; i++) {
                    window.scrollTo(0, (document.documentElement.scrollHeight / 15) * i);
                    await new Promise(resolve => setTimeout(resolve, 200));
                }
            }
        """
        )

        console.print("[cyan]Waiting for network idle...[/cyan]")
        await page.wait_for_load_state("networkidle", timeout=20000)
        await page.wait_for_timeout(2000)

        console.print("[cyan]Taking screenshot...[/cyan]")
        await page.screenshot(path=str(screenshot_path), full_page=True)
    except Exception as e:
        error_msg = str(e)
        console.print(f"[yellow]Warning during scraping: {e}[/yellow]")
        console.print("[yellow]Continuing to save captured media...[/yellow]")
    finally:
        console.print("[cyan]Waiting for all downloads to complete...[/cyan]")
        await download_queue.join()

        for _ in range(5):
            await download_queue.put(None)
        await asyncio.gather(*workers)

    result = {
        "name": "extract_images_and_videos",
        "data": captured_files,
        "count": len(captured_files["images"]) + len(captured_files["videos"]),
        "images_count": len(captured_files["images"]),
        "videos_count": len(captured_files["videos"]),
        "session_dir": str(session_dir),
    }

    if screenshot_path.exists():
        result["screenshot"] = str(screenshot_path)

    if error_msg:
        result["error"] = error_msg
        result["partial"] = True

    return result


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
    start_time = asyncio.get_event_loop().time()
    camoufox_options = camoufox_options or {}

    async def _run_processors(browser) -> tuple[dict[str, dict[str, Any]], list[str]]:
        page: Page | None = None
        try:
            page = await browser.new_page()
            successful_results: dict[str, dict[str, Any]] = {}
            failed_processors: list[str] = []

            for i, proc in enumerate(processors):
                result = None
                try:
                    result = await (proc(page, url, timeout) if i == 0 else proc(page))
                    successful_results[result.get("name", proc.__name__)] = result
                    if result.get("error"):
                        proc_name = result.get("name", proc.__name__)
                        failed_processors.append(f"{proc_name}: {result['error']}")
                except Exception as e:
                    proc_name = proc.__name__
                    failed_processors.append(f"{proc_name}: {str(e)}")
                    console.print(f"[red]Processor {proc_name} failed: {e}[/red]")
            return successful_results, failed_processors
        finally:
            if page:
                await page.close()

    try:
        if engine != "camoufox":
            raise ValueError(f"Only 'camoufox' engine is supported")

        async with AsyncCamoufox(headless=headless, **camoufox_options) as browser:
            successful_results, failed_processors = await _run_processors(browser)

        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000
        return ScraperResult(
            url,
            engine,
            True,
            None,
            duration_ms,
            datetime.now().isoformat(),
            successful_results,
            failed_processors,
        )
    except Exception as e:
        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000
        return ScraperResult(
            url, engine, False, str(e), duration_ms, datetime.now().isoformat(), {}, []
        )


async def main(url: str, processors: ProcessorType):
    console.print(
        Panel.fit(
            f"[bold cyan]Web Scraper with Network Capture[/bold cyan]\n[yellow]URL:[/yellow] {url}\n[yellow]Processors:[/yellow] {len(processors)}",
            border_style="cyan",
        )
    )
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("[cyan]Scraping webpage...", total=None)
        results = await scrape(url, processors)
        progress.update(task, completed=True)

    if results.success:
        console.print(
            f"\n[bold green]✓ Scrape completed in {results.duration_ms:.2f}ms[/bold green]"
        )
        console.print(f"[dim]Engine: {results.engine}[/dim]")

        if results.results:
            table = Table(
                title="Processor Results", show_header=True, header_style="bold magenta"
            )
            table.add_column("Processor", style="cyan", no_wrap=True)
            table.add_column("Items", justify="right", style="green")
            table.add_column("Status", justify="center")

            for name, data in results.results.items():
                count = data.get("count", "N/A")
                if name == "extract_images_and_videos":
                    details = f"{count} (imgs: {data.get('images_count', 0)}, vids: {data.get('videos_count', 0)})"
                    table.add_row(name, details, "✓")
                else:
                    table.add_row(name, str(count), "✓")
            console.print(table)

        if results.failed_processors:
            console.print(f"\n[bold yellow]⚠ Failed Processors:[/bold yellow]")
            for failure in results.failed_processors:
                console.print(f"  [red]✗[/red] {failure}")
    else:
        console.print(f"\n[bold red]✗ Scrape failed[/bold red]")
        console.print(f"[red]Error:[/red] {results.error}")

    session_dir = results.results.get("extract_images_and_videos", {}).get(
        "session_dir"
    )
    if session_dir:
        result_json = Path(session_dir) / "scrape_result.json"
    else:
        result_json = OUTPUT_DIR / "scrape_result.json"

    result_json.parent.mkdir(parents=True, exist_ok=True)
    result_json.write_text(json.dumps(asdict(results), indent=2))
    console.print(f"\n[dim]Full results saved to: {result_json}[/dim]")
    return results


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else None
    if not url:
        console.print("[bold red]Error:[/bold red] No URL provided")
        console.print(
            "[yellow]Usage:[/yellow] python scraper_with_network_capture.py <url>"
        )
        console.print(
            "[yellow]Example:[/yellow] python scraper_with_network_capture.py https://example.com"
        )
        sys.exit(1)

    extractors = [extract_images_and_videos, extract_text, extract_metadata]
    asyncio.run(main(url, extractors))
