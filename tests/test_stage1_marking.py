"""Автотесты Этапа 1 для модуля цифровой маркировки (apps/marking)."""

import json
from datetime import date
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.marking.models import MarkedProduct, MarkingScan
from apps.marking.services.crpt_client import CrptClientError, ProverkaChekaClient
from apps.marking.services.crpt_extractor import extract_marking_item
from apps.marking.services.gs1_parser import parse_datamatrix


def _load_crpt_fixture(filename: str) -> dict:
    """Вспомогательная функция чтения JSON-фикстуры ЧЗ из fixtures/crpt/."""
    path = Path(settings.FIXTURES_DIR) / 'crpt' / filename
    return json.loads(path.read_text(encoding='utf-8'))


def test_gs1_parser_handles_fnc1_and_serial_with_gs_letters() -> None:
    """Проверяет разбор DataMatrix с \\u001d и защиту серийного номера, содержащего 'GS'."""
    raw = '\u001d0104603988019991215GS123TEST\u001d91EE08\u001d92CryptoTail=='
    parsed = parse_datamatrix(raw)

    assert parsed.is_valid_gs1 is True
    assert parsed.gtin == '04603988019991'
    assert parsed.barcode_ean13 == '4603988019991'
    # Важно: буквы 'GS' внутри серийного номера не должны ломаться
    assert parsed.serial == '5GS123TEST'
    assert parsed.crypto_tail == 'EE08'


def test_gs1_parser_supports_parentheses_ean13_and_zero_day() -> None:
    """Проверяет скобочный формат (01)(21)(17) с днем '00' и линейный штрихкод EAN-13."""
    paren_code = '(01)04607025148882(21)SER-777(17)260200(11)250115'
    parsed = parse_datamatrix(paren_code)

    assert parsed.is_valid_gs1 is True
    assert parsed.gtin == '04607025148882'
    assert parsed.serial == 'SER-777'
    # Для февраля 2026 года нулевой день в GS1 означает 28-е число
    assert parsed.expiration_date == date(2026, 2, 28)
    assert parsed.production_date == date(2025, 1, 15)

    ean = parse_datamatrix('4607025148882')
    assert ean.is_valid_gs1 is True
    assert ean.gtin == '04607025148882'
    assert ean.barcode_ean13 == '4607025148882'


def test_crpt_extractor_parses_all_reference_fixtures() -> None:
    """Проверяет глубокое извлечение атрибутов, очистку ТН ВЭД, заглушек '~' и warnings."""
    # 1. Обувь (INTRODUCED, без предупреждений, фото и сертификаты присутствуют)
    shoes = extract_marking_item(_load_crpt_fixture('demo_shoes_offline.json'))
    assert shoes.crpt_found is True
    assert shoes.category_cz == 'shoes'
    assert shoes.brand == 'Nike'
    assert shoes.tnvd == '6402190000'
    assert shoes.country == 'Вьетнам'
    assert len(shoes.images) == 2
    assert len(shoes.certificates) == 1
    assert shoes.warnings == []

    # 2. Парфюмерия (RETIRED + warning, но данные успешно извлечены)
    perfume = extract_marking_item(_load_crpt_fixture('demo_perfumery_offline.json'))
    assert perfume.crpt_found is True
    assert perfume.category_cz == 'perfumery'
    assert perfume.brand == 'Tom Ford'
    assert perfume.tnvd == '3303001000'
    assert any('RETIRED' in w for w in perfume.warnings)

    # 3. Реальный ответ лекарства/препарата (attrList в 3 блоках + мусорная заглушка '~')
    real_drug = extract_marking_item(_load_crpt_fixture('real_04603988013503.json'))
    assert real_drug.crpt_found is True
    assert real_drug.gtin == '04603988013503'
    assert real_drug.barcode_ean13 == '4603988013503'
    assert real_drug.country == 'РОССИЯ'
    attr_labels = {a.label for a in real_drug.attributes}
    # Атрибут 'Комплектность' со значением '~' должен быть отсеян
    assert 'Комплектность' not in attr_labels
    assert 'Показания к применению' in attr_labels
    assert 'Действующее вещество' in attr_labels
    assert len(real_drug.warnings) >= 2


