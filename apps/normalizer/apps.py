"""Конфигурация приложения normalizer."""

from django.apps import AppConfig


class NormalizerConfig(AppConfig):
    """Класс конфигурации модуля гибридной нормализации данных."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.normalizer'
    verbose_name = 'Гибридный ИИ-модуль нормализации'
