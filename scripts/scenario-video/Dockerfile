FROM mcr.microsoft.com/playwright/python:v1.48.0-jammy
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir playwright==1.48.0 "psycopg[binary]==3.2.3" && python -c "import playwright, psycopg; print('ok')"
