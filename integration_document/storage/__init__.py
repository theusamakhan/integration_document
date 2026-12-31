"""Storage backends. `get_backend(storage)` returns an object with
test / upload / download / delete / signed_url / close."""

import frappe

BACKENDS = {
	"Amazon S3 / S3 Compatible": "integration_document.storage.s3.S3Backend",
	"Google Drive": "integration_document.storage.gdrive.GoogleDriveBackend",
	"Server Folder": "integration_document.storage.folder.FolderBackend",
	"SFTP Server": "integration_document.storage.sftp.SFTPBackend",
}


class StorageAuthError(Exception):
	"""The storage refuses our credentials: no other file can succeed either."""


def get_backend(storage, write=False):
	"""`write=True` for uploads: refused when the storage is disabled or incomplete.
	Files that were already moved stay readable when a storage is disabled."""
	doc = storage if not isinstance(storage, str) else frappe.get_cached_doc("Integration Storage", storage)
	if write:
		problem = doc.get_problem()
		if problem:
			frappe.throw(problem)
	return frappe.get_attr(BACKENDS[doc.storage_type])(doc)
