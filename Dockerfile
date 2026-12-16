# Dockerfile — воспроизведение Linux-части CI/CD пайплайна в изолированном контейнере.
#
# Позволяет проверить, что сборка frozen-бинарника (PyInstaller) и smoke-тесты
# проходят так же, как в GitHub Actions, без ожидания раннера.
#
# Быстрый запуск (сборка + smoke-тесты, контейнер выходит с кодом 0 при успехе):
#   docker build -t ad_detect-ci .
#   docker run --rm ad_detect-ci
#
# Посмотреть help бинарника внутри контейнера:
#   docker run --rm ad_detect-ci ./dist/ad_detect --help
#
# Выгрузить собранный бинарник на хост:
#   docker build -t ad_detect-ci .
#   docker run --rm --rm -v "$(pwd)/dist:/app/dist" ad_detect-ci
#   # или: docker create + docker cp
#   docker create -t ad_detect-ci ad_detect-ci
#   docker cp <container>:/app/dist/ad_detect ./ad_detect

FROM python:3.12-slim

# slim-образ не содержит базовые утилиты; PyInstaller при --onefile может нуждаться
# в ld/binutils и системных библиотеках Python. Ставим минимальный набор.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# requirements.txt отдельно, чтобы кэшироваться (нет изменений -> не переставлять)
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

# Исходники проекта (без артефактов сборки — см. .dockerignore)
COPY . .

# --- Сборка frozen-бинарника: та же команда, что в Linux-джобах CI ---
RUN python -m PyInstaller --onefile --name ad_detect --strip --add-data "translations:translations" ad_detect.py

# --- Smoke-тесты: как в CI (--help) + проверка локалей ---
RUN ./dist/ad_detect --help \
    && LC_ALL=C ./dist/ad_detect --help \
    && LANG=en_US.UTF-8 ./dist/ad_detect --help \
    && LANG=ru_RU.UTF-8 ./dist/ad_detect --help \
    && echo "=== ad_detect: all smoke tests passed ==="

# Бинарник остаётся в образе, чтобы его можно было выполнить/выгрузить.
CMD ["./dist/ad_detect", "--help"]