"""Storage backends. `get_backend(storage)` returns an object with
test / upload / download / delete / signed_url / close."""

import frappe

BACKENDS = {
	"Amazon S3 / S3 Compatible": "integration_document.storage.s3.S3Backend",
	"Google Drive": "integration_document.storage.gdrive.GoogleDriveBackend",
	"Server Folder": "integration_document.storage.folder.FolderBackend",
	"SFTP Server": "integration_document.storage.sftp.SFTPBackend",
}


def get_backend(storage):
	doc = storage if not isinstance(storage, str) else frappe.get_cached_doc("Integration Storage", storage)
	if not doc.enabled:
		frappe.throw(frappe._("Storage {0} is disabled").format(doc.name))
	return frappe.get_attr(BACKENDS[doc.storage_type])(doc)
