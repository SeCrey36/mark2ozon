"""Сервис гибридного поиска значений справочников Ozon (кэш БД + поиск через API)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from apps.ozon.models import OzonCategoryAttribute, OzonDictionaryValue
from apps.ozon.services.gateway import OzonGateway, get_ozon_gateway
from apps.ozon.services.sync_service import SKIPPED_GIANT_ATTRIBUTE_IDS


class OzonDictionarySearchService:
    """
    Ищет допустимые значения атрибута Ozon с минимальным числом внешних вызовов.

    Для небольших закэшированных словарей (Пол, Цвет, Страна, Сезон, Материал)
    поиск выполняется локально в БД (`source='cache'`). Для гигантских словарей
    (например, «Бренд», `attribute_id=85`) или незакэшированных атрибутов
    запрос прозрачно проксируется в шлюз OzonGateway (`source='gateway'`).
    """

    def __init__(self, gateway: Optional[OzonGateway] = None) -> None:
        """
        Инициализирует сервис поиска.

        Args:
            gateway: Экземпляр OzonGateway (по умолчанию создается через get_ozon_gateway).
        """
        self._gateway = gateway

    @property
    def gateway(self) -> OzonGateway:
        """Лениво инициализирует шлюз только если реально нужен внешний поиск."""
        if self._gateway is None:
            self._gateway = get_ozon_gateway()
        return self._gateway

    def search_values(
        self,
        *,
        description_category_id: int,
        type_id: int,
        attribute_id: int,
        query: str = '',
        limit: int = 20,
    ) -> Dict[str, Any]:
        """
        Выполняет гибридный поиск значений словаря для указанного атрибута категории.

        Args:
            description_category_id: ID категории Ozon.
            type_id: ID типа товара Ozon.
            attribute_id: ID атрибута (например, 85 — Бренд, 10097 — Цвет товара).
            query: Строка поиска (пустая строка возвращает первые limit значений).
            limit: Максимальное количество элементов в ответе.

        Returns:
            Dict[str, Any]: Словарь с полями source, attribute_id, dictionary_id, count, results.
        """
        cleaned_query = (query or '').strip()

        attr = (
            OzonCategoryAttribute.objects.select_related('category_node')
            .filter(
                category_node__description_category_id=description_category_id,
                category_node__type_id=type_id,
                attribute_id=attribute_id,
            )
            .first()
        )

        # гигантские словари, отсутствующие в БД атрибуты и незакэшированные словари идут в шлюз
        should_use_gateway = (
            attribute_id in SKIPPED_GIANT_ATTRIBUTE_IDS
            or attr is None
            or not attr.is_dictionary_cached
            or attr.dictionary_id <= 0
        )

        if not should_use_gateway and attr is not None:
            scope_node = attr.category_node if attr.category_dependent else None
            base_qs = OzonDictionaryValue.objects.filter(
                dictionary_id=attr.dictionary_id,
                category_node=scope_node,
            )

            # если кэш для этой области внезапно пуст — безопасно переключаемся на шлюз
            if base_qs.exists():
                if cleaned_query:
                    # фильтруем в python, т.к. sqlite LIKE регистрозависим для кириллицы
                    needle = cleaned_query.lower()
                    items = [
                        item
                        for item in base_qs.order_by('value')
                        if needle in item.value.lower()
                    ][:limit]
                else:
                    items = list(base_qs.order_by('value')[:limit])
                results: List[Dict[str, Any]] = [
                    {
                        'id': item.value_id,
                        'value': item.value,
                        'info': item.info,
                        'picture': item.picture,
                    }
                    for item in items
                ]
                return {
                    'source': 'cache',
                    'attribute_id': attribute_id,
                    'dictionary_id': attr.dictionary_id,
                    'count': len(results),
                    'results': results,
                }

        gateway_items = self.gateway.search_attribute_values(
            description_category_id=description_category_id,
            type_id=type_id,
            attribute_id=attribute_id,
            value=cleaned_query,
            limit=limit,
        )
        results = [item.model_dump() for item in gateway_items]
        return {
            'source': 'gateway',
            'attribute_id': attribute_id,
            'dictionary_id': attr.dictionary_id if attr is not None else 0,
            'count': len(results),
            'results': results,
        }
