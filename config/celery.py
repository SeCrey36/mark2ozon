"""Конфигурация Celery для фоновых задач и опроса статусов импорта Ozon."""

import os
from celery import Celery

# Устанавливаем настройки Django для воркера Celery
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('mark2ozon')

# Считываем параметры Celery из settings.py с префиксом CELERY_
app.config_from_object('django.conf:settings', namespace='CELERY')

# Автоматически ищем файлы tasks.py во всех подключенных приложениях
app.autodiscover_tasks()
