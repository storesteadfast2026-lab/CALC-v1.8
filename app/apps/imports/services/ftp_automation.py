from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, Value, When
from django.utils import timezone

from apps.authentication_gateway.services import is_django_administrator
from apps.clients.customer_import import CustomerImportError
from apps.clients.models import Client
from apps.imports.models import ExternalDataFile, FtpImportConfiguration, FtpImportSchedule
from apps.imports.services.audit import create_audit_event
from apps.imports.services.ftp_apply import (
    apply_customers, apply_postcodes, apply_products, apply_rate_pair, apply_stock,
)
from apps.imports.services.ftp_inbox import (
    FtpInboxError,
    _create_snapshot,
    ftp_uploaded_data_root,
)
from apps.imports.services.ftp_report import email_ftp_cycle
from apps.imports.services.fuel import FuelImportError, activate_fuel_file, validate_fuel_file
from apps.imports.services.product_master import register_product_master_snapshot
from apps.imports.services.global_stock_master import register_stock_master_snapshot
from apps.imports.services.rate_source_load import RATE_SOURCE_TYPES, SUPPORTED_CLIENT
from apps.imports.services.ratecard_operational import get_operational_pair


class FtpSourceWaiting(FtpInboxError):
    """The configured source is absent, empty, too new, or still changing."""


def shared_ftp_configurations():
    """Select one enabled mapping per type while retaining existing import history."""
    mappings = (
        FtpImportConfiguration.objects.filter(active=True, client__active=True)
        .annotate(preference=Case(When(client__code__iexact=SUPPORTED_CLIENT, then=Value(0)),
                                  default=Value(1)))
        .order_by('preference', 'pk')
    )
    shared = {}
    for mapping in mappings:
        shared.setdefault(mapping.file_type, mapping)
    return shared


def configuration_is_due(
    configuration: FtpImportConfiguration,
    *,
    schedule: FtpImportSchedule | None = None,
    now=None,
) -> bool:
    """Return whether one enabled file is due under the shared schedule."""
    if not configuration.active:
        return False

    schedule = schedule or FtpImportSchedule.objects.first()
    if schedule is None or not schedule.active:
        return False

    now = now or timezone.now()
    schedule_timezone = timezone.get_default_timezone()
    local_now = timezone.localtime(now, schedule_timezone)
    if not getattr(schedule, schedule.WEEKDAY_FIELDS[local_now.weekday()]):
        return False
    if local_now.time().replace(tzinfo=None) < schedule.run_time:
        return False
    starts_at = schedule.starts_at
    if starts_at and now < starts_at:
        return False

    # Attempts before the new schedule started do not count towards its first run.
    first_run_day = (
        starts_at is not None
        and timezone.localdate(starts_at, schedule_timezone) == local_now.date()
    )

    if configuration.last_checked_at and (
        not first_run_day or configuration.last_checked_at >= starts_at
    ):
        retry_at = configuration.last_checked_at + timedelta(
            minutes=schedule.retry_minutes
        )
        if now < retry_at:
            return False
    return True


def next_configuration_check(configuration, *, schedule, now):
    """Return the first eligible check time, including a pending retry."""
    if not configuration.active or not schedule or not schedule.active:
        return None
    enabled_days = {
        day for day, field in enumerate(schedule.WEEKDAY_FIELDS) if getattr(schedule, field)
    }
    if not enabled_days:
        return None

    schedule_timezone = timezone.get_default_timezone()
    first_possible = max(now, schedule.starts_at) if schedule.starts_at else now
    day = timezone.localdate(first_possible, schedule_timezone)
    retry_at = (
        configuration.last_checked_at + timedelta(minutes=schedule.retry_minutes)
        if configuration.last_checked_at else None
    )
    while True:
        if day.weekday() in enabled_days:
            run_at = timezone.make_aware(datetime.combine(day, schedule.run_time), schedule_timezone)
            if schedule.starts_at:
                run_at = max(run_at, schedule.starts_at)
            if configuration_is_due(configuration, schedule=schedule, now=run_at):
                return run_at
            if retry_at and retry_at > run_at and timezone.localdate(retry_at, schedule_timezone) == day:
                if configuration_is_due(configuration, schedule=schedule, now=retry_at):
                    return retry_at
        day += timedelta(days=1)


