import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from integration_document import offload

FREQUENCY_HOURS = {"Hourly": 1, "Every 6 Hours": 6, "Every 12 Hours": 12, "Daily": 24, "Weekly": 168}


def hourly():
	"""Move anything still pending, free disk space, tidy the download cache."""
	s = offload.get_settings()
	if cint(s.enabled) and s.storage:
		offload.migrate_all()
		offload.purge_local_copies()
	offload.cleanup_cache()


def check_scheduled_backup():
	s = offload.get_settings()
	if not cint(s.backup_enabled) or not (s.backup_storage or s.storage):
		return
	hours = FREQUENCY_HOURS.get(s.backup_frequency or "Daily", 24)
	now = now_datetime()
	if s.last_backup_on:
		# 10 minutes of slack so a daily backup does not drift later every day
		if get_datetime(s.last_backup_on) > add_to_date(now, hours=-hours, minutes=10):
			return
	if hours >= 24 and now.hour < cint(s.backup_hour):
		return
	if hours >= 24 and s.last_backup_on and get_datetime(s.last_backup_on).date() == now.date():
		return
	enqueue_backup("Scheduler")


def enqueue_backup(triggered_by):
	frappe.enqueue(
		"integration_document.backup.run_backup",
		queue="long",
		timeout=6 * 3600,
		triggered_by=triggered_by,
		job_id=f"integration_document_backup::{frappe.local.site}",
		deduplicate=True,
	)
