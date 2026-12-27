"""Настройки тестовой БД для проверки конкурентных транзакций."""

import pytest
from django.conf import settings


@pytest.fixture(scope='session')
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix, tmp_path_factory):
    """Использует отдельный файл SQLite с тем же режимом блокировок, что при запуске."""
    database = settings.DATABASES['default']
    if database['ENGINE'] == 'django.db.backends.sqlite3':
        database['TEST']['NAME'] = str(tmp_path_factory.mktemp('sqlite') / 'test.sqlite3')
