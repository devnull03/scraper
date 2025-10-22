# Use official Playwright Python image (includes browsers and dependencies)
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble

# Copy uv from official image
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set working directory
WORKDIR /app

# Copy application code
COPY . .

# Run the application as pwuser (recommended for scraping)
USER pwuser
CMD ["uv", "run", "main.py"]
