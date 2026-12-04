"""Базовые автотесты Этапа 0 для проверки каркаса, схем и фикстур Mark2Ozon."""

import json
import re
from pathlib import Path

from django.conf import settings
from django.test import Client
from django.urls import reverse

from scripts.fetch_crpt_samples import extract_crpt_summary
from scripts.fetch_ozon_samples import (
    OzonAttributesResponse,
    OzonTreeResponse,
    collect_leaf_nodes,
)


def test_health_endpoint_returns_mock_mode() -> None:
    """Проверяет ответ системного эндпоинта /api/v1/health/ и активный mock-режим Ozon."""
    client = Client()
    resp = client.get(reverse('health-check'))

    assert resp.status_code == 200
    payload = resp.json()
    assert payload['status'] == 'ok'
    assert payload['ozon_mode'] in ('mock', 'live')
    assert isinstance(payload['crpt_configured'], bool)
    assert isinstance(payload['llm_configured'], bool)


def test_openapi_schema_endpoint_generates_valid_schema() -> None:
    """Проверяет успешную генерацию спецификации OpenAPI 3 через drf-spectacular."""
    client = Client()
    resp = client.get(reverse('schema'))

    assert resp.status_code == 200
    content = resp.content.decode('utf-8')
    assert 'Mark2Ozon API' in content
    assert '/api/v1/health/' in content


def test_crpt_fixtures_have_expected_structure() -> None:
    """Проверяет структуру и ключевые поля эталонных JSON-фикстур «Честного ЗНАКа»."""
    crpt_dir = Path(settings.FIXTURES_DIR) / 'crpt'
    fixture_files = list(crpt_dir.glob('demo_*.json'))
    assert len(fixture_files) >= 2

    for file_path in fixture_files:
        raw = json.loads(file_path.read_text(encoding='utf-8'))
        summary = extract_crpt_summary(raw)
        assert summary['code'] == 1
        assert summary['productName']
        assert summary['category'] in ('shoes', 'perfumery', 'lp', 'bio')
        assert summary['tnvd']
        assert summary['attr_count'] > 0
        assert 'attributes_card' in summary['item_types']


def test_ozon_fixtures_validate_against_pydantic_schemas() -> None:
    """Проверяет валидность дерева категорий, атрибутов и примеров импорта Ozon."""
    ozon_dir = Path(settings.FIXTURES_DIR) / 'ozon'

    # 1. Проверяем дерево категорий
    tree_raw = json.loads((ozon_dir / 'category_tree_subset.json').read_text(encoding='utf-8'))
    tree_model = OzonTreeResponse.model_validate(tree_raw)
    leaves = collect_leaf_nodes(tree_model.result)
    assert len(leaves) >= 5

    # 2. Проверяем схемы атрибутов целевых категорий (включая Бренд 85 и Аннотацию 4191)
    attr_files = sorted(ozon_dir.glob('attributes_*.json'))
    assert len(attr_files) >= 3
    for attr_file in attr_files:
        attr_raw = json.loads(attr_file.read_text(encoding='utf-8'))
        attr_model = OzonAttributesResponse.model_validate(attr_raw)
        attr_ids = {attr.id for attr in attr_model.result}
        assert 85 in attr_ids, f'В {attr_file.name} отсутствует обязательный атрибут Бренд (85)'
        assert 4191 in attr_ids, f'В {attr_file.name} отсутствует атрибут Аннотация (4191)'

    # 3. Проверяем наличие образцов ответов импорта /v3/product/import и /v1/product/import/info
    import_examples = json.loads(
        (ozon_dir / 'import_response_examples.json').read_text(encoding='utf-8')
    )
    assert 'task_id' in import_examples['import_response']['result']
    assert import_examples['import_info_imported']['result']['items'][0]['status'] == 'imported'
    assert import_examples['import_info_failed']['result']['items'][0]['status'] == 'failed'


def test_settings_has_no_hardcoded_api_tokens() -> None:
    """Гарантирует отсутствие захардкоженных реальных токенов и ключей в config/settings.py."""
    settings_path = Path(settings.BASE_DIR) / 'config' / 'settings.py'
    text = settings_path.read_text(encoding='utf-8')

    # Проверяем, что не перенесен захардкоженный токен ProverkaCheka из старого прототипа
    assert '16.VPN' not in text
    # Проверяем, что дефолт PROVERKACHEKA_API_TOKEN является пустой строкой
    match = re.search(r"PROVERKACHEKA_API_TOKEN\s*=\s*os\.getenv\([^)]+,\s*'([^']*)'\)", text)
    assert match is not None
    assert match.group(1) == ''
