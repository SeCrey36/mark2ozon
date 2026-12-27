# Mark2Ozon

Бэкенд-сервис автоматизированного формирования карточек товаров для маркетплейса **Ozon** на основе данных цифровой маркировки ГИС МТ **«Честный ЗНАК»** (DataMatrix) и гибридного ИИ-модуля нормализации.

## Этап 2.5

[План MVP и критерии проверки](ROADMAP.md)

Сканирование и история требуют входа. У каждого пользователя свой список
товаров по сканам, счётчик и даты первого и последнего сканирования.
Справочные характеристики GTIN общие. Записи без владельца в API не видны.
При каждом скане запрашивается статус экземпляра. Режим mock относится к Ozon.
По умолчанию доступно 30 попыток сканирования и 60 поисков значений Ozon
в минуту. Лимиты локального кэша действуют в пределах одного процесса.

### Windows и PowerShell

В корне репозитория при первой установке выполните

```powershell
py -3.12 -m venv .venv-win
.\.venv-win\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# заполните SECRET_KEY и при необходимости токен проверки ЧЗ в .env
.\.venv-win\Scripts\python.exe manage.py migrate
.\.venv-win\Scripts\python.exe manage.py sync_ozon_catalog --mode mock
.\.venv-win\Scripts\python.exe manage.py createsuperuser
.\.venv-win\Scripts\python.exe manage.py runserver
```

[Вход](http://127.0.0.1:8000/api-auth/login/) открывает Swagger после авторизации.
Для повседневной работы можно создать обычного пользователя через админку.
В Swagger для запросов с записью можно использовать Authorize → basicAuth
на локальном сервере. Вне localhost используйте HTTPS.

### Синхронизация справочника

Явно отключённые типы и их ветки скрываются автоматически. Отсутствующие
в ответе типы сохраняются. Флаг `--complete-tree` отключает отсутствующие типы,
поэтому применяйте его только к проверенному полному снимку того же источника.
Не смешивайте mock и live в общей базе.

### Состав проекта

- Чистый каркас **Django 5 + DRF + drf-spectacular + Celery + Pydantic v2**.
- Пять предметных приложений в `apps/`: `accounts`, `marking`, `ozon`, `normalizer`, `cards`.
- Системный эндпоинт состояния `GET /api/v1/health/` и документация Swagger `GET /api/docs/`.
- Эталонные JSON-фикстуры для «Честного ЗНАКа» (`fixtures/crpt/`) и Ozon Seller API (`fixtures/ozon/`).
- Диагностические скрипты `scripts/fetch_crpt_samples.py` и `scripts/fetch_ozon_samples.py` (поддержка Mock- и Live-режимов).

## Быстрый старт

```bash
# 1. Создание виртуального окружения и установка зависимостей
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Настройка переменных окружения
cp .env.example .env
# Заполните PROVERKACHEKA_API_TOKEN и SECRET_KEY в .env

# 3. Применение миграций и проверка конфигурации
python manage.py migrate
python manage.py check
python manage.py sync_ozon_catalog --mode mock
python manage.py createsuperuser

# 4. Запуск сервера разработки
python manage.py runserver
```

После запуска:
- Проверка состояния сервиса: `http://127.0.0.1:8000/api/v1/health/`
- Swagger UI: `http://127.0.0.1:8000/api/docs/`
- ReDoc: `http://127.0.0.1:8000/api/redoc/`

## Диагностические скрипты Этапа 0

### 1. Сбор и разбор ответа API маркировки («Честный ЗНАК»)

```bash
python scripts/fetch_crpt_samples.py \
  --dmraw $'\x1d0104603988013503215C488587CI58E\x1d91EE08\x1d92CyCKQlQWBkAoagppwtV1C+N/aiTRQOIDuO0QYh8G0Ac=' \
  --slug sample_code
```

Поддерживаются также `--gtin` + `--sernum` и `--image-file /path/to/photo.jpg`.

### 2. Валидация схем Ozon Seller API (Mock-режим)

```bash
python scripts/fetch_ozon_samples.py --mode mock
```

## Переключение на реальный Ozon Seller API (Live-режим)

Пока доступ к кабинету селлера отсутствует, сервис работает на локальных эталонных фикстурах (`OZON_USE_MOCK=True`). Когда появятся реальные `Client-Id` и `Api-Key`:

1. В `.env` задайте:
   ```env
   OZON_USE_MOCK=False
   OZON_CLIENT_ID=<ваш_client_id>
   OZON_API_KEY=<ваш_api_key>
   ```
2. Выгрузите живые справочники Ozon:
   ```bash
   python scripts/fetch_ozon_samples.py --mode live
   ```

## Запуск тестов

```bash
pytest
```
