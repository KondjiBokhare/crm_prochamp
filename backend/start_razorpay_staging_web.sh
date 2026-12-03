#!/usr/bin/env bash
set -euo pipefail
export DJANGO_SETTINGS_MODULE=config.razorpay_staging_settings
python manage.py check_razorpay_staging
python manage.py migrate --noinput
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:?PORT required}"
