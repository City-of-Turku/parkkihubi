import os
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from parkings.importers.wfs_turku import (
    TurkuWfsAreaImporter, TurkuWfsClient, WfsImportError)
from parkings.models import EnforcementDomain, PaymentZone, PermitArea

mydir = os.path.dirname(__file__)

ZONES = 'Pysakoinnin_maksuvyohykkeet'
AREAS = 'Lupapysakointialueet'
FILES = {
    ZONES: 'turku_wfs_payment_zones.gml',
    AREAS: 'turku_wfs_permit_areas.gml',
}
EXCEPTION_REPORT = (
    b'<ExceptionReport xmlns="http://www.opengis.net/ows"><Exception>'
    b'<ExceptionText>Unsupported WFS version</ExceptionText></Exception>'
    b'</ExceptionReport>')


def read(layer):
    with open(os.path.join(mydir, FILES[layer]), 'rb') as f:
        return f.read()


@pytest.fixture
def wfs(monkeypatch):
    """Patch downloads; override responses via `wfs.responses[layer]`."""
    responses = {layer: read(layer) for layer in FILES}

    def download(self, layer):
        return responses[layer]

    monkeypatch.setattr(TurkuWfsClient, '_download', download)
    return mock.Mock(responses=responses)


def test_parse_transforms_to_gk25fin():
    zones = TurkuWfsClient.parse(read(ZONES), ZONES)
    assert sorted(p['maksuvyohyke'] for p, _ in zones) == ['1', '2', '3']
    for _, geom in zones:
        assert geom.srid == 3879
        # Source coordinates are in GK23 (x ~ 23.46M), Turku is ~ 25.49M in GK25
        assert 25_300_000 < geom.centroid.x < 25_600_000
        assert 6_650_000 < geom.centroid.y < 6_760_000
    assert any(len(poly) > 1 for _, geom in zones for poly in geom)  # holes


def test_parse_rejects_exception_report_and_empty():
    with pytest.raises(WfsImportError):
        TurkuWfsClient.parse(EXCEPTION_REPORT, AREAS)
    empty = b'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs"/>'
    with pytest.raises(WfsImportError):
        TurkuWfsClient.parse(empty, AREAS)
    with pytest.raises(WfsImportError):
        TurkuWfsClient.parse(b'<html>', AREAS)


@pytest.mark.django_db
def test_import_is_repeatable(wfs):
    TurkuWfsAreaImporter().import_all()
    assert PaymentZone.objects.count() == 3
    assert PermitArea.objects.count() == 13
    ids = set(PermitArea.objects.values_list('pk', flat=True))

    TurkuWfsAreaImporter().import_all()
    assert PaymentZone.objects.count() == 3
    assert set(PermitArea.objects.values_list('pk', flat=True)) == ids
    area = PermitArea.objects.get(identifier='D')
    assert area.name == 'Lupapysäköintialue D'
    assert area.domain.code == EnforcementDomain.get_default_domain_code()
    zone = PaymentZone.objects.get(code='3')
    assert zone.number == 2 + 1
    assert zone.extra['maksuvyohykehinta'] == '0,6 €/h'
    assert zone.extra['maksullisuus_arki'] == '9-18'


@pytest.mark.django_db
def test_import_preserves_existing_data(wfs):
    domain = EnforcementDomain.get_default_domain()
    other = EnforcementDomain.objects.create(code='OTH', name='Other')
    geom = TurkuWfsClient.parse(read(AREAS), AREAS)[0][1]
    stale = PermitArea.objects.create(
        domain=domain, identifier='Z', name='Stale', geom=geom)
    foreign = PermitArea.objects.create(
        domain=other, identifier='D', name='Foreign', geom=geom)
    renamed = PermitArea.objects.create(
        domain=domain, identifier='A', name='Custom name', geom=geom)

    TurkuWfsAreaImporter().import_all()

    assert PermitArea.objects.filter(pk=stale.pk).exists()
    foreign.refresh_from_db()
    assert (foreign.name, foreign.geom.wkt) == ('Foreign', geom.wkt)
    renamed.refresh_from_db()
    assert renamed.name == 'Custom name'
    assert renamed.geom.wkt != geom.wkt
    assert PermitArea.objects.filter(domain=domain, identifier='D').count() == 1


@pytest.mark.django_db
def test_invalid_response_writes_nothing(wfs):
    wfs.responses[AREAS] = EXCEPTION_REPORT
    with pytest.raises(WfsImportError):
        TurkuWfsAreaImporter().import_all()
    assert PaymentZone.objects.count() == 0
    assert PermitArea.objects.count() == 0


@pytest.mark.django_db
def test_duplicate_identifiers_are_rejected(wfs):
    wfs.responses[AREAS] = read(AREAS).replace(
        'Lupapysäköintialue B'.encode(), 'Lupapysäköintialue A'.encode())
    with pytest.raises(WfsImportError):
        TurkuWfsAreaImporter().import_all()
    assert PermitArea.objects.count() == 0


@pytest.mark.django_db
def test_command(wfs):
    call_command('import_turku_wfs_areas', '--skip-payment-zones')
    assert PermitArea.objects.count() == 13
    assert PaymentZone.objects.count() == 0

    wfs.responses[ZONES] = EXCEPTION_REPORT
    with pytest.raises(CommandError):
        call_command('import_turku_wfs_areas')
