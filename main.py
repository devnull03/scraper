import asyncio
import sys
import json

# import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from datetime import datetime
from dataclasses import dataclass, asdict

import aiohttp
from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Page, async_playwright
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.panel import Panel
from rich.table import Table

console = Console()

MIN_IMAGE_DIMENSION = 40 


async def screenshot_element(
    element,
    output_dir: Path,
    index: int,
    src: str | None = None,
    alt: str | None = None,
    min_dimension: int = MIN_IMAGE_DIMENSION,
) -> dict[str, Any] | None:
    try:
        box = await element.bounding_box()
        if box is None or box["width"] < 1 or box["height"] < 1:
            console.print(
                f"[dim yellow]Skipped element {index} (no dimensions)[/dim yellow]"
            )
            return None

        if box["width"] < min_dimension or box["height"] < min_dimension:
            console.print(
                f"[dim yellow]Skipped element {index} (too small: {box['width']:.0f}x{box['height']:.0f})[/dim yellow]"
            )
            return None

        if src:
            filename = src.split("/")[-1].split("?")[0]
            if not filename or filename == "":
                filename = f"image_{index}"
        else:
            filename = f"image_{index}"

        if "." not in filename:
            filename = f"{filename}.png"
        else:
            filename = filename.rsplit(".", 1)[0] + ".png"

        filepath = output_dir / filename

        if filepath.exists():
            console.print(f"[dim yellow]Skipped (exists): {filename}[/dim yellow]")
            return {
                "index": index,
                "src": src or "",
                "alt": alt or "",
                "saved_path": str(filepath),
                "method": "screenshot",
                "dimensions": {"width": box["width"], "height": box["height"]},
            }

        await element.scroll_into_view_if_needed()
        await asyncio.sleep(0.1)  # Small delay for rendering
        await element.screenshot(path=str(filepath))

        console.print(
            f"[dim green]Screenshot: {filename} ({box['width']:.0f}x{box['height']:.0f})[/dim green]"
        )

        return {
            "index": index,
            "src": src or "",
            "alt": alt or "",
            "saved_path": str(filepath),
            "method": "screenshot",
            "dimensions": {"width": box["width"], "height": box["height"]},
        }

    except Exception as e:
        console.print(f"[dim red]Failed to screenshot element {index}: {e}[/dim red]")
        return None


async def download_file(
    session: aiohttp.ClientSession,
    url: str,
    output_dir: Path,
    filename: str | None = None,
    file_extension: str | None = None,
    metadata: dict[str, Any] | None = None,
    timeout: int = 30,
    skip_if_exists: bool = True,
) -> dict[str, Any] | None:
    try:
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            return None

        if not filename:
            filename = url.split("/")[-1].split("?")[0]
            if not filename:
                filename = f"download_{hash(url)}"

        if file_extension:
            if "." in filename:
                filename = filename.rsplit(".", 1)[0]
            filename = f"{filename}.{file_extension.lstrip('.')}"

        filepath = output_dir / filename

        if skip_if_exists and filepath.exists():
            console.print(f"[dim yellow]Skipped (exists): {filename}[/dim yellow]")
            result = {
                "url": url,
                "saved_path": str(filepath),
            }
            if metadata:
                result.update(metadata)
            return result

        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=timeout)
        ) as response:
            if response.status == 200:
                content = await response.read()
                filepath.write_bytes(content)

                result = {
                    "url": url,
                    "saved_path": str(filepath),
                }

                if metadata:
                    result.update(metadata)

                console.print(f"[dim green]Downloaded: {filename}[/dim green]")
                return result

    except Exception as e:
        console.print(f"[dim red]Failed to download {url}: {e}[/dim red]")

    return None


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


async def main(url: str, processors: ProcessorType):
    console.print(
        Panel.fit(
            f"[bold cyan]Starting Web Scraper[/bold cyan]\n"
            f"[yellow]URL:[/yellow] {url}\n"
            f"[yellow]Processors:[/yellow] {len(processors)}",
            border_style="cyan",
        )
    )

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
                table.add_row(name, str(count), "✓")

            console.print(table)

        if results.failed_processors:
            console.print(f"\n[bold yellow]⚠ Failed Processors:[/bold yellow]")
            for failure in results.failed_processors:
                console.print(f"  [red]✗[/red] {failure}")
    else:
        console.print(f"\n[bold red]✗ Scrape failed[/bold red]")
        console.print(f"[red]Error:[/red] {results.error}")

    output_dir = Path("scraped_data")
    output_dir.mkdir(parents=True, exist_ok=True)

    result_json = output_dir / "scrape_result.json"
    result_json.write_text(json.dumps(asdict(results), indent=2))
    console.print(f"\n[dim]Full results saved to: {result_json}[/dim]")

    return results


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
            await page.goto(url, wait_until="networkidle", timeout=timeout)
            await page.wait_for_timeout(2000)
            await preprocess_page(page)

            tasks = [proc(page) for proc in processors]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            successful_results: dict[str, dict[str, Any]] = {}
            failed_processors: list[str] = []

            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    proc_name = processors[i].__name__
                    failed_processors.append(f"{proc_name}: {str(result)}")
                else:
                    proc_name = result.get("name", processors[i].__name__)
                    successful_results[proc_name] = result

            return successful_results, failed_processors
        finally:
            if page is not None:
                await page.close()

    try:
        if engine == "camoufox":
            async with AsyncCamoufox(headless=headless, **camoufox_options) as browser:
                successful_results, failed_processors = await _run_processors(browser)
        else:
            async with async_playwright() as p:
                if headless == "virtual":
                    raise ValueError(
                        "'virtual' headless mode is only supported with Camoufox."
                    )

                if engine == "chromium":
                    browser = await p.chromium.launch(headless=headless)
                elif engine == "firefox":
                    browser = await p.firefox.launch(headless=headless)
                else:
                    raise ValueError(f"Unsupported engine: {engine}")

                try:
                    successful_results, failed_processors = await _run_processors(
                        browser
                    )
                finally:
                    await browser.close()

        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000

        return ScraperResult(
            url=url,
            engine=engine,
            success=True,
            error=None,
            duration_ms=duration_ms,
            timestamp=datetime.now().isoformat(),
            results=successful_results,
            failed_processors=failed_processors,
        )

    except Exception as e:
        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000

        return ScraperResult(
            url=url,
            engine=engine,
            success=False,
            error=str(e),
            duration_ms=duration_ms,
            timestamp=datetime.now().isoformat(),
            results={},
            failed_processors=[],
        )


