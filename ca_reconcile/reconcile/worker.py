import os
from django.utils import timezone
from django.db import connection
from .models import UploadJob, InvoiceLedger
from .parser import parse_excel_file, validate_magic_bytes
from .engine import run_reconciliation, normalize_invoice_number

def execute_job(job_id):
    """
    Executes the ingestion and reconciliation job steps for both books and portal files.
    """
    try:
        # Load job
        job = UploadJob.objects.get(id=job_id)
        job.status = 'PROCESSING'
        job.save()

        ledger_records = []

        # 1. Process BOOKS file
        if job.books_file_path:
            if not os.path.exists(job.books_file_path):
                raise FileNotFoundError(f"Books file not found at {job.books_file_path}")

            with open(job.books_file_path, 'rb') as f:
                books_content = f.read()

            if not validate_magic_bytes(books_content):
                raise ValueError("Books file validation failed: Not a valid Excel workbook.")

            books_rows = parse_excel_file(books_content, 'BOOKS')
            for r in books_rows:
                normalized_inv = normalize_invoice_number(r['raw_invoice_number'])
                ledger_records.append(InvoiceLedger(
                    upload_job=job,
                    client=job.client,
                    source_type='BOOKS',
                    period=job.period,
                    raw_invoice_number=r['raw_invoice_number'],
                    normalized_invoice_number=normalized_inv,
                    supplier_gstin=r['supplier_gstin'],
                    supplier_name=r['supplier_name'],
                    taxable_amount=r['taxable_amount'],
                    igst_amount=r['igst_amount'],
                    cgst_amount=r['cgst_amount'],
                    sgst_amount=r['sgst_amount'],
                    total_tax_amount=r['total_tax_amount'],
                    status='UNMATCHED'
                ))
            job.books_rows_parsed = len(books_rows)

        # 2. Process PORTAL file
        if job.portal_file_path:
            if not os.path.exists(job.portal_file_path):
                raise FileNotFoundError(f"Portal file not found at {job.portal_file_path}")

            with open(job.portal_file_path, 'rb') as f:
                portal_content = f.read()

            if not validate_magic_bytes(portal_content):
                raise ValueError("Portal file validation failed: Not a valid Excel workbook.")

            portal_rows = parse_excel_file(portal_content, 'PORTAL')
            for r in portal_rows:
                normalized_inv = normalize_invoice_number(r['raw_invoice_number'])
                ledger_records.append(InvoiceLedger(
                    upload_job=job,
                    client=job.client,
                    source_type='PORTAL',
                    period=job.period,
                    raw_invoice_number=r['raw_invoice_number'],
                    normalized_invoice_number=normalized_inv,
                    supplier_gstin=r['supplier_gstin'],
                    supplier_name=r['supplier_name'],
                    taxable_amount=r['taxable_amount'],
                    igst_amount=r['igst_amount'],
                    cgst_amount=r['cgst_amount'],
                    sgst_amount=r['sgst_amount'],
                    total_tax_amount=r['total_tax_amount'],
                    status='UNMATCHED'
                ))
            job.portal_rows_parsed = len(portal_rows)

        # Perform Bulk Create in a transaction
        if ledger_records:
            InvoiceLedger.objects.bulk_create(ledger_records)
        
        job.save()

        # Trigger matching engine
        run_reconciliation(job.client.id, job.id)

    except Exception as e:
        try:
            job = UploadJob.objects.get(id=job_id)
            job.status = 'FAILED'
            job.error_message = str(e)
            job.completed_at = timezone.now()
            job.save()
        except Exception:
            pass
        raise e

def process_upload_job_thread(job_id):
    """
    Wrapper function run inside a thread. Safely closes database connection on exit.
    """
    try:
        execute_job(job_id)
    finally:
        connection.close()
