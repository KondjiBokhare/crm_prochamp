from django import forms
from .models import Organization


class OrganizationInvitationForm(forms.Form):
    organization = forms.ModelChoiceField(queryset=Organization.objects.all())
    email = forms.EmailField(label='Organization administrator email')


class OrganizationActivationForm(forms.Form):
    code = forms.CharField(max_length=128, label='Invitation code', widget=forms.PasswordInput(attrs={'autocomplete': 'off'}))
    password = forms.CharField(min_length=14, max_length=128, strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    confirm_password = forms.CharField(min_length=14, max_length=128, strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def clean(self):
        data = super().clean()
        if data.get('password') != data.get('confirm_password'):
            self.add_error('confirm_password', 'Passwords do not match.')
        return data
