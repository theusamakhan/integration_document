import frappe
from frappe.utils import cint

from integration_document import offload


def file_after_insert(doc, method=None):
	"""Queue the upload of a new attachment (runs after the request has committed)."""
	if doc.is_folder or not offload.is_local(doc.file_url):
		return
	try:
		s = offload.get_settings()
	except Exception:
		return
	if not (cint(s.enabled) and s.storage and cint(s.auto_upload)):
		return
	if doc.attached_to_doctype in offload.excluded_doctypes(s):
		return
	frappe.enqueue(
		"integration_document.offload.offload_file",
		queue="long",
		timeout=3600,
		file_name=doc.name,
		enqueue_after_commit=True,
	)
