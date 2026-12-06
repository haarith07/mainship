# mainship v0.1 — one image for a site. Models and site files are mounted, never baked in.
#   docker build -t mainship .                                   (CPU)
#   docker build -t mainship --build-arg TORCH=cu121 .           (NVIDIA GPU; run with --gpus all)
FROM python:3.12-slim
ARG TORCH=cpu
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install torch torchvision --index-url https://download.pytorch.org/whl/${TORCH} \
 && pip install -r requirements.txt "rfdetr>=1.7"
COPY mainship ./mainship
COPY tools/rid_bridge.py tools/make_test_site.py tools/scenarios.py ./tools/
COPY config/example_site.yaml ./config/example_site.yaml
COPY models/MANIFEST.sha256 ./models/MANIFEST.sha256
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,ssl;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4)" || exit 1
ENTRYPOINT ["python", "-m", "mainship"]
CMD ["run", "/site/site.yaml", "--host", "0.0.0.0", "--port", "8000"]