async def preprocess_page(page: Page):
    # Extract content from iframes and inject into main page.
    try:
        iframe_count = await page.locator("iframe").count()

        if iframe_count == 0:
            return

        console.print(f"[dim]Found {iframe_count} iframes, extracting content...[/dim]")

        for i in range(iframe_count):
            try:
                frame_loc = page.frame_locator("iframe").nth(i)

                iframe_images = frame_loc.locator("img")
                img_count = await iframe_images.count()
                for j in range(img_count):
                    src = await iframe_images.nth(j).get_attribute("src")
                    alt = await iframe_images.nth(j).get_attribute("alt")
                    if src:
                        await page.evaluate(
                            """(data) => {
                                const img = document.createElement('img');
                                img.src = data.src;
                                img.alt = data.alt || '';
                                img.setAttribute('data-from-iframe', 'true');
                                document.body.appendChild(img);
                            }""",
                            {"src": src, "alt": alt or ""},
                        )

                iframe_sources = frame_loc.locator("picture source, source[srcset]")
                src_count = await iframe_sources.count()
                for j in range(src_count):
                    srcset = await iframe_sources.nth(j).get_attribute("srcset")
                    if srcset:
                        first_src = srcset.split(",")[0].split()[0]
                        await page.evaluate(
                            """(data) => {
                                const img = document.createElement('img');
                                img.src = data.src;
                                img.setAttribute('data-from-iframe', 'true');
                                img.setAttribute('data-from-srcset', 'true');
                                document.body.appendChild(img);
                            }""",
                            {"src": first_src},
                        )

                iframe_videos = frame_loc.locator("video")
                vid_count = await iframe_videos.count()
                for j in range(vid_count):
                    src = await iframe_videos.nth(j).get_attribute("src")
                    if src:
                        await page.evaluate(
                            """(src) => {
                                const video = document.createElement('video');
                                video.src = src;
                                video.setAttribute('data-from-iframe', 'true');
                                document.body.appendChild(video);
                            }""",
                            src,
                        )

                    # Check poster attribute (inject as img, not video)
                    poster = await iframe_videos.nth(j).get_attribute("poster")
                    if poster:
                        await page.evaluate(
                            """(src) => {
                                const img = document.createElement('img');
                                img.src = src;
                                img.setAttribute('data-from-iframe', 'true');
                                img.setAttribute('data-is-poster', 'true');
                                img.alt = 'Video poster';
                                document.body.appendChild(img);
                            }""",
                            poster,
                        )

                    source_locator = iframe_videos.nth(j).locator("source")
                    source_count = await source_locator.count()
                    for k in range(source_count):
                        source_src = await source_locator.nth(k).get_attribute("src")
                        if source_src:
                            await page.evaluate(
                                """(src) => {
                                    const video = document.createElement('video');
                                    video.src = src;
                                    video.setAttribute('data-from-iframe', 'true');
                                    document.body.appendChild(video);
                                }""",
                                source_src,
                            )

                iframe_text = await frame_loc.locator("body").inner_text()
                if iframe_text.strip():
                    await page.evaluate(
                        """(text) => {
                            const div = document.createElement('div');
                            div.textContent = text;
                            div.setAttribute('data-from-iframe', 'true');
                            div.style.display = 'none';
                            document.body.appendChild(div);
                        }""",
                        iframe_text,
                    )

            except Exception as e:
                console.print(f"[dim red]Failed to process iframe {i}: {e}[/dim red]")
                continue

    except Exception as e:
        console.print(f"[dim red]Failed to preprocess iframes: {e}[/dim red]")


