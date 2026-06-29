import os
import uuid
import threading
from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from django.contrib import messages
from django.db import models
from django.utils import timezone
from django.core.paginator import Paginator

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from .models import Client, UploadJob, InvoiceLedger, ReconciliationLog
from .forms import CAFirmRegisterForm, CAFirmLoginForm, ClientForm, UploadForm
from .worker import process_upload_job_thread

def register_view(request):
    if request.user.is_authenticated:
        return redirect('clients_list')
    if request.method == 'POST':
        form = CAFirmRegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Welcome to Reconify, {user.name}!")
            return redirect('clients_list')
    else:
        form = CAFirmRegisterForm()
    return render(request, 'reconcile/register.html', {'form': form})

def login_view(request):
    if request.user.is_authenticated:
        return redirect('clients_list')
    if request.method == 'POST':
        form = CAFirmLoginForm(request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f"Logged in successfully. Welcome back, {user.name}!")
            return redirect('clients_list')
    else:
        form = CAFirmLoginForm()
    return render(request, 'reconcile/login.html', {'form': form})

def logout_view(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect('login')

@login_required
def client_list_view(request):
    # Fetch all active clients for the CA Firm
    clients = Client.objects.filter(ca_firm=request.user, is_active=True).order_by('name')
    
    # Global metrics across all clients of this CA
    total_clients = clients.count()
    
    # Fetch jobs and ledger records related to this CA's clients
    client_ids = clients.values_list('id', flat=True)
    total_jobs = UploadJob.objects.filter(client_id__in=client_ids).count()
    
    # Total matched invoices
    total_matched_invoices = InvoiceLedger.objects.filter(
        client_id__in=client_ids,
        status='FULLY_MATCHED'
    ).count()
    
    # Total claimed ITC (tax value of matched books invoices)
    total_claimed_itc = InvoiceLedger.objects.filter(
        client_id__in=client_ids,
        source_type='BOOKS',
        status='FULLY_MATCHED'
    ).aggregate(sum_val=models.Sum('total_tax_amount'))['sum_val'] or Decimal('0.00')

    # Recent activity: latest 5 upload jobs
    recent_jobs = UploadJob.objects.filter(
        client_id__in=client_ids
    ).order_by('-created_at')[:5]

    # Report: Match status summary per client for their latest period
    client_reports = []
    for client in clients:
        # Find the latest period uploaded for this client
        latest_job = UploadJob.objects.filter(client=client).order_by('-period').first()
        if latest_job:
            period = latest_job.period
            # Aggregate stats
            books_qs = InvoiceLedger.objects.filter(client=client, source_type='BOOKS', period=period)
            portal_qs = InvoiceLedger.objects.filter(client=client, source_type='PORTAL', period=period)
            
            fully_matched = books_qs.filter(status='FULLY_MATCHED').count()
            partial_match = books_qs.filter(status='PARTIAL_MATCH').count()
            unmatched = books_qs.filter(status='UNMATCHED').count() + portal_qs.filter(status='UNMATCHED').count()
            
            client_reports.append({
                'client': client,
                'period': period,
                'fully_matched': fully_matched,
                'partial_match': partial_match,
                'unmatched': unmatched,
                'total_books': books_qs.count(),
                'total_portal': portal_qs.count()
            })
        else:
            client_reports.append({
                'client': client,
                'period': 'No data',
                'fully_matched': 0,
                'partial_match': 0,
                'unmatched': 0,
                'total_books': 0,
                'total_portal': 0
            })

    context = {
        'clients': clients,
        'stats': {
            'total_clients': total_clients,
            'total_jobs': total_jobs,
            'total_matched_invoices': total_matched_invoices,
            'total_claimed_itc': total_claimed_itc
        },
        'recent_jobs': recent_jobs,
        'client_reports': client_reports
    }
    return render(request, 'reconcile/clients_list.html', context)

@login_required
def client_create_view(request):
    if request.method == 'POST':
        form = ClientForm(request.POST)
        if form.is_valid():
            client = form.save(commit=False)
            client.ca_firm = request.user
            client.save()
            messages.success(request, f"Client {client.name} created successfully!")
            return redirect('clients_list')
    else:
        form = ClientForm(initial={
            'threshold_limit': request.user.threshold_limit,
            'fuzzy_matching_enabled': request.user.fuzzy_matching_enabled,
        })
    return render(request, 'reconcile/client_form.html', {'form': form, 'title': 'Add New Client'})

@login_required
def client_update_view(request, client_id):
    client = get_object_or_404(Client, id=client_id, ca_firm=request.user, is_active=True)
    if request.method == 'POST':
        form = ClientForm(request.POST, instance=client)
        if form.is_valid():
            form.save()
            messages.success(request, f"Client {client.name} updated successfully!")
            return redirect('clients_list')
    else:
        form = ClientForm(instance=client)
    return render(request, 'reconcile/client_form.html', {'form': form, 'title': 'Edit Client Details', 'client': client})

@login_required
def client_delete_view(request, client_id):
    client = get_object_or_404(Client, id=client_id, ca_firm=request.user, is_active=True)
    if request.method == 'POST':
        client.is_active = False
        client.save()
        messages.success(request, f"Client {client.name} soft-deleted.")
        return redirect('clients_list')
    return render(request, 'reconcile/client_confirm_delete.html', {'client': client})

@login_required
def client_dashboard_view(request, client_id):
    client = get_object_or_404(Client, id=client_id, ca_firm=request.user, is_active=True)
    
    # Get all distinct periods with uploads for this client to populate period filter
    periods_list = InvoiceLedger.objects.filter(client=client).values_list('period', flat=True).distinct()
    periods_list = sorted(list(set(periods_list)), reverse=True)
    
    # Get current period from request or default to newest upload period or current calendar month
    current_period = request.GET.get('period')
    if not current_period:
        if periods_list:
            current_period = periods_list[0]
        else:
            current_period = timezone.now().strftime('%Y-%m')

    # Get uploads and statistics for the period
    upload_jobs = UploadJob.objects.filter(client=client, period=current_period).order_by('-created_at')
    
    # Calculate period stats
    books_qs = InvoiceLedger.objects.filter(client=client, source_type='BOOKS', period=current_period)
    portal_qs = InvoiceLedger.objects.filter(client=client, source_type='PORTAL', period=current_period)
    
    total_books = books_qs.count()
    total_portal = portal_qs.count()
    
    fully_matched = books_qs.filter(status='FULLY_MATCHED').count()
    partial_match = books_qs.filter(status='PARTIAL_MATCH').count()
    mismatched = books_qs.filter(status='MISMATCHED').count()
    unmatched_books = books_qs.filter(status='UNMATCHED').count()
    unmatched_portal = portal_qs.filter(status='UNMATCHED').count()
    
    # Sum up ITC values
    itc_claimable = books_qs.filter(status='FULLY_MATCHED').aggregate(sum_val=models.Sum('taxable_amount'))['sum_val'] or Decimal('0.00')
    itc_in_doubt = books_qs.filter(status__in=['UNMATCHED', 'MISMATCHED']).aggregate(sum_val=models.Sum('taxable_amount'))['sum_val'] or Decimal('0.00')
    
    # Cross period matches
    cross_period_matches = ReconciliationLog.objects.filter(
        client=client,
        is_cross_period=True,
        books_invoice__period=current_period
    ).count()

    stats = {
        'total_books': total_books,
        'total_portal': total_portal,
        'fully_matched': fully_matched,
        'partial_match': partial_match,
        'mismatched': mismatched,
        'unmatched_books': unmatched_books,
        'unmatched_portal': unmatched_portal,
        'itc_claimable': itc_claimable,
        'itc_in_doubt': itc_in_doubt,
        'cross_period_matches': cross_period_matches,
    }

    # Handle file upload form
    if request.method == 'POST':
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            period = form.cleaned_data['period']
            is_reupload = form.cleaned_data['is_reupload']
            
            # Check duplicate upload
            duplicate_exists = UploadJob.objects.filter(
                client=client,
                period=period,
                status__in=['PENDING', 'PROCESSING', 'COMPLETED']
            ).exists()
            
            if duplicate_exists and not is_reupload:
                form.add_error(None, f"A reconciliation has already been run for this client and period. Check 'Is Re-upload/Correction' to overwrite.")
            else:
                # Handle re-upload correction (clean previous records to avoid duplicate contamination)
                if is_reupload:
                    InvoiceLedger.objects.filter(client=client, period=period).delete()
                    UploadJob.objects.filter(client=client, period=period).update(
                        status='FAILED', 
                        error_message="Superseded by re-upload correction"
                    )

                # Save files to media root
                media_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'media', str(request.user.id), str(client.id))
                os.makedirs(media_path, exist_ok=True)
                
                # Books file
                books_file = request.FILES['books_file']
                books_file_name = f"{uuid.uuid4().hex}_books_{books_file.name}"
                books_path = os.path.join(media_path, books_file_name)
                with open(books_path, 'wb+') as destination:
                    for chunk in books_file.chunks():
                        destination.write(chunk)
                        
                # Portal file
                portal_file = request.FILES['portal_file']
                portal_file_name = f"{uuid.uuid4().hex}_portal_{portal_file.name}"
                portal_path = os.path.join(media_path, portal_file_name)
                with open(portal_path, 'wb+') as destination:
                    for chunk in portal_file.chunks():
                        destination.write(chunk)
                
                # Create upload job
                job = UploadJob.objects.create(
                    client=client,
                    ca_firm=request.user,
                    period=period,
                    books_file_path=books_path,
                    portal_file_path=portal_path,
                    status='PENDING'
                )
                
                # Launch thread to parse and reconcile
                threading.Thread(target=process_upload_job_thread, args=(job.id,)).start()
                
                messages.success(request, f"Files uploaded and reconciliation started for period {period} (Job ID: {job.id})")
                return redirect(f"/clients/{client.id}/dashboard/?period={period}")
    else:
        form = UploadForm(initial={'period': current_period})

    context = {
        'client': client,
        'periods': periods_list,
        'current_period': current_period,
        'upload_jobs': upload_jobs,
        'stats': stats,
        'form': form,
    }
    return render(request, 'reconcile/client_dashboard.html', context)

