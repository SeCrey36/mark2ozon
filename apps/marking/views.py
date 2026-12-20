"""DRF-представления (views) модуля цифровой маркировки (apps/marking)."""

from django.db.models import Q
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


class ScanMarkingView(views.APIView):
    """
    Эндпоинт приема и обработки кода маркировки DataMatrix.

    Поддерживает JSON (`raw_code` или `gtin`+`sernum`) и загрузку файла
    изображения (`multipart/form-data` с полем `image_file`). Каждый вызов
    честно опрашивает API ЧЗ без кэша и сохраняет событие сканирования в БД.
    """

    permission_classes = [permissions.AllowAny]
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
            raw_code=validated.get('raw_code'),
            gtin=validated.get('gtin'),
            sernum=validated.get('sernum'),
            image_file=validated.get('image_file'),
        )

        return response.Response(
            MarkingScanSerializer(scan).data,
            status=status.HTTP_200_OK,
        )


class MarkedProductListView(generics.ListAPIView):
    """
    Список накопленных уникальных товаров из «Честного ЗНАКа» (каталог по GTIN).

    Поддерживает фильтрацию по товарной группе `category_cz` и поиск `search`
    по наименованию, бренду, GTIN или коду ТН ВЭД.
    """

    serializer_class = MarkedProductSerializer
    permission_classes = [permissions.AllowAny]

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
        qs = MarkedProduct.objects.all()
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

    queryset = MarkedProduct.objects.all()
    serializer_class = MarkedProductSerializer
    lookup_field = 'gtin'
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary='Детальная информация о маркированном товаре по GTIN',
        tags=['Marking'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает объект товара по 14-значному GTIN."""
        return super().get(request, *args, **kwargs)


class MarkingScanListView(generics.ListAPIView):
    """История всех сканирований кодов маркировки с привязанными товарами."""

    # Используем select_related для исключения проблемы N+1 при сериализации product
    queryset = MarkingScan.objects.select_related('product').all()
    serializer_class = MarkingScanSerializer
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary='Журнал сканирований кодов маркировки',
        tags=['Marking'],
    )
    def get(self, request, *args, **kwargs):
        """Возвращает пагинированный список событий сканирования."""
        return super().get(request, *args, **kwargs)