def _read_configured_source(configuration: FtpImportConfiguration, *, now):
    filename = str(configuration.filename or '').strip()
    if not filename or Path(filename).name != filename or filename in {'.', '..'}:
        raise FtpInboxError('Configured FTP filename must be a simple filename.')

    root = ftp_uploaded_data_root()
    if not root.exists() or not root.is_dir():
        raise FtpSourceWaiting(
            'FTP inbox is unavailable because its configured folder does not exist.'
        )

    source_path = (root / filename).resolve()
    if source_path.parent != root:
        raise FtpInboxError('Configured FTP source must be directly inside the FTP inbox.')
    if not source_path.exists() or not source_path.is_file():
        raise FtpSourceWaiting(
            f'File not found: {filename}. Upload the completed file to the FTP inbox '
            'using this exact filename.'
        )

    before = source_path.stat()
    modified_at = datetime.fromtimestamp(
        before.st_mtime,
        tz=timezone.get_current_timezone(),
    )
    age_seconds = (now - modified_at).total_seconds()
    if age_seconds < configuration.minimum_file_age_seconds:
        remaining = max(
            1,
            int(configuration.minimum_file_age_seconds - age_seconds),
        )
        raise FtpSourceWaiting(
            f'{filename} was found but may still be transferring. Try again in about '
            f'{remaining} second(s).'
        )

    content = source_path.read_bytes()
    after = source_path.stat()
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise FtpSourceWaiting(
            f'{filename} changed while it was being read. It will be retried automatically.'
        )
    if not content:
        raise FtpSourceWaiting(
            f'{filename} was found but is empty. Upload a complete, non-empty file '
            'using this exact filename.'
        )
    return source_path, content, modified_at


def _save_result(
    configuration,
    *,
    now,
    status,
    message,
    success=False,
    external_file=None,
):
    configuration.last_checked_at = now
    configuration.last_status = status
    configuration.last_message = message
    fields = ['last_checked_at', 'last_status', 'last_message', 'updated_at']
    if success:
        configuration.last_success_at = now
        fields.append('last_success_at')
    if external_file is not None:
        configuration.last_snapshot = external_file
        fields.append('last_snapshot')
    configuration.save(update_fields=fields)


def _process_fuel_snapshot(external_file, *, actor, request):
    if external_file.status == 'ACTIVE':
        if (external_file.import_summary or {}).get('shared_ftp'):
            return None
        with transaction.atomic():
            validate_fuel_file(external_file, actor=actor, request=request, shared_ftp=True)
            return activate_fuel_file(
                external_file, actor=actor, request=request, shared_ftp=True, upgrade_active=True,
            )
    elif external_file.status not in {'UPLOADED', 'VALIDATED', 'VALIDATION_FAILED', 'IMPORT_FAILED'}:
        return None

    validate_fuel_file(external_file, actor=actor, request=request, shared_ftp=True)
    return activate_fuel_file(external_file, actor=actor, request=request, shared_ftp=True)


def _ftp_snapshot(configuration, *, client, now, actor, snapshots):
    if configuration.pk not in snapshots:
        try:
            source_path, content, modified_at = _read_configured_source(configuration, now=now)
        except (FtpSourceWaiting, FtpInboxError) as exc:
            snapshots[configuration.pk] = exc
            raise
        external_file, created = _create_snapshot(
            client=client, file_type=configuration.file_type,
            source_path=source_path, content=content, actor=actor,
        )
        snapshots[configuration.pk] = (source_path, content, modified_at, external_file, created)
    result = snapshots[configuration.pk]
    if isinstance(result, Exception):
        raise result
    result[3].refresh_from_db()
    return result


