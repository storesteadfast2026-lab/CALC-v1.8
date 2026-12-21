from django.core.mail import EmailMessage
from django.db import transaction

from apps.authentication_gateway.models import InterfaceSettings
from apps.authentication_gateway.support_messages import FTP_REPORT_DEFAULT_MESSAGE
from apps.imports.models import ExternalDataFile


def _product_details(products):
    lines = []
    has_issues = bool(products['unprocessed'] or products['rows_without_customer'])
    for customer in products['customers']:
        imported, review, invalid = customer['imported'], customer['review'], customer['invalid']
        has_issues = has_issues or bool(review or invalid)
        lines.extend([
            customer['code'],
            f'Imported ({len(imported)}): {", ".join(imported) or "None"}',
            f'Already current: {customer["unchanged"]}',
            f'Products to review: {len(review)}',
        ])
        lines.extend(f'- {sku}: {"; ".join(reasons)}' for sku, reasons in review.items())
        lines.append(f'Invalid rows: {len(invalid)}')
        for row in invalid:
            sku = row['product_code_normalized'] or 'No SKU'
            errors = '; '.join(row['validation_errors'])
            lines.append(f'- {sku} (row {row["source_row_number"]}): {errors}')
    for code, count in sorted(products['unprocessed'].items()):
        lines.append(f'{code}: {count} rows not imported (customer not enabled for product imports).')
    if products['rows_without_customer']:
        lines.append(f'{products["rows_without_customer"]} rows not imported (missing Customer).')
    return lines, has_issues


def _source_details(source, products):
    summary = source.import_summary or {}
    validation = source.validation_summary or {}
    if source.file_type == 'PRODUCTS' and products is not None:
        lines, has_issues = _product_details(products)
        return [f'New products imported: {summary["products_added"]}', *lines], has_issues
    if source.file_type == 'STOCK':
        return [f'Stock rows validated for reference: {validation.get("rows_valid", 0)}'], False
    if source.file_type == 'FUEL':
        unmatched = summary.get('ratecards_not_found_in_django', [])
        lines = [
            f'Fuel rows loaded into the shared file: {summary.get("rows_received", 0)}',
            f'Carrier settings updated: {summary.get("configs_updated", 0)}',
            f'Carrier settings already current: {summary.get("configs_unchanged", 0)}',
        ]
        if unmatched:
            lines.append(f'Rate cards without a matching carrier setting: {", ".join(unmatched)}')
        return lines, bool(unmatched)
    if source.file_type == 'SUBURBS':
        excluded = summary.get('source_rows_excluded', 0)
        lines = [
            f'Postcodes added: {summary.get("created_count", 0)}',
            f'Already current: {summary.get("existing_confirmed_in_current_source", 0)}',
            f'Rows excluded: {excluded}',
        ]
        examples = validation.get('excluded_rows', [])
        lines.extend(f'- Row {row["source_row"]}: {row["reason"]}' for row in examples)
        if excluded > len(examples):
            lines.append(f'- {excluded - len(examples)} additional rows excluded.')
        return lines, bool(excluded)
    if source.file_type in {'RATES', 'ZONES'}:
        preview = validation.get('load_preview', {})
        warnings = summary.get('operational_validation', {}).get('warnings', [])
        lines = [f'Rows loaded: {summary.get("rows_loaded", 0)}']
        if source.file_type == 'RATES' and 'cards_changed' in preview:
            lines.extend(
                f'Rate cards {change}: {preview[f"cards_{change}"]["count"]}'
                for change in ('added', 'changed', 'removed')
            )
        if source.file_type == 'ZONES' and 'rows_in_file' in preview:
            outside_scope = preview['rows_in_file'] - preview['rows_for_client']
            if outside_scope:
                lines.append(f'Rows outside the configured zone scope: {outside_scope}')
            if 'rows_added' in preview:
                lines.extend(f'Rows {change}: {preview[f"rows_{change}"]}' for change in ('added', 'removed'))
        lines.extend(f'- {warning["carrier"]}: {warning["detail"]}' for warning in warnings)
        return lines, bool(warnings)
    return [], False


def email_ftp_cycle(results):
    if not any(result.get('notify') for result in results):
        return
    preferences = (InterfaceSettings.objects.filter(pk=1)
                   .values_list('customer_service_messages', flat=True).first()) or {}
    recipient = preferences.get('ftp_report_recipient', '').strip()
    if not recipient:
        return
    sources = ExternalDataFile.objects.in_bulk(
        result['external_file_id'] for result in results if result.get('loaded')
    )
    sections = [preferences.get('ftp_report_message') or FTP_REPORT_DEFAULT_MESSAGE]
    for result in results:
        filename = result['filename']
        status = result['status']
        source = sources.get(result.get('external_file_id')) if result.get('loaded') else None
        if status in {'ERROR', 'WAITING'}:
            label = 'Failed' if status == 'ERROR' else 'Waiting'
            details = [result['message'], 'No records from this file were applied.']
        elif status == 'SKIPPED':
            label, details = 'Not checked', [result['message']]
        elif source is None:
            label, details = 'OK (unchanged)', ['No new records to apply.']
        else:
            details, has_issues = _source_details(source, result.get('product_results'))
            label = 'OK (with items to review)' if has_issues else 'OK (processed)'
        sections.append('\n'.join([f'{filename} — {label}', *details]))

    email = EmailMessage('FTP import results', '\n\n'.join(sections), to=[recipient])
    transaction.on_commit(email.send, robust=True)
