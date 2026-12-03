# Organization administrator recovery email

The credential recovery email now includes the full public HTTPS recovery URL and separate single-use code. It derives the recovery URL from the existing `ORGANIZATION_INVITATION_URL` in the sending process, replacing the exact activation path with `/organization-admin/recover/`. No second URL setting is required. The URL is not derived from the private gateway hostname or any incoming request header.

For TechGear's deployed service, configure the private admin process with:

```dotenv
ORGANIZATION_INVITATION_URL='https://crm-prochamp-api.onrender.com/organization-admin/activate/'
```

Restart the local private administration process after updating code. The public recovery endpoint must already be deployed and enabled for the existing authorized workflow. Do not expose the private administration gateway or bypass the role/MFA requirements. Invalid URL configuration causes email delivery to fail without activating a recovery code. HTTP is only permitted for loopback development settings.

The code remains separate from the link, expires after 15 minutes, and is usable once. Credential replacement does not unlock the account. Separate unlock approval remains mandatory. Previously sent messages cannot be changed; a still-valid code can be entered at the correct public URL. Do not create duplicate active recovery requests just to test mail.

Run the dedicated tests and existing privileged credential workflow tests using isolated local test settings. No migration or dependency change is required. Verify real email delivery and public endpoint accessibility before declaring production verification complete.