async def extract_text(page: Page) -> dict[str, Any]:
    text_elements_locator = page.locator("body")

    # console.print(await text_elements_locator.evaluate("node => Array.from(node.querySelectorAll('source')).map(v => v.src)"))

    all_texts = await text_elements_locator.all_inner_texts()

    cleaned_texts = [text.strip() for text in all_texts if text.strip()]

    return {"name": "extract_text", "data": cleaned_texts, "count": len(cleaned_texts)}


async def extract_videos(page: Page) -> dict[str, Any]:
    video_urls = set()
    video_locators = page.locator("video")

    output_dir = Path("scraped_data/videos")
    output_dir.mkdir(parents=True, exist_ok=True)

    video_locators_count = await video_locators.count()
    console.print(f"[dim cyan]Found {video_locators_count} video locators[/dim cyan]")

    for i in range(video_locators_count):
        src = await video_locators.nth(i).get_attribute("src")
        if src:
            video_urls.add(src)

        source_locator = video_locators.nth(i).locator("source")
        source_count = await source_locator.count()
        for j in range(source_count):
            source_src = await source_locator.nth(j).get_attribute("src")
            if source_src:
                video_urls.add(source_src)

        track_locator = video_locators.nth(i).locator("track")
        track_count = await track_locator.count()
        for j in range(track_count):
            track_src = await track_locator.nth(j).get_attribute("src")
            if track_src:
                video_urls.add(track_src)

    console.print(f"[dim cyan]Extracted {len(video_urls)} unique video URLs[/dim cyan]")

    async with aiohttp.ClientSession() as session:
        download_tasks = [
            download_file(
                session=session,
                url=url,
                output_dir=output_dir,
                file_extension="mp4",
            )
            for url in video_urls
        ]

        results = await asyncio.gather(*download_tasks)
        downloaded_videos = [r for r in results if r is not None]

    return {
        "name": "extract_videos",
        "data": downloaded_videos,
        "count": len(downloaded_videos),
    }


async def extract_images(page: Page) -> dict[str, Any]:
    output_dir = Path("scraped_data/images")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Scroll through the page to trigger lazy loading
    console.print("[dim cyan]Scrolling to load lazy images...[/dim cyan]")
    await page.evaluate(
        """
        async () => {
            const scrolls = 10;
            const scrollDelay = 200;
            const scrollHeight = document.body.scrollHeight;
            const scrollStep = scrollHeight / scrolls;
            
            for (let i = 0; i <= scrolls; i++) {
                window.scrollTo(0, scrollStep * i);
                await new Promise(resolve => setTimeout(resolve, scrollDelay));
            }
            
            window.scrollTo(0, 0);
        }
        """
    )

    # Wait a bit for images to load
    await page.wait_for_timeout(1000)

    image_locators = page.locator("img")
    img_count = await image_locators.count()
    console.print(
        f"[dim cyan]Found {img_count} image elements to screenshot[/dim cyan]"
    )

    screenshot_tasks = []
    for i in range(img_count):
        img_element = image_locators.nth(i)

        src = await img_element.get_attribute("src")
        alt = await img_element.get_attribute("alt")

        screenshot_tasks.append(
            screenshot_element(
                element=img_element,
                output_dir=output_dir,
                index=i,
                src=src,
                alt=alt,
            )
        )

    console.print("[dim cyan]Taking screenshots concurrently...[/dim cyan]")
    results = await asyncio.gather(*screenshot_tasks)
    screenshots = [r for r in results if r is not None]

    return {
        "name": "extract_images",
        "data": screenshots,
        "count": len(screenshots),
    }


async def extract_metadata(page: Page) -> dict[str, Any]:
    title = await page.title()

    description_element = page.locator('meta[name="description"]')
    description = None
    if await description_element.count() > 0:
        description = await description_element.first.get_attribute("content")

    og_image_element = page.locator('meta[property="og:image"]')
    og_images = []
    og_count = await og_image_element.count()
    for i in range(og_count):
        content = await og_image_element.nth(i).get_attribute("content")
        if content:
            og_images.append(content)

    downloaded_og_images = []
    if og_images:
        output_dir = Path("scraped_data/images")
        output_dir.mkdir(parents=True, exist_ok=True)

        async with aiohttp.ClientSession() as session:
            download_tasks = [
                download_file(
                    session=session,
                    url=url,
                    output_dir=output_dir,
                    metadata={"type": "og:image"},
                    timeout=10,
                )
                for url in og_images
            ]

            results = await asyncio.gather(*download_tasks)
            downloaded_og_images = [r for r in results if r is not None]

    metadata = {
        "title": title,
        "description": description,
        "og_images": og_images,
        "og_image": og_images[0] if og_images else None,
        "downloaded_og_images": downloaded_og_images,
    }

    return {
        "name": "extract_metadata",
        "data": metadata,
    }


if __name__ == "__main__":
    url = None

    if len(sys.argv) > 1:
        url = sys.argv[1]

    if not url:
        console.print("[bold red]Error:[/bold red] No URL provided")
        console.print("[yellow]Usage:[/yellow] python main.py <url>")
        console.print("[yellow]Example:[/yellow] python main.py https://example.com")
        sys.exit(1)

    extractors = [extract_text, extract_videos, extract_images, extract_metadata]

    asyncio.run(main(url, extractors))
