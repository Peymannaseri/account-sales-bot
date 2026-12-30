#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "$0")/.."

bash -n install.sh update.sh scripts/validate.sh

python3 -m compileall -q .
python3 -m py_compile \
  bot.py config.py plans.py storage.py runtime.py app_settings.py restore_manager.py account_notifications.py renewal.py winback.py gift_codes.py sales_report.py server_alerts.py user_admin.py tutorial_support.py account_cleanup.py discount_codes.py \
  services/mikrotik.py services/xui.py services/zarinpal.py

for test_file in \
  test_resilience.py \
  test_settings.py \
  test_sales_controls.py \
  test_card_transfer.py \
  test_resellers.py \
  test_notifications.py \
  test_reseller_trials.py \
  test_feature_toggles.py \
  test_expiry_notifications.py \
  test_admin_ui_v110.py \
  test_restore.py \
  test_broadcast.py \
  test_features_v15.py \
  test_account_cleanup.py \
  test_discount_codes.py \
  test_plan_categories.py \
  test_auto_renew.py \
  test_link_user.py \
  test_winback_content.py \
  test_gift_report_qr.py \
  test_broadcast_segments.py \
  test_server_alerts.py \
  test_public_release.py \
  test_admin_usage.py
do
  python3 -m unittest discover -s tests -p "$test_file"
done
