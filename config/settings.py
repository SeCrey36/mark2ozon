"""Настройки Django-проекта Mark2Ozon."""

import os
from pathlib import Path
import dj_database_url
from dotenv import load_dotenv

# Корневая директория проекта (mark2ozon/)
BASE_DIR = Path(__file__).resolve().parent.parent

# Загружаем переменные окружения из файла .env, если он присутствует
load_dotenv(BASE_DIR / '.env')

# Криптографический ключ Django берется строго из окружения; дефолт только для тестов
SECRET_KEY = os.getenv('SECRET_KEY') or 'django-insecure-local-dev-only-change-in-env'

# Режим отладки (в продакшене обязательно False)
DEBUG = os.getenv('DEBUG', 'True').lower() in ('true', '1', 'yes')

# Разрешенные хосты для входящих HTTP-запросов
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
    if host.strip()
]

# Подключенные приложения
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Сторонние библиотеки
    'corsheaders',
    'rest_framework',
    'drf_spectacular',

    # Модули предметной области Mark2Ozon
    'apps.accounts.apps.AccountsConfig',
    'apps.marking.apps.MarkingConfig',
    'apps.ozon.apps.OzonConfig',
    'apps.normalizer.apps.NormalizerConfig',
    'apps.cards.apps.CardsConfig',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# Конфигурация базы данных через DATABASE_URL (по умолчанию локальный SQLite)
DATABASE_URL = os.getenv('DATABASE_URL', f'sqlite:///{BASE_DIR / "db.sqlite3"}')
DATABASES = {
    'default': dj_database_url.config(
        default=DATABASE_URL,
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# в SQLite резервируем запись в начале транзакции, до чтения товара
if DATABASES['default']['ENGINE'] == 'django.db.backends.sqlite3':
    DATABASES['default'].setdefault('OPTIONS', {})['transaction_mode'] = 'IMMEDIATE'

# Валидаторы паролей пользователей
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Локализация и часовой пояс
LANGUAGE_CODE = 'ru-ru'
TIME_ZONE = 'Europe/Moscow'
USE_I18N = True
USE_TZ = True

# Статические и загружаемые медиафайлы
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Директория с эталонными JSON-фикстурами для тестов и Mock-режима
FIXTURES_DIR = BASE_DIR / 'fixtures'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Настройки CORS для взаимодействия с мобильным веб-фронтендом
CORS_ALLOWED_ORIGINS = [
    origin.strip() for origin in os.getenv('CORS_ALLOWED_ORIGINS', '').split(',') if origin.strip()
]
LOGIN_REDIRECT_URL = '/api/docs/'
CORS_ALLOW_CREDENTIALS = True

# Конфигурация Django REST Framework и автогенерации схемы OpenAPI
REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.BasicAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'DEFAULT_THROTTLE_RATES': {
        'marking_scan': os.getenv('MARKING_SCAN_RATE', '30/min'),
        'ozon_search': os.getenv('OZON_SEARCH_RATE', '60/min'),
    },
    'PAGE_SIZE': 20,
    'DATETIME_FORMAT': '%Y-%m-%d %H:%M:%S',
}

# Параметры Swagger / OpenAPI (drf-spectacular)
SPECTACULAR_SETTINGS = {
    'TITLE': 'Mark2Ozon API',
    'DESCRIPTION': (
        'REST API системы автоматизированного формирования карточек товаров '
        'для Ozon на основе данных цифровой маркировки «Честный ЗНАК».'
    ),
    'VERSION': '0.1.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
}

# Настройки Celery и Redis
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# Ключ шифрования Fernet для безопасного хранения ключей селлеров в БД
CREDENTIALS_ENCRYPTION_KEY = os.getenv('CREDENTIALS_ENCRYPTION_KEY', '')

# Параметры API «Честный ЗНАК» (ProverkaCheka) — без захардкоженных токенов
PROVERKACHEKA_API_URL = os.getenv(
    'PROVERKACHEKA_API_URL',
    'https://proverkacheka.com/api/v1/crpt/get',
)
PROVERKACHEKA_API_TOKEN = os.getenv('PROVERKACHEKA_API_TOKEN', '')

# Параметры Ozon Seller API (по умолчанию включен безопасный Mock-режим)
OZON_USE_MOCK = os.getenv('OZON_USE_MOCK', 'True').lower() in ('true', '1', 'yes')
OZON_API_BASE_URL = os.getenv('OZON_API_BASE_URL', 'https://api-seller.ozon.ru')
OZON_CLIENT_ID = os.getenv('OZON_CLIENT_ID', '')
OZON_API_KEY = os.getenv('OZON_API_KEY', '')

# Параметры LLM-провайдера для модуля семантической нормализации
LLM_PROVIDER = os.getenv('LLM_PROVIDER', 'gemini')
LLM_API_KEY = os.getenv('LLM_API_KEY', '')
LLM_MODEL = os.getenv('LLM_MODEL', 'gemini-2.5-flash')
