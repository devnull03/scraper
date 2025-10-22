import asyncio
from typing import Any, Awaitable, Callable
from playwright.async_api import Page
from dataclasses import dataclass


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
    # do some logging logic here 

    results = await scrape(url, processors)

    print("uhhh")




async def scrape(
    url: str,
    processors: ProcessorType,
    timeout: int = 60000
) -> ScraperResult:
    """
    Args:
        url: Target webpage URL
        processors: List of async functions that take a Page and return dict
        timeout: Navigation timeout in ms
    
    Returns:
        ScraperResult with metadata and all processor outputs
    """

    pass # just laying out ideas rn

    page: Page = None # TODO: impliment

    tasks = [proc(page) for proc in processors]
    results = await asyncio.gather(*tasks)

    # ...aggregation


async def extract_text(page: Page) -> dict[str, Any]:
    pass

async def extract_videos(page: Page) -> dict[str, Any]:
    pass

async def extract_images(page: Page) -> dict[str, Any]:
    pass

async def extract_metadata(page: Page) -> dict[str, Any]:
    # for more information about the page ?
    pass



if __name__ == "__main__":
    import sys

    url = None

    if len(sys.argv) > 1:
        url = sys.argv[1]
        print(f"Page link: {url}")

    if not url:
        print("No webpage link provided")
        sys.exit()


    extractors = [extract_videos, extract_text, extract_images]

    asyncio.run(main(url, extractors))
