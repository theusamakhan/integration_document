import frappe
from frappe import _
from frappe.utils import cint, get_url_to_form, getdate, now_datetime

from integration_document import offload


def _only_admin():
	frappe.only_for("System Manager")


@frappe.whitelist()
def test_connection(storage):
	_only_admin()
	from integration_document.storage import get_backend

	try:
		with get_backend(storage) as backend:
			msg = backend.test()
		ok = True
	except Exception as e:
		msg, ok = f"{type(e).__name__}: {e}", False
	frappe.db.set_value("Integration Storage", storage,
		{"last_test_status": ("OK: " if ok else "FAILED: ") + msg[:1000], "last_tested_on": now_datetime()})
	return {"ok": ok, "message": msg}


@frappe.whitelist()
def get_status():
	_only_admin()
	return offload.get_status()


@frappe.whitelist()
def start_migration(transfer_other=0):
	_only_admin()
	s = offload.get_settings()
	if not (cint(s.enabled) and s.storage):
		frappe.throw(_("Select a Storage and click Enable first"))
	_check_ready(s)
	offload.enqueue_migration(transfer_other=cint(transfer_other))
	return True


def _check_ready(s):
	if not s.storage:
		frappe.throw(_("Select a Storage and save first"))
	problem = frappe.get_doc("Integration Storage", s.storage).get_problem()
	if problem:
		frappe.throw(problem)
	if offload.is_locked("migrate"):
		frappe.throw(_("Files are already being moved. Stop that first or wait until it has finished."))


@frappe.whitelist()
def enable(move_scope="All Attachments", from_date=None, to_date=None):
	"""Enable button: check the storage, then start moving attachments."""
	_only_admin()
	s = frappe.get_doc(offload.SETTINGS)
	if not s.storage:
		frappe.throw(_("Select a Storage and save first"))
	problem = frappe.get_doc("Integration Storage", s.storage).get_problem()
	if problem:
		frappe.throw(problem)
	res = test_connection(s.storage)
	if not res["ok"]:
		frappe.throw(_("The storage {0} does not work: {1}").format(s.storage, frappe.utils.escape_html(res["message"])))
	s.enabled = 1
	s.move_scope = move_scope
	s.from_date, s.to_date = (from_date, to_date) if move_scope == "Date Range" else (None, None)
	s.save()
	return True


@frappe.whitelist()
def disable():
	"""Disable button: nothing is moved any more; a running move stops after its current file."""
	_only_admin()
	s = frappe.get_doc(offload.SETTINGS)
	s.enabled = 0
	s.save()
	offload.request_stop()  # also a one-time move, which runs while the process is disabled
	return True


@frappe.whitelist()
def stop():
	"""Stop button: end the running move / restore, leave the settings as they are."""
	_only_admin()
	offload.request_stop()
	return True


def _check_dates(from_date, to_date):
	if not (from_date and to_date):
		frappe.throw(_("Select From Date and To Date"))
	if getdate(from_date) > getdate(to_date):
		frappe.throw(_("From Date cannot be after To Date"))


@frappe.whitelist()
def count_date_range(from_date, to_date):
	_only_admin()
	_check_dates(from_date, to_date)
	return len(offload.pending_urls(covered=offload.date_filter(from_date, to_date)))


@frappe.whitelist()
def move_date_range(from_date, to_date):
	"""One-time move of the attachments uploaded between two dates (both included)."""
	_only_admin()
	_check_dates(from_date, to_date)
	_check_ready(offload.get_settings())
	offload.enqueue_migration(from_date=str(getdate(from_date)), to_date=str(getdate(to_date)))
	return True


@frappe.whitelist()
def start_restore(delete_remote_copy=0):
	_only_admin()
	if offload.is_locked("migrate"):
		frappe.throw(_("Files are being moved right now; try again when it has finished"))
	# stop new uploads first, otherwise restored files would be moved again
	frappe.db.set_single_value(offload.SETTINGS, "enabled", 0)
	frappe.db.commit()
	frappe.enqueue("integration_document.offload.restore_all", queue="long", timeout=12 * 3600,
		delete_remote_copy=cint(delete_remote_copy), run=offload.current_run(), job_id=f"integration_document_restore::{frappe.local.site}", deduplicate=True)
	return True


@frappe.whitelist()
def backup_now():
	_only_admin()
	from integration_document.tasks import enqueue_backup

	s = offload.get_settings()
	if not (s.backup_storage or s.storage):
		frappe.throw(_("Select a Backup Storage (or an attachment Storage) first"))
	enqueue_backup(frappe.session.user)
	return True


@frappe.whitelist()
def retry_failed():
	_only_admin()
	s = offload.get_settings()
	if not cint(s.enabled):
		frappe.throw(_("Select a Storage and click Enable first"))
	_check_ready(s)
	urls = frappe.get_all(offload.MAP, filters={"status": "Failed"}, pluck="original_url")
	frappe.db.delete(offload.MAP, {"status": "Failed"})
	if urls:
		offload.enqueue_migration(urls=urls)
	return True


# ---------------------------------------------------------------- Google OAuth
@frappe.whitelist()
def google_auth_url(storage):
	_only_admin()
	from urllib.parse import urlencode

	from integration_document.storage.gdrive import SCOPE, redirect_uri

	doc = frappe.get_doc("Integration Storage", storage)
	if not doc.client_id or not doc.get_password("client_secret", raise_exception=False):
		frappe.throw(_("Enter the OAuth Client ID and Client Secret and save first"))
	state = frappe.generate_hash(length=24)
	frappe.cache.set_value(f"integration_document:oauth:{state}", {"storage": storage, "user": frappe.session.user},
		expires_in_sec=900)
	return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
		"client_id": doc.client_id.strip(), "redirect_uri": redirect_uri(), "response_type": "code",
		"scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state})


@frappe.whitelist()
def google_callback(code=None, state=None, error=None):
	import requests

	from integration_document.storage.gdrive import TOKEN_URL, redirect_uri

	info = frappe.cache.get_value(f"integration_document:oauth:{state}") if state else None
	if not info or info.get("user") != frappe.session.user:
		frappe.throw(_("The Google authorization expired or is invalid. Please try again."), frappe.PermissionError)
	frappe.only_for("System Manager")
	frappe.cache.delete_value(f"integration_document:oauth:{state}")
	doc = frappe.get_doc("Integration Storage", info["storage"])
	if error or not code:
		frappe.throw(_("Google authorization was cancelled: {0}").format(error or ""))
	r = requests.post(TOKEN_URL, data={
		"code": code, "client_id": doc.client_id.strip(), "client_secret": doc.get_password("client_secret"),
		"redirect_uri": redirect_uri(), "grant_type": "authorization_code"}, timeout=30)
	data = r.json()
	if r.status_code >= 400 or not data.get("refresh_token"):
		frappe.throw(_("Google did not return a refresh token: {0}").format(data.get("error_description") or data))
	doc.refresh_token = data["refresh_token"]
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = get_url_to_form("Integration Storage", doc.name)
