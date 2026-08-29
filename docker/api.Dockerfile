FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1
ENV PYTHONPATH=/app
ENV CREWAI_DISABLE_TELEMETRY=true

WORKDIR /app

COPY api/requirements.txt /tmp/jinx-production-requirements.txt
RUN pip install --requirement /tmp/jinx-production-requirements.txt

# Self-contained — no sibling-repo imports, no discord.py dependency.
COPY api ./api
# The desktop catalog adapter shares the repository's canonical signing and
# canonical-JSON verifier. Keep the publisher CLI out of the image while
# shipping only the two importable verifier modules it needs.
COPY scripts/model_catalog.py scripts/runtime_manifest.py ./scripts/

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
