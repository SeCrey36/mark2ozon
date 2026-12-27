"""DRF-представления (views) модуля цифровой маркировки (apps/marking)."""

from django.db.models import Count, Max, Min, Prefetch, Q
from rest_framework.throttling import ScopedRateThrottle
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, permissions, response, status, views
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser

from .models import MarkedProduct, MarkingScan
from .serializers import (
    MarkedProductSerializer,
    MarkingScanSerializer,
    ScanMarkingRequestSerializer,
)
from .services import MarkingScanService


def products_for(user):
    """Возвращает товары пользователя со статистикой только по его сканам."""
    if not user.is_authenticated:
        return MarkedProduct.objects.none()
    return MarkedProduct.objects.filter(scans__owner=user).annotate(
        user_count=Count('scans'),
        first_seen=Min('scans__scanned_at'),
        last_seen=Max('scans__scanned_at'),
    ).order_by('-last_seen', 'pk')


def scans_for(user):
    """Загружает историю и товары владельца без запросов для каждой строки."""
    if not user.is_authenticated:
        return MarkingScan.objects.none()
    return MarkingScan.objects.filter(owner=user).prefetch_related(
        Prefetch('product', queryset=products_for(user)),
    )


class ScanMarkingView(views.APIView):
    """
    Эндпоинт приема и обработки кода маркировки DataMatrix.

    Поддерживает JSON (`raw_code` или `gtin`+`sernum`) и загрузку файла
    изображения (`multipart/form-data` с полем `image_file`). Каждый вызов
    честно опрашивает API ЧЗ без кэша и сохраняет событие сканирования в БД.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'marking_scan'
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    @extend_schema(
        request=ScanMarkingRequestSerializer,
        responses={200: MarkingScanSerializer},
        summary='Сканировать код маркировки DataMatrix (строка, GTIN+Serial или фото)',
        tags=['Marking'],
    )
    def post(self, request):
        """
        Обрабатывает POST-запрос на сканирование кода маркировки.

        Args:
            request: Входящий HTTP-запрос с кодом, парой полей или файлом.

        Returns:
            Response: JSON с нормализованным паспортом товара, статусами и предупреждениями.
        """
        serializer = ScanMarkingRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        # Передаем обработку в сервисный слой (views остается «тонким»)
        service = MarkingScanService()
        scan = service.process_scan(
            owner=request.user,
            raw_code=validated.get('raw_code'),
            gtin=validated.get('gtin'),
            sernum=validated.get('sernum'),
            image_file=validated.get('image_file'),
        )

        return response.Response(
            MarkingScanSerializer(scans_for(request.user).get(pk=scan.pk)).data,
            status=status.HTTP_200_OK,
        )


class MarkedProductListView(generics.ListAPIView):
    """
    Список накопленных уникальных товаров из «Честного ЗНАКа» (каталог по GTIN).

    Поддерживает фильтрацию по товарной группе `category_cz` и поиск `search`
    по наименованию, бренду, GTIN или коду ТН ВЭД.
    """

    serializer_class = MarkedProductSerializer
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary='Список накопленных товаров из маркировки (ЧЗ)',
        parameters=[
            OpenApiParameter(name='category_cz', description='Фильтр по группе ЧЗ (shoes, lp, perfumery...)', required=False, type=str),
            OpenApiParameter(name='search', description='Поиск по названию, бренду, GTIN или ТН ВЭД', required=False, type=str),
        ],
        tags=['Marking'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает пагинированный список товаров каталога."""
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        """
        Формирует QuerySet с учетом параметров фильтрации и поиска.

        Returns:
            QuerySet[MarkedProduct]: Отфильтрованная выборка товаров.
        """
        qs = products_for(self.request.user)
        category_cz = self.request.query_params.get('category_cz')
        search = self.request.query_params.get('search')

        if category_cz:
            qs = qs.filter(category_cz__iexact=category_cz.strip())

        if search:
            q_str = search.strip()
            qs = qs.filter(
                Q(product_name__icontains=q_str)
                | Q(brand__icontains=q_str)
                | Q(gtin__icontains=q_str)
                | Q(tnvd__icontains=q_str)
            )

        return qs


class MarkedProductDetailView(generics.RetrieveAPIView):
    """Детальная карточка товара из каталога маркировки по GTIN."""

    def get_queryset(self):
        return products_for(self.request.user)

    serializer_class = MarkedProductSerializer
    lookup_field = 'gtin'
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary='Детальная информация о маркированном товаре по GTIN',
        tags=['Marking'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает объект товара по 14-значному GTIN."""
        return super().get(request, *args, **kwargs)


class MarkingScanListView(generics.ListAPIView):
    """Личная история сканирований кодов маркировки с привязанными товарами."""

    def get_queryset(self):
        return scans_for(self.request.user)

    serializer_class = MarkingScanSerializer
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary='Журнал сканирований кодов маркировки',
        tags=['Marking'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает пагинированный список событий сканирования."""
        return super().get(request, *args, **kwargs)
