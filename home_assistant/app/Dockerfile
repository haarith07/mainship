# mainship as a Home Assistant app. Home Assistant builds this on your computer when you press Install (this folder is all it gets, so the
# program itself is fetched here, at one fixed version). Checked by .github/workflows/home-assistant-app.yml before every version.
FROM python:3.12-slim
ARG BUILD_VERSION=0.1.1
ARG REF=refs/tags/home-assistant-${BUILD_VERSION}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
RUN python -c "import sys,io,tarfile,urllib.request as u; t=tarfile.open(fileobj=io.BytesIO(u.urlopen('https://github.com/haarith07/mainship/archive/'+sys.argv[1]+'.tar.gz',timeout=120).read())); t.extractall('/tmp/src',filter='data')" "${REF}" \
 && cd /tmp/src/* && mkdir -p /app/tools /app/models && cp -r mainship LICENSE requirements.txt /app/ && cp tools/get_model.py /app/tools/ && cp models/MANIFEST.sha256 /app/models/ && rm -rf /tmp/src
RUN pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt "rfdetr>=1.7"
RUN python tools/get_model.py
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="amd64"
CMD ["python", "-m", "mainship.ingress"]
