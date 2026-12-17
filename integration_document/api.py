import frappe
from frappe import _
from frappe.utils import cint, get_url_to_form, now_datetime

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
		frappe.throw(_("Enable 'Move Attachments to External Storage' and select a Storage first"))
	if offload.is_locked("migrate"):
		frappe.throw(_("Files are already being moved"))
	frappe.enqueue("integration_document.offload.migrate_all", queue="long", timeout=12 * 3600,
		transfer_other=cint(transfer_other), job_id=f"integration_document_migrate::{frappe.local.site}", deduplicate=True)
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
		delete_remote_copy=cint(delete_remote_copy), job_id=f"integration_document_restore::{frappe.local.site}", deduplicate=True)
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
	frappe.db.delete(offload.MAP, {"status": "Failed"})
	return start_migration()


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
