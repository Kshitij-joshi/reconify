from django import forms
from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from .models import CAFirm, Client, UploadJob
import re

GSTIN_REGEX = re.compile(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$')

class CAFirmRegisterForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter strong password (min 8 chars)'
    }))
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control',
        'placeholder': 'Confirm password'
    }))

    class Meta:
        model = CAFirm
        fields = ('name', 'email')
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'CA Firm Name'}),
            'email': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'office@firm.com'}),
        }

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if CAFirm.objects.filter(email=email).exists():
            raise ValidationError("A CA firm with this email already exists.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and len(password) < 8:
            self.add_error('password', "Password must be at least 8 characters long.")

        if password and confirm_password and password != confirm_password:
            self.add_error('confirm_password', "Passwords do not match.")

        return cleaned_data

    def save(self, commit=True):
        firm = super().save(commit=False)
        firm.set_password(self.cleaned_data["password"])
        if commit:
            firm.save()
        return firm


class CAFirmLoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'form-control',
        'placeholder': 'office@firm.com'
    }))
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control',
        'placeholder': 'Enter password'
    }))

    def clean(self):
        cleaned_data = super().clean()
        email = cleaned_data.get('email')
        password = cleaned_data.get('password')

        if email and password:
            user = authenticate(email=email, password=password)
            if not user:
                raise ValidationError("Invalid email or password.")
            self.user_cache = user
        return cleaned_data

    def get_user(self):
        return getattr(self, 'user_cache', None)


class ClientForm(forms.ModelForm):
    threshold_limit = forms.FloatField(
        required=False,
        initial=1.00,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'})
    )

    class Meta:
        model = Client
        fields = ('name', 'gstin', 'threshold_limit', 'fuzzy_matching_enabled')
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Client Business Name'}),
            'gstin': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 27AABCS1429B1Z1'}),
            'fuzzy_matching_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_gstin(self):
        gstin = self.cleaned_data.get('gstin')
        if not gstin:
            return ""
        gstin = gstin.strip().upper()
        if not GSTIN_REGEX.match(gstin):
            raise ValidationError("Invalid GSTIN format. Must be a valid 15-character Indian GSTIN.")
        return gstin

    def clean_threshold_limit(self):
        val = self.cleaned_data.get('threshold_limit')
        if val is None:
            return 1.00
        return val


class UploadForm(forms.Form):
    period = forms.CharField(
        widget=forms.TextInput(attrs={
            'type': 'month',
            'class': 'form-control'
        })
    )
    books_file = forms.FileField(
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': '.xlsx, .xls'
        })
    )
    portal_file = forms.FileField(
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': '.xlsx, .xls'
        })
    )
    is_reupload = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )

    def clean_books_file(self):
        file = self.cleaned_data.get('books_file')
        if file:
            if file.size > 10 * 1024 * 1024:
                raise ValidationError("Books file size exceeds the 10MB limit.")
            ext = os.path.splitext(file.name)[1].lower()
            if ext not in ['.xlsx', '.xls']:
                raise ValidationError("Only Excel files (.xlsx, .xls) are allowed.")
        return file

    def clean_portal_file(self):
        file = self.cleaned_data.get('portal_file')
        if file:
            if file.size > 10 * 1024 * 1024:
                raise ValidationError("Portal file size exceeds the 10MB limit.")
            ext = os.path.splitext(file.name)[1].lower()
            if ext not in ['.xlsx', '.xls']:
                raise ValidationError("Only Excel files (.xlsx, .xls) are allowed.")
        return file

import os