@login_required
def job_status_view(request, job_id):
    job = get_object_or_404(UploadJob, id=job_id, ca_firm=request.user)
    return JsonResponse({
        'job_id': job.id,
        'status': job.status,
        'books_rows_parsed': job.books_rows_parsed,
        'portal_rows_parsed': job.portal_rows_parsed,
        'rows_matched': job.rows_matched,
        'error_message': job.error_message,
        'completed_at': job.completed_at.isoformat() if job.completed_at else None
    })

@login_required
def records_list_view(request, client_id):
    client = get_object_or_404(Client, id=client_id, ca_firm=request.user, is_active=True)
    
    current_period = request.GET.get('period')
    status_filter = request.GET.get('status')
    search_query = request.GET.get('q', '').strip()
    source_filter = request.GET.get('source', '')
    
    # Distinct periods for dropdown
    periods_list = InvoiceLedger.objects.filter(client=client).values_list('period', flat=True).distinct()
    periods_list = sorted(list(set(periods_list)), reverse=True)
    
    # Queryset
    records = InvoiceLedger.objects.filter(client=client).order_by('-period', 'raw_invoice_number')
    
    if current_period:
        records = records.filter(period=current_period)
    if status_filter:
        records = records.filter(status=status_filter)
    if source_filter:
        records = records.filter(source_type=source_filter)
    if search_query:
        records = records.filter(
            models.Q(raw_invoice_number__icontains=search_query) | 
            models.Q(supplier_gstin__icontains=search_query) |
            models.Q(supplier_name__icontains=search_query)
        )
        
    paginator = Paginator(records, 50)  # Paginate: 50 records per page
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    context = {
        'client': client,
        'periods': periods_list,
        'current_period': current_period,
        'status_filter': status_filter,
        'source_filter': source_filter,
        'search_query': search_query,
        'page_obj': page_obj,
        'total_count': records.count(),
    }
    return render(request, 'reconcile/records_list.html', context)

