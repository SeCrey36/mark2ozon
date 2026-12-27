"""Автотесты Этапа 2 для модуля интеграции с Ozon Seller API (apps/ozon)."""

from __future__ import annotations

import json
from io import StringIO
from typing import Any, Dict, List

import httpx
import pytest
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from apps.ozon.models import OzonCategoryAttribute, OzonCategoryNode, OzonDictionaryValue
from apps.ozon.schemas import OzonAttributeDTO, OzonTreeNodeDTO
from apps.ozon.services import (
    MockOzonClient,
    OzonAuthError,
    OzonCatalogSyncService,
    OzonValidationError,
    RealOzonClient,
)


def _valid_import_item(**overrides: Any) -> Dict[str, Any]:
    """Возвращает корректную базовую карточку товара для /v3/product/import."""
    item: Dict[str, Any] = {
        'offer_id': 'DM-04603988019991',
        'name': 'Кроссовки Nike Air Max 90 черные, размер 42',
        'description_category_id': 17036198,
        'type_id': 95821,
        'price': '12990.00',
        'old_price': '15990.00',
        'vat': '0.2',
        'depth': 320,
        'width': 200,
        'height': 120,
        'weight': 850,
        'dimension_unit': 'mm',
        'weight_unit': 'g',
        'barcode': '4603988019991',
        'images': ['https://example.com/images/sneakers-1.jpg'],
        'attributes': [
            {
                'complex_id': 0,
                'id': 85,
                'values': [{'dictionary_value_id': 14210, 'value': 'Nike'}],
            }
        ],
    }
    item.update(overrides)
    return item


def test_mock_ozon_client_catalog_pagination_and_search() -> None:
    """Проверяет чтение дерева (7 листьев), атрибутов, пагинацию и поиск словарей в MockOzonClient."""
    client = MockOzonClient()

    tree = client.get_category_tree()
    assert len(tree) == 3

    # проверяем все 7 листовых пар из category_tree_subset.json
    pairs = [
        (17036198, 95821),
        (17036198, 95814),
        (17033758, 93080),
        (17033758, 93215),
        (17034110, 97067),
        (17034110, 97068),
        (17034890, 94510),
    ]
    for cat_id, type_id in pairs:
        attrs = client.get_category_attributes(cat_id, type_id)
        assert len(attrs) >= 6, f'Ожидались атрибуты для пары [{cat_id}/{type_id}]'

    # постраничная выборка по словарю «Цвет товара» (id=10097, 5 элементов в фикстуре)
    page1 = client.get_attribute_values(17036198, 95821, 10097, last_value_id=0, limit=2)
    assert len(page1.result) == 2
    assert page1.has_next is True

    page2 = client.get_attribute_values(
        17036198, 95821, 10097, last_value_id=page1.result[-1].id, limit=2
    )
    assert len(page2.result) == 2
    assert page2.has_next is True
    assert page2.result[0].id > page1.result[-1].id

    page3 = client.get_attribute_values(
        17036198, 95821, 10097, last_value_id=page2.result[-1].id, limit=2
    )
    assert len(page3.result) == 1
    assert page3.has_next is False

    # поиск по словарю «Бренд» (id=85)
    found_brands = client.search_attribute_values(17036198, 95821, 85, value='nike', limit=5)
    assert len(found_brands) == 1
    assert found_brands[0].id == 14210
    assert found_brands[0].value == 'Nike'


def test_mock_ozon_client_import_validation_and_info() -> None:
    """Проверяет базовую Pydantic-валидацию импорта и шаблоны ответа import/info."""
    client = MockOzonClient()

    # корректная карточка возвращает эталонный task_id
    import_res = client.import_products([_valid_import_item()])
    assert import_res.task_id > 0

    info_ok = client.get_import_info(import_res.task_id)
    assert info_ok.items[0].status == 'imported'

    # task_id=0 в MockOzonClient отдает эталонный пример failed
    info_failed = client.get_import_info(0)
    assert info_failed.items[0].status == 'failed'
    assert len(info_failed.items[0].errors) > 0

    # цена не строкой -> ошибка валидации
    with pytest.raises(OzonValidationError):
        client.import_products([_valid_import_item(price=12990.0)])

    # old_price меньше или равна price -> ошибка валидации
    with pytest.raises(OzonValidationError):
        client.import_products([_valid_import_item(price='12990.00', old_price='10000.00')])

    # не-HTTPS ссылка на фото -> ошибка валидации
    with pytest.raises(OzonValidationError):
        client.import_products([_valid_import_item(images=['http://127.0.0.1:8000/media/1.jpg'])])


