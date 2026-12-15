# The store cloud service with its dashboard. Run it with the store endpoint and token:
#   docker run --rm -p 8000:8000 --env-file .env -v storecloud-data:/data <image>
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . \
    && useradd --system --uid 10001 storecloud \
    && mkdir /data && chown storecloud /data

USER storecloud
# The history survives a new image when /data is a volume.
ENV DATABASE_URL=sqlite:////data/storecloud.db
VOLUME /data
EXPOSE 8000

CMD ["uvicorn", "--factory", "storecloud.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