def _apply_rates_or_zones(
    configuration, external_file, *, client, mappings, now, actor, request, snapshots, pair_errors,
):
    current_pair = get_operational_pair(client)
    current = {source.file_type: source for source in (current_pair or ())}
    other_type = 'ZONES' if configuration.file_type == 'RATES' else 'RATES'
    other_config = mappings.get(other_type)
    other = current.get(other_type)
    if other_config:
        _, _, _, other, _ = _ftp_snapshot(other_config, client=client, now=now, actor=actor, snapshots=snapshots)
    if not other:
        raise FtpSourceWaiting(f'Waiting for a {other_type} file to validate Rates and Zones together.')

    sources = {configuration.file_type: external_file, other_type: other}
    for file_type, source in current.items():
        if sources[file_type].sha256 == source.sha256:
            sources[file_type] = source

    rates, zones = sources['RATES'], sources['ZONES']
    pair_key = (rates.pk, zones.pk)
    if pair_key in pair_errors:
        raise FtpInboxError(pair_errors[pair_key])
    try:
        return apply_rate_pair(rates, zones, current_pair, actor=actor, request=request)
    except FtpInboxError as exc:
        pair_errors[pair_key] = str(exc)
        raise


@transaction.atomic
def process_ftp_configuration(
    configuration_or_id,
    *,
    actor=None,
    request=None,
    trigger='MANUAL',
    force=False,
    now=None,
    snapshots=None,
    pair_errors=None,
    apply_customers_now=False,
) -> dict:
    """Register FTP files and apply them in scheduled runs or a confirmed Customer import."""
    configuration_id = (
        configuration_or_id.pk
        if isinstance(configuration_or_id, FtpImportConfiguration)
        else int(configuration_or_id)
    )
    automatic = trigger == 'AUTOMATIC'
    requested = FtpImportConfiguration.objects.get(pk=configuration_id)
    if requested.file_type == 'CUSTOMERS' and request is not None:
        if not is_django_administrator(request.user):
            raise PermissionDenied
    import_customers_from_snapshot = requested.file_type == 'CUSTOMERS' and (automatic or apply_customers_now)
    mappings = shared_ftp_configurations()
    mapping = mappings.get(requested.file_type)
    if not requested.active or mapping is None:
        return {
            'configuration_id': requested.pk,
            'status': 'SKIPPED',
            'message': 'Configuration is inactive.',
            'processed': False,
        }
    if request is not None and mapping.pk != requested.pk:
        # Admin entry points pass the authorised shared mapping directly.
        return {
            'configuration_id': requested.pk,
            'status': 'SKIPPED',
            'message': 'Use the shared FTP file configuration.',
            'processed': False,
        }
    snapshots = {} if snapshots is None else snapshots
    pair_errors = {} if pair_errors is None else pair_errors
    if mapping.file_type in RATE_SOURCE_TYPES:
        # Rate sources share one operational pair under the existing rate owner.
        source_client = Client.objects.select_for_update().filter(code__iexact=SUPPORTED_CLIENT).first()
    else:
        source_client = mapping.client
    configuration = (
        FtpImportConfiguration.objects.select_for_update(of=('self',))
        .select_related('client')
        .get(pk=mapping.pk)
    )
    now = now or timezone.now()

    if not configuration.active:
        return {
            'configuration_id': configuration.pk,
            'status': 'SKIPPED',
            'message': 'Configuration is inactive.',
            'processed': False,
        }
    if trigger == 'AUTOMATIC' and not force and not configuration_is_due(
        configuration,
        now=now,
    ):
        return {
            'configuration_id': configuration.pk,
            'status': 'SKIPPED',
            'message': 'Configuration is not due.',
            'processed': False,
        }

    external_file = None
    created = False
    applied_message = None
    product_results = None
    previous_status = configuration.last_status
    previous_snapshot_id = configuration.last_snapshot_id
    try:
        if source_client is None:
            raise FtpInboxError('The operational Rates and Zones owner is not configured.')
        if import_customers_from_snapshot:
            # Take the same Client locks as the Customer importer before locking the snapshot owner.
            list(Client.objects.select_for_update().values_list('pk', flat=True))
        source_path, content, modified_at, external_file, created = _ftp_snapshot(
            configuration, client=source_client, now=now, actor=actor, snapshots=snapshots,
        )
        product_master = None
        stock_master = None
        if configuration.file_type == 'PRODUCTS':
            product_master, _master_created = register_product_master_snapshot(
                content,
                source_path.name,
                actor=actor,
            )
        elif configuration.file_type == 'STOCK':
            stock_master, _master_created = register_stock_master_snapshot(
                content,
                source_path.name,
                actor=actor,
                validate=not automatic,
            )
        if import_customers_from_snapshot:
            if not external_file.last_imported_at:
                applied_message = apply_customers(external_file, content, actor=actor, request=request)
        elif automatic:
            file_type = configuration.file_type
            if file_type in RATE_SOURCE_TYPES:
                applied_message = _apply_rates_or_zones(
                    configuration, external_file, client=source_client, mappings=mappings,
                    now=now, actor=actor, request=request, snapshots=snapshots, pair_errors=pair_errors,
                )
            else:
                external_file = ExternalDataFile.objects.select_for_update().get(pk=external_file.pk)
                if file_type == 'FUEL':
                    activation = _process_fuel_snapshot(external_file, actor=actor, request=request)
                    if activation is not None:
                        applied_message = (
                            f'Fuel file {source_path.name} was validated and activated '
                            f'(snapshot #{external_file.pk}, {activation["configs_updated"]} rate(s) changed).'
                        )
                elif external_file.status == 'VALIDATION_FAILED':
                    raise FtpInboxError(external_file.error_message)
                elif external_file.status in {'UPLOADED', 'VALIDATED', 'IMPORT_FAILED'}:
                    summary = external_file.import_summary or {}
                    if product_master is not None:
                        # Older runs could register the file while skipping an entire customer's products.
                        skipped_under_previous_policy = (
                            summary.get('customer_review') and not summary.get('ftp_product_partial_apply')
                        )
                        if not summary.get('ftp_shared_products') or skipped_under_previous_policy:
                            applied_message, product_results = apply_products(
                                external_file, product_master, actor=actor, request=request,
                            )
                    elif not summary.get('ftp_apply_message'):
                        if stock_master is not None:
                            applied_message = apply_stock(external_file, stock_master, actor=actor)
                        elif file_type == 'SUBURBS':
                            applied_message = apply_postcodes(external_file, actor=actor, request=request)
        status = 'NEW_SNAPSHOT' if created else 'UNCHANGED'
        message = applied_message or (external_file.import_summary or {}).get('ftp_apply_message') or (
            f'Snapshot #{external_file.pk} registered from {source_path.name}.'
            if created
            else f'{source_path.name} is unchanged; snapshot #{external_file.pk} already exists.'
        )
        if (
            automatic and not created and applied_message is None
            and configuration.last_snapshot_id == external_file.pk
            and configuration.last_status in {'NEW_SNAPSHOT', 'UNCHANGED'}
        ):
            _save_result(
                configuration,
                now=now,
                status=configuration.last_status,
                message=configuration.last_message,
                success=True,
            )
            return {
                'configuration_id': configuration.pk,
                'status': 'UNCHANGED',
                'message': configuration.last_message,
                'processed': True,
                'external_file_id': external_file.pk,
            }
        _save_result(
            configuration,
            now=now,
            status=status,
            message=message,
            success=automatic or import_customers_from_snapshot,
            external_file=external_file,
        )
        operational_data_changed = applied_message is not None
        if product_master is not None:
            operational_data_changed = operational_data_changed and external_file.import_summary['products_added'] > 0
        create_audit_event(
            event_type=(
                'FTP_SCHEDULED_FILE_REGISTERED'
                if created
                else 'FTP_SCHEDULED_FILE_UNCHANGED'
            ),
            message=(
                f'{trigger.title()} FTP import: {message}'
            ),
            actor=actor,
            client=configuration.client,
            external_file=external_file,
            metadata={
                'configuration_id': configuration.pk,
                'trigger': trigger,
                'filename': source_path.name,
                'file_type': configuration.file_type,
                'source_modified_at': modified_at.isoformat(),
                'sha256': external_file.sha256,
                'new_snapshot': created,
                'product_master_id': product_master.pk if product_master else None,
                'stock_master_id': stock_master.pk if stock_master else None,
                'operational_data_changed': operational_data_changed,
            },
            request=request,
        )
        return {
            'configuration_id': configuration.pk,
            'status': status,
            'message': message,
            'processed': True,
            'new_snapshot': created,
            'external_file_id': external_file.pk,
            'product_master_id': product_master.pk if product_master else None,
            'stock_master_id': stock_master.pk if stock_master else None,
            'applied': operational_data_changed,
            'fuel_activated': configuration.file_type == 'FUEL' and applied_message is not None,
            'loaded': created or applied_message is not None or previous_snapshot_id != external_file.pk,
            'product_results': product_results,
            'notify': created or applied_message is not None or previous_status in {'ERROR', 'WAITING'},
        }
    except FtpSourceWaiting as exc:
        message = str(exc)
        _save_result(
            configuration,
            now=now,
            status='WAITING',
            message=message,
            external_file=external_file,
        )
        create_audit_event(
            event_type='FTP_SCHEDULED_FILE_WAITING',
            message=message,
            actor=actor,
            client=configuration.client,
            severity='WARNING',
            metadata={
                'configuration_id': configuration.pk,
                'trigger': trigger,
                'filename': configuration.filename,
                'file_type': configuration.file_type,
                'operational_data_changed': False,
            },
            request=request,
        )
        return {
            'configuration_id': configuration.pk,
            'status': 'WAITING',
            'message': message,
            'processed': True,
            'notify': previous_status != 'WAITING',
        }
    except Exception as exc:
        if applied_message is not None:
            raise
        message = str(exc)
        if isinstance(exc, CustomerImportError) and external_file is not None:
            external_file.status = 'VALIDATION_FAILED'
            external_file.error_message = message
            external_file.save(update_fields=['status', 'error_message'])
        if automatic and configuration.file_type == 'FUEL':
            message = (
                f'Fuel file {configuration.filename} was rejected. '
                f'Current fuel rates were kept. {message}'
            )
        elif automatic:
            message = f'{configuration.filename} could not be applied. Current data were kept. {message}'
        already_reported = (
            configuration.last_status == 'ERROR' and configuration.last_message == message
            and (external_file is None or configuration.last_snapshot_id == external_file.pk)
        )
        _save_result(
            configuration,
            now=now,
            status='ERROR',
            message=message,
            external_file=external_file,
        )
        if already_reported:
            return {
                'configuration_id': configuration.pk,
                'status': 'ERROR',
                'message': message,
                'processed': True,
                'external_file_id': external_file.pk if external_file else None,
            }
        create_audit_event(
            event_type='FTP_SCHEDULED_FILE_ERROR',
            message=message,
            actor=actor,
            client=configuration.client,
            external_file=external_file,
            severity='ERROR',
            metadata={
                'configuration_id': configuration.pk,
                'trigger': trigger,
                'filename': configuration.filename,
                'file_type': configuration.file_type,
                'operational_data_changed': False,
            },
            request=request,
        )
        return {
            'configuration_id': configuration.pk,
            'status': 'ERROR',
            'message': message,
            'processed': True,
            'new_snapshot': created,
            'external_file_id': external_file.pk if external_file else None,
            'notify': True,
        }