@login_required
def download_report_view(request, client_id):
    client = get_object_or_404(Client, id=client_id, ca_firm=request.user, is_active=True)
    period = request.GET.get('period')
    
    if not period:
        messages.error(request, "Reconciliation period must be specified to export a report.")
        return redirect('clients_list')

    # Query matching data
    fully_matched_logs = ReconciliationLog.objects.filter(client=client, match_type='FULLY_MATCHED', period_books=period)
    partial_matched_logs = ReconciliationLog.objects.filter(client=client, match_type='PARTIAL_MATCH', period_books=period)
    
    # Unmatched
    unmatched_books = InvoiceLedger.objects.filter(client=client, period=period, source_type='BOOKS', status__in=['UNMATCHED', 'MISMATCHED'])
    unmatched_portal = InvoiceLedger.objects.filter(client=client, period=period, source_type='PORTAL', status__in=['UNMATCHED', 'MISMATCHED'])

    wb = Workbook()
    
    # Setup styles
    title_font = Font(name='Segoe UI', size=14, bold=True, color='FFFFFF')
    header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
    body_font = Font(name='Segoe UI', size=10)
    
    header_fill = PatternFill(start_color='1F4E79', end_color='1F4E79', fill_type='solid') # Deep blue
    title_fill = PatternFill(start_color='16365C', end_color='16365C', fill_type='solid') # Dark navy
    
    border_side = Side(border_style='thin', color='D9D9D9')
    cell_border = Border(left=border_side, right=border_side, top=border_side, bottom=border_side)
    
    center_align = Alignment(horizontal='center', vertical='center')
    left_align = Alignment(horizontal='left', vertical='center')
    right_align = Alignment(horizontal='right', vertical='center')

    # SHEET 1: Fully Matched
    ws1 = wb.active
    ws1.title = "Fully Matched Invoices"
    headers1 = [
        "Books Invoice No.", "Portal Invoice No.", "Supplier GSTIN", "Supplier Name",
        "Books Period", "Portal Period", "Is Cross-Period?", "Taxable Amount (Rs.)", "Total Tax Amount (Rs.)"
    ]
    ws1.append(headers1)
    for col_idx, text in enumerate(headers1, 1):
        cell = ws1.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align

    for log in fully_matched_logs:
        ws1.append([
            log.books_invoice.raw_invoice_number,
            log.portal_invoice.raw_invoice_number,
            log.books_invoice.supplier_gstin,
            log.books_invoice.supplier_name,
            log.period_books,
            log.period_portal,
            "Yes" if log.is_cross_period else "No",
            float(log.books_invoice.taxable_amount),
            float(log.books_invoice.total_tax_amount),
        ])

    # SHEET 2: Partial Matches
    ws2 = wb.create_sheet(title="Partial Matches")
    headers2 = [
        "Books Invoice No.", "Portal Invoice No.", "Supplier GSTIN", "Supplier Name",
        "Books Period", "Portal Period", "Books Tax (Rs.)", "Portal Tax (Rs.)", "Tax Difference (Rs.)"
    ]
    ws2.append(headers2)
    for col_idx, text in enumerate(headers2, 1):
        cell = ws2.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align

    for log in partial_matched_logs:
        ws2.append([
            log.books_invoice.raw_invoice_number,
            log.portal_invoice.raw_invoice_number,
            log.books_invoice.supplier_gstin,
            log.books_invoice.supplier_name,
            log.period_books,
            log.period_portal,
            float(log.books_invoice.total_tax_amount),
            float(log.portal_invoice.total_tax_amount),
            float(log.amount_difference),
        ])

    # SHEET 3: Unmatched Books
    ws3 = wb.create_sheet(title="Unmatched Books")
    headers3 = ["Invoice No.", "Supplier GSTIN", "Supplier Name", "Period", "Taxable Amount (Rs.)", "Total Tax (Rs.)", "Status"]
    ws3.append(headers3)
    for col_idx, text in enumerate(headers3, 1):
        cell = ws3.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align

    for inv in unmatched_books:
        ws3.append([
            inv.raw_invoice_number,
            inv.supplier_gstin,
            inv.supplier_name,
            inv.period,
            float(inv.taxable_amount),
            float(inv.total_tax_amount),
            inv.get_status_display()
        ])

    # SHEET 4: Unmatched Portal
    ws4 = wb.create_sheet(title="Unmatched Portal")
    headers4 = ["Invoice No.", "Supplier GSTIN", "Supplier Name", "Period", "Taxable Amount (Rs.)", "Total Tax (Rs.)", "Status"]
    ws4.append(headers4)
    for col_idx, text in enumerate(headers4, 1):
        cell = ws4.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align

    for inv in unmatched_portal:
        ws4.append([
            inv.raw_invoice_number,
            inv.supplier_gstin,
            inv.supplier_name,
            inv.period,
            float(inv.taxable_amount),
            float(inv.total_tax_amount),
            inv.get_status_display()
        ])

    # Universal formatting: fonts, border, column widths
    for sheet in [ws1, ws2, ws3, ws4]:
        # Enable grid lines
        sheet.views.sheetView[0].showGridLines = True
        
        # Fit column widths
        for col in sheet.columns:
            max_len = 0
            for cell in col:
                cell.font = body_font if cell.row > 1 else header_font
                cell.border = cell_border
                val_str = str(cell.value or '')
                if len(val_str) > max_len:
                    max_len = len(val_str)
            col_letter = get_column_letter(col[0].column)
            sheet.column_dimensions[col_letter].width = max(max_len + 3, 12)

    # Output to response
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    clean_client_name = "".join([c if c.isalnum() else "_" for c in client.name])
    response['Content-Disposition'] = f'attachment; filename="Reconciliation_{clean_client_name}_{period}.xlsx"'
    wb.save(response)
    return response

