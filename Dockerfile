# Microsoft's official Playwright + Python base image bundles Chromium
# and all required system libraries — no extra apt steps needed.
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

WORKDIR /app

# Install Python dependencies first (layer cached unless requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create the data directory (Railway Volume will be mounted here)
RUN mkdir -p /app/data/publications

# Expose the port Flask listens on (Railway injects $PORT at runtime)
EXPOSE 5000

# Start the app
CMD ["python", "app.py"]
