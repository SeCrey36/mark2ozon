"""DRF-представления (views) модуля справочников Ozon Seller API (apps/ozon)."""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.throttling import ScopedRateThrottle
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, permissions, response, status, views

from .models import OzonCategoryAttribute, OzonCategoryNode
from .serializers import (
    OzonAttributeValuesSearchQuerySerializer,
    OzonAttributeValuesSearchResponseSerializer,
    OzonCategoryAttributeSerializer,
    OzonCategoryNodeSerializer,
)
from .services import OzonDictionarySearchService, OzonGatewayError


class OzonCategoryListView(generics.ListAPIView):
    """
    Список закэшированных листовых категорий Ozon.

    Поддерживает фильтрацию по корневой ветке `branch` и поиск `search`
    по полному пути, названию категории или типу товара.
    """

    serializer_class = OzonCategoryNodeSerializer
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary='Список закэшированных категорий Ozon',
        parameters=[
            OpenApiParameter(
                name='search',
                description='Поиск по полному пути, названию категории или типу товара',
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name='branch',
                description='Фильтр по ветке каталога (Обувь, Одежда, Парфюмерия...)',
                required=False,
                type=str,
            ),
        ],
        tags=['Ozon'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает пагинированный список активных листовых категорий."""
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        """Формирует отфильтрованный QuerySet категорий Ozon."""
        qs = OzonCategoryNode.objects.filter(disabled=False)
        branch = (self.request.query_params.get('branch') or '').strip()
        search = (self.request.query_params.get('search') or '').strip()

        if branch:
            qs = qs.filter(
                Q(root_category_name__icontains=branch) | Q(full_path__icontains=branch)
            )

        if search:
            qs = qs.filter(
                Q(full_path__icontains=search)
                | Q(category_name__icontains=search)
                | Q(type_name__icontains=search)
            )

        return qs


class OzonCategoryAttributeListView(generics.ListAPIView):
    """
    Список атрибутов конкретной листовой категории Ozon из локального кэша.

    Если категория (description_category_id, type_id) отсутствует в кэше,
    возвращает HTTP 404.
    """

    serializer_class = OzonCategoryAttributeSerializer
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary='Схема атрибутов категории Ozon',
        parameters=[
            OpenApiParameter(
                name='is_required',
                description='Фильтр по обязательности (true/false)',
                required=False,
                type=bool,
            ),
            OpenApiParameter(
                name='has_dictionary',
                description='Фильтр по наличию словаря (true/false)',
                required=False,
                type=bool,
            ),
            OpenApiParameter(
                name='search',
                description='Поиск по названию или описанию атрибута',
                required=False,
                type=str,
            ),
        ],
        tags=['Ozon'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает пагинированный список атрибутов выбранной категории."""
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        """Загружает атрибуты указанной категории с учетом query-фильтров."""
        node = get_object_or_404(
            OzonCategoryNode,
            disabled=False,
            description_category_id=self.kwargs['description_category_id'],
            type_id=self.kwargs['type_id'],
        )
        # используем select_related для исключения лишних запросов к узлу категории
        qs = OzonCategoryAttribute.objects.select_related('category_node').filter(category_node=node)

        is_required_raw = (self.request.query_params.get('is_required') or '').strip().lower()
        if is_required_raw in ('true', '1', 'yes'):
            qs = qs.filter(is_required=True)
        elif is_required_raw in ('false', '0', 'no'):
            qs = qs.filter(is_required=False)

        has_dict_raw = (self.request.query_params.get('has_dictionary') or '').strip().lower()
        if has_dict_raw in ('true', '1', 'yes'):
            qs = qs.filter(dictionary_id__gt=0)
        elif has_dict_raw in ('false', '0', 'no'):
            qs = qs.filter(dictionary_id=0)

        search = (self.request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(description__icontains=search))

        return qs


class OzonAttributeValuesSearchView(views.APIView):
    """
    Гибридный поиск значений словаря атрибута Ozon.

    Небольшие закэшированные словари обслуживаются локально (`source=cache`),
    гигантские (в т.ч. «Бренд», id=85) и незакэшированные — через шлюз (`source=gateway`).
    """

    permission_classes = [permissions.AllowAny]

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'ozon_search'

    @extend_schema(
        summary='Гибридный поиск значений справочника атрибута Ozon',
        parameters=[
            OpenApiParameter(
                name='description_category_id',
                description='ID категории Ozon',
                required=True,
                type=int,
            ),
            OpenApiParameter(
                name='type_id',
                description='ID типа товара Ozon',
                required=True,
                type=int,
            ),
            OpenApiParameter(
                name='attribute_id',
                description='ID атрибута Ozon (85 — Бренд, 10097 — Цвет и др.)',
                required=True,
                type=int,
            ),
            OpenApiParameter(
                name='query',
                description='Подстрока поиска по значению',
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name='limit',
                description='Максимум результатов (1–100)',
                required=False,
                type=int,
            ),
        ],
        responses={200: OzonAttributeValuesSearchResponseSerializer},
        tags=['Ozon'],
    )
    def get(self, request):
        """Обрабатывает GET-запрос поиска значений словаря."""
        query_serializer = OzonAttributeValuesSearchQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        params = query_serializer.validated_data

        get_object_or_404(
            OzonCategoryNode,
            disabled=False,
            description_category_id=params['description_category_id'],
            type_id=params['type_id'],
        )
        service = OzonDictionarySearchService()
        try:
            payload = service.search_values(
                description_category_id=params['description_category_id'],
                type_id=params['type_id'],
                attribute_id=params['attribute_id'],
                query=params['query'],
                limit=params['limit'],
            )
        except OzonGatewayError as exc:
            return response.Response(
                {'detail': f'Ошибка обращения к Ozon Seller API: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        out_serializer = OzonAttributeValuesSearchResponseSerializer(payload)
        return response.Response(out_serializer.data, status=status.HTTP_200_OK)
