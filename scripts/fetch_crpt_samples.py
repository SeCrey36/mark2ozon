#!/usr/bin/env python3
"""
Диагностический скрипт Этапа 0 для опроса API «Честный ЗНАК» (ProverkaCheka).

Позволяет отправить сырой DataMatrix-код, пару GTIN + SERNUM или файл
изображения кода в API, сохранить полный JSON-ответ в fixtures/crpt/ и
вывести в консоль компактную сводку найденных полей и блоков screen.items.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import requests
from dotenv import load_dotenv

# Корневая директория проекта (на один уровень выше scripts/)
BASE_DIR = Path(__file__).resolve().parent.parent


def extract_crpt_summary(raw_response: Dict[str, Any]) -> Dict[str, Any]:
    """
    Извлекает ключевую диагностическую информацию из ответа API маркировки.

    Args:
        raw_response: Сырой словарь JSON-ответа от proverkacheka.com.

    Returns:
        Dict[str, Any]: Словарь со сводкой по полям верхнего уровня и screen.items.
    """
    code_status = raw_response.get('code')
    data_block = raw_response.get('data') or {}

    # Определяем, где именно размещена полезная нагрузка (в data.json или прямо в data)
    if isinstance(data_block, dict) and isinstance(data_block.get('json'), dict):
        payload_source = 'data.json'
        payload = data_block['json']
    elif isinstance(data_block, dict):
        payload_source = 'data'
        payload = data_block
    else:
        payload_source = 'unknown'
        payload = {}

    screen_items = (payload.get('screen') or {}).get('items') or []
    item_types: List[str] = []
    attr_count = 0
    chips_count = 0
    images_count = 0
    certs_count = 0

    # Обходим все экранные блоки Национального каталога и считаем извлеченные сущности
    for item in screen_items:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get('itemType') or 'unknown')
        item_types.append(item_type)

        if isinstance(item.get('attrList'), list):
            attr_count += len(item['attrList'])
        if isinstance(item.get('chips'), list):
            chips_count += len(item['chips'])
        if isinstance(item.get('images'), list):
            images_count += len(item['images'])
        if isinstance(item.get('certDocList'), list):
            certs_count += len(item['certDocList'])

    return {
        'code': code_status,
        'payload_source': payload_source,
        'productName': payload.get('productName'),
        'category': payload.get('category'),
        'tnvd': payload.get('tnvd'),
        'outerStatus': payload.get('outerStatus'),
        'gtin': payload.get('gtin'),
        'serial': payload.get('serial'),
        'item_types': item_types,
        'attr_count': attr_count,
        'chips_count': chips_count,
        'images_count': images_count,
        'certs_count': certs_count,
    }


def send_crpt_request(
    api_url: str,
    token: str,
    dmraw: str | None = None,
    gtin: str | None = None,
    sernum: str | None = None,
    image_file: Path | None = None,
) -> Dict[str, Any]:
    """
    Выполняет POST-запрос к API проверки маркировки товара.

    Args:
        api_url: URL эндпоинта API маркировки.
        token: Токен доступа к API (в логах не отображается).
        dmraw: Сырая строка DataMatrix со сканера.
        gtin: 14-значный код товара (используется вместе с sernum).
        sernum: Серийный номер упаковки.
        image_file: Путь к файлу изображения DataMatrix-кода.

    Returns:
        Dict[str, Any]: Распарсенный JSON-ответ сервера.

    Raises:
        ValueError: Если не передан ни один поддерживаемый способ идентификации кода.
        requests.RequestException: При сетевой ошибке или HTTP-ошибке ответа.
    """
    form_data: Dict[str, str] = {'token': token}

    if image_file is not None:
        # Режим 4: отправка файла картинки кода через multipart/form-data
        with image_file.open('rb') as img_handle:
            resp = requests.post(
                api_url,
                data=form_data,
                files={'imageFile': (image_file.name, img_handle)},
                timeout=15,
            )
    elif dmraw:
        # Режим 2: передача сырой строки DataMatrix
        form_data['dmraw'] = dmraw
        resp = requests.post(api_url, data=form_data, timeout=15)
    elif gtin and sernum:
        # Режим 1: передача пары GTIN и серийного номера
        form_data['gtin'] = gtin
        form_data['sernum'] = sernum
        resp = requests.post(api_url, data=form_data, timeout=15)
    else:
        raise ValueError(
            'Укажите --dmraw, либо пару --gtin и --sernum, либо --image-file.'
        )

    resp.raise_for_status()
    return resp.json()


def build_arg_parser() -> argparse.ArgumentParser:
    """
    Создает парсер аргументов командной строки для скрипта сбора фикстур ЧЗ.

    Returns:
        argparse.ArgumentParser: Сконфигурированный парсер CLI-аргументов.
    """
    parser = argparse.ArgumentParser(
        description='Запрос информации о маркировке через API Честного ЗНАКа и сохранение фикстуры.'
    )
    parser.add_argument('--dmraw', help='Сырая строка DataMatrix-кода')
    parser.add_argument('--gtin', help='Код GTIN (14 цифр) для ручного режима')
    parser.add_argument('--sernum', help='Серийный номер для ручного режима')
    parser.add_argument('--image-file', type=Path, help='Путь к изображению DataMatrix-кода')
    parser.add_argument(
        '--slug',
        default='crpt_sample',
        help='Имя выходного JSON-файла (без расширения .json)',
    )
    parser.add_argument(
        '--output-dir',
        type=Path,
        default=BASE_DIR / 'fixtures' / 'crpt',
        help='Директория для сохранения JSON-фикстур',
    )
    return parser


def main() -> int:
    """
    Точка входа CLI-скрипта получения и анализа образца из API маркировки.

    Returns:
        int: Код завершения процесса (0 при успехе, 1 при ошибке).
    """
    # Загружаем переменные окружения из .env в корне проекта
    load_dotenv(BASE_DIR / '.env')

    token = os.getenv('PROVERKACHEKA_API_TOKEN', '').strip()
    api_url = os.getenv(
        'PROVERKACHEKA_API_URL',
        'https://proverkacheka.com/api/v1/crpt/get',
    ).strip()

    if not token:
        print(
            'Ошибка: переменная PROVERKACHEKA_API_TOKEN не задана в .env или окружении.',
            file=sys.stderr,
        )
        return 1

    parser = build_arg_parser()
    args = parser.parse_args()

    if args.image_file and not args.image_file.exists():
        print(f'Ошибка: файл изображения не найден: {args.image_file}', file=sys.stderr)
        return 1

    try:
        raw_response = send_crpt_request(
            api_url=api_url,
            token=token,
            dmraw=args.dmraw,
            gtin=args.gtin,
            sernum=args.sernum,
            image_file=args.image_file,
        )
    except ValueError as exc:
        print(f'Ошибка параметров: {exc}', file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        print(f'Ошибка HTTP-запроса к API маркировки: {exc}', file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f'Ошибка разбора JSON-ответа: {exc}', file=sys.stderr)
        return 1

    # Сохраняем полный ответ в fixtures/crpt/<slug>.json для офлайн-разработки и тестов
    args.output_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = ''.join(ch for ch in args.slug if ch.isalnum() or ch in ('_', '-')) or 'crpt_sample'
    output_path = args.output_dir / f'{safe_slug}.json'
    output_path.write_text(
        json.dumps(raw_response, indent=2, ensure_ascii=False),
        encoding='utf-8',
    )

    summary = extract_crpt_summary(raw_response)
    print(f'Фикстура сохранена: {output_path}')
    print('--- Сводка ответа API «Честный ЗНАК» ---')
    print(f"code:           {summary['code']}")
    print(f"источник данных:{summary['payload_source']}")
    print(f"productName:    {summary['productName']}")
    print(f"category:       {summary['category']}")
    print(f"tnvd:           {summary['tnvd']}")
    print(f"outerStatus:    {summary['outerStatus']}")
    print(f"gtin / serial:  {summary['gtin']} / {summary['serial']}")
    print(f"screen.items:   {', '.join(summary['item_types']) or 'нет блоков'}")
    print(
        f"количества:     attrList={summary['attr_count']}, "
        f"chips={summary['chips_count']}, images={summary['images_count']}, "
        f"certs={summary['certs_count']}"
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
