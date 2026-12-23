# One image for every Python service: BP_SERVICE selects which one a container runs.
FROM python:3.13-slim AS build
WORKDIR /src
COPY requirements.lock ./
RUN python -m venv /opt/bankpolski && /opt/bankpolski/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.lock
COPY pyproject.toml ./
COPY bankpolski ./bankpolski
RUN pip wheel --no-cache-dir --no-deps -w /tmp/wheel . && /opt/bankpolski/bin/pip install --no-cache-dir --no-deps --no-index /tmp/wheel/*.whl

FROM python:3.13-slim
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin bank
COPY --from=build /opt/bankpolski /opt/bankpolski
ENV PATH=/opt/bankpolski/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=2)"]
CMD ["bankpolski", "serve", "--host", "0.0.0.0"]
