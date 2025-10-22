# Use official Playwright Python image (includes browsers and dependencies)
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble

# Set working directory
WORKDIR /app

# Install uv for faster package management
RUN pip install --no-cache-dir uv

# Copy application code
COPY . .

# Run the application as pwuser (recommended for scraping)
USER pwuser
CMD ["uv", "run", "main.py"]
