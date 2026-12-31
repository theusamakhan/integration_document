"""Tests starting and stopping the move, and moving by date, on a throwaway site.

Usage (from frappe-bench/sites):
  ../env/bin/python ../apps/integration_document/dev/process_test.py <site> <storage folder>

Background jobs are recorded instead of queued, so no worker is needed and the
test decides when they run. Google is never contacted: its answers are faked.
"""

import shutil
import sys
from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

site, folder = sys.argv[1], sys.argv[2]
frappe.init(site=site, sites_path=".")
frappe.connect()
frappe.set_user("Administrator")

from integration_document import api, offload, tasks  # noqa: E402
from integration_document.storage.folder import FolderBackend  # noqa: E402
from integration_document.storage.gdrive import GoogleDriveBackend  # noqa: E402

SETTINGS = offload.SETTINGS
jobs, failures = [], []


def enqueue(method, **kw):
	jobs.append((method, kw))


frappe.enqueue = enqueue


def check(cond, msg):
	print(("OK   " if cond else "FAIL ") + msg)
	if not cond:
		failures.append(msg)


def run_jobs():
	"""Run recorded moves the way a worker would."""
	moved = 0
	todo, jobs[:] = list(jobs), []
	for method, kw in todo:
		if method.endswith("migrate_all"):
			args = {k: v for k, v in kw.items() if k in ("run", "from_date", "to_date", "urls", "transfer_other")}
			moved += offload.migrate_all(**args)
	return moved


def new_file(days_ago=0):
	h = frappe.generate_hash(length=8)
	f = frappe.get_doc({"doctype": "File", "file_name": f"p-{h}.txt", "content": f"process test {h}", "is_private": 1}).insert()
	if days_ago:
		frappe.db.set_value("File", f.name, "creation", f"{add_days(nowdate(), -days_ago)} 23:30:00", update_modified=False)
	frappe.db.commit()
	return f.name


def moved(name):
	return offload.is_offloaded(frappe.db.get_value("File", name, "file_url"))


def settings():
	return frappe.get_doc(SETTINGS)


def throws(fn, *a, **kw):
	try:
		fn(*a, **kw)
	except Exception as e:
		frappe.db.rollback()
		return str(e) or type(e).__name__
	return ""


def set_storage(name):
	s = settings()
	s.storage = name
	s.save()
	frappe.db.commit()


def enable(**kw):
	api.enable(**kw)
	frappe.db.commit()


def storage(name, **kw):
	if frappe.db.exists("Integration Storage", name):
		doc = frappe.get_doc("Integration Storage", name)
	else:
		doc = frappe.new_doc("Integration Storage")
		doc.storage_name = name
	doc.update({"enabled": 1, **kw})
	doc.save()
	frappe.db.commit()
	return doc


# ---------------------------------------------------------------- start from a clean state
shutil.rmtree(folder, ignore_errors=True)
s = settings()
s.enabled, s.storage, s.move_scope, s.from_date, s.to_date = 0, None, "All Attachments", None, None
s.local_copy_grace_minutes, s.auto_upload, s.include_private, s.min_file_size_kb = 0, 1, 1, 0
s.save()
storage("P Folder", storage_type="Server Folder", folder_path=folder)

print("\n1. Enable / Disable")
f = new_file()
check(throws(api.enable), "Enable without a storage is refused")
set_storage("P Folder")
jobs.clear()
check(not settings().enabled and not run_jobs() and not moved(f), "selecting a storage and saving does not start anything")
check(throws(api.start_migration), "'Move All' is refused while disabled")
enable()
check(settings().enabled and any(j[0].endswith("migrate_all") for j in jobs), "Enable starts the process")
run_jobs()
check(moved(f), "existing attachment moved after Enable")
api.disable()
frappe.db.commit()
jobs.clear()
f = new_file()
check(not any("offload_file" in j[0] for j in jobs), "new upload is not queued after Disable")
offload.offload_file(f)
tasks.hourly()
check(not moved(f), "neither a queued job nor the hourly job moves files after Disable")

print("\n2. Stop while files are being moved")
real_upload = FolderBackend.upload


def interrupted(action, after=2, **enable_args):
	"""Start moving 6 files and run `action` during upload number `after`."""
	names = [new_file() for _ in range(6)]
	jobs.clear()
	enable(**enable_args)
	n = {"n": 0}

	def upload(self, *a, **kw):
		n["n"] += 1
		if n["n"] == after:
			action()
			frappe.db.commit()
		return real_upload(self, *a, **kw)

	with patch.object(FolderBackend, "upload", upload):
		run_jobs()
	return n["n"], sum(moved(x) for x in names)


api.disable()
frappe.db.commit()
uploads, _m = interrupted(api.disable)
check(uploads == 2, f"Disable stops after the current file ({uploads} of 7 uploaded)")
check(frappe.db.count(offload.MAP, {"status": "Uploaded", "refs_updated": 0}) == 0, "files uploaded before the stop have their new links")
check(not offload.is_locked("migrate"), "lock released after the stop")
uploads, _m = interrupted(api.stop)
check(uploads == 2 and settings().enabled, f"Stop Now ends the run but leaves the process enabled ({uploads} uploaded)")
offload.migrate_all()
check(not offload.pending_urls(), "the next run moves the rest")

