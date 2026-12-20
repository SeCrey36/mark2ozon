"""Оркестратор сканирования маркировки: GS1 -> API ЧЗ -> БД (MarkedProduct + MarkingScan)."""

import logging
from typing import Any, BinaryIO, Dict, Optional, Tuple, Union

from django.db import transaction
from django.db.models import F

from ..models import MarkedProduct, MarkingScan, build_seo_slug
from ..schemas import NormalizedMarkingItem, ParsedGS1Data
from .crpt_client import CrptClientError, ProverkaChekaClient
from .crpt_extractor import extract_marking_item
from .gs1_parser import parse_datamatrix

logger = logging.getLogger(__name__)


class MarkingScanService:
    """
    Сервис полного цикла обработки скана маркировки (без кэширования запросов к ЧЗ).

    Выполняет локальный разбор GS1, живой запрос в ProverkaCheka, глубокое
    извлечение атрибутов и сохранение результата в нормализованные таблицы БД.
    """

    def __init__(self, crpt_client: Optional[ProverkaChekaClient] = None) -> None:
        """
        Инициализирует оркестратор с поддержкой инъекции клиента ЧЗ для тестов.

        Args:
            crpt_client: Экземпляр HTTP-клиента ProverkaCheka (по умолчанию штатный).
        """
        self.crpt_client = crpt_client or ProverkaChekaClient()

    def _upsert_marked_product(self, item: NormalizedMarkingItem) -> Optional[MarkedProduct]:
        """
        Создает или обновляет общую карточку товара по GTIN при успешном ответе ЧЗ.

        Если данные из ЧЗ не получены (мягкая деградация), не создает пустую
        заглушку, но привязывает скан к уже существующему в БД товару.

        Args:
            item: Нормализованный паспорт товара.

        Returns:
            Optional[MarkedProduct]: Объект товара из каталога или None.
        """
        if not item.gtin:
            return None

        if not item.crpt_found:
            # При недоступности ЧЗ привязываем к уже накопленному товару, если он есть
            return MarkedProduct.objects.filter(gtin=item.gtin).first()

        existing = MarkedProduct.objects.filter(gtin=item.gtin).first()
        attrs_dump = [attr.model_dump() for attr in item.attributes]
        certs_dump = [cert.model_dump() for cert in item.certificates]

        if existing is None:
            # Создаем новую запись товара с уникальным SEO-slug
            return MarkedProduct.objects.create(
                gtin=item.gtin,
                slug=build_seo_slug(item.product_name, item.gtin),
                barcode_ean13=item.barcode_ean13 or '',
                product_name=item.product_name,
                brand=item.brand,
                category_cz=item.category_cz,
                tnvd=item.tnvd,
                country=item.country,
                attributes_json=attrs_dump,
                images_json=item.images,
                certs_json=certs_dump,
                scans_count=1,
            )

        # Обновляем только непустые поля, чтобы не затереть уже накопленные данные
        if item.barcode_ean13:
            existing.barcode_ean13 = item.barcode_ean13
        if item.product_name:
            existing.product_name = item.product_name
        if item.brand:
            existing.brand = item.brand
        if item.category_cz:
            existing.category_cz = item.category_cz
        if item.tnvd:
            existing.tnvd = item.tnvd
        if item.country:
            existing.country = item.country
        if attrs_dump:
            existing.attributes_json = attrs_dump
        if item.images:
            existing.images_json = item.images
        if certs_dump:
            existing.certs_json = certs_dump

        # Атомарный инкремент счетчика сканирований в БД (защита от гонок)
        existing.scans_count = F('scans_count') + 1
        existing.save()
        existing.refresh_from_db()
        return existing

    def process_scan(
        self,
        *,
        raw_code: Optional[str] = None,
        gtin: Optional[str] = None,
        sernum: Optional[str] = None,
        image_file: Optional[Union[BinaryIO, Tuple[str, bytes, str]]] = None,
    ) -> MarkingScan:
        """
        Выполняет полный цикл обработки скана и сохраняет событие в базу данных.

        Всегда обращается к внешнему API ЧЗ (без кэша). При сетевой ошибке
        выполняет мягкую деградацию: сохраняет локально распарсенный GTIN/serial
        и возвращает скан с предупреждением вместо HTTP 500.

        Args:
            raw_code: Сырая строка DataMatrix или штрихкод EAN.
            gtin: Код GTIN при ручном вводе.
            sernum: Серийный номер при ручном вводе.
            image_file: Загруженное изображение DataMatrix-кода.

        Returns:
            MarkingScan: Сохраненная в БД запись о сканировании.
        """
        parsed_gs1: Optional[ParsedGS1Data] = None
        input_mode = MarkingScan.InputMode.RAW_CODE

        if image_file is not None:
            input_mode = MarkingScan.InputMode.IMAGE_FILE
        elif raw_code:
            input_mode = MarkingScan.InputMode.RAW_CODE
            parsed_gs1 = parse_datamatrix(raw_code)
        elif gtin and sernum:
            input_mode = MarkingScan.InputMode.MANUAL
            clean_gtin = gtin.strip().zfill(14) if gtin.strip().isdigit() else gtin.strip()
            ean13 = clean_gtin[1:] if (len(clean_gtin) == 14 and clean_gtin.startswith('0')) else None
            parsed_gs1 = ParsedGS1Data(
                raw_code=f'{clean_gtin}:{sernum.strip()}',
                gtin=clean_gtin,
                barcode_ean13=ean13,
                serial=sernum.strip(),
                is_valid_gs1=clean_gtin.isdigit() and len(clean_gtin) == 14,
            )

        raw_response: Dict[str, Any] = {}
        client_error_msg: Optional[str] = None

        # Всегда опрашиваем внешний API без кэширования
        try:
            raw_response = self.crpt_client.fetch(
                dmraw=raw_code if input_mode == MarkingScan.InputMode.RAW_CODE else None,
                gtin=gtin if input_mode == MarkingScan.InputMode.MANUAL else None,
                sernum=sernum if input_mode == MarkingScan.InputMode.MANUAL else None,
                image_file=image_file if input_mode == MarkingScan.InputMode.IMAGE_FILE else None,
            )
        except CrptClientError as exc:
            client_error_msg = str(exc)
            logger.warning('Мягкая деградация сканирования ЧЗ: %s', client_error_msg)

        # Нормализуем ответ ЧЗ + локальные данные GS1 в единый DTO
        normalized_item = extract_marking_item(
            raw_response if not client_error_msg else None,
            parsed_gs1=parsed_gs1,
        )
        if client_error_msg:
            normalized_item.warnings = [
                f'Ошибка обращения к API «Честный ЗНАК»: {client_error_msg}'
            ]

        # Фиксируем товар и событие сканирования в единой транзакции БД
        with transaction.atomic():
            product = self._upsert_marked_product(normalized_item)
            scan = MarkingScan.objects.create(
                product=product,
                input_mode=input_mode,
                raw_code=raw_code or '',
                gtin=normalized_item.gtin or '',
                serial=normalized_item.serial or '',
                status_cz=normalized_item.status_cz,
                outer_status=normalized_item.outer_status,
                withdraw_reason=normalized_item.withdraw_reason,
                crpt_found=normalized_item.crpt_found,
                warnings_json=normalized_item.warnings,
                normalized_json=normalized_item.model_dump(mode='json'),
                raw_crpt_response=raw_response,
            )

        return scan
