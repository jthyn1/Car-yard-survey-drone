FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY simulator ./simulator
COPY tests ./tests
COPY tools ./tools
COPY dataset ./dataset
COPY fixtures ./fixtures
COPY scenarios ./scenarios
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
