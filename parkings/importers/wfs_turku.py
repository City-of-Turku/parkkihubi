import logging
import re

import requests
from django.contrib.gis.geos import LinearRing, MultiPolygon, Polygon
from django.db import connection, transaction
from lxml import etree

from ..models import EnforcementDomain, PaymentZone, PermitArea
from ..models.constants import GK25FIN_SRID

logger = logging.getLogger(__name__)

GML = 'http://www.opengis.net/gml'
GIS = 'http://www.tekla.com/schemas/GIS'
WFS = 'http://www.opengis.net/wfs'

# Arbitrary constant for pg_advisory_xact_lock, to prevent concurrent runs
ADVISORY_LOCK_ID = 0x7475726b75776673


class WfsImportError(Exception):
    pass


class TurkuWfsClient:
    """
    Reader for the Tekla Xcity WFS of the City of Turku.

    The server speaks only WFS 1.0.0 with GML 2 output.
    """

    url = 'https://turku.asiointi.fi/teklaogcweb/wfs.ashx'

    def __init__(self, url=None, timeout=60):
        self.url = url or self.url
        self.timeout = timeout

    def get_features(self, layer):
        """
        Download and parse all features of a layer.

        :returns: List of (properties dict, MultiPolygon in GK25FIN) pairs.
        :raises WfsImportError: If anything in the response is unexpected.
        """
        content = self._download(layer)
        return self.parse(content, layer)

    def _download(self, layer):
        params = {
            'service': 'WFS',
            'version': '1.0.0',
            'request': 'GetFeature',
            'typeName': 'GIS:' + layer,
        }
        logger.info('Downloading WFS layer %s', layer)
        try:
            response = requests.get(
                self.url, params=params, timeout=self.timeout)
            response.raise_for_status()
        except requests.RequestException as error:
            raise WfsImportError(
                'Failed to download layer {}: {}'.format(layer, error))
        return response.content

    @classmethod
    def parse(cls, content, layer):
        try:
            root = etree.fromstring(content)
        except etree.XMLSyntaxError as error:
            raise WfsImportError(
                'Layer {}: invalid XML: {}'.format(layer, error))

        if root.tag != '{%s}FeatureCollection' % WFS:
            # E.g. an OWS ExceptionReport, which is returned with HTTP 200
            raise WfsImportError(
                'Layer {}: expected FeatureCollection, got {}'.format(
                    layer, root.tag))

        tag = '{%s}%s' % (GIS, layer)
        features = []
        members = root.findall('{%s}featureMember' % GML)
        for member in members:
            elements = list(member)
            if len(elements) != 1 or elements[0].tag != tag:
                raise WfsImportError(
                    'Layer {}: unexpected feature member'.format(layer))
            features.append(cls._parse_feature(elements[0], layer))

        if not features:
            raise WfsImportError('Layer {}: no features returned'.format(layer))
        return features

    @classmethod
    def _parse_feature(cls, element, layer):
        props = {}
        geom = None
        for child in element:
            name = etree.QName(child).localname
            if name == 'Geometry':
                geom = cls._parse_geometry(child, layer)
            else:
                props[name] = (child.text or '').strip()
        if geom is None:
            raise WfsImportError('Layer {}: feature without geometry'.format(layer))
        return props, geom

    @classmethod
    def _parse_geometry(cls, element, layer):
        shapes = list(element)
        if len(shapes) != 1:
            raise WfsImportError('Layer {}: bad geometry'.format(layer))
        shape = shapes[0]
        srs = shape.get('srsName', '')
        if not srs.endswith('#3877'):
            raise WfsImportError(
                'Layer {}: unexpected CRS {!r}'.format(layer, srs))

        name = etree.QName(shape).localname
        if name == 'Polygon':
            polygons = [cls._parse_polygon(shape, layer)]
        elif name == 'MultiPolygon':
            polygons = [
                cls._parse_polygon(polygon, layer)
                for polygon in shape.iter('{%s}Polygon' % GML)]
        else:
            raise WfsImportError(
                'Layer {}: unexpected geometry type {}'.format(layer, name))
        if not polygons:
            raise WfsImportError('Layer {}: empty geometry'.format(layer))

        geom = MultiPolygon(*polygons, srid=3877)
        if not geom.valid:
            raise WfsImportError(
                'Layer {}: invalid geometry: {}'.format(layer, geom.valid_reason))
        geom.transform(GK25FIN_SRID)
        return geom

    @classmethod
    def _parse_polygon(cls, polygon, layer):
        rings = []
        for ring in polygon.iter('{%s}LinearRing' % GML):
            coordinates = ring.find('{%s}coordinates' % GML)
            if coordinates is None or not coordinates.text:
                raise WfsImportError('Layer {}: ring without coordinates'.format(layer))
            try:
                points = [
                    tuple(float(value) for value in pair.split(','))
                    for pair in coordinates.text.split()]
                rings.append(LinearRing(points))
            except (ValueError, TypeError) as error:
                raise WfsImportError(
                    'Layer {}: bad coordinates: {}'.format(layer, error))
        if not rings:
            raise WfsImportError('Layer {}: polygon without rings'.format(layer))
        return Polygon(*rings)


