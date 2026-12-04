"""Конфигурация приложения ozon."""

from django.apps import AppConfig


class OzonConfig(AppConfig):
    """Класс конфигурации модуля интеграции с Ozon Seller API."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.ozon'
    verbose_name = 'Интеграция с Ozon Seller API'
