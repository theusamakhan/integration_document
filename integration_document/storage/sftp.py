import io
import posixpath

import frappe
from frappe import _
from frappe.utils import cint

from integration_document.storage.base import StorageBackend


class SFTPBackend(StorageBackend):
	def __init__(self, doc):
		super().__init__(doc)
		self._ssh = None
		self._sftp = None
		self.base = (doc.sftp_path or "/").strip() or "/"

	@property
	def sftp(self):
		if self._sftp is None:
			import paramiko

			ssh = paramiko.SSHClient()
			ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
			kwargs = dict(hostname=self.doc.sftp_host.strip(), port=cint(self.doc.sftp_port) or 22,
				username=(self.doc.sftp_username or "").strip(), timeout=30, allow_agent=False, look_for_keys=False)
			key_text = (self.doc.sftp_private_key or "").strip()
			if key_text:
				kwargs["pkey"] = self._load_key(paramiko, key_text)
			pwd = self.secret("sftp_password")
			if pwd:
				kwargs["password"] = pwd
			ssh.connect(**kwargs)
			self._ssh, self._sftp = ssh, ssh.open_sftp()
		return self._sftp

	@staticmethod
	def _load_key(paramiko, text):
		for cls in ("Ed25519Key", "RSAKey", "ECDSAKey"):
			try:
				return getattr(paramiko, cls).from_private_key(io.StringIO(text))
			except Exception:
				continue
		frappe.throw(_("Could not read the SFTP private key"))

	def path(self, key):
		return posixpath.join(self.base, self.clean_key(key))

	def _mkdirs(self, folder):
		parts, cur = folder.strip("/").split("/"), "/" if folder.startswith("/") else ""
		for part in parts:
			if not part:
				continue
			cur = posixpath.join(cur, part) if cur else part
			try:
				self.sftp.stat(cur)
			except OSError:
				self.sftp.mkdir(cur)

	def test(self):
		p = self.path(f"{self.doc.root_folder or 'erpnext'}/.integration-test")
		self._mkdirs(posixpath.dirname(p))
		with self.sftp.open(p, "w") as f:
			f.write("ok")
		self.sftp.remove(p)
		return _("Connected to {0} (read / write OK)").format(self.doc.sftp_host)

	def upload(self, local_path, key, content_type=None):
		key = self.clean_key(key)
		dest = self.path(key)
		self._mkdirs(posixpath.dirname(dest))
		self.sftp.put(local_path, dest + ".part")
		try:
			self.sftp.posix_rename(dest + ".part", dest)
		except OSError:
			self.sftp.rename(dest + ".part", dest)
		return key

	def download(self, remote_id, dest_path):
		self.sftp.get(self.path(remote_id), dest_path)

	def delete(self, remote_id):
		try:
			self.sftp.remove(self.path(remote_id))
		except FileNotFoundError:
			pass

	def close(self):
		for obj in (self._sftp, self._ssh):
			try:
				obj and obj.close()
			except Exception:
				pass
		self._sftp = self._ssh = None
