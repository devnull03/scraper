# Scraper

A Python web scraper using Playwright.

## Docker Usage

Build the image:
```bash
docker build -t scraper .
```

Run the container:
```bash
docker run --ipc=host scraper
```

The `--ipc=host` flag is recommended for Chromium to avoid memory issues.
