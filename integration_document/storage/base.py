import posixpath

import frappe


class StorageBackend:
	"""Keys are POSIX paths relative to the storage root, e.g.
	erpnext/site1.local/files/private/2026/12/abc123/invoice.pdf"""

	def __init__(self, doc):
		self.doc = doc
		self.name = doc.name

	def secret(self, fieldname):
		return self.doc.get_password(fieldname, raise_exception=False) or ""

	@staticmethod
	def clean_key(key):
		key = posixpath.normpath("/" + key.replace("\\", "/")).lstrip("/")
		if not key or key.startswith("..") or "/../" in f"/{key}/":
			frappe.throw("Invalid storage path")
		return key

	# ------------------------------------------------------------ interface
	def test(self) -> str:
		raise NotImplementedError

	def upload(self, local_path, key, content_type=None) -> str:
		"""Upload a local file, return the remote id used for download/delete."""
		raise NotImplementedError

	def download(self, remote_id, dest_path):
		raise NotImplementedError

	def delete(self, remote_id):
		raise NotImplementedError

	def signed_url(self, remote_id, filename=None, content_type=None, inline=True):
		"""A direct, time-limited download URL, or None when not supported."""
		return None

	def close(self):
		pass

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.close()
