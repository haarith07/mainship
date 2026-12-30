# mainship as a Home Assistant app. Built from the whole repository by .github/workflows/home-assistant-app.yml:
#   docker build -f home_assistant/app/Dockerfile -t mainship-home-assistant .
FROM python:3.12-slim
ARG BUILD_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt "rfdetr>=1.7"
COPY tools/get_model.py ./tools/get_model.py
COPY models/MANIFEST.sha256 ./models/MANIFEST.sha256
RUN python tools/get_model.py
COPY LICENSE ./
COPY mainship ./mainship
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="amd64" org.opencontainers.image.source="https://github.com/haarith07/mainship" org.opencontainers.image.licenses="Apache-2.0"
CMD ["python", "-m", "mainship.ingress"]