def test_real_ozon_client_headers_retries_and_auth_error() -> None:
    """Проверяет заголовки, ретраи на 429/503 и отсутствие утечки ключа в RealOzonClient."""
    attempts: List[int] = []
    seen_headers: Dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(len(attempts) + 1)
        seen_headers['client-id'] = request.headers.get('Client-Id', '')
        seen_headers['api-key'] = request.headers.get('Api-Key', '')

        if len(attempts) == 1:
            return httpx.Response(429, headers={'Retry-After': '0'}, json={'message': 'rate limit'})
        if len(attempts) == 2:
            return httpx.Response(503, json={'message': 'service unavailable'})
        return httpx.Response(
            200,
            json={'result': [{'description_category_id': 1, 'category_name': 'Обувь', 'children': []}]},
        )

    client = RealOzonClient(
        client_id='123456',
        api_key='super-secret-ozon-key',
        max_retries=3,
        backoff_base=0.0,
        transport=httpx.MockTransport(handler),
    )

    tree = client.get_category_tree()
    assert len(attempts) == 3
    assert seen_headers['client-id'] == '123456'
    assert seen_headers['api-key'] == 'super-secret-ozon-key'
    assert len(tree) == 1

    # на 401 клиент не должен делать ретраи и не должен раскрывать api_key в тексте ошибки
    auth_attempts = 0

    def auth_fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal auth_attempts
        auth_attempts += 1
        return httpx.Response(401, json={'message': 'unauthorized'})

    auth_client = RealOzonClient(
        client_id='123456',
        api_key='super-secret-ozon-key',
        max_retries=3,
        backoff_base=0.0,
        transport=httpx.MockTransport(auth_fail_handler),
    )
    with pytest.raises(OzonAuthError) as exc_info:
        auth_client.get_category_tree()

    assert auth_attempts == 1
    assert 'super-secret-ozon-key' not in str(exc_info.value)


@pytest.mark.django_db
def test_sync_service_and_command_idempotency() -> None:
    """Проверяет синхронизацию, гибридный кэш словарей, защиту от Бренда и идемпотентность."""
    out = StringIO()
    call_command('sync_ozon_catalog', '--mode', 'mock', stdout=out)
    assert 'Синхронизация завершена' in out.getvalue()

    assert OzonCategoryNode.objects.count() == 7
    assert OzonCategoryAttribute.objects.count() > 0

    # бренд (attribute_id=85, dictionary_id=28732849) не должен кэшироваться целиком
    assert OzonDictionaryValue.objects.filter(dictionary_id=28732849).count() == 0
    brand_attrs = OzonCategoryAttribute.objects.filter(attribute_id=85)
    assert brand_attrs.exists()
    assert all(not attr.is_dictionary_cached for attr in brand_attrs)

    # глобальный словарь «Пол» (50920) сохраняется с category_node=None без дублирования
    gender_values = OzonDictionaryValue.objects.filter(dictionary_id=50920)
    assert gender_values.count() == 3
    assert all(val.category_node_id is None for val in gender_values)

    # зависимый словарь «Цвет товара» (50912) привязывается к конкретным категориям
    color_values = OzonDictionaryValue.objects.filter(dictionary_id=50912)
    assert color_values.count() > 0
    assert all(val.category_node_id is not None for val in color_values)

    # запоминаем количество записей и запускаем повторно для проверки идемпотентности
    counts_first = (
        OzonCategoryNode.objects.count(),
        OzonCategoryAttribute.objects.count(),
        OzonDictionaryValue.objects.count(),
    )
    call_command('sync_ozon_catalog', '--mode', 'mock', stdout=StringIO())
    counts_second = (
        OzonCategoryNode.objects.count(),
        OzonCategoryAttribute.objects.count(),
        OzonDictionaryValue.objects.count(),
    )
    assert counts_first == counts_second


@pytest.mark.django_db
def test_sync_service_skips_disabled_nodes_and_enforces_dict_limit() -> None:
    """Проверяет пропуск disabled-ветки и срабатывание предохранителя max_values_per_dict."""

    class DisabledAndLimitGateway(MockOzonClient):
        def get_category_tree(self, language: str = 'RU') -> List[OzonTreeNodeDTO]:
            return [
                OzonTreeNodeDTO(
                    description_category_id=100,
                    category_name='Активная ветка',
                    disabled=False,
                    children=[
                        OzonTreeNodeDTO(type_id=200, type_name='Кроссовки', disabled=False),
                    ],
                ),
                OzonTreeNodeDTO(
                    description_category_id=300,
                    category_name='Закрытая ветка',
                    disabled=True,
                    children=[
                        OzonTreeNodeDTO(type_id=400, type_name='Недоступный товар', disabled=False),
                    ],
                ),
            ]

        def get_category_attributes(
            self, description_category_id: int, type_id: int, language: str = 'RU'
        ) -> List[OzonAttributeDTO]:
            return [
                OzonAttributeDTO(
                    id=10097,
                    name='Цвет товара',
                    type='String',
                    dictionary_id=50912,
                    category_dependent=True,
                ),
            ]

    service = OzonCatalogSyncService(DisabledAndLimitGateway())
    # в словаре 50912 ровно 5 цветов — задаем лимит 3, чтобы сработал предохранитель
    report = service.sync_all(branches=None, sync_dictionaries=True, max_values_per_dict=3)

    assert report.categories_synced == 1
    assert report.categories_skipped_disabled == 1
    assert report.dictionaries_skipped_giant == 1
    assert OzonDictionaryValue.objects.filter(dictionary_id=50912).count() == 0
    attr = OzonCategoryAttribute.objects.get(attribute_id=10097)
    assert attr.is_dictionary_cached is False


