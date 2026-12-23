import logging

from django.core.management.base import BaseCommand, CommandError

from parkings.importers.wfs_turku import (
    TurkuWfsAreaImporter, TurkuWfsClient, WfsImportError)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        'Imports payment zones and permit areas from the Turku WFS. '
        'Only creates and updates, never deletes.')

    def add_arguments(self, parser):
        parser.add_argument('--domain', '-d', default=None,
                            help='Enforcement domain code (default: default domain)')
        parser.add_argument('--url', default=None, help='Override the WFS URL')
        parser.add_argument('--timeout', type=int, default=60,
                            help='HTTP timeout in seconds')
        parser.add_argument('--skip-payment-zones', action='store_true')
        parser.add_argument('--skip-permit-areas', action='store_true')

    def handle(self, *, domain, url, timeout, skip_payment_zones,
               skip_permit_areas, **kwargs):
        importer = TurkuWfsAreaImporter(
            client=TurkuWfsClient(url=url, timeout=timeout),
            domain_code=domain)
        try:
            done = importer.import_all(
                payment_zones=not skip_payment_zones,
                permit_areas=not skip_permit_areas)
        except Exception as error:
            self._report_failure()
            if isinstance(error, WfsImportError):
                raise CommandError('Turku WFS import failed: {}'.format(error))
            raise
        if not done:
            self.stdout.write('Skipped: another import is running.')

    def _report_failure(self):
        logger.exception('Turku WFS import failed')
        try:
            from raven.contrib.django.raven_compat.models import client
            client.captureException()
        except Exception:
            logger.warning('Could not report the failure to Sentry')
