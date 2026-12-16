FROM python:3.12-slim
WORKDIR /project
COPY apps/api/requirements.txt /project/apps/api/requirements.txt
RUN pip install --no-cache-dir -r apps/api/requirements.txt
COPY apps/api /project/apps/api
COPY db /project/db
COPY contracts /project/contracts
COPY data/map/network.json data/map/stops.geojson /project/data/map/
ENV PYTHONPATH=/project
CMD ["sh", "-c", "alembic -c db/alembic.ini upgrade head && python -m apps.api.integration_seed && uvicorn apps.api.main:app --host 0.0.0.0 --port 8000"]

