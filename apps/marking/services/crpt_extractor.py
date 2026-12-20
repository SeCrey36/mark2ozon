"""Глубокий экстрактор ответа API «Честный ЗНАК» в нормализованный DTO."""

import re
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from ..schemas import (
    MarkingAttributeDTO,
    MarkingCertificateDTO,
    NormalizedMarkingItem,
    ParsedGS1Data,
)

# Справочник числовых кодов стран эмитентов ЕАЭС по спецификации API ЧЗ
EAEU_COUNTRY_MAP: Dict[int, str] = {
    1: 'Республика Армения',
    2: 'Республика Беларусь',
    3: 'Республика Казахстан',
    4: 'Кыргызская Республика',
    5: 'Россия',
}

# Значения-заглушки из Национального каталога (например, "~" в реальном ответе), которые игнорируем
EMPTY_PLACEHOLDERS: Set[str] = {
    '',
    '-',
    '--',
    '~',
    '—',
    'н/д',
    'нет данных',
    'none',
    'null',
}

# Возможные названия атрибутов бренда/производителя в карточках ЧЗ
_BRAND_LABELS: Tuple[str, ...] = (
    'бренд',
    'товарный знак / бренд',
    'товарный знак',
    'торговая марка',
    'производитель',
)

# Возможные названия атрибутов страны производства в карточках ЧЗ
_COUNTRY_LABELS: Tuple[str, ...] = (
    'страна производства',
    'страна-изготовитель',
    'страна изготовитель',
    'страна происхождения',
)


def _clean_text(value: Any) -> str:
    """
    Очищает текстовое значение от лишних пробелов и отсеивает заглушки вроде '~'.

    Args:
        value: Исходное значение из JSON ответа ЧЗ.

    Returns:
        str: Очищенная строка или пустая строка, если значение неинформативно.
    """
    if value is None:
        return ''
    text = re.sub(r'\s+', ' ', str(value)).strip()
    if text.lower() in EMPTY_PLACEHOLDERS:
        return ''
    return text


def _clean_tnvd(value: Any) -> str:
    """
    Нормализует код ТН ВЭД ЕАЭС, удаляя пробелы и нецифровые разделители.

    Args:
        value: Исходный код ТН ВЭД (например, '6402 19 00 00').

    Returns:
        str: Слитный цифровой код (например, '6402190000') или пустая строка.
    """
    text = _clean_text(value)
    return re.sub(r'\s+', '', text) if text else ''