f = new_file()
real_update, tries = offload.update_references, []


def conflicting(mapping):
	tries.append(1)
	real_update(mapping)
	if len(tries) == 1:
		raise frappe.QueryDeadlockError("Record has changed since last read")


with patch.object(offload, "update_references", conflicting):
	offload.migrate_all()
check(len(tries) == 2 and moved(f), "a record changed by someone else at the same moment is retried")

print("\n3. Storage removed / disabled / incomplete")
api.disable()
uploads, _m = interrupted(lambda: set_storage(None))
check(uploads == 2, f"removing the Storage and saving stops the running move ({uploads} uploaded)")
check(not settings().enabled, "... and disables the process")
set_storage("P Folder")
uploads, _m = interrupted(lambda: storage("P Folder", enabled=0))
check(uploads == 2 and not settings().enabled, f"disabling the Integration Storage stops and disables ({uploads} uploaded)")
check(throws(api.enable), "Enable is refused while the storage is disabled")
storage("P Folder", enabled=1)
uploads, _m = interrupted(lambda: storage("P Folder", description=None))
check(settings().enabled, "saving a usable storage keeps the process enabled")
check(any(j[0].endswith("migrate_all") for j in jobs), "... and continues with a fresh connection")
run_jobs()
check(not offload.pending_urls(), "... until everything is moved")
api.disable()
frappe.db.commit()

set_storage("P Folder")
enable()
s = settings()
s.backup_enabled, s.backup_storage = 1, None
s.save()
frappe.db.commit()
set_storage(None)
check(not settings().enabled and not settings().backup_enabled, "the Storage can also be removed while the scheduled backup uses it")
s = settings()
s.backup_enabled = 1
check(throws(s.save), "... and a backup without any storage cannot be switched on")

print("\n4. Google Drive")
GD = dict(storage_type="Google Drive", gdrive_auth="OAuth (Google Account)", gdrive_folder_id="https://drive.google.com/drive/folders/abc_DEF-123?usp=sharing",
	client_id="cid", client_secret="secret", refresh_token="token")


def gdrive_enabled():
	# changing the client ID drops the token, so it is set in a second save (as the Google callback does)
	storage("P Drive", **GD)
	storage("P Drive", refresh_token="token")
	set_storage("P Drive")
	with patch.object(GoogleDriveBackend, "test", lambda self: "ok"):
		enable()


for field, label in (("gdrive_folder_id", "Drive Folder"), ("client_id", "OAuth Client ID"), ("client_secret", "Client Secret")):
	gdrive_enabled()
	check(settings().enabled, f"Google Drive enabled ({label} filled)")
	storage("P Drive", **{field: ""})
	check(not settings().enabled, f"removing the {label} disables the process")
	calls = []
	f = new_file()
	with patch.object(GoogleDriveBackend, "upload", lambda self, *a, **k: calls.append(1) or "id"):
		offload.offload_file(f)
		offload.migrate_all()
	check(not calls and not moved(f), "... and nothing is sent to Google Drive")


class Deleted:
	status_code, headers, text = 401, {}, ""

	def json(self):
		return {"error": "deleted_client", "error_description": "The OAuth client was deleted."}


gdrive_enabled()
posts = []
for _ in range(4):
	new_file()
with patch("integration_document.storage.gdrive.requests.post", lambda *a, **k: posts.append(1) or Deleted()):
	jobs.clear()
	offload.migrate_all()
check(len(posts) == 1, f"OAuth client deleted at Google: stops at the first file ({len(posts)} attempt)")
check(not offload.is_locked("migrate"), "... and the lock is released")
api.disable()
frappe.db.commit()

print("\n5. Date range")
set_storage("P Folder")
offload.request_stop()
enable()
run_jobs()
api.disable()
frappe.db.commit()
ages = {d: new_file(d) for d in (0, 5, 10, 15, 20)}
day = lambda n: add_days(nowdate(), -n)  # noqa: E731
check(api.count_date_range(day(15), day(10)) == 2, "count for the range, first and last day included")
check(throws(api.move_date_range, day(5), day(10)), "From after To is refused")
check(throws(api.move_date_range, day(5), None), "missing To Date is refused")
jobs.clear()
api.move_date_range(day(15), day(10))
run_jobs()
check([d for d in ages if moved(ages[d])] == [10, 15], "one-time move takes only that range, while disabled")
check(not settings().enabled, "... and the process stays disabled")
enable(move_scope="Date Range", from_date=day(6), to_date=day(4))
run_jobs()
check([d for d in ages if moved(ages[d])] == [5, 10, 15], "Enable with a date range moves only that range")
f = new_file()
offload.offload_file(f)
check(moved(f), "... and new uploads are moved as well")
tasks.hourly()
check(not moved(ages[20]) and not moved(ages[0]), "the hourly job respects the range")
api.disable()
frappe.db.commit()
enable(move_scope="New Attachments Only")
run_jobs()
check(not moved(ages[20]), "'New Attachments Only' leaves existing files alone")
api.disable()
frappe.db.commit()

print(f"\n{'FAILED: ' + str(len(failures)) if failures else 'PROCESS TEST PASSED'}")
sys.exit(1 if failures else 0)
