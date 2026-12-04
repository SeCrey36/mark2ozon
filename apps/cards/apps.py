"""Конфигурация приложения cards."""

from django.apps import AppConfig


class CardsConfig(AppConfig):
    """Класс конфигурации модуля черновиков карточек товаров."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.cards'
    verbose_name = 'Карточки и черновики товаров'
