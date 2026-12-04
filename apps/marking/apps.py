"""Конфигурация приложения marking."""

from django.apps import AppConfig


class MarkingConfig(AppConfig):
    """Класс конфигурации модуля цифровой маркировки."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.marking'
    verbose_name = 'Цифровая маркировка (ЧЗ / DataMatrix)'