def download_template_view(request):
    """
    Generates downloadable Excel templates containing sample rows to test reconciliation.
    Supports BOOKS or PORTAL templates based on URL parameter ?type=BOOKS|PORTAL
    """
    template_type = request.GET.get('type', 'BOOKS')
    
    wb = Workbook()
    ws = wb.active
    
    header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
    body_font = Font(name='Segoe UI', size=10)
    header_fill = PatternFill(start_color='1F4E79', end_color='1F4E79', fill_type='solid')
    border_side = Side(border_style='thin', color='D9D9D9')
    cell_border = Border(left=border_side, right=border_side, top=border_side, bottom=border_side)
    center_align = Alignment(horizontal='center', vertical='center')

    # Required Columns: Invoice No., GSTIN, Supplier Name, Taxable Amount, IGST, CGST, SGST
    headers = ["Invoice No.", "GSTIN", "Supplier Name", "Taxable Amount", "IGST", "CGST", "SGST"]
    ws.append(headers)
    
    for col_idx, text in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align

    # Sample rows demonstrating different cases:
    # 1. Exact Match
    # 2. Partial Match (small rounding difference)
    # 3. Mismatch (large price difference)
    # 4. Unmatched Books only
    # 5. Unmatched Portal only
    # 6. Cross-Period filing (books in March, portal in April)
    # 7. Fuzzy match case (formatting differs)
    
    if template_type == 'BOOKS':
        rows = [
            ["INV/2026/001", "27AABCS1429B1Z1", "Alpha Traders", 10000.00, 1800.00, 0.00, 0.00],       # Exact match counterpart
            ["INV/2026/002", "27AABCS1429B1Z1", "Alpha Traders", 5000.00, 0.00, 450.00, 450.00],        # Partial match counterpart (Books: 900, Portal: 899.50)
            ["INV/2026/003", "27AABCS1429B1Z1", "Alpha Traders", 2000.00, 360.00, 0.00, 0.00],          # Mismatch counterpart (Books: 360, Portal: 310)
            ["INV/2026/004", "27AABCS1429B1Z1", "Alpha Traders", 12000.00, 2160.00, 0.00, 0.00],        # Unmatched books only
            ["INV/2026/006", "27AABCS1429B1Z1", "Alpha Traders", 15000.00, 2700.00, 0.00, 0.00],        # Cross-period books (March 2026)
            ["INV/FUZZY/999", "27AABCS1429B1Z1", "Alpha Traders", 4000.00, 720.00, 0.00, 0.00]          # Fuzzy match books
        ]
        ws.title = "Purchase Register (Books)"
        filename = "Reconify_Books_Template.xlsx"
    else:
        rows = [
            ["INV-2026-001", "27AABCS1429B1Z1", "Alpha Traders", 10000.00, 1800.00, 0.00, 0.00],       # Exact match counterpart
            ["INV-2026-002", "27AABCS1429B1Z1", "Alpha Traders", 5000.00, 0.00, 449.75, 449.75],        # Partial match counterpart (Portal total tax = 899.50)
            ["INV-2026-003", "27AABCS1429B1Z1", "Alpha Traders", 2000.00, 310.00, 0.00, 0.00],          # Mismatch counterpart (Portal total tax = 310)
            ["INV-2026-005", "27AABCS1429B1Z1", "Alpha Traders", 8000.00, 1440.00, 0.00, 0.00],         # Unmatched portal only
            ["INV-2026-006", "27AABCS1429B1Z1", "Alpha Traders", 15000.00, 2700.00, 0.00, 0.00],        # Cross-period portal (April 2026 upload)
            ["FUZZY-999", "27AABCS1429B1Z1", "Alpha Traders", 4000.00, 720.00, 0.00, 0.00]              # Fuzzy match portal
        ]
        ws.title = "GSTR-2B (Portal)"
        filename = "Reconify_Portal_Template.xlsx"

    for r in rows:
        ws.append(r)

    # Format column widths
    for col in ws.columns:
        max_len = 0
        for cell in col:
            cell.font = body_font if cell.row > 1 else header_font
            cell.border = cell_border
            val_str = str(cell.value or '')
            if len(val_str) > max_len:
                max_len = len(val_str)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

    ws.views.sheetView[0].showGridLines = True
    
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response
