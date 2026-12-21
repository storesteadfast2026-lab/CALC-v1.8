from django.db import transaction
from django.utils import timezone

from apps.clients.customer_import import import_customers
from apps.clients.models import Customer
from apps.imports.management.commands.validate_sth_rate_sources import validate_sources
from apps.imports.services.ftp_inbox import FtpInboxError
from apps.imports.services.global_stock_master import validate_stock_master
from apps.imports.services.postcodes import activate_postcodes_file, validate_postcodes_file
from apps.imports.services.product_dimensions import cubic_dimension_confirmation_factor
from apps.imports.models import ExternalDataFile
from apps.imports.services.product_master import (
    import_new_products_from_master,
    new_product_warnings,
    product_master_records_by_customer,
    reconciliation_rows_for_customer,
    validate_product_master,
)
from apps.imports.services.product_reconciliation_workspace import build_workspace
from apps.imports.services.rate_source_load import load_source, prepare_source, read_source_bytes
from apps.imports.services.ratecard_operational import activate_operational_pair, build_operational_gate


def _record_master_application(external_file, master, *, message, summary):
    external_file.status = 'VALIDATED'
    external_file.validated_at = timezone.now()
    external_file.validated_by = master.validated_by
    external_file.validation_summary = master.validation_summary
    external_file.import_summary = {**external_file.import_summary, **summary, 'ftp_apply_message': message}
    external_file.error_message = ''
    external_file.save(update_fields=[
        'status', 'validated_at', 'validated_by', 'validation_summary', 'import_summary', 'error_message',
    ])
    return message


@transaction.atomic
def apply_customers(external_file, content, *, actor=None, request=None):
    history = import_customers(
        content, filename=external_file.original_filename, actor=actor, request=request,
    )
    message = (
        f'Customers imported: {history.created_count} added, '
        f'{history.updated_count} updated.'
    )
    external_file.status = 'IMPORTED'
    external_file.validated_at = history.uploaded_at
    external_file.validated_by = history.uploaded_by
    external_file.last_imported_at = history.uploaded_at
    external_file.imported_by = history.uploaded_by
    external_file.validation_summary = {'rows_valid': history.total_rows}
    external_file.import_summary = {
        'customer_import_id': history.pk,
        'ftp_apply_message': message,
    }
    external_file.error_message = ''
    external_file.save(update_fields=[
        'status', 'validated_at', 'validated_by', 'last_imported_at', 'imported_by',
        'validation_summary', 'import_summary', 'error_message',
    ])
    return message


@transaction.atomic
def apply_stock(external_file, master, *, actor=None):
    if master.status != 'VALIDATED':
        master = validate_stock_master(master.pk, actor=actor)
    if master.status != 'VALIDATED':
        raise FtpInboxError(master.error_message)
    summary = master.validation_summary
    rejected = summary.get('rows_rejected_by_reader', 0) + summary.get('rows_invalid', 0)
    if rejected:
        details = (summary.get('invalid_rows') or summary.get('reader_rejected') or [])[:3]
        raise FtpInboxError(f'Stock contains {rejected} invalid row(s). {details}')
    return _record_master_application(
        external_file, master,
        message=f'Stock validated for informational inventory ({summary["rows_valid"]} rows).',
        summary={'stock_master_id': master.pk},
    )


def _apply_customer_products(master, customer, records, *, actor, request, confirmation_factor):
    source_rows, invalid = reconciliation_rows_for_customer(
        master, customer, include_invalid=True, customer_records=records,
    )
    invalid_skus = {row['product_code_normalized'] for row in invalid}
    client = customer.linked_client
    source = ExternalDataFile(client=client, file_type='PRODUCTS',
                              status='VALIDATED', original_filename=master.original_filename)
    rows, _ = build_workspace(source, source_rows=source_rows, pending_rejected=0, include_decisions=False)
    eligible = []
    review = {}
    unchanged = 0
    for row in rows:
        if row['sku'] in invalid_skus:
            if row['status'] == 'SOURCE_ONLY':
                review[row['sku']] = ['Another row for this SKU is invalid.']
            continue
        if row['status'] == 'SOURCE_ONLY':
            warnings = new_product_warnings(row, client, confirmation_factor=confirmation_factor)
            if warnings:
                review[row['sku']] = warnings
            else:
                eligible.append(row['sku'])
        elif row['status'] == 'DIFFERENT':
            fields = ', '.join(row['changed_fields'])
            review[row['sku']] = [f'Differs from the product currently in use ({fields}).']
        elif row['status'] == 'DUPLICATE_SOURCE':
            review[row['sku']] = ['Duplicate SKU in the file.']
        elif row['status'] == 'SAME':
            unchanged += 1
    if eligible:
        import_new_products_from_master(
            master, customer, eligible, actor=actor, request=request,
            automatic=True, customer_records=records,
        )
    return eligible, review, invalid, unchanged