def _parse_crpt_date(value: Any) -> Optional[datetime]:
    """
    Разбирает дату из ответа ЧЗ (Unix ms, Unix sec или ISO-строку).

    Args:
        value: Метка времени или строковое представление даты.

    Returns:
        Optional[datetime]: Объект datetime в UTC или None, если дата не распознана.
    """
    if value is None or value == '':
        return None

    if isinstance(value, (int, float)):
        try:
            # Значения > 10^11 соответствуют миллисекундам (стандарт ответа ProverkaCheka)
            seconds = value / 1000.0 if value > 100_000_000_000 else float(value)
            return datetime.fromtimestamp(seconds, tz=dt_timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None

    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            return _parse_crpt_date(int(cleaned))
        try:
            return datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
        except ValueError:
            return None

    return None


def _build_warnings(payload: Dict[str, Any], screen_items: List[Dict[str, Any]]) -> List[str]:
    """
    Формирует человекочитаемый список предупреждений по статусам кода в ЧЗ.

    Важно: статусы RETIRED или expired не блокируют создание карточки в системе,
    а лишь фиксируются как предупреждения для продавца.

    Args:
        payload: Распакованный словарь data.json ответа ЧЗ.
        screen_items: Список экранных карточек screen.items.

    Returns:
        List[str]: Список уникальных текстовых предупреждений.
    """
    warnings: List[str] = []

    outer_status = _clean_text(payload.get('outerStatus')).upper()
    status_cz = _clean_text(payload.get('status')).lower()

    if outer_status in ('RETIRED', 'WRITTEN_OFF', 'WITHDRAWN', 'DISAGGREGATED'):
        warnings.append(f'Код маркировки уже выведен из оборота ({outer_status}).')
    elif outer_status == 'OFD_RETAIL_ERROR':
        warnings.append('Зафиксирована розничная ошибка ОФД по статусу кода (OFD_RETAIL_ERROR).')

    if status_cz == 'expired':
        warnings.append('По данным «Честного ЗНАКа» срок годности экземпляра истек.')
    elif status_cz == 'item_sold_receipt':
        warnings.append('Товар уже числится проданным по кассовому чеку (item_sold_receipt).')

    if payload.get('isBlocked') is True:
        warnings.append('Код маркировки помечен как заблокированный в системе ЧЗ.')
    if payload.get('wrongDocs') is True:
        warnings.append('Выявлено несоответствие разрешительной документации в ЧЗ.')

    # Дополнительно проверяем statusCard внутри main_card
    for item in screen_items:
        if not isinstance(item, dict):
            continue
        status_card = item.get('statusCard')
        if isinstance(status_card, dict):
            stype = _clean_text(status_card.get('statusType')).lower()
            stitle = _clean_text(status_card.get('title'))
            if stype in ('wrong', 'warning', 'error') and stitle:
                warnings.append(f'Статус карточки ЧЗ: {stitle}')

    # Удаляем дубликаты с сохранением исходного порядка
    return list(dict.fromkeys(warnings))


def extract_marking_item(
    raw_response: Optional[Dict[str, Any]],
    parsed_gs1: Optional[ParsedGS1Data] = None,
) -> NormalizedMarkingItem:
    """
    Извлекает и очищает структурированный паспорт товара из сырого ответа API ЧЗ.

    Учитывает нестабильность структуры ответа ProverkaCheka: извлекает данные
    из data.json или напрямую из data, собирает attrList из нескольких типов
    блоков screen.items (attributes_card, attributes, instruction, pharmacy_search),
    отсеивает пустышки и дополняет локально распарсенными полями GS1.

    Args:
        raw_response: Полный JSON-словарь ответа API маркировки (или None при сбое сети).
        parsed_gs1: Результат локального разбора GS1 DataMatrix (для фолбэка и дополнения).

    Returns:
        NormalizedMarkingItem: Единый нормализованный объект товара для БД и нормалайзера.
    """
    local_gtin = parsed_gs1.gtin if parsed_gs1 else None
    local_ean13 = parsed_gs1.barcode_ean13 if parsed_gs1 else None
    local_serial = parsed_gs1.serial if parsed_gs1 else None

    if not raw_response or not isinstance(raw_response, dict):
        return NormalizedMarkingItem(
            gtin=local_gtin,
            barcode_ean13=local_ean13,
            serial=local_serial,
            warnings=['Данные из API «Честного ЗНАКа» не получены; использован только локальный GS1-разбор.'],
            crpt_found=False,
        )

    code_flag = raw_response.get('code')
    data_block = raw_response.get('data') or {}

    # Защитное извлечение: полезные поля могут лежать в data.json либо сразу в data
    if isinstance(data_block, dict) and isinstance(data_block.get('json'), dict):
        payload = data_block['json']
    elif isinstance(data_block, dict):
        payload = data_block
    else:
        payload = {}

    if code_flag != 1 or not payload:
        return NormalizedMarkingItem(
            gtin=local_gtin,
            barcode_ean13=local_ean13,
            serial=local_serial,
            warnings=['Код маркировки не найден в API «Честного ЗНАКа» (code != 1).'],
            crpt_found=False,
        )

    # Определяем итоговые идентификаторы (приоритет у ЧЗ, затем локальный GS1)
    gtin = _clean_text(payload.get('gtin')) or local_gtin
    if gtin and len(gtin) == 13 and gtin.isdigit():
        gtin = gtin.zfill(14)
    barcode_ean13 = gtin[1:] if (gtin and len(gtin) == 14 and gtin.startswith('0')) else local_ean13
    serial = _clean_text(payload.get('serial')) or local_serial

    screen_items = (payload.get('screen') or {}).get('items') or []
    if not isinstance(screen_items, list):
        screen_items = []

    attributes: List[MarkingAttributeDTO] = []
    seen_attrs: Set[Tuple[str, str]] = set()
    chips: List[Dict[str, str]] = []
    images: List[str] = []
    seen_images: Set[str] = set()
    certificates: List[MarkingCertificateDTO] = []

    tnvd = _clean_tnvd(payload.get('tnvd'))
    brand = ''
    country = ''

    def _add_attr(label_raw: Any, value_raw: Any, source_block: str) -> None:
        """Внутренний хелпер для очистки и дедупликации атрибута."""
        nonlocal tnvd, brand, country
        label = _clean_text(label_raw)
        value = _clean_text(value_raw)
        if not label or not value:
            return

        key = (label.lower(), value.lower())
        if key in seen_attrs:
            return
        seen_attrs.add(key)

        attributes.append(
            MarkingAttributeDTO(label=label, value=value, source_block=source_block)
        )

        # Выцепляем ключевые сквозные поля, если они не заполнены на верхнем уровне
        label_low = label.lower()
        if not brand and label_low in _BRAND_LABELS:
            brand = value
        if not country and label_low in _COUNTRY_LABELS:
            country = value
        if not tnvd and 'тн вэд' in label_low:
            tnvd = _clean_tnvd(value)

    # Проходим по всем экранным карточкам ответа Национального каталога
    for block in screen_items:
        if not isinstance(block, dict):
            continue
        item_type = _clean_text(block.get('itemType')) or 'unknown'

        # 1. Короткие теги из main_card.chips
        if isinstance(block.get('chips'), list):
            for chip in block['chips']:
                if not isinstance(chip, dict):
                    continue
                chip_type = _clean_text(chip.get('chipType'))
                chip_val = _clean_text(chip.get('value'))
                if chip_val:
                    chips.append({'type': chip_type, 'value': chip_val})
                    if not brand and chip_type == 'brand':
                        brand = chip_val
                    if not country and chip_type == 'country':
                        country = chip_val

        # 2. Фотографии из group_card.images
        if isinstance(block.get('images'), list):
            for img_url in block['images']:
                clean_url = _clean_text(img_url)
                if clean_url and clean_url not in seen_images:
                    seen_images.add(clean_url)
                    images.append(clean_url)

        # 3. Атрибуты из attributes_card / attributes / instruction
        if isinstance(block.get('attrList'), list):
            for attr in block['attrList']:
                if isinstance(attr, dict):
                    _add_attr(attr.get('label'), attr.get('value'), item_type)

        # 4. Специфический аптечный блок pharmacy_search (встречается для лекарств/БАД)
        if isinstance(block.get('pharmacyData'), dict):
            pdata = block['pharmacyData']
            _add_attr('Действующее вещество', pdata.get('activeSubstance'), item_type)
            _add_attr('Форма выпуска', pdata.get('form'), item_type)
            _add_attr('Дозировка', pdata.get('dosage'), item_type)
            _add_attr('Количество в упаковке', pdata.get('quantity'), item_type)

        # 5. Сертификаты и декларации соответствия из doc_links
        if isinstance(block.get('certDocList'), list):
            for cert in block['certDocList']:
                if not isinstance(cert, dict):
                    continue
                cert_num = _clean_text(cert.get('number'))
                cert_type = _clean_text(cert.get('certDocType'))
                cert_date = _clean_text(cert.get('date'))
                if cert_num or cert_type:
                    certificates.append(
                        MarkingCertificateDTO(
                            cert_type=cert_type,
                            number=cert_num,
                            date=cert_date,
                        )
                    )

    # Если страна не нашлась в атрибутах/чипсах — берем по коду страны ЕАЭС верхнего уровня
    if not country and isinstance(payload.get('country'), int):
        country = EAEU_COUNTRY_MAP.get(payload['country'], '')

    product_name = _clean_text(payload.get('productName'))
    if not product_name:
        # Фолбэк: пробуем взять заголовок из main_card
        for block in screen_items:
            if isinstance(block, dict) and block.get('itemType') == 'main_card':
                product_name = _clean_text(block.get('title'))
                if product_name:
                    break

    warnings = _build_warnings(payload, screen_items)

    return NormalizedMarkingItem(
        gtin=gtin,
        barcode_ean13=barcode_ean13,
        serial=serial,
        product_name=product_name,
        brand=brand,
        category_cz=_clean_text(payload.get('category')),
        tnvd=tnvd,
        country=country,
        emission_type=_clean_text(payload.get('emissionType')),
        pack_type=_clean_text(payload.get('packType')),
        status_cz=_clean_text(payload.get('status')),
        outer_status=_clean_text(payload.get('outerStatus')),
        withdraw_reason=_clean_text(payload.get('withdrawReason')),
        produced_date=_parse_crpt_date(payload.get('producedDate')),
        introduced_date=_parse_crpt_date(payload.get('introducedDate')),
        expire_date=_parse_crpt_date(payload.get('expireDate')),
        attributes=attributes,
        chips=chips,
        images=images,
        certificates=certificates,
        warnings=warnings,
        crpt_found=True,
    )
