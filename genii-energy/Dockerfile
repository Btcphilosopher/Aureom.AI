# The pages are built first, then packed with the Python programme into one image. The same image runs the server and the workers.
FROM node:22-slim AS pages
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 MPLCONFIGDIR=/tmp/matplotlib NUMBA_CACHE_DIR=/tmp/numba \
    GENII_ENERGY_ENV=production GENII_ENERGY_HOME=/data GENII_ENERGY_HOST=0.0.0.0 GENII_ENERGY_WORKERS=0
WORKDIR /app
COPY pyproject.toml README.md ./
# The libraries change less often than the programme, so they get a layer of their own.
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; x = p['optional-dependencies']; print('\n'.join(p['dependencies'] + x['anthropic'] + x['postgres'] + x['redis']))" > /tmp/needs.txt \
 && pip install -r /tmp/needs.txt
COPY src ./src
COPY --from=pages /build/src/genii_energy/web ./src/genii_energy/web
RUN pip install --no-deps . \
 && useradd --uid 10001 --home-dir /data --create-home genii
USER genii
VOLUME /data
EXPOSE 8440
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8440/api/health', timeout=4)"]
CMD ["genii-energy", "serve"]