def _product_review_message(customer_code, review, invalid):
    issues = []
    if review:
        examples = ', '.join(list(review)[:5])
        issues.append(f'{len(review)} product(s) to review for {customer_code}. Example SKUs: {examples}.')
    if invalid:
        examples = ', '.join(str(row['source_row_number']) for row in invalid[:5])
        issues.append(f'{len(invalid)} invalid row(s) for {customer_code}. Source rows: {examples}.')
    return ' '.join(issues)


@transaction.atomic
def apply_products(external_file, master, *, actor=None, request=None):
    if master.status != 'VALIDATED':
        master = validate_product_master(master.pk, actor=actor)
    if master.status != 'VALIDATED':
        raise FtpInboxError(master.error_message)
    if master.validation_summary.get('rows_rejected_by_reader'):
        raise FtpInboxError('Product Master contains unreadable rows. Review the source file.')

    records = product_master_records_by_customer(master)
    customers = Customer.objects.filter(
        code__in=records.keys(), linked_client__active=True, is_special=False,
    ).select_related('linked_client').order_by('pk')
    confirmation_factor = cubic_dimension_confirmation_factor()
    added = 0
    review = []
    results = []
    unprocessed = dict(master.validation_summary['customer_counts'])
    for customer in customers:
        unprocessed.pop(customer.code, None)
        imported, pending, invalid, unchanged = _apply_customer_products(
            master, customer, records[customer.code], actor=actor, request=request,
            confirmation_factor=confirmation_factor,
        )
        added += len(imported)
        results.append({
            'code': customer.code, 'imported': imported, 'review': pending,
            'invalid': invalid, 'unchanged': unchanged,
        })
        if pending or invalid:
            review.append(_product_review_message(customer.code, pending, invalid))

    message = '1 new product added.' if added == 1 else f'{added} new products added.'
    if review:
        message = f'{message} See Product Reconciliation. {" ".join(review)}'
    message = _record_master_application(
        external_file, master, message=message,
        summary={'product_master_id': master.pk, 'ftp_shared_products': True, 'ftp_product_partial_apply': True,
                 'customer_review': review, 'products_added': added},
    )
    return message, {
        'customers': results,
        'unprocessed': unprocessed,
        'rows_without_customer': master.validation_summary['rows_omitted_without_customer'],
    }


def apply_postcodes(external_file, *, actor=None, request=None):
    summary = validate_postcodes_file(external_file, actor=actor, request=request)
    # The established validator excludes unsupported source records from its additive policy.
    result = activate_postcodes_file(external_file, actor=actor, request=request)
    return (
        f'Postcodes validated and activated ({result["created_count"]} added, '
        f'{summary["excluded_rows_count"]} rows excluded by the postcode policy).'
    )


@transaction.atomic
def apply_rate_pair(rates, zones, current_pair, *, actor=None, request=None):
    if current_pair and (rates.pk, zones.pk) == tuple(source.pk for source in current_pair):
        return None
    for source in (rates, zones):
        if source.status == 'ACTIVE':
            continue
        if source.status not in {'UPLOADED', 'VALIDATED', 'VALIDATION_FAILED'}:
            raise FtpInboxError(f'{source.original_filename} refers to a {source.get_status_display()} version.')
        prepare_source(source, actor=actor, request=request)
        if source.status != 'VALIDATED':
            raise FtpInboxError(f'{source.original_filename}: {source.error_message}')

    report = validate_sources(read_source_bytes(rates), read_source_bytes(zones), rates.original_filename)
    gate = build_operational_gate(report)
    if not gate['activation_allowed']:
        details = '; '.join(f"{item['carrier']}: {item['detail']}" for item in gate['blockers'])
        raise FtpInboxError(f'Rates and Zones did not pass operational validation. {details}')
    for source in (rates, zones):
        if source.status != 'ACTIVE':
            load_source(source, actor=actor, request=request, retain_history=True)
    activate_operational_pair(rates, zones, gate, actor=actor, request=request)
    return f'Rates #{rates.pk} and Zones #{zones.pk} activated together ({len(gate["warnings"])} warnings).'
