FROM python:3.12-slim
WORKDIR /opt/smart-search
ENV PYTHONPATH=/opt/smart-search/site PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
COPY site/ site/
COPY searchapp/ searchapp/
COPY migrations/ migrations/
USER 65532:65532
CMD ["python", "-m", "uvicorn", "searchapp.api:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8955", "--no-access-log"]
