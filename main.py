import asyncio
import sys
import json

# import os
from pathlib import Path
from typing import Any, Awaitable, Callable
from datetime import datetime
from playwright.async_api import async_playwright, Page
from dataclasses import dataclass, asdict
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.panel import Panel
from rich.table import Table
from rich import print as rprint
import aiohttp

console = Console()


# Main flow:
# 1. Initialize browser (chromium/camoufox? this one seems good for stealth)
# 2. Navigate to URL and get page content
# 3. Run all processor functions concurrently on the page
# 4. Aggregate results
# 5. Return structured response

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
    url: str, processors: ProcessorType, engine: str = "chromium", timeout: int = 60000
) -> ScraperResult:
    """
    Args:
        url: Target webpage URL
        processors: List of async functions that take a Page and return dict
        engine: Browser engine to use (chromium, firefox)
        timeout: Navigation timeout in ms

    Returns:
        ScraperResult with metadata and all processor outputs
    """
    start_time = asyncio.get_event_loop().time()

    async with async_playwright() as p:
        try:
            if engine == "chromium":
                browser = await p.chromium.launch(headless=True)
            elif engine == "firefox":
                browser = await p.firefox.launch(headless=True)
            else:
                raise ValueError(f"Unsupported engine: {engine}")

            page = await browser.new_page()
            await page.goto(url, wait_until="networkidle", timeout=timeout)

            await page.wait_for_timeout(2000)

            await preprocess_page(page)

            tasks = [proc(page) for proc in processors]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            successful_results = {}
            failed_processors = []

            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    proc_name = processors[i].__name__
                    failed_processors.append(f"{proc_name}: {str(result)}")
                else:
                    proc_name = result.get("name", processors[i].__name__)
                    successful_results[proc_name] = result

            duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000

            await browser.close()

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
    """Extract content from iframes and inject into main page."""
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

                # Also check for picture > source elements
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
                    # Check video src attribute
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

                    # Check all source tags inside this video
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
        # try:
        #     video_html = await video_locators.nth(i).evaluate("el => el.outerHTML")
        #     console.print(f"[dim yellow]Video {i} HTML:[/dim yellow]")
        #     console.print(f"[dim]{video_html[:200]}...[/dim]")
        # except Exception as e:
        #     console.print(f"[dim red]Could not get HTML for video {i}: {e}[/dim red]")

        src = await video_locators.nth(i).get_attribute("src")
        if src:
            video_urls.add(src)
        
        # console.print(await video_locators.nth(i).evaluate("node => node.currentSrc"))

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

    downloaded_videos = []

    async with aiohttp.ClientSession() as session:
        for url in video_urls:
            try:
                if url.startswith("//"):
                    url = "https:" + url
                elif url.startswith("/"):
                    continue

                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=30)
                ) as response:
                    if response.status == 200:
                        filename = url.split("/")[-1].split("?")[0] or "video.mp4"
                        filepath = output_dir / filename

                        content = await response.read()
                        filepath.write_bytes(content)

                        downloaded_videos.append(
                            {"url": url, "saved_path": str(filepath)}
                        )
                        console.print(
                            f"[dim green]Downloaded video: {filename}[/dim green]"
                        )
            except Exception as e:
                console.print(f"[dim red]Failed to download {url}: {e}[/dim red]")

    return {
        "name": "extract_videos",
        "data": downloaded_videos,
        "count": len(downloaded_videos),
    }


async def extract_images(page: Page) -> dict[str, Any]:
    image_urls = set()
    image_locators = page.locator("img")

    output_dir = Path("scraped_data/images")
    output_dir.mkdir(parents=True, exist_ok=True)

    for i in range(await image_locators.count()):
        src = await image_locators.nth(i).get_attribute("src")
        alt = await image_locators.nth(i).get_attribute("alt")
        if src:
            image_urls.add((src, alt or ""))

        srcset = await image_locators.nth(i).get_attribute("srcset")
        if srcset:
            # srcset format: "image1.jpg 1x, image2.jpg 2x" or "image1.jpg 800w, image2.jpg 1600w"
            for entry in srcset.split(","):
                url_part = entry.strip().split()[0]
                if url_part:
                    image_urls.add((url_part, alt or ""))

    downloaded_images = []

    async with aiohttp.ClientSession() as session:
        for url, alt in image_urls:
            try:
                if url.startswith("//"):
                    url = "https:" + url
                elif url.startswith("/"):
                    continue

                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=10)
                ) as response:
                    if response.status == 200:
                        filename = url.split("/")[-1].split("?")[0] or "image.jpg"
                        filepath = output_dir / filename

                        content = await response.read()
                        filepath.write_bytes(content)

                        downloaded_images.append(
                            {"url": url, "alt": alt, "saved_path": str(filepath)}
                        )
            except Exception as e:
                console.print(f"[dim red]Failed to download {url}: {e}[/dim red]")

    return {
        "name": "extract_images",
        "data": downloaded_images,
        "count": len(downloaded_images),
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

    metadata = {
        "title": title, 
        "description": description, 
        "og_images": og_images, 
        "og_image": og_images[0] if og_images else None  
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
