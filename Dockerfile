FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PCS_DATA_DIR=/data HOST=0.0.0.0 PORT=8000
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pcsview ./pcsview
COPY frontend ./frontend
COPY run.py .
RUN useradd -m pcs && mkdir -p /data && chown pcs /data
USER pcs
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/api/health')"
CMD ["python", "run.py"]
