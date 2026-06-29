import os
from decimal import Decimal
from django.test import TestCase, Client as HttpClient
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from openpyxl import load_workbook
import io

from .models import CAFirm, Client, UploadJob, InvoiceLedger, ReconciliationLog
from .engine import normalize_invoice_number, run_reconciliation
from .parser import validate_magic_bytes, parse_excel_file

User = get_user_model()

class ReconifyTestCase(TestCase):
    def setUp(self):
        self.client = HttpClient()
        
        # Create CA Firm 1
        self.firm_data = {
            'name': 'CA Sharma & Associates',
            'email': 'sharma@firm.com',
            'password': 'securepassword123',
            'confirm_password': 'securepassword123'
        }
        self.firm = User.objects.create_user(
            email=self.firm_data['email'],
            password=self.firm_data['password'],
            name=self.firm_data['name']
        )
        
        # Create CA Firm 2 for multi-tenant isolation testing
        self.other_firm = User.objects.create_user(
            email='other@firm.com',
            password='otherpassword123',
            name='CA Gupta & Co.'
        )

        # Create a Client for Firm 1
        self.client_entity = Client.objects.create(
            ca_firm=self.firm,
            name='Garg Electronics',
            gstin='27AABCS1429B1Z1',
            threshold_limit=1.00,
            fuzzy_matching_enabled=True
        )

    def test_firm_registration_and_login(self):
        """
        Verify that a new CA firm can register and log in.
        """
        # Register a new firm
        reg_url = reverse('register')
        reg_data = {
            'name': 'CA Mehta & Partners',
            'email': 'mehta@firm.com',
            'password': 'password1234',
            'confirm_password': 'password1234',
            'threshold_limit': 1.00,
            'fuzzy_matching_enabled': True
        }
        response = self.client.post(reg_url, reg_data)
        self.assertEqual(response.status_code, 302) # Redirect to clients list after success
        self.assertTrue(User.objects.filter(email='mehta@firm.com').exists())

        # Logout first so duplicate registration check works (otherwise it redirects automatically)
        self.client.post(reverse('logout'))

        # Attempt duplicate registration (should show error)
        response_dup = self.client.post(reg_url, reg_data)
        self.assertEqual(response_dup.status_code, 200) # Re-renders page on error
        self.assertContains(response_dup, "A CA firm with this email already exists.")


        # Login
        login_url = reverse('login')
        login_data = {
            'email': 'mehta@firm.com',
            'password': 'password1234'
        }
        response_login = self.client.post(login_url, login_data)
        self.assertEqual(response_login.status_code, 302) # Redirect to clients list

    def test_client_crud_and_validation(self):
        """
        Verify Client CRUD and GSTIN validation.
        """
        self.client.login(email=self.firm_data['email'], password=self.firm_data['password'])

        # Create Client
        create_url = reverse('client_add')
        valid_client_data = {
            'name': 'Mehra Retailers',
            'gstin': '07AAAAA1111A1Z1', # Valid GSTIN
            'threshold_limit': 1.50,
            'fuzzy_matching_enabled': True
        }
        response = self.client.post(create_url, valid_client_data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Client.objects.filter(gstin='07AAAAA1111A1Z1', is_active=True).exists())

        # Create Client with invalid GSTIN (should fail)
        invalid_client_data = {
            'name': 'Typo Corp',
            'gstin': 'invalid-gst', # Fits length 15 but fails regex format
            'threshold_limit': 1.00,
            'fuzzy_matching_enabled': False
        }
        response_invalid = self.client.post(create_url, invalid_client_data)
        self.assertEqual(response_invalid.status_code, 200)
        self.assertContains(response_invalid, "Invalid GSTIN format. Must be a valid 15-character Indian GSTIN.")


        # Soft Delete Client
        new_client = Client.objects.get(gstin='07AAAAA1111A1Z1')
        delete_url = reverse('client_delete', args=[new_client.id])
        response_delete = self.client.post(delete_url)
        self.assertEqual(response_delete.status_code, 302)
        
        # Verify it is soft-deleted (is_active = False)
        new_client.refresh_from_db()
        self.assertFalse(new_client.is_active)

    def test_multi_tenant_isolation(self):
        """
        Ensure CA Firm 2 cannot access CA Firm 1's clients.
        """
        # Login as Firm 2
        self.client.login(email='other@firm.com', password='otherpassword123')

        # Try to view Firm 1's client dashboard
        dashboard_url = reverse('client_dashboard', args=[self.client_entity.id])
        response = self.client.get(dashboard_url)
        self.assertEqual(response.status_code, 404) # Not found or unauthorized

        # Try to edit Firm 1's client
        edit_url = reverse('client_edit', args=[self.client_entity.id])
        response_edit = self.client.post(edit_url, {'name': 'Hacked Name', 'gstin': self.client_entity.gstin})
        self.assertEqual(response_edit.status_code, 404)

    def test_normalization_rules(self):
        """
        Verify canonical invoice normalization logic.
        """
        self.assertEqual(normalize_invoice_number("ABC/123/01234"), "ABC12301234")
        self.assertEqual(normalize_invoice_number("INV-2024-00567"), "INV202400567")
        self.assertEqual(normalize_invoice_number("01234"), "1234")
        self.assertEqual(normalize_invoice_number("000"), "0")
        self.assertEqual(normalize_invoice_number(""), "0")
        self.assertEqual(normalize_invoice_number(None), "0")

    def test_reconciliation_engine(self):
        """
        Verify matching engine logic for exact, partial, mismatched, unmatched, cross-period, and fuzzy matches.
        """
        # Create an upload job for Books and Portal reconciliation
        job = UploadJob.objects.create(
            client=self.client_entity,
            ca_firm=self.firm,
            period='2026-03',
            books_file_path='/tmp/fake_books.xlsx',
            portal_file_path='/tmp/fake_portal.xlsx',
            status='COMPLETED'
        )

        # 1. Exact Match records
        inv_books_exact = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/2026/001', normalized_invoice_number='INV20261',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('10000.00'), total_tax_amount=Decimal('1800.00'), status='UNMATCHED'
        )
        inv_portal_exact = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='PORTAL', period='2026-03',
            raw_invoice_number='INV-2026-001', normalized_invoice_number='INV20261',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('10000.00'), total_tax_amount=Decimal('1800.00'), status='UNMATCHED'
        )

        # 2. Partial Match records (Rounding difference within threshold of ₹1.00)
        inv_books_partial = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/2026/002', normalized_invoice_number='INV20262',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('5000.00'), total_tax_amount=Decimal('900.00'), status='UNMATCHED'
        )
        inv_portal_partial = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='PORTAL', period='2026-03',
            raw_invoice_number='INV-2026-002', normalized_invoice_number='INV20262',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('5000.00'), total_tax_amount=Decimal('899.50'), status='UNMATCHED' # Diff: ₹0.50
        )

        # 3. Mismatched records (Difference exceeding threshold ₹1.00)
        inv_books_mismatched = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/2026/003', normalized_invoice_number='INV20263',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('2000.00'), total_tax_amount=Decimal('360.00'), status='UNMATCHED'
        )
        inv_portal_mismatched = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='PORTAL', period='2026-03',
            raw_invoice_number='INV-2026-003', normalized_invoice_number='INV20263',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('2000.00'), total_tax_amount=Decimal('310.00'), status='UNMATCHED' # Diff: ₹50.00
        )

        # 4. Unmatched Books record (No portal counterpart)
        inv_books_unmatched = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/2026/004', normalized_invoice_number='INV20264',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('12000.00'), total_tax_amount=Decimal('2160.00'), status='UNMATCHED'
        )

        # 5. Cross-Period records (Books in March, Portal in April)
        job_portal_april = UploadJob.objects.create(
            client=self.client_entity, ca_firm=self.firm, period='2026-04',
            portal_file_path='/tmp/fake_portal_april.xlsx', status='COMPLETED'
        )
        inv_books_cross = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/2026/006', normalized_invoice_number='INV20266',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('15000.00'), total_tax_amount=Decimal('2700.00'), status='UNMATCHED'
        )
        inv_portal_cross = InvoiceLedger.objects.create(
            upload_job=job_portal_april, client=self.client_entity, source_type='PORTAL', period='2026-04',
            raw_invoice_number='INV-2026-006', normalized_invoice_number='INV20266',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('15000.00'), total_tax_amount=Decimal('2700.00'), status='UNMATCHED'
        )

        # 6. Fuzzy Match records (Normalized Books: "INVFUZZY999", Normalized Portal: "INFUZZY999" -> 86.9% similarity)
        inv_books_fuzzy = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/FUZZY/999', normalized_invoice_number='INVFUZZY999',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('4000.00'), total_tax_amount=Decimal('720.00'), status='UNMATCHED'
        )
        inv_portal_fuzzy = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='PORTAL', period='2026-03',
            raw_invoice_number='IN/FUZZY/999', normalized_invoice_number='INFUZZY999',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('4000.00'), total_tax_amount=Decimal('720.00'), status='UNMATCHED'
        )

        # Run reconciliation
        run_reconciliation(self.client_entity.id, job.id)

        # Refresh all from database
        inv_books_exact.refresh_from_db()
        inv_portal_exact.refresh_from_db()
        inv_books_partial.refresh_from_db()
        inv_portal_partial.refresh_from_db()
        inv_books_mismatched.refresh_from_db()
        inv_portal_mismatched.refresh_from_db()
        inv_books_unmatched.refresh_from_db()
        inv_books_cross.refresh_from_db()
        inv_portal_cross.refresh_from_db()
        inv_books_fuzzy.refresh_from_db()
        inv_portal_fuzzy.refresh_from_db()

        # Assertions
        # 1. Exact Match
        self.assertEqual(inv_books_exact.status, 'FULLY_MATCHED')
        self.assertEqual(inv_portal_exact.status, 'FULLY_MATCHED')
        self.assertTrue(ReconciliationLog.objects.filter(books_invoice=inv_books_exact, portal_invoice=inv_portal_exact, match_type='FULLY_MATCHED').exists())

        # 2. Partial Match
        self.assertEqual(inv_books_partial.status, 'PARTIAL_MATCH')
        self.assertEqual(inv_portal_partial.status, 'PARTIAL_MATCH')
        self.assertTrue(ReconciliationLog.objects.filter(books_invoice=inv_books_partial, portal_invoice=inv_portal_partial, match_type='PARTIAL_MATCH', amount_difference=Decimal('0.50')).exists())

        # 3. Mismatched
        self.assertEqual(inv_books_mismatched.status, 'MISMATCHED')
        self.assertEqual(inv_portal_mismatched.status, 'MISMATCHED')
        self.assertTrue(ReconciliationLog.objects.filter(books_invoice=inv_books_mismatched, portal_invoice=inv_portal_mismatched, match_type='MISMATCHED', amount_difference=Decimal('50.00')).exists())

        # 4. Unmatched
        self.assertEqual(inv_books_unmatched.status, 'UNMATCHED')

        # 5. Cross-Period
        self.assertEqual(inv_books_cross.status, 'FULLY_MATCHED')
        self.assertEqual(inv_portal_cross.status, 'FULLY_MATCHED')
        log_cross = ReconciliationLog.objects.get(books_invoice=inv_books_cross)
        self.assertTrue(log_cross.is_cross_period)
        self.assertEqual(log_cross.period_books, '2026-03')
        self.assertEqual(log_cross.period_portal, '2026-04')

        # 6. Fuzzy Match
        self.assertEqual(inv_books_fuzzy.status, 'FULLY_MATCHED')
        self.assertEqual(inv_portal_fuzzy.status, 'FULLY_MATCHED')
        log_fuzzy = ReconciliationLog.objects.get(books_invoice=inv_books_fuzzy)
        self.assertIn("Fuzzy Match", log_fuzzy.normalization_applied)

    def test_excel_report_generation(self):
        """
        Verify that downloading the reconciliation report produces a valid 4-sheet Excel workbook.
        """
        self.client.login(email=self.firm_data['email'], password=self.firm_data['password'])

        # Setup simple exact match
        job = UploadJob.objects.create(
            client=self.client_entity, ca_firm=self.firm, period='2026-03',
            books_file_path='/tmp/a.xlsx', portal_file_path='/tmp/b.xlsx', status='COMPLETED'
        )
        inv_books = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='BOOKS', period='2026-03',
            raw_invoice_number='INV/1', normalized_invoice_number='INV1',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('100.00'), total_tax_amount=Decimal('18.00'), status='FULLY_MATCHED'
        )
        inv_portal = InvoiceLedger.objects.create(
            upload_job=job, client=self.client_entity, source_type='PORTAL', period='2026-03',
            raw_invoice_number='INV-1', normalized_invoice_number='INV1',
            supplier_gstin='27AABCS1429B1Z1', taxable_amount=Decimal('100.00'), total_tax_amount=Decimal('18.00'), status='FULLY_MATCHED'
        )
        ReconciliationLog.objects.create(
            books_invoice=inv_books, portal_invoice=inv_portal, client=self.client_entity,
            match_type='FULLY_MATCHED', amount_difference=Decimal('0.00'), matched_by_job=job,
            period_books='2026-03', period_portal='2026-03', is_cross_period=False
        )

        # Trigger download endpoint
        report_url = reverse('download_report', args=[self.client_entity.id]) + "?period=2026-03"
        response = self.client.get(report_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        
        # Load output bytes into openpyxl
        wb_bytes = io.BytesIO(response.content)
        wb = load_workbook(wb_bytes)
        
        # Assert 4 sheets are present with correct names
        self.assertEqual(len(wb.sheetnames), 4)
        self.assertIn("Fully Matched Invoices", wb.sheetnames)
        self.assertIn("Partial Matches", wb.sheetnames)
        self.assertIn("Unmatched Books", wb.sheetnames)
        self.assertIn("Unmatched Portal", wb.sheetnames)

    def test_dynamic_templates_download(self):
        """
        Verify the template download endpoints.
        """
        template_url = reverse('download_template')
        
        # Books template
        response_books = self.client.get(template_url + "?type=BOOKS")
        self.assertEqual(response_books.status_code, 200)
        self.assertEqual(response_books['Content-Type'], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        
        # Portal template
        response_portal = self.client.get(template_url + "?type=PORTAL")
        self.assertEqual(response_portal.status_code, 200)
        self.assertEqual(response_portal['Content-Type'], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