def process_due_ftp_configurations(*, now=None) -> dict:
    """Process each enabled FTP file under the shared schedule."""
    now = now or timezone.now()
    schedule = FtpImportSchedule.objects.first()
    mappings = list(shared_ftp_configurations().values())
    snapshots = {}
    pair_errors = {}
    results = []
    for mapping in mappings:
        result = process_ftp_configuration(
            mapping.pk,
            trigger='AUTOMATIC',
            now=now,
            snapshots=snapshots,
            pair_errors=pair_errors,
        )
        result.update(filename=mapping.filename, file_type=mapping.file_type)
        results.append(result)
    email_ftp_cycle(results)
    processed = [item for item in results if item['processed']]
    return {
        'configured': len(mappings),
        'schedule_configured': schedule is not None,
        'processed': len(processed),
        'new_snapshots': sum(item.get('new_snapshot', False) for item in processed),
        'applied': sum(item.get('applied', False) for item in processed),
        'fuel_activated': sum(item.get('fuel_activated', False) for item in processed),
        'unchanged': sum(item['status'] == 'UNCHANGED' for item in processed),
        'waiting': sum(item['status'] == 'WAITING' for item in processed),
        'errors': sum(item['status'] == 'ERROR' for item in processed),
        'skipped': sum(item['status'] == 'SKIPPED' for item in results),
        'results': results,
    }
