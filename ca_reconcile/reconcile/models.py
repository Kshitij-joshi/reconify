import uuid
from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import RegexValidator

gstin_validator = RegexValidator(
    regex=r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$',
    message="GSTIN must be a valid 15-character Indian GSTIN format (e.g., 27AABCS1429B1Z1)."
)

class CAFirmManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('The Email field must be set')
        email = self.normalize_email(email)
        extra_fields.setdefault('is_active', True)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_admin', True)
        return self.create_user(email, password, **extra_fields)

class CAFirm(AbstractUser):
    username = None
    email = models.EmailField(unique=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    threshold_limit = models.FloatField(default=1.00)
    fuzzy_matching_enabled = models.BooleanField(default=True)
    is_admin = models.BooleanField(default=False)

    objects = CAFirmManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    def __str__(self):
        return f"{self.name} ({self.email})"

class Client(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ca_firm = models.ForeignKey(CAFirm, on_delete=models.CASCADE, related_name='clients')
    name = models.CharField(max_length=255)
    gstin = models.CharField(max_length=15, validators=[gstin_validator], blank=True, default="")
    threshold_limit = models.FloatField(default=1.00)
    fuzzy_matching_enabled = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.gstin}"

class UploadJob(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('PROCESSING', 'Processing'),
        ('COMPLETED', 'Completed'),
        ('FAILED', 'Failed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='upload_jobs')
    ca_firm = models.ForeignKey(CAFirm, on_delete=models.CASCADE, related_name='upload_jobs')
    period = models.CharField(max_length=7)  # YYYY-MM
    books_file_path = models.CharField(max_length=500, blank=True, null=True)
    portal_file_path = models.CharField(max_length=500, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    books_rows_parsed = models.IntegerField(default=0)
    portal_rows_parsed = models.IntegerField(default=0)
    rows_matched = models.IntegerField(default=0)
    error_message = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"Reconciliation for {self.client.name} ({self.period}) - {self.status}"

class InvoiceLedger(models.Model):
    STATUS_CHOICES = (
        ('UNMATCHED', 'Unmatched'),
        ('PARTIAL_MATCH', 'Partial Match'),
        ('FULLY_MATCHED', 'Fully Matched'),
        ('MISMATCHED', 'Mismatched'),
    )
    SOURCE_CHOICES = (
        ('BOOKS', 'Books'),
        ('PORTAL', 'Portal'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    upload_job = models.ForeignKey(UploadJob, on_delete=models.CASCADE, related_name='ledger_records')
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='ledger_records')
    source_type = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    period = models.CharField(max_length=7)  # YYYY-MM
    raw_invoice_number = models.TextField()
    normalized_invoice_number = models.CharField(max_length=100)
    supplier_gstin = models.CharField(max_length=15)
    supplier_name = models.TextField(blank=True, null=True)
    taxable_amount = models.DecimalField(max_digits=15, decimal_places=2)
    igst_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.00)
    cgst_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.00)
    sgst_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0.00)
    total_tax_amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='UNMATCHED')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['client', 'status'], name='idx_ledger_client_status'),
            models.Index(fields=['client', 'normalized_invoice_number', 'supplier_gstin'], name='idx_ledger_match_key'),
            models.Index(fields=['client', 'source_type', 'period'], name='idx_ledger_client_src_period'),
        ]

    def __str__(self):
        return f"{self.source_type} - {self.raw_invoice_number} ({self.status})"

class ReconciliationLog(models.Model):
    MATCH_CHOICES = (
        ('FULLY_MATCHED', 'Fully Matched'),
        ('PARTIAL_MATCH', 'Partial Match'),
        ('MISMATCHED', 'Mismatched'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    books_invoice = models.ForeignKey(InvoiceLedger, on_delete=models.CASCADE, related_name='books_reconciliations')
    portal_invoice = models.ForeignKey(InvoiceLedger, on_delete=models.CASCADE, related_name='portal_reconciliations')
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='reconciliation_logs')
    match_type = models.CharField(max_length=20, choices=MATCH_CHOICES)
    amount_difference = models.DecimalField(max_digits=15, decimal_places=2)
    normalization_applied = models.TextField(blank=True, null=True)
    matched_by_job = models.ForeignKey(UploadJob, on_delete=models.CASCADE, related_name='reconciliation_logs')
    period_books = models.CharField(max_length=7)
    period_portal = models.CharField(max_length=7)
    is_cross_period = models.BooleanField(default=False)
    matched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['client', 'matched_by_job'], name='idx_recon_client_job'),
        ]

    def __str__(self):
        return f"Match: {self.books_invoice.raw_invoice_number} <-> {self.portal_invoice.raw_invoice_number} ({self.match_type})"
