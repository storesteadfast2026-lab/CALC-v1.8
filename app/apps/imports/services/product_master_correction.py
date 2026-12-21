"""Read and write customer-specific correction workbooks."""
from io import BytesIO

import xlrd
import xlwt

from apps.imports.models import ProductMasterCorrection

from .product_file_adapters.adapter import _open_legacy_xls
from .product_master import _read_product_master, normalize_customer, read_stored_product_master
from .product_source import _parse_product_records
from .xlsx_reader import SourceImportError, normalize_product_sku


def _read_workbook(content, filename):
    source = _read_product_master(content, filename)
    if source.source_format != 'XLS':
        raise SourceImportError('Save the workbook in Excel 97-2003 (.xls) format.')
    book = _open_legacy_xls(content)
    try:
        sheet = book.sheet_by_name(source.worksheet)
        cells = [[[cell.ctype, cell.value] for cell in sheet.row(index)]
                 for index in range(sheet.nrows)]
        return source, cells, book.datemode, book.nsheets
    finally:
        book.release_resources()


def _original_workbook(master):
    return _read_workbook(read_stored_product_master(master), master.original_filename)


def download_blocked_products(master, customer, blocked):
    source, cells, date_mode, _ = _original_workbook(master)
    saved = ProductMasterCorrection.objects.filter(master=master, customer=customer).first()
    corrections = saved.rows if saved else {}
    book = xlwt.Workbook()
    book.set_dates_1904(bool(date_mode))
    sheet = book.add_sheet(source.worksheet)
    date_style = xlwt.easyxf(num_format_str='yyyy-mm-dd hh:mm:ss')

    def write_row(row_index, row):
        for column, (cell_type, value) in enumerate(row):
            if cell_type == xlrd.XL_CELL_DATE:
                sheet.write(row_index, column, value, date_style)
            elif cell_type == xlrd.XL_CELL_BOOLEAN:
                sheet.write(row_index, column, bool(value))
            elif cell_type == xlrd.XL_CELL_ERROR:
                sheet.row(row_index).set_cell_error(column, value)
            elif cell_type not in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                sheet.write(row_index, column, value)

    write_row(source.header_row - 1, cells[source.header_row - 1])
    for index, original_row in enumerate(sorted(blocked.values()), start=source.header_row):
        corrected = corrections.get(str(original_row))
        write_row(index, corrected['cells'] if corrected else cells[original_row - 1])
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def validate_blocked_products(master, customer, blocked, content, filename, *, validation_event_id):
    original, _, original_date_mode, _ = _original_workbook(master)
    source, cells, date_mode, sheet_count = _read_workbook(content, filename)
    if (sheet_count != 1 or source.worksheet != original.worksheet
            or source.header_row != original.header_row or source.headers != original.headers
            or date_mode != original_date_mode):
        raise SourceImportError('Keep the worksheet, header and column order from the download.')

    records = {}
    for record in source.records:
        sku = normalize_product_sku(record.get('code'))
        if normalize_customer(record.get('customer')) != customer.code or sku not in blocked:
            raise SourceImportError('The workbook must contain only the currently blocked SKUs for this customer.')
        if sku in records:
            raise SourceImportError('Each blocked SKU must appear exactly once.')
        records[sku] = record

    parsed_rows = {record['_row_number'] for record in records.values()}
    extra_rows = any(
        any(value != '' for _, value in row)
        for number, row in enumerate(cells, start=1)
        if number != source.header_row and number not in parsed_rows
    )
    if records.keys() != blocked.keys() or source.rejected_rows or extra_rows:
        raise SourceImportError('Keep all blocked SKUs from the download and remove any extra rows.')

    _, errors, duplicates, _, _ = _parse_product_records(list(records.values()), with_customer=True)
    if errors or duplicates:
        raise SourceImportError('Some rows contain invalid values. Check the workbook and try again.')

    saved, _ = ProductMasterCorrection.objects.get_or_create(master=master, customer=customer)
    for sku, record in records.items():
        original_row = blocked[sku]
        saved.rows[str(original_row)] = {
            'record': {**record, '_row_number': original_row},
            'cells': cells[record['_row_number'] - 1],
            'validation_event_id': validation_event_id,
        }
    saved.save(update_fields=['rows'])
