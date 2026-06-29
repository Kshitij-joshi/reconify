import re
import difflib
from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from .models import Client, UploadJob, InvoiceLedger, ReconciliationLog

def normalize_invoice_number(raw: str) -> str:
    """
    Normalizes an invoice number:
    1. Removes all non-alphanumeric characters, converts to uppercase.
    2. Strips leading zeros.
    """
    if not raw:
        return '0'
    # Step 1: Remove non-alphanumeric and uppercase
    step1 = re.sub(r'[^A-Za-z0-9]', '', str(raw)).upper()
    # Step 2: Strip leading zeros
    step2 = step1.lstrip('0')
    return step2 if step2 else '0'

def run_reconciliation(client_id, job_id):
    """
    Runs the reconciliation engine for a client triggered by an upload job.
    Matches Books vs Portal records across all periods.
    """
    try:
        # Load client and job
        client = Client.objects.get(id=client_id)
        job = UploadJob.objects.get(id=job_id)
        threshold = Decimal(str(client.threshold_limit))
        fuzzy_enabled = client.fuzzy_matching_enabled
        
        # We wrap the engine execution in an atomic database transaction
        with transaction.atomic():
            # Set job status to PROCESSING
            job.status = 'PROCESSING'
            job.save()

            # 1. Fetch Books records not fully matched
            books_records = list(InvoiceLedger.objects.filter(
                client=client, 
                source_type='BOOKS'
            ).exclude(status='FULLY_MATCHED'))

            # 2. Fetch Portal records not fully matched
            portal_records = list(InvoiceLedger.objects.filter(
                client=client, 
                source_type='PORTAL'
            ).exclude(status='FULLY_MATCHED'))

            # Helper sorting method since order_type_independent_sorting() isn't standard, we'll sort in memory:
            # We want to match closest periods first, so sort portal records by period desc, and then by id
            portal_records.sort(key=lambda x: (x.period, str(x.id)), reverse=True)
            books_records.sort(key=lambda x: (x.period, str(x.id)))

            # Build exact match lookup dictionary for Portal records
            # Key: (normalized_invoice_number, supplier_gstin) -> list of portal records
            portal_lookup = {}
            for pr in portal_records:
                key = (pr.normalized_invoice_number, pr.supplier_gstin)
                if key not in portal_lookup:
                    portal_lookup[key] = []
                portal_lookup[key].append(pr)

            matched_books_ids = set()
            matched_portal_ids = set()
            logs_to_create = []
            records_to_update = []
            
            # PASS 1: Exact Composite Matches
            for br in books_records:
                key = (br.normalized_invoice_number, br.supplier_gstin)
                if key in portal_lookup and portal_lookup[key]:
                    # Pick the closest portal record candidate (already sorted by period desc)
                    pr = portal_lookup[key].pop(0)
                    
                    matched_books_ids.add(br.id)
                    matched_portal_ids.add(pr.id)
                    
                    # Calculate difference in total tax amount
                    diff = abs(br.total_tax_amount - pr.total_tax_amount)
                    
                    if diff == Decimal('0.00'):
                        match_type = 'FULLY_MATCHED'
                    elif diff <= threshold:
                        match_type = 'PARTIAL_MATCH'
                    else:
                        match_type = 'MISMATCHED'
                        
                    br.status = match_type
                    pr.status = match_type
                    
                    records_to_update.extend([br, pr])
                    
                    logs_to_create.append(ReconciliationLog(
                        books_invoice=br,
                        portal_invoice=pr,
                        client=client,
                        match_type=match_type,
                        amount_difference=diff,
                        normalization_applied="Exact composite key match (Normalized Inv No + Supplier GSTIN)",
                        matched_by_job=job,
                        period_books=br.period,
                        period_portal=pr.period,
                        is_cross_period=(br.period != pr.period)
                    ))

            # PASS 2: Fuzzy Matches (if enabled)
            if fuzzy_enabled:
                # Get remaining unmatched portal records (those not popped from portal_lookup)
                remaining_portals = []
                for key, pr_list in portal_lookup.items():
                    for pr in pr_list:
                        if pr.id not in matched_portal_ids:
                            remaining_portals.append(pr)
                            
                # Group remaining portals by supplier GSTIN to limit string comparisons
                portal_by_gstin = {}
                for pr in remaining_portals:
                    if pr.supplier_gstin not in portal_by_gstin:
                        portal_by_gstin[pr.supplier_gstin] = []
                    portal_by_gstin[pr.supplier_gstin].append(pr)

                for br in books_records:
                    if br.id in matched_books_ids:
                        continue
                        
                    gstin = br.supplier_gstin
                    if gstin in portal_by_gstin and portal_by_gstin[gstin]:
                        best_ratio = 0.0
                        best_match_pr = None
                        
                        for pr in portal_by_gstin[gstin]:
                            if pr.id in matched_portal_ids:
                                continue
                            # Calculate similarity ratio between normalized invoice numbers
                            ratio = difflib.SequenceMatcher(None, br.normalized_invoice_number, pr.normalized_invoice_number).ratio()
                            if ratio > best_ratio:
                                best_ratio = ratio
                                best_match_pr = pr
                                
                        # Fuzzy match threshold is 85% similarity
                        if best_ratio >= 0.85 and best_match_pr is not None:
                            pr = best_match_pr
                            
                            # Pop from grouped portals list to avoid matching twice
                            portal_by_gstin[gstin].remove(pr)
                            
                            matched_books_ids.add(br.id)
                            matched_portal_ids.add(pr.id)
                            
                            diff = abs(br.total_tax_amount - pr.total_tax_amount)
                            
                            if diff == Decimal('0.00'):
                                match_type = 'FULLY_MATCHED'
                            elif diff <= threshold:
                                match_type = 'PARTIAL_MATCH'
                            else:
                                match_type = 'MISMATCHED'
                                
                            br.status = match_type
                            pr.status = match_type
                            
                            records_to_update.extend([br, pr])
                            
                            logs_to_create.append(ReconciliationLog(
                                books_invoice=br,
                                portal_invoice=pr,
                                client=client,
                                match_type=match_type,
                                amount_difference=diff,
                                normalization_applied=f"Fuzzy Match similarity {best_ratio:.2f}",
                                matched_by_job=job,
                                period_books=br.period,
                                period_portal=pr.period,
                                is_cross_period=(br.period != pr.period)
                            ))

            # Batch update the invoice ledger statuses
            if records_to_update:
                # Use bulk_update to update status field for all modified records
                InvoiceLedger.objects.bulk_update(records_to_update, ['status'])
                
            # Batch insert reconciliation logs
            if logs_to_create:
                ReconciliationLog.objects.bulk_create(logs_to_create)

            # Update job metrics
            job.status = 'COMPLETED'
            # Count the records parsed in this upload job
            job.books_rows_parsed = InvoiceLedger.objects.filter(upload_job=job, source_type='BOOKS').count()
            job.portal_rows_parsed = InvoiceLedger.objects.filter(upload_job=job, source_type='PORTAL').count()
            # Count total matches created by this job (logs_to_create represents matches established in this run)
            job.rows_matched = len(logs_to_create)
            job.completed_at = timezone.now()
            job.save()

    except Exception as e:
        # Mark job as failed and log error
        try:
            job = UploadJob.objects.get(id=job_id)
            job.status = 'FAILED'
            job.error_message = str(e)
            job.completed_at = timezone.now()
            job.save()
        except Exception:
            pass
        raise e
