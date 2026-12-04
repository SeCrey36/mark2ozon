#!/usr/bin/env python3
"""
Диагностический скрипт Этапа 0 для валидации и выгрузки справочников Ozon Seller API.

Поддерживает два режима:
- mock (по умолчанию): проверяет через Pydantic v2 все эталонные JSON-фикстуры
  в fixtures/ozon/ и выводит сводную таблицу категорий и атрибутов;
- live: при наличии OZON_CLIENT_ID и OZON_API_KEY выгружает реальное дерево
  категорий и атрибуты из https://api-seller.ozon.ru в fixtures/ozon/live/.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError

# Корневая директория проекта (на один уровень выше scripts/)
BASE_DIR = Path(__file__).resolve().parent.parent


class OzonTreeNode(BaseModel):
    """Pydantic-схема узла дерева категорий Ozon (/v1/description-category/tree)."""

    description_category_id: Optional[int] = None
    category_name: Optional[str] = None
    type_id: Optional[int] = None
    type_name: Optional[str] = None
    disabled: bool = False
    children: List['OzonTreeNode'] = Field(default_factory=list)


class OzonTreeResponse(BaseModel):
    """Pydantic-схема ответа метода /v1/description-category/tree."""

    result: List[OzonTreeNode]


class OzonAttributeSchema(BaseModel):
    """Pydantic-схема отдельного атрибута категории (/v1/description-category/attribute)."""

    id: int
    name: str
    description: str = ''
    type: str
    is_collection: bool = False
    is_required: bool = False
    is_aspect: bool = False
    dictionary_id: int = 0
    max_value_count: int = 1
    group_id: int = 0
    group_name: str = ''
    category_dependent: bool = False


class OzonAttributesResponse(BaseModel):
    """Pydantic-схема ответа метода /v1/description-category/attribute."""

    description_category_id: Optional[int] = None
    type_id: Optional[int] = None
    result: List[OzonAttributeSchema]


def collect_leaf_nodes(
    nodes: List[OzonTreeNode],
    parent_category_id: Optional[int] = None,
    path_prefix: str = '',
) -> List[Tuple[int, int, str]]:
    """
    Рекурсивно собирает листовые пары (description_category_id, type_id, путь) из дерева Ozon.

    Args:
        nodes: Список узлов текущего уровня дерева категорий.
        parent_category_id: Наследуемый ID родительской категории.
        path_prefix: Человекочитаемый путь от корня дерева.

    Returns:
        List[Tuple[int, int, str]]: Список кортежей (category_id, type_id, full_path).
    """
    leaves: List[Tuple[int, int, str]] = []

    for node in nodes:
        current_category_id = node.description_category_id or parent_category_id
        label = node.type_name or node.category_name or 'Без названия'
        current_path = f'{path_prefix} / {label}' if path_prefix else label

        # Листовым в дереве Ozon считается узел с type_id и пустым списком children
        if node.type_id is not None and current_category_id is not None and not node.children:
            leaves.append((current_category_id, node.type_id, current_path))
            continue

        if node.children:
            leaves.extend(collect_leaf_nodes(node.children, current_category_id, current_path))

    return leaves


def validate_mock_fixtures(ozon_fixtures_dir: Path) -> int:
    """
    Проверяет эталонные JSON-фикстуры Ozon и печатает сводную таблицу.

    Args:
        ozon_fixtures_dir: Путь к директории fixtures/ozon/.

    Returns:
        int: Код завершения (0 — все валидно, 1 — обнаружены ошибки).
    """
    tree_path = ozon_fixtures_dir / 'category_tree_subset.json'
    if not tree_path.exists():
        print(f'Ошибка: не найден файл дерева категорий {tree_path}', file=sys.stderr)
        return 1

    try:
        tree_payload = json.loads(tree_path.read_text(encoding='utf-8'))
        tree_model = OzonTreeResponse.model_validate(tree_payload)
    except (json.JSONDecodeError, ValidationError) as exc:
        print(f'Ошибка валидации дерева категорий: {exc}', file=sys.stderr)
        return 1

    leaves = collect_leaf_nodes(tree_model.result)
    print(f'Дерево категорий валидно. Найдено листовых типов товара: {len(leaves)}')
    for cat_id, type_id, full_path in leaves:
        print(f'  - [{cat_id} / {type_id}] {full_path}')

    # Валидируем все файлы описаний атрибутов категорий
    attribute_files = sorted(ozon_fixtures_dir.glob('attributes_*.json'))
    if not attribute_files:
        print('Предупреждение: не найдено ни одного файла attributes_*.json', file=sys.stderr)
        return 1

    print('\n--- Сводка атрибутов целевых категорий Ozon (Mock) ---')
    print(f"{'Файл':<30} | {'Всего':>5} | {'Обязат.':>7} | {'Словарн.':>8} | Ключевые required")
    print('-' * 95)

    for attr_file in attribute_files:
        try:
            raw_attr = json.loads(attr_file.read_text(encoding='utf-8'))
            attr_model = OzonAttributesResponse.model_validate(raw_attr)
        except (json.JSONDecodeError, ValidationError) as exc:
            print(f'Ошибка валидации {attr_file.name}: {exc}', file=sys.stderr)
            return 1

        required_attrs = [item for item in attr_model.result if item.is_required]
        dict_attrs = [item for item in attr_model.result if item.dictionary_id > 0]
        req_names = ', '.join(f'{item.name}({item.id})' for item in required_attrs[:4])
        if len(required_attrs) > 4:
            req_names += ' ...'

        print(
            f'{attr_file.name:<30} | {len(attr_model.result):>5} | '
            f'{len(required_attrs):>7} | {len(dict_attrs):>8} | {req_names}'
        )

    return 0


def fetch_live_ozon_fixtures(
    base_url: str,
    client_id: str,
    api_key: str,
    output_dir: Path,
) -> int:
    """
    Запрашивает живое дерево категорий и атрибуты из Ozon Seller API.

    Args:
        base_url: Базовый хост Ozon Seller API (обычно https://api-seller.ozon.ru).
        client_id: Идентификатор кабинета продавца Ozon.
        api_key: Секретный ключ API продавца Ozon (в логах не отображается).
        output_dir: Каталог для сохранения живых дампов (fixtures/ozon/live).

    Returns:
        int: Код завершения (0 при успехе, 1 при ошибке).
    """
    if not client_id or not api_key:
        print(
            'Ошибка: для --mode live необходимо задать OZON_CLIENT_ID и OZON_API_KEY в .env.',
            file=sys.stderr,
        )
        return 1

    headers = {
        'Client-Id': client_id,
        'Api-Key': api_key,
        'Content-Type': 'application/json',
    }

    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        with httpx.Client(base_url=base_url, headers=headers, timeout=20.0) as client:
            # Шаг 1: выгружаем дерево категорий Ozon
            tree_resp = client.post('/v1/description-category/tree', json={'language': 'RU'})
            tree_resp.raise_for_status()
            tree_json = tree_resp.json()
            tree_model = OzonTreeResponse.model_validate(tree_json)

            (output_dir / 'category_tree.json').write_text(
                json.dumps(tree_json, indent=2, ensure_ascii=False),
                encoding='utf-8',
            )

            # Шаг 2: берем первые 2 листовые категории для тестового снятия атрибутов
            leaves = collect_leaf_nodes(tree_model.result)[:2]
            for cat_id, type_id, full_path in leaves:
                attr_resp = client.post(
                    '/v1/description-category/attribute',
                    json={
                        'description_category_id': cat_id,
                        'type_id': type_id,
                        'language': 'RU',
                    },
                )
                attr_resp.raise_for_status()
                attr_json = attr_resp.json()
                OzonAttributesResponse.model_validate(attr_json)

                attr_path = output_dir / f'attributes_{cat_id}_{type_id}.json'
                attr_path.write_text(
                    json.dumps(attr_json, indent=2, ensure_ascii=False),
                    encoding='utf-8',
                )
                print(f'Сохранены живые атрибуты [{cat_id}/{type_id}] {full_path} -> {attr_path}')

    except (httpx.HTTPError, ValidationError) as exc:
        print(f'Ошибка при обращении к Ozon Seller API: {exc}', file=sys.stderr)
        return 1

    return 0


def main() -> int:
    """
    Точка входа CLI-скрипта проверки и выгрузки справочников Ozon.

    Returns:
        int: Код завершения процесса.
    """
    load_dotenv(BASE_DIR / '.env')

    parser = argparse.ArgumentParser(
        description='Валидация эталонных фикстур Ozon (mock) или выгрузка живых справочников (live).'
    )
    parser.add_argument(
        '--mode',
        choices=['mock', 'live'],
        default='mock' if os.getenv('OZON_USE_MOCK', 'True').lower() in ('true', '1', 'yes') else 'live',
        help='Режим работы: mock (локальные фикстуры) или live (запросы к Ozon Seller API)',
    )
    args = parser.parse_args()

    ozon_dir = BASE_DIR / 'fixtures' / 'ozon'

    if args.mode == 'mock':
        return validate_mock_fixtures(ozon_dir)

    return fetch_live_ozon_fixtures(
        base_url=os.getenv('OZON_API_BASE_URL', 'https://api-seller.ozon.ru').strip(),
        client_id=os.getenv('OZON_CLIENT_ID', '').strip(),
        api_key=os.getenv('OZON_API_KEY', '').strip(),
        output_dir=ozon_dir / 'live',
    )


if __name__ == '__main__':
    raise SystemExit(main())
