FROM python:3.12-slim-bookworm
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /tests
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*
COPY test_paperless_browser.py .
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=/artifacts/browser-junit.xml"]
