import asyncio
from pathlib import Path
from playwright.async_api import async_playwright, Response
from rich.console import Console
from camoufox.async_api import AsyncCamoufox

console = Console()

# Configuration
TEST_URL = (
        # "https://medium.com/@amit25173/scrapy-vs-beautifulsoup-vs-selenium-579bce149262"
    "https://magichour.ai"
#     "https://www.cbc.ca/news/canada/british-columbia/islamophobia-in-b-c-1.6576808"
)
OUTPUT_DIR = Path("scraped_data/network_capture")


async def on_response(response: Response):
    """Handle network responses and capture media files."""
    try:
        # Only process successful responses
        if not response.ok:
            return

        resource_type = response.request.resource_type
        url = response.url

        # Capture images
        if resource_type == "image":
            # Extract filename from URL
            filename = url.split("/")[-1].split("?")[0]
            if not filename:
                filename = f"image_{hash(url)}.png"

            # Ensure directory exists
            image_dir = OUTPUT_DIR / "images"
            image_dir.mkdir(parents=True, exist_ok=True)

            filepath = image_dir / filename

            # Save image
            body = await response.body()
            filepath.write_bytes(body)

            console.print(
                f"[green]Captured image:[/green] {filename} ({len(body)} bytes)"
            )

        # Capture videos
        elif resource_type == "media":
            # Extract filename from URL
            filename = url.split("/")[-1].split("?")[0]
            if not filename:
                filename = f"video_{hash(url)}.mp4"

            # Ensure directory exists
            video_dir = OUTPUT_DIR / "videos"
            video_dir.mkdir(parents=True, exist_ok=True)

            filepath = video_dir / filename

            # Save video
            body = await response.body()
            filepath.write_bytes(body)

            console.print(
                f"[green]Captured video:[/green] {filename} ({len(body)} bytes)"
            )

    except Exception as e:
        console.print(f"[red]Failed to capture {response.url}:[/red] {e}")


async def test_network_capture():
    """Test capturing images and videos via network responses."""
    console.print(f"[cyan]Testing network capture on:[/cyan] {TEST_URL}")
    console.print(f"[cyan]Output directory:[/cyan] {OUTPUT_DIR}")

    # Clean output directory
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Use Camoufox for stealth browsing
    async with AsyncCamoufox(headless=True) as browser:
        page = await browser.new_page()

        # Attach response handler
        page.on("response", on_response)

        console.print("[cyan]Navigating to page...[/cyan]")

        try:
            # Navigate to page with more lenient wait condition
            await page.goto(TEST_URL, wait_until="domcontentloaded", timeout=90000)

            # Wait a bit more for lazy-loaded content
            console.print("[cyan]Waiting for initial content...[/cyan]")
            await page.wait_for_timeout(5000)

            # Scroll to trigger lazy loading
            console.print("[cyan]Scrolling to trigger lazy loading...[/cyan]")
            await page.evaluate(
                """
                async () => {
                    const scrolls = 10;
                    const scrollDelay = 300;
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

            # Wait for final requests
            console.print("[cyan]Waiting for remaining requests...[/cyan]")
            await page.wait_for_timeout(3000)

        except Exception as e:
            console.print(f"[red]Error during page load: {e}[/red]")

        console.print("[green]Network capture complete![/green]")

        # Count captured files
        image_count = (
            len(list((OUTPUT_DIR / "images").glob("*")))
            if (OUTPUT_DIR / "images").exists()
            else 0
        )
        video_count = (
            len(list((OUTPUT_DIR / "videos").glob("*")))
            if (OUTPUT_DIR / "videos").exists()
            else 0
        )

        console.print(f"[bold green]Captured:[/bold green]")
        console.print(f"  Images: {image_count}")
        console.print(f"  Videos: {video_count}")

        await browser.close()


async def test_all_resources():
    """Test capturing all resource types to see what's available."""
    console.print(f"[cyan]Testing all resource types on:[/cyan] {TEST_URL}")

    resource_types = {}

    async def count_resources(response: Response):
        resource_type = response.request.resource_type
        if resource_type not in resource_types:
            resource_types[resource_type] = []
        resource_types[resource_type].append(response.url)

    # Use Camoufox for stealth browsing
    async with AsyncCamoufox(headless=True) as browser:
        page = await browser.new_page()
        page.on("response", count_resources)

        await page.goto(TEST_URL, wait_until="load", timeout=90000)
        await page.wait_for_timeout(3000)

        # Scroll
        await page.evaluate(
            """
            async () => {
                const scrollHeight = document.body.scrollHeight;
                for (let i = 0; i <= 10; i++) {
                    window.scrollTo(0, (scrollHeight / 10) * i);
                    await new Promise(resolve => setTimeout(resolve, 200));
                }
            }
        """
        )

        await page.wait_for_timeout(2000)
        await browser.close()

    console.print("\n[bold cyan]Resource Types Found:[/bold cyan]")
    for resource_type, urls in sorted(resource_types.items()):
        console.print(f"\n[yellow]{resource_type}[/yellow] ({len(urls)} requests):")
        for url in urls[:3]:  # Show first 3 examples
            console.print(f"  {url[:80]}...")
        if len(urls) > 3:
            console.print(f"  ... and {len(urls) - 3} more")


if __name__ == "__main__":
    console.print("[bold cyan]Network Capture Test[/bold cyan]\n")

    # Run the resource type analyzer first
    console.print("[bold]Step 1: Analyzing resource types...[/bold]")
    asyncio.run(test_all_resources())

    console.print("\n" + "=" * 80 + "\n")

    # Run the actual capture test
    console.print("[bold]Step 2: Capturing images and videos...[/bold]")
    asyncio.run(test_network_capture())
