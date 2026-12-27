"""Management-команда синхронизации дерева категорий, атрибутов и словарей Ozon."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ozon.services import (
    DEFAULT_MAX_DICT_VALUES,
    DEFAULT_TARGET_BRANCHES,
    OzonCatalogSyncService,
    OzonGatewayError,
    get_ozon_gateway,
)


class Command(BaseCommand):
    """
    Синхронизирует справочники Ozon Seller API в локальный кэш БД.

    Примеры запуска:
        python manage.py sync_ozon_catalog --mode mock
        python manage.py sync_ozon_catalog --mode live --branches "Обувь,Одежда"
        python manage.py sync_ozon_catalog --mode mock --all-branches --skip-dictionaries
    """

    help = 'Синхронизирует дерево категорий, атрибуты и небольшие словари Ozon в локальную БД.'

    def add_arguments(self, parser) -> None:
        """Регистрирует аргументы командной строки."""
        default_mode = 'mock' if getattr(settings, 'OZON_USE_MOCK', True) else 'live'
        parser.add_argument(
            '--mode',
            choices=['mock', 'live'],
            default=default_mode,
            help='Режим источника данных: mock (локальные фикстуры) или live (боевой Ozon API).',
        )
        parser.add_argument(
            '--branches',
            type=str,
            default=','.join(DEFAULT_TARGET_BRANCHES),
            help='Целевые ветки каталога через запятую (по умолчанию Обувь, Одежда, Парфюмерия, БАДы).',
        )
        parser.add_argument(
            '--all-branches',
            action='store_true',
            help='Игнорировать --branches и синхронизировать атрибуты/словари для всех веток дерева.',
        )
        parser.add_argument(
            '--complete-tree',
            action='store_true',
            help='Отключить отсутствующие типы. Только для полного дерева того же источника.',
        )
        parser.add_argument(
            '--skip-dictionaries',
            action='store_true',
            help='Не загружать значения небольших словарей в OzonDictionaryValue.',
        )
        parser.add_argument(
            '--max-dict-values',
            type=int,
            default=DEFAULT_MAX_DICT_VALUES,
            help=f'Предохранитель по числу записей на один словарь (по умолчанию {DEFAULT_MAX_DICT_VALUES}).',
        )

    def handle(self, *args, **options) -> None:
        """Выполняет синхронизацию и выводит итоговую статистику."""
        mode = options['mode']
        use_mock = mode == 'mock'
        max_dict_values = options['max_dict_values']

        if max_dict_values <= 0:
            raise CommandError('Параметр --max-dict-values должен быть положительным целым числом.')

        branches = None
        if not options['all_branches']:
            branches = [
                part.strip()
                for part in (options['branches'] or '').split(',')
                if part.strip()
            ]

        self.stdout.write(f'Запуск синхронизации каталога Ozon (режим={mode})...')

        gateway = get_ozon_gateway(use_mock=use_mock)
        service = OzonCatalogSyncService(gateway)

        try:
            report = service.sync_all(
                complete_tree=options['complete_tree'],
                branches=branches,
                sync_dictionaries=not options['skip_dictionaries'],
                max_values_per_dict=max_dict_values,
            )
        except OzonGatewayError as exc:
            raise CommandError(f'Ошибка синхронизации с Ozon: {exc}') from exc

        self.stdout.write(
            self.style.SUCCESS(
                'Синхронизация завершена: '
                f'категорий={report.categories_synced} '
                f'(пропущено disabled={report.categories_skipped_disabled}), '
                f'атрибутов={report.attributes_synced}, '
                f'значений словарей={report.dictionary_values_synced}, '
                f'пропущено гигантских словарей={report.dictionaries_skipped_giant}.'
            )
        )
