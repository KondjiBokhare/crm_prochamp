#!/usr/bin/env bash
set -euo pipefail
export DJANGO_SETTINGS_MODULE=config.razorpay_staging_settings
python manage.py check_razorpay_staging
python manage.py migrate --check
exec python manage.py reconcile_razorpay_payments --watch --interval 30