class TurkuWfsAreaImporter:
    """
    Imports Turku payment zones and permit areas from the Turku WFS.

    Only creates and updates rows in the given enforcement domain, keyed by
    zone number / permit area identifier.  Never deletes anything: Turku's
    WFS provides no deletion markers, and permit areas are referenced by
    permits.  Rows missing from the source are only reported.
    """

    payment_zone_layer = 'Pysakoinnin_maksuvyohykkeet'
    permit_area_layer = 'Lupapysakointialueet'
    permit_area_name_re = re.compile(r'^Lupapysäköintialue ([A-ZÅÄÖ0-9]{1,10})$')

    def __init__(self, client=None, domain_code=None):
        self.client = client or TurkuWfsClient()
        self.domain_code = domain_code

    def get_domain(self):
        if self.domain_code:
            return EnforcementDomain.objects.get(code=self.domain_code)
        return EnforcementDomain.get_default_domain()

    def import_all(self, payment_zones=True, permit_areas=True):
        """
        Download everything first and write only when all of it is valid.

        :returns: False if another import holds the lock and nothing was done
        """
        zones = areas = None
        if payment_zones:
            zones = self._read_payment_zones()
        if permit_areas:
            areas = self._read_permit_areas()

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT pg_try_advisory_xact_lock(%s)', [ADVISORY_LOCK_ID])
                if not cursor.fetchone()[0]:
                    logger.warning('Another Turku WFS import is running, skipping.')
                    return False
            domain = self.get_domain()
            if zones is not None:
                self._save_payment_zones(domain, zones)
            if areas is not None:
                self._save_permit_areas(domain, areas)
        return True

    def _read_payment_zones(self):
        zones = {}
        for props, geom in self.client.get_features(self.payment_zone_layer):
            number = props.get('maksuvyohyke', '')
            if not number.isdigit():
                raise WfsImportError(
                    'Payment zone with bad number: {!r}'.format(number))
            if number in zones:
                raise WfsImportError('Duplicate payment zone: ' + number)
            extra = {k: v for k, v in props.items() if v}
            zones[number] = (geom, extra)
        return zones

    def _read_permit_areas(self):
        areas = {}
        for props, geom in self.client.get_features(self.permit_area_layer):
            name = props.get('Lupapysakointialue', '')
            match = self.permit_area_name_re.match(name)
            if not match:
                raise WfsImportError('Permit area with bad name: {!r}'.format(name))
            identifier = match.group(1)
            if identifier in areas:
                raise WfsImportError('Duplicate permit area: ' + identifier)
            areas[identifier] = (name, geom)
        return areas

    def _save_payment_zones(self, domain, zones):
        for number, (geom, extra) in zones.items():
            # Name is only set for new zones, to preserve manual edits
            zone = PaymentZone.objects.filter(domain=domain, code=number).first()
            created = zone is None
            if created:
                zone = PaymentZone(
                    domain=domain, code=number, name='Maksuvyöhyke ' + number)
            zone.number = int(number)
            zone.geom = geom
            zone.extra = extra
            zone.save()
            logger.info('%s payment zone %s', 'Created' if created else 'Updated', number)
        missing = PaymentZone.objects.filter(domain=domain).exclude(
            code__in=zones.keys())
        for zone in missing:
            logger.warning('Payment zone %s is not in the source, kept.', zone.code)

    def _save_permit_areas(self, domain, areas):
        for identifier, (name, geom) in areas.items():
            area = PermitArea.objects.filter(
                domain=domain, identifier=identifier).first()
            created = area is None
            if created:
                area = PermitArea(domain=domain, identifier=identifier, name=name)
            area.geom = geom
            area.save()
            logger.info('%s permit area %s', 'Created' if created else 'Updated', identifier)
        missing = PermitArea.objects.filter(domain=domain).exclude(
            identifier__in=areas.keys())
        for area in missing:
            logger.warning('Permit area %s is not in the source, kept.', area.identifier)
