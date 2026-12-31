"""Site backup to the external storage.

Order: (1) move every pending attachment, so the database dump already contains
the new file locations, (2) take the Frappe backup, (3) upload it, (4) remove
backups older than 'Number of Backups to Keep'.
"""

import json
import os

import frappe
from frappe.utils import cint, now_datetime

from integration_document import offload
from integration_document.storage import get_backend

LOG = "Integration Backup Log"


def run_backup(triggered_by="Manual"):
	s = offload.get_settings()
	storage = s.backup_storage or s.storage
	if not storage:
		frappe.throw("Set a Backup Storage first")
	if not offload._lock("backup", ttl=6 * 3600):
		return
	log = frappe.get_doc(
		{"doctype": LOG, "status": "Running", "storage": storage, "triggered_by": triggered_by, "started_on": now_datetime()}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	try:
		moved = 0
		if cint(s.move_files_before_backup) and cint(s.enabled) and s.storage:
			offload.publish("backup", 0, 0, "Moving pending attachments before the backup")
			offload._unlock("backup")  # migrate_all uses its own lock
			try:
				moved = offload.migrate_all()
			finally:
				offload._lock("backup", ttl=6 * 3600)

		offload.publish("backup", 0, 0, "Taking the backup")
		from frappe.utils.backups import new_backup

		odb = new_backup(ignore_files=not cint(s.include_files_in_backup), force=True)
		paths = [odb.backup_path_db, getattr(odb, "backup_path_conf", None)]
		if cint(s.include_files_in_backup):
			paths += [odb.backup_path_files, odb.backup_path_private_files]
		paths = [os.path.abspath(p) for p in paths if p and os.path.exists(os.path.abspath(p))]

		st = frappe.get_cached_doc("Integration Storage", storage)
		root = (st.root_folder or "erpnext").strip("/ ") or "erpnext"
		folder = f"{root}/{frappe.local.site}/backups/{now_datetime():%Y-%m-%d_%H%M%S}"
		uploaded, total = [], 0
		with get_backend(storage, write=True) as backend:
			for p in paths:
				offload.publish("backup", 0, 0, f"Uploading {os.path.basename(p)}")
				rid = backend.upload(p, f"{folder}/{os.path.basename(p)}", "application/octet-stream")
				size = os.path.getsize(p)
				total += size
				uploaded.append({"file": os.path.basename(p), "remote_id": rid, "size": size})

		log.db_set({"status": "Success", "finished_on": now_datetime(), "files_moved": moved, "total_size": total,
			"remote_folder": folder, "backup_files": json.dumps(uploaded, indent=1)})
		frappe.db.set_single_value(offload.SETTINGS, {"last_backup_on": now_datetime(), "last_backup_status": "Success"})
		frappe.db.commit()
		apply_retention(storage, cint(s.keep_backups))
		offload.publish("backup_done", 0, 0, f"Backup uploaded to {storage}: {folder}")
	except Exception:
		frappe.db.rollback()
		log.reload()
		log.db_set({"status": "Failed", "finished_on": now_datetime(), "error": frappe.get_traceback()})
		frappe.db.set_single_value(offload.SETTINGS, {"last_backup_on": now_datetime(), "last_backup_status": "Failed"})
		frappe.db.commit()
		offload.publish("backup_done", 0, 0, "Backup failed, see Integration Backup Log")
		frappe.log_error(title="Integration Document: backup failed")
	finally:
		offload._unlock("backup")


def apply_retention(storage, keep):
	if keep <= 0:
		return
	old = frappe.get_all(LOG, filters={"status": "Success", "storage": storage}, fields=["name", "backup_files"],
		order_by="started_on desc", start=keep, limit=1000)
	if not old:
		return
	with get_backend(storage) as backend:
		for row in old:
			for f in json.loads(row.backup_files or "[]"):
				try:
					backend.delete(f["remote_id"])
				except Exception:
					frappe.log_error(title="Integration Document: could not delete an old backup")
			frappe.db.set_value(LOG, row.name, "status", "Expired", update_modified=False)
	frappe.db.commit()