@pytest.mark.django_db
def test_scan_api_supports_all_three_inputs_and_no_cache(monkeypatch) -> None:
    """Проверяет 3 режима ввода, отсутствие кэширования и накопление каталога без дублей."""
    shoes_fixture = _load_crpt_fixture('demo_shoes_offline.json')
    calls = []

    def fake_fetch(self, *, dmraw=None, gtin=None, sernum=None, image_file=None):
        calls.append({'dmraw': dmraw, 'gtin': gtin, 'sernum': sernum, 'has_file': image_file is not None})
        return shoes_fixture

    monkeypatch.setattr(ProverkaChekaClient, 'fetch', fake_fetch)

    client = Client()
    client.force_login(get_user_model().objects.create_user(username='seller'))
    scan_url = reverse('marking-scan')

    # 1. Режим raw_code
    r1 = client.post(
        scan_url,
        data=json.dumps({'raw_code': '\u001d0104603988019991215SHOESDEMO1\u001d91EE08'}),
        content_type='application/json',
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1['input_mode'] == 'raw_code'
    assert d1['crpt_found'] is True
    assert d1['product']['gtin'] == '04603988019991'
    assert d1['product']['scans_count'] == 1

    # 2. Режим gtin + sernum для того же GTIN (должен сходить в API повторно и обновить scans_count)
    r2 = client.post(
        scan_url,
        data=json.dumps({'gtin': '04603988019991', 'sernum': '5SHOESDEMO2'}),
        content_type='application/json',
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2['input_mode'] == 'manual'
    assert d2['product']['scans_count'] == 2

    # 3. Режим image_file (multipart/form-data)
    fake_img = SimpleUploadedFile('box_dm.jpg', b'\xff\xd8\xff\xe0fake-jpeg', content_type='image/jpeg')
    r3 = client.post(scan_url, data={'image_file': fake_img})
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3['input_mode'] == 'image_file'
    assert d3['product']['scans_count'] == 3

    # Проверяем: 3 запроса в API без кэша, 3 записи MarkingScan, но 1 уникальный MarkedProduct
    assert len(calls) == 3
    assert MarkingScan.objects.count() == 3
    assert MarkedProduct.objects.count() == 1


@pytest.mark.django_db
def test_scan_api_graceful_degradation_and_catalog_endpoints(monkeypatch) -> None:
    """Проверяет мягкую деградацию при ошибке ЧЗ / code=0 и работу GET-эндпоинтов."""
    client = Client()
    client.force_login(get_user_model().objects.create_user(username='seller'))
    scan_url = reverse('marking-scan')

    # Сценарий A: внешний API ЧЗ упал с сетевой ошибкой
    def fail_fetch(self, **kwargs):
        raise CrptClientError('Таймаут соединения с proverkacheka')

    monkeypatch.setattr(ProverkaChekaClient, 'fetch', fail_fetch)
    resp_err = client.post(
        scan_url,
        data=json.dumps({'raw_code': '\u001d0104607025148882215LOCALSER1'}),
        content_type='application/json',
    )
    assert resp_err.status_code == 200
    body_err = resp_err.json()
    assert body_err['crpt_found'] is False
    assert body_err['gtin'] == '04607025148882'
    assert body_err['serial'] == '5LOCALSER1'
    assert body_err['product'] is None
    assert len(body_err['warnings_json']) == 1

    # Сценарий B: внешний API вернул code=0 (код не найден в базе ЧЗ)
    monkeypatch.setattr(ProverkaChekaClient, 'fetch', lambda self, **kw: {'code': 0, 'data': {}})
    resp_not_found = client.post(
        scan_url,
        data=json.dumps({'gtin': '04607025148882', 'sernum': '5LOCALSER2'}),
        content_type='application/json',
    )
    assert resp_not_found.status_code == 200
    assert resp_not_found.json()['crpt_found'] is False

    # Сценарий C: успешный скан парфюма (RETIRED) -> появляется в каталоге и истории
    perfume_fixture = _load_crpt_fixture('demo_perfumery_offline.json')
    monkeypatch.setattr(ProverkaChekaClient, 'fetch', lambda self, **kw: perfume_fixture)
    resp_ok = client.post(
        scan_url,
        data=json.dumps({'raw_code': '\u001d0104607025148882215PERFUME01'}),
        content_type='application/json',
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()['outer_status'] == 'RETIRED'
    assert len(resp_ok.json()['warnings_json']) >= 1

    # Проверяем GET /products/, /products/<gtin>/ и /scans/
    list_resp = client.get(reverse('marking-product-list'), {'category_cz': 'perfumery', 'search': 'Tom Ford'})
    assert list_resp.status_code == 200
    assert list_resp.json()['count'] == 1

    detail_resp = client.get(reverse('marking-product-detail', kwargs={'gtin': '04607025148882'}))
    assert detail_resp.status_code == 200
    assert detail_resp.json()['brand'] == 'Tom Ford'

    scans_resp = client.get(reverse('marking-scan-list'))
    assert scans_resp.status_code == 200
    assert scans_resp.json()['count'] == 3


@pytest.mark.django_db
def test_scan_api_rejects_invalid_payloads() -> None:
    """Проверяет валидацию 400 Bad Request при пустом теле или неполной паре gtin/sernum."""
    client = Client()
    client.force_login(get_user_model().objects.create_user(username='seller'))
    scan_url = reverse('marking-scan')

    r_empty = client.post(scan_url, data=json.dumps({}), content_type='application/json')
    assert r_empty.status_code == 400

    r_half = client.post(
        scan_url,
        data=json.dumps({'gtin': '04607025148882'}),
        content_type='application/json',
    )
    assert r_half.status_code == 400


@pytest.mark.django_db(transaction=True)
def test_concurrent_product_creation():
    """Два параллельных скана создают один товар и сохраняют оба обновления."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connections, transaction

    from apps.marking.schemas import NormalizedMarkingItem
    from apps.marking.services import MarkingScanService

    start = Barrier(2)

    def save_product(fields):
        """Записывает результат в отдельном соединении потока."""
        try:
            item = NormalizedMarkingItem(gtin='04603988019991', crpt_found=True, **fields)
            start.wait(timeout=5)
            with transaction.atomic():
                MarkingScanService()._upsert_marked_product(item)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(save_product, [{'brand': 'Nike'}, {'product_name': 'Кеды'}]))
    product = MarkedProduct.objects.get()
    assert (product.brand, product.product_name, product.scans_count) == ('Nike', 'Кеды', 2)


@pytest.mark.django_db
def test_scan_ownership_and_personal_counts(client, django_user_model, monkeypatch):
    """Проверяет доступ гостей, чужие сканы, подмену владельца и общий GTIN."""
    scan_url = reverse('marking-scan')
    history = reverse('marking-scan-list')
    catalog = reverse('marking-product-list')
    gtin = '04607025148882'
    detail = reverse('marking-product-detail', kwargs={'gtin': gtin})
    for url in (catalog, detail, history):
        assert client.get(url).status_code == 403
    assert client.post(scan_url).status_code == 403

    first = django_user_model.objects.create_user(username='first')
    second = django_user_model.objects.create_user(username='second')
    MarkingScan.objects.create(serial='legacy')
    perfume = _load_crpt_fixture('demo_perfumery_offline.json')
    monkeypatch.setattr(ProverkaChekaClient, 'fetch', lambda self, **kw: perfume)
    client.force_login(first)
    payload = {'gtin': gtin, 'sernum': 'ABC123', 'owner': second.pk}
    original = client.post(scan_url, payload).json()
    assert MarkingScan.objects.get(pk=original['id']).owner == first
    client.force_login(second)
    assert client.get(history).json()['count'] == 0
    assert client.get(catalog).json()['count'] == 0
    assert client.get(detail).status_code == 404
    own = client.post(scan_url, payload).json()
    assert own['product']['scans_count'] == 1
    assert client.get(detail).json()['scans_count'] == 1
    assert client.get(catalog).json()['results'][0]['scans_count'] == 1
    results = client.get(history).json()['results']
    assert [row['id'] for row in results] == [own['id']]
    assert results[0]['product']['scans_count'] == 1


@pytest.mark.django_db
def test_session_login_and_scan_limit(client, django_user_model, monkeypatch):
    """Проверяет вход через форму DRF и отказ до обращения к ЧЗ сверх лимита."""
    from django.core.cache import cache
    from rest_framework.throttling import ScopedRateThrottle

    cache.clear()
    monkeypatch.setattr(ScopedRateThrottle, 'THROTTLE_RATES', {'marking_scan': '1/min'})
    credentials = {'username': 'tester', 'password': 'local-test-only'}
    django_user_model.objects.create_user(**credentials)
    assert client.get('/api-auth/login/').status_code == 200
    assert client.post('/api-auth/login/', credentials).status_code == 302
    assert client.get(reverse('marking-scan-list')).status_code == 200
    url = reverse('marking-scan')
    assert client.post(url, {}).status_code == 400
    assert client.post(url, {}).status_code == 429
    cache.clear()
