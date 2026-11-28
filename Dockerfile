FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY skills ./skills

RUN pip install --no-cache-dir .

ENV CAREER_WORKSPACE=/workspace
WORKDIR /workspace

EXPOSE 8081

ENTRYPOINT ["arthera-career"]
CMD ["--transport", "stdio"]
