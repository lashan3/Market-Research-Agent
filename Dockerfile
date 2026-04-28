FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt pyproject.toml README.md LICENSE ./
COPY market_research_deck_agent ./market_research_deck_agent

RUN pip install --upgrade pip && pip install -e .

EXPOSE 8000

CMD ["market-deck", "serve"]
