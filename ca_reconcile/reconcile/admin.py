from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import CAFirm, Client, UploadJob, InvoiceLedger, ReconciliationLog

class CAFirmAdmin(admin.ModelAdmin):
    list_display = ('email', 'name', 'threshold_limit', 'fuzzy_matching_enabled', 'is_admin', 'is_staff')
    search_fields = ('email', 'name')
    ordering = ('email',)

class ClientAdmin(admin.ModelAdmin):
    list_display = ('name', 'gstin', 'ca_firm', 'threshold_limit', 'fuzzy_matching_enabled', 'is_active', 'created_at')
    list_filter = ('is_active', 'ca_firm')
    search_fields = ('name', 'gstin')

class UploadJobAdmin(admin.ModelAdmin):
    list_display = ('id', 'client', 'period', 'status', 'books_rows_parsed', 'portal_rows_parsed', 'rows_matched', 'created_at')
    list_filter = ('status', 'period')
    search_fields = ('client__name', 'id')

class InvoiceLedgerAdmin(admin.ModelAdmin):
    list_display = ('raw_invoice_number', 'client', 'source_type', 'period', 'supplier_gstin', 'total_tax_amount', 'status')
    list_filter = ('source_type', 'status', 'period')
    search_fields = ('raw_invoice_number', 'supplier_gstin', 'supplier_name')

class ReconciliationLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'books_invoice', 'portal_invoice', 'client', 'match_type', 'amount_difference', 'is_cross_period', 'matched_at')
    list_filter = ('match_type', 'is_cross_period')
    search_fields = ('books_invoice__raw_invoice_number', 'portal_invoice__raw_invoice_number', 'client__name')

admin.site.register(CAFirm, CAFirmAdmin)
admin.site.register(Client, ClientAdmin)
admin.site.register(UploadJob, UploadJobAdmin)
admin.site.register(InvoiceLedger, InvoiceLedgerAdmin)
admin.site.register(ReconciliationLog, ReconciliationLogAdmin)
