"""Сервис синхронизации дерева категорий, атрибутов и небольших словарей Ozon."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from django.db import transaction

from apps.ozon.models import OzonCategoryAttribute, OzonCategoryNode, OzonDictionaryValue
from apps.ozon.schemas import OzonTreeNodeDTO
from apps.ozon.services.gateway import OzonGateway, OzonGatewayError

logger = logging.getLogger(__name__)

# Атрибуты с гигантскими справочниками (сотни тысяч записей) — не выкачиваются целиком
SKIPPED_GIANT_ATTRIBUTE_IDS: frozenset[int] = frozenset({85})  # 85 — «Бренд»

# Предохранитель по количеству значений в одном словаре при локальном кэшировании
DEFAULT_MAX_DICT_VALUES = 500

# Целевые ветки каталога для MVP (Обувь, Одежда, Парфюмерия, БАДы)
DEFAULT_TARGET_BRANCHES: Tuple[str, ...] = (
    'Обувь',
    'Одежда',
    'Парфюмерия',
    'Биологически активные добавки',
)


@dataclass
class OzonSyncReport:
    """Сводные счетчики выполненной синхронизации справочников Ozon."""

    categories_synced: int = 0
    categories_skipped_disabled: int = 0
    attributes_synced: int = 0
    dictionary_values_synced: int = 0
    dictionaries_skipped_giant: int = 0


@dataclass
class _CollectedLeaf:
    """Внутреннее представление листового узла при рекурсивном обходе дерева."""

    description_category_id: int
    type_id: int
    category_name: str
    type_name: str
    root_category_name: str
    full_path: str
    parent_chain: List[str]
    disabled: bool


class OzonCatalogSyncService:
    """
    Оркестратор идемпотентной загрузки каталога Ozon в локальные таблицы БД.

    Выполняет три шага:
    1. Обход дерева категорий и сохранение активных листовых пар (category_id, type_id);
    2. Загрузка схемы атрибутов для целевых веток каталога;
    3. Постраничная выгрузка небольших словарей с отсечкой гигантских (в т.ч. «Бренд»).
    """

    def __init__(self, gateway: OzonGateway) -> None:
        """
        Инициализирует сервис синхронизации поверх абстрактного шлюза OzonGateway.

        Args:
            gateway: Экземпляр MockOzonClient или RealOzonClient.
        """
        self.gateway = gateway

    def _collect_leaves(
        self,
        nodes: List[OzonTreeNodeDTO],
        parent_category_id: Optional[int] = None,
        parent_category_name: str = '',
        parent_chain: Optional[List[str]] = None,
        parent_disabled: bool = False,
    ) -> List[_CollectedLeaf]:
        """Рекурсивно собирает все листовые узлы дерева, прокидывая флаг disabled от родителей."""
        leaves: List[_CollectedLeaf] = []
        chain = list(parent_chain or [])

        for node in nodes:
            is_disabled = parent_disabled or node.disabled
            current_cat_id = node.description_category_id or parent_category_id
            current_cat_name = node.category_name or parent_category_name

            # конечный тип товара в дереве Ozon имеет type_id и пустой список children
            if node.type_id is not None and current_cat_id is not None and not node.children:
                type_label = node.type_name or node.category_name or 'Без названия'
                full_chain = chain + [type_label]
                leaves.append(
                    _CollectedLeaf(
                        description_category_id=current_cat_id,
                        type_id=node.type_id,
                        category_name=current_cat_name or type_label,
                        type_name=type_label,
                        root_category_name=chain[0] if chain else type_label,
                        full_path=' / '.join(full_chain),
                        parent_chain=chain,
                        disabled=is_disabled,
                    )
                )
                continue

            if node.children:
                next_label = node.category_name or node.type_name or ''
                next_chain = chain + [next_label] if next_label else chain
                leaves.extend(
                    self._collect_leaves(
                        nodes=node.children,
                        parent_category_id=current_cat_id,
                        parent_category_name=current_cat_name,
                        parent_chain=next_chain,
                        parent_disabled=is_disabled,
                    )
                )

        return leaves

    def sync_tree(self, language: str = 'RU', *, complete_tree: bool = False) -> Tuple[List[OzonCategoryNode], int]:
        """
        Синхронизирует активные листовые категории Ozon в таблицу OzonCategoryNode.

        Returns:
            Tuple[List[OzonCategoryNode], int]: Список сохраненных узлов и число пропущенных disabled.
        """
        tree_nodes = self.gateway.get_category_tree(language=language)
        collected = self._collect_leaves(tree_nodes)
        # пустой ответ не подтверждает исчезновение всего каталога
        if not collected:
            raise OzonGatewayError('Дерево Ozon не содержит типов. Каталог сохранён.')

        synced_nodes: List[OzonCategoryNode] = []
        skipped_disabled = 0

        with transaction.atomic():
            for leaf in collected:
                if leaf.disabled:
                    OzonCategoryNode.objects.filter(
                        description_category_id=leaf.description_category_id,
                        type_id=leaf.type_id,
                    ).update(disabled=True)
                    skipped_disabled += 1
                    continue

                node, _ = OzonCategoryNode.objects.update_or_create(
                    description_category_id=leaf.description_category_id,
                    type_id=leaf.type_id,
                    defaults={
                        'category_name': leaf.category_name,
                        'type_name': leaf.type_name,
                        'root_category_name': leaf.root_category_name,
                        'full_path': leaf.full_path,
                        'parent_chain': leaf.parent_chain,
                        'disabled': False,
                    },
                )
                synced_nodes.append(node)

            # только для подтверждённого полного снимка того же источника
            if complete_tree:
                active_ids = [node.pk for node in synced_nodes]
                OzonCategoryNode.objects.filter(disabled=False).exclude(pk__in=active_ids).update(disabled=True)

        return synced_nodes, skipped_disabled

    @staticmethod
    def filter_target_nodes(
        nodes: Sequence[OzonCategoryNode],
        branches: Optional[Sequence[str]],
    ) -> List[OzonCategoryNode]:
        """Фильтрует узлы дерева по списку названий целевых веток (без учета регистра)."""
        if branches is None:
            return list(nodes)

        normalized_branches = [branch.strip().lower() for branch in branches if branch.strip()]
        if not normalized_branches:
            return list(nodes)

        return [
            node
            for node in nodes
            if any(branch in node.full_path.lower() for branch in normalized_branches)
        ]

    def sync_attributes_for_node(self, node: OzonCategoryNode, language: str = 'RU') -> int:
        """
        Загружает и обновляет схему атрибутов для одной листовой категории.

        Returns:
            int: Количество сохраненных атрибутов.
        """
        attrs = self.gateway.get_category_attributes(
            description_category_id=node.description_category_id,
            type_id=node.type_id,
            language=language,
        )

        seen_attr_ids = set()
        with transaction.atomic():
            for attr in attrs:
                seen_attr_ids.add(attr.id)
                OzonCategoryAttribute.objects.update_or_create(
                    category_node=node,
                    attribute_id=attr.id,
                    defaults={
                        'name': attr.name,
                        'description': attr.description,
                        'type': attr.type,
                        'is_required': attr.is_required,
                        'is_collection': attr.is_collection,
                        'is_aspect': attr.is_aspect,
                        'dictionary_id': attr.dictionary_id,
                        'max_value_count': attr.max_value_count,
                        'complex_id': attr.complex_id,
                        'group_id': attr.group_id,
                        'group_name': attr.group_name,
                        'category_dependent': attr.category_dependent,
                    },
                )

            # удаляем устаревшие атрибуты, исчезнувшие из схемы категории Ozon
            node.attributes.exclude(attribute_id__in=seen_attr_ids).delete()

        return len(attrs)

    def _fetch_dictionary_with_limit(
        self,
        node: OzonCategoryNode,
        attribute_id: int,
        max_values: int,
        language: str = 'RU',
    ) -> Tuple[Optional[list], bool]:
        """
        Постранично выгружает значения словаря с предохранителем по объему.

        Returns:
            Tuple[Optional[list], bool]: (список значений или None, превышен_ли_лимит).
        """
        collected = []
        last_value_id = 0
        page_limit = min(100, max_values)

        while True:
            page = self.gateway.get_attribute_values(
                description_category_id=node.description_category_id,
                type_id=node.type_id,
                attribute_id=attribute_id,
                last_value_id=last_value_id,
                limit=page_limit,
                language=language,
            )

            if not page.result:
                break

            collected.extend(page.result)
            # если словарь превышает лимит — считаем его гигантским и не кэшируем целиком
            if len(collected) > max_values or (len(collected) == max_values and page.has_next):
                return None, True

            if not page.has_next:
                break

            new_last_id = page.result[-1].id
            if new_last_id <= last_value_id:
                break
            last_value_id = new_last_id

        return collected, False

    def _replace_dictionary_values(
        self,
        dictionary_id: int,
        category_node: Optional[OzonCategoryNode],
        values: list,
    ) -> int:
        """Идемпотентно сохраняет значения словаря для заданной области (global или категория)."""
        seen_value_ids = set()

        with transaction.atomic():
            for item in values:
                seen_value_ids.add(item.id)
                OzonDictionaryValue.objects.update_or_create(
                    dictionary_id=dictionary_id,
                    category_node=category_node,
                    value_id=item.id,
                    defaults={
                        'value': item.value,
                        'info': item.info,
                        'picture': item.picture,
                    },
                )

            scope_qs = OzonDictionaryValue.objects.filter(
                dictionary_id=dictionary_id,
                category_node=category_node,
            )
            scope_qs.exclude(value_id__in=seen_value_ids).delete()

        return len(values)

    def sync_dictionaries_for_nodes(
        self,
        nodes: Sequence[OzonCategoryNode],
        max_values_per_dict: int = DEFAULT_MAX_DICT_VALUES,
        language: str = 'RU',
    ) -> Tuple[int, int]:
        """
        Кэширует значения небольших словарей для переданных категорий.

        Общие словари (`category_dependent=False`) выгружаются один раз с
        `category_node=None`, чтобы не дублировать записи между категориями.

        Returns:
            Tuple[int, int]: (сохранено_значений, пропущено_гигантских_словарей).
        """
        # карта уже обработанных глобальных словарей: dictionary_id -> успешно_ли_закэширован
        processed_global_dicts: Dict[int, bool] = {}
        values_synced = 0
        skipped_giant = 0

        for node in nodes:
            dict_attrs = node.attributes.filter(dictionary_id__gt=0).order_by('attribute_id')
            for attr in dict_attrs:
                # явный черный список гигантских справочников (в первую очередь «Бренд», id=85)
                if attr.attribute_id in SKIPPED_GIANT_ATTRIBUTE_IDS:
                    if attr.is_dictionary_cached:
                        attr.is_dictionary_cached = False
                        attr.save(update_fields=['is_dictionary_cached', 'updated_at'])
                    skipped_giant += 1
                    logger.info(
                        'Словарь атрибута %s (%d) пропущен как гигантский (черный список)',
                        attr.name,
                        attr.attribute_id,
                    )
                    continue

                if not attr.category_dependent and attr.dictionary_id in processed_global_dicts:
                    is_cached = processed_global_dicts[attr.dictionary_id]
                    if attr.is_dictionary_cached != is_cached:
                        attr.is_dictionary_cached = is_cached
                        attr.save(update_fields=['is_dictionary_cached', 'updated_at'])
                    continue

                scope_node = node if attr.category_dependent else None
                values, exceeded = self._fetch_dictionary_with_limit(
                    node=node,
                    attribute_id=attr.attribute_id,
                    max_values=max_values_per_dict,
                    language=language,
                )

                if exceeded or values is None:
                    # удаляем возможные старые частичные записи этой области
                    OzonDictionaryValue.objects.filter(
                        dictionary_id=attr.dictionary_id,
                        category_node=scope_node,
                    ).delete()
                    attr.is_dictionary_cached = False
                    attr.save(update_fields=['is_dictionary_cached', 'updated_at'])
                    if not attr.category_dependent:
                        processed_global_dicts[attr.dictionary_id] = False
                    skipped_giant += 1
                    logger.warning(
                        'Словарь %d (атрибут %d) превысил лимит %d значений и не кэшируется',
                        attr.dictionary_id,
                        attr.attribute_id,
                        max_values_per_dict,
                    )
                    continue

                saved_count = self._replace_dictionary_values(
                    dictionary_id=attr.dictionary_id,
                    category_node=scope_node,
                    values=values,
                )
                values_synced += saved_count
                attr.is_dictionary_cached = True
                attr.save(update_fields=['is_dictionary_cached', 'updated_at'])

                if not attr.category_dependent:
                    processed_global_dicts[attr.dictionary_id] = True

        return values_synced, skipped_giant

    def sync_all(
        self,
        *,
        branches: Optional[Sequence[str]] = DEFAULT_TARGET_BRANCHES,
        complete_tree: bool = False,
        sync_dictionaries: bool = True,
        max_values_per_dict: int = DEFAULT_MAX_DICT_VALUES,
        language: str = 'RU',
    ) -> OzonSyncReport:
        """
        Запускает полный цикл синхронизации дерева, атрибутов и словарей Ozon.

        Args:
            branches: Список названий целевых веток (None — все ветки дерева).
            complete_tree: Отключать отсутствующие узлы только для полного дерева.
            sync_dictionaries: Нужно ли выгружать значения небольших словарей.
            max_values_per_dict: Максимум значений на один словарь для локального кэша.
            language: Язык названий Ozon API ('RU' по умолчанию).

        Returns:
            OzonSyncReport: Итоговая статистика синхронизации.
        """
        report = OzonSyncReport()

        all_nodes, skipped_disabled = self.sync_tree(language=language, complete_tree=complete_tree)
        report.categories_synced = len(all_nodes)
        report.categories_skipped_disabled = skipped_disabled

        target_nodes = self.filter_target_nodes(all_nodes, branches)
        for node in target_nodes:
            report.attributes_synced += self.sync_attributes_for_node(node, language=language)

        if sync_dictionaries and target_nodes:
            values_synced, skipped_giant = self.sync_dictionaries_for_nodes(
                target_nodes,
                max_values_per_dict=max_values_per_dict,
                language=language,
            )
            report.dictionary_values_synced = values_synced
            report.dictionaries_skipped_giant = skipped_giant

        return report
