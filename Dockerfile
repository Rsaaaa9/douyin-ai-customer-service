FROM python:3.12-slim

WORKDIR /app
COPY . .

ENV PYTHONUNBUFFERED=1
EXPOSE 8765

# PORT is injected by Render / Railway / Fly / most PaaS providers.
CMD ["sh", "-c", "python web.py --host 0.0.0.0 --port ${PORT:-8765}"]
