FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 pipeline && chown pipeline:pipeline /app
COPY --chown=pipeline:pipeline *.py *.html *.css *.js snapshot.json ./
USER pipeline
RUN python pipeline.py demo --snapshot /tmp/pipelinepulse-deployment.json
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3)"
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
