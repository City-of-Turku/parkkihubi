from rest_framework import permissions, viewsets
from rest_framework_gis.pagination import GeoJsonPagination
from rest_framework_gis.serializers import (
    GeoFeatureModelSerializer, GeometrySerializerMethodField)

from parkings.models import PaymentZone, PermitArea

from ..common import WGS84InBBoxFilter


class WGS84Serializer(GeoFeatureModelSerializer):
    wgs84_geometry = GeometrySerializerMethodField()

    def get_wgs84_geometry(self, instance):
        return instance.geom.transform(4326, clone=True)

    class Meta:
        abstract = True
        geo_field = 'wgs84_geometry'


class PaymentZoneSerializer(WGS84Serializer):
    class Meta(WGS84Serializer.Meta):
        model = PaymentZone
        fields = ('id', 'code', 'number', 'name', 'extra')


class PermitAreaSerializer(WGS84Serializer):
    class Meta(WGS84Serializer.Meta):
        model = PermitArea
        fields = ('id', 'identifier', 'name')


class PublicAPIPaymentZoneViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.AllowAny]
    queryset = PaymentZone.objects.order_by('domain__code', 'code')
    serializer_class = PaymentZoneSerializer
    pagination_class = GeoJsonPagination
    bbox_filter_field = 'geom'
    filter_backends = (WGS84InBBoxFilter,)
    bbox_filter_include_overlapping = True


class PublicAPIPermitAreaViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.AllowAny]
    queryset = PermitArea.objects.order_by('domain__code', 'identifier')
    serializer_class = PermitAreaSerializer
    pagination_class = GeoJsonPagination
    bbox_filter_field = 'geom'
    filter_backends = (WGS84InBBoxFilter,)
    bbox_filter_include_overlapping = True
