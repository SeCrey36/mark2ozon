"""Пакет корневой конфигурации проекта Mark2Ozon."""

# Экспортируем экземпляр Celery, чтобы Django загружал его при старте
from .celery import app as celery_app

__all__ = ('celery_app',)
