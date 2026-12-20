"""Парсер кодов маркировки GS1 DataMatrix («Честный ЗНАК») и штрихкодов EAN."""

import calendar
import re
from datetime import date, datetime
from typing import Optional

from ..schemas import ParsedGS1Data

# Управляющий разделитель GS (Group Separator / FNC1, ASCII 29)
GS_CHAR = '\u001d'


def _parse_yymmdd(date_str: str) -> Optional[date]:
    """
    Разбирает дату формата YYMMDD по спецификации GS1.

    Если день указан как '00', по стандарту GS1 берется последний день
    соответствующего месяца.

    Args:
        date_str: Шестизначная строка даты (YYMMDD).

    Returns:
        Optional[date]: Объект даты или None при некорректном формате.
    """
    if not date_str or len(date_str) != 6 or not date_str.isdigit():
        return None

    try:
        yy = int(date_str[0:2])
        mm = int(date_str[2:4])
        dd = int(date_str[4:6])

        # Определяем век относительно текущего года (правило GS1 ±50 лет)
        current_year = datetime.now().year
        century = (current_year // 100) * 100
        full_year = century + yy if (century + yy) <= current_year + 50 else (century - 100) + yy

        if dd == 0:
            # Нулевой день в GS1 означает конец указанного месяца
            _, last_day = calendar.monthrange(full_year, mm)
            dd = last_day

        return date(full_year, mm, dd)
    except ValueError:
        return None


def _gtin_to_ean13(gtin: Optional[str]) -> Optional[str]:
    """
    Преобразует 14-значный GTIN с ведущим нулем в 13-значный штрихкод EAN-13.

    Args:
        gtin: Строка GTIN из 14 цифр.

    Returns:
        Optional[str]: 13-значный EAN-13 или None, если преобразование неприменимо.
    """
    if gtin and len(gtin) == 14 and gtin.isdigit() and gtin.startswith('0'):
        return gtin[1:]
    return None


def parse_datamatrix(raw_code: str) -> ParsedGS1Data:
    """
    Разбирает сырую строку GS1 DataMatrix или линейный штрихкод EAN/GTIN.

    Поддерживает:
    - EAN-8 / EAN-12 / EAN-13 / GTIN-14 (дополняются слева нулями до 14 цифр);
    - человекочитаемый формат со скобками `(01)...(21)...(17)...`;
    - потоковый формат ГИС МТ с разделителем FNC1 (`\\x1d`, `\\u001d`, `<GS>`, `[GS]`)
      или без него.

    Args:
        raw_code: Необработанная строка, полученная со сканера или введенная вручную.

    Returns:
        ParsedGS1Data: Типизированный результат разбора с извлеченными AI-полями.
    """
    # Убираем только пробелы/переносы по краям, сохраняя внутренний управляющий \u001d
    cleaned = (raw_code or '').strip(' \t\r\n')
    result = ParsedGS1Data(raw_code=cleaned)

    if not cleaned:
        return result

    # 1. Простой числовой штрихкод (EAN-8, UPC-12, EAN-13, GTIN-14)
    if cleaned.isdigit() and len(cleaned) in (8, 12, 13, 14):
        result.gtin = cleaned.zfill(14)
        result.barcode_ean13 = _gtin_to_ean13(result.gtin)
        result.is_valid_gs1 = True
        return result

    # 2. Формат с круглыми скобками Application Identifiers: (01)...(21)...
    if '(' in cleaned and ')' in cleaned:
        ai_matches = re.findall(r'\((\d{2,4})\)([^()]+)', cleaned)
        if ai_matches:
            for ai, val in ai_matches:
                val = val.strip()
                if ai == '01' and len(val) == 14 and val.isdigit():
                    result.gtin = val
                    result.barcode_ean13 = _gtin_to_ean13(val)
                elif ai == '21':
                    result.serial = val
                elif ai == '17':
                    result.expiration_date = _parse_yymmdd(val[:6])
                elif ai == '11':
                    result.production_date = _parse_yymmdd(val[:6])
                elif ai == '10':
                    result.batch_lot = val
                elif ai in ('91', '92', '93'):
                    result.crypto_tail = val
            if result.gtin:
                result.is_valid_gs1 = True
                return result

    # 3. Потоковый формат «Честный ЗНАК»: приводим только явные маркеры разделителя FNC1
    # ВАЖНО: не заменяем голую подстроку "GS", чтобы не повредить серийные номера с буквами GS
    normalized = (
        cleaned.replace('\x1d', GS_CHAR)
        .replace('<GS>', GS_CHAR)
        .replace('[GS]', GS_CHAR)
    )

    # Извлекаем AI (01) — GTIN-14 (всегда фиксированной длины 14 цифр)
    gtin_match = re.search(rf'(?:^|{GS_CHAR})01(\d{{14}})', normalized)
    if gtin_match:
        result.gtin = gtin_match.group(1)
        result.barcode_ean13 = _gtin_to_ean13(result.gtin)
        result.is_valid_gs1 = True
    else:
        # Фолбэк: строка начинается прямо с 14 цифр без префикса 01
        raw_14_match = re.match(rf'^(?:{GS_CHAR})?(\d{{14}})$', normalized)
        if raw_14_match:
            result.gtin = raw_14_match.group(1)
            result.barcode_ean13 = _gtin_to_ean13(result.gtin)
            result.is_valid_gs1 = True

    # Выделяем хвост строки после блока 01<14_цифр> для надежного поиска остальных AI
    tail = normalized[gtin_match.end():] if gtin_match else normalized

    # Извлекаем AI (21) — серийный номер (до разделителя FNC1 либо начала криптохвоста 91/92/93)
    serial_match = re.search(
        rf'(?:^|{GS_CHAR})21([^{GS_CHAR}]+?)(?:{GS_CHAR}|17\d{{6}}|11\d{{6}}|91[A-Za-z0-9]{{4}}|92|93|$)',
        tail,
    )
    if serial_match:
        result.serial = serial_match.group(1)

    # Извлекаем AI (17) — срок годности и AI (11) — дата производства
    exp_match = re.search(rf'(?:^|{GS_CHAR})17(\d{{2}}(?:0[1-9]|1[0-2])(?:0[0-9]|[12][0-9]|3[01]))', tail)
    if not exp_match and not serial_match:
        exp_match = re.search(r'17(\d{2}(?:0[1-9]|1[0-2])(?:0[0-9]|[12][0-9]|3[01]))', tail)
    if exp_match:
        result.expiration_date = _parse_yymmdd(exp_match.group(1))

    prod_match = re.search(rf'(?:^|{GS_CHAR})11(\d{{2}}(?:0[1-9]|1[0-2])(?:0[0-9]|[12][0-9]|3[01]))', tail)
    if prod_match:
        result.production_date = _parse_yymmdd(prod_match.group(1))

    # Извлекаем AI (10) — номер партии
    batch_match = re.search(rf'(?:^|{GS_CHAR})10([^{GS_CHAR}]{{1,20}})', tail)
    if batch_match:
        result.batch_lot = batch_match.group(1)

    # Извлекаем AI (91/92/93) — криптохвост проверки подлинности
    crypto_match = re.search(rf'(?:^|{GS_CHAR})(9[123])([^{GS_CHAR}]+)', tail)
    if crypto_match:
        result.crypto_tail = crypto_match.group(2)

    return result
