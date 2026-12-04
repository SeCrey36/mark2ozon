#!/usr/bin/env python
"""Точка входа административных команд Django для проекта Mark2Ozon."""

import os
import sys


def main() -> None:
    """
    Запускает утилиту командной строки Django.

    Устанавливает модуль настроек по умолчанию и передает аргументы
    выполнения в стандартный обработчик Django.
    """
    # Указываем путь к основному модулю конфигурации проекта
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Не удалось импортировать Django. Убедитесь, что виртуальное "
            "окружение активировано и зависимости из requirements.txt установлены."
        ) from exc
    # Передаем аргументы командной строки в диспетчер Django
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