@pytest.mark.django_db
def test_ozon_rest_api_endpoints_and_openapi_schema() -> None:
    """Проверяет три read-only эндпоинта /api/v1/ozon/ и их наличие в OpenAPI-схеме."""
    call_command('sync_ozon_catalog', '--mode', 'mock', stdout=StringIO())
    client = Client()

    # 1. Список и фильтрация категорий
    resp_all = client.get(reverse('ozon-category-list'))
    assert resp_all.status_code == 200
    assert resp_all.json()['count'] == 7

    resp_search = client.get(reverse('ozon-category-list'), {'search': 'Кроссовки'})
    assert resp_search.status_code == 200
    assert resp_search.json()['count'] == 1
    assert resp_search.json()['results'][0]['type_id'] == 95821

    resp_branch = client.get(reverse('ozon-category-list'), {'branch': 'Одежда'})
    assert resp_branch.status_code == 200
    assert resp_branch.json()['count'] == 2

    # 2. Атрибуты категории (с фильтром is_required и 404 на неизвестную)
    resp_attrs = client.get(
        reverse('ozon-category-attributes', kwargs={'description_category_id': 17036198, 'type_id': 95821}),
        {'is_required': 'true'},
    )
    assert resp_attrs.status_code == 200
    attrs_data = resp_attrs.json()['results']
    assert len(attrs_data) > 0
    assert all(item['is_required'] is True for item in attrs_data)

    resp_404 = client.get(
        reverse('ozon-category-attributes', kwargs={'description_category_id': 999999, 'type_id': 999999})
    )
    assert resp_404.status_code == 404

    # 3. Гибридный поиск словарей: закэшированный пол -> cache, бренд -> gateway
    resp_gender = client.get(
        reverse('ozon-attribute-values-search'),
        {
            'description_category_id': 17036198,
            'type_id': 95821,
            'attribute_id': 9163,
            'query': 'муж',
        },
    )
    assert resp_gender.status_code == 200
    gender_payload = resp_gender.json()
    assert gender_payload['source'] == 'cache'
    assert gender_payload['count'] == 1
    assert gender_payload['results'][0]['value'] == 'Мужской'

    resp_brand = client.get(
        reverse('ozon-attribute-values-search'),
        {
            'description_category_id': 17036198,
            'type_id': 95821,
            'attribute_id': 85,
            'query': 'nike',
        },
    )
    assert resp_brand.status_code == 200
    brand_payload = resp_brand.json()
    assert brand_payload['source'] == 'gateway'
    assert brand_payload['count'] == 1
    assert brand_payload['results'][0]['id'] == 14210

    # 4. Проверка OpenAPI-схемы
    schema_resp = client.get(reverse('schema'))
    assert schema_resp.status_code == 200
    schema_text = schema_resp.content.decode('utf-8')
    assert '/api/v1/ozon/categories/' in schema_text
    assert '/api/v1/ozon/attributes/values-search/' in schema_text


@pytest.mark.django_db
def test_catalog_state_transitions_and_partial_snapshot(client):
    """Проверяет отключение, восстановление и защиту от неполной сверки."""
    from unittest.mock import Mock

    from apps.ozon.services import OzonGatewayError

    gateway = Mock()
    service = OzonCatalogSyncService(gateway)
    branch = OzonTreeNodeDTO(
        description_category_id=12, category_name='Обувь',
        children=[OzonTreeNodeDTO(type_id=34, type_name='Кеды')],
    )
    other = OzonTreeNodeDTO(description_category_id=13, type_id=35)
    gateway.get_category_tree.return_value = [branch, other]
    service.sync_tree()
    node = OzonCategoryNode.objects.get(type_id=34)
    branch.disabled = True
    service.sync_tree()
    node.refresh_from_db()
    assert node.disabled
    keys = {'description_category_id': 12, 'type_id': 34}
    assert client.get(reverse('ozon-category-attributes', kwargs=keys)).status_code == 404
    assert client.get(reverse('ozon-attribute-values-search'), {
        **keys, 'attribute_id': 85, 'query': 'Nike',
    }).status_code == 404

    branch.disabled = False
    service.sync_tree()
    gateway.get_category_tree.return_value = [other]
    service.sync_tree()
    node.refresh_from_db()
    assert not node.disabled
    gateway.get_category_tree.return_value = []
    with pytest.raises(OzonGatewayError):
        service.sync_tree(complete_tree=True)
    node.refresh_from_db()
    assert not node.disabled
    gateway.get_category_tree.return_value = [other]
    service.sync_tree(complete_tree=True)
    node.refresh_from_db()
    assert node.disabled
