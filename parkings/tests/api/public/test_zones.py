import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.urls import reverse

from parkings.models import EnforcementDomain, PaymentZone, PermitArea

from ..utils import check_method_status_codes, get

zone_url = reverse('public:v1:paymentzone-list')
area_url = reverse('public:v1:permitarea-list')

GEOM = MultiPolygon(Polygon(
    ((25496000, 6703000), (25497000, 6703000), (25497000, 6704000),
     (25496000, 6703000)), srid=3879))


@pytest.mark.django_db
def test_payment_zone_and_permit_area_lists(api_client):
    domain = EnforcementDomain.get_default_domain()
    PaymentZone.objects.create(
        domain=domain, code='1', number=1, name='Zone 1', geom=GEOM,
        extra={'maksuvyohykehinta': '0,6 €/h'})
    PermitArea.objects.create(
        domain=domain, identifier='A', name='Area A', geom=GEOM)

    zones = get(api_client, zone_url)
    assert zones['count'] == 1
    feature = zones['features'][0]
    assert feature['properties'] == {
        'code': '1', 'number': 1, 'name': 'Zone 1',
        'extra': {'maksuvyohykehinta': '0,6 €/h'}}
    assert feature['geometry']['type'] == 'MultiPolygon'
    lon, lat = feature['geometry']['coordinates'][0][0][0]
    assert 24 < lon < 25 and 60 < lat < 61

    areas = get(api_client, area_url)
    assert areas['features'][0]['properties'] == {
        'identifier': 'A', 'name': 'Area A'}


@pytest.mark.django_db
def test_read_only(api_client):
    check_method_status_codes(
        api_client, (zone_url, area_url), ('post', 'put', 'patch', 'delete'), 405)
