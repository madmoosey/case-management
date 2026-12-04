# Local image: Django's development server and a SQLite file in a volume.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_DB_PATH=/data/db.sqlite3

WORKDIR /app

# Dependencies first, so editing code does not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as a non-root user. /data holds the SQLite file and is a volume.
RUN useradd --create-home app && mkdir /data && chown app:app /data
USER app
VOLUME /data

EXPOSE 8001

# Migrate and seed on every start. Both are safe to repeat.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py seed_demo && exec python manage.py runserver 0.0.0.0:8001"]
