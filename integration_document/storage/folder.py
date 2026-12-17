import os
import shutil

import frappe
from frappe import _

from integration_document.storage.base import StorageBackend


class FolderBackend(StorageBackend):
	def __init__(self, doc):
		super().__init__(doc)
		base = (doc.folder_path or "").strip()
		if not base or not os.path.isabs(base):
			frappe.throw(_("Folder Path must be an absolute path, e.g. /mnt/nas/erpnext-files"))
		self.base = os.path.realpath(base)

	def path(self, key):
		p = os.path.realpath(os.path.join(self.base, *self.clean_key(key).split("/")))
		if os.path.commonpath((self.base, p)) != self.base:
			frappe.throw(_("Invalid storage path"))
		return p

	def test(self):
		os.makedirs(self.base, exist_ok=True)
		p = self.path(f"{self.doc.root_folder or 'erpnext'}/.integration-test")
		os.makedirs(os.path.dirname(p), exist_ok=True)
		with open(p, "w") as f:
			f.write("ok")
		os.remove(p)
		free = shutil.disk_usage(self.base).free / (1024**3)
		return _("Folder {0} is writable ({1} GB free)").format(self.base, f"{free:.1f}")

	def upload(self, local_path, key, content_type=None):
		key = self.clean_key(key)
		dest = self.path(key)
		os.makedirs(os.path.dirname(dest), exist_ok=True)
		tmp = dest + ".part"
		shutil.copyfile(local_path, tmp)
		os.replace(tmp, dest)
		return key

	def download(self, remote_id, dest_path):
		shutil.copyfile(self.path(remote_id), dest_path)

	def delete(self, remote_id):
		p = self.path(remote_id)
		if os.path.exists(p):
			os.remove(p)
		# tidy up empty folders up to the base
		d = os.path.dirname(p)
		while d != self.base and d.startswith(self.base):
			try:
				os.rmdir(d)
			except OSError:
				break
			d = os.path.dirname(d)
