# Copyright (c) 2026, DeliveryDevs and contributors
# For license information, please see license.txt

import json
import os
import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from integration_document import offload


class IntegrationStorage(Document):
	def validate(self):
		self.root_folder = (self.root_folder or "erpnext").strip().strip("/") or "erpnext"
		for f in ("bucket_name", "region", "endpoint_url", "access_key_id", "gdrive_folder_id", "client_id",
				"folder_path", "sftp_host", "sftp_username", "sftp_path"):
			if self.get(f):
				self.set(f, self.get(f).strip())
		if self.storage_type == "Server Folder" and self.folder_path and not os.path.isabs(self.folder_path):
			frappe.throw(_("Folder Path must be an absolute path, e.g. /mnt/nas/erpnext-files"))
		if self.storage_type == "Google Drive":
			self.gdrive_folder_id = drive_folder_id(self.gdrive_folder_id)
			self.service_account_email = ""
			if self.gdrive_auth == "Service Account" and (self.service_account_json or "").strip():
				try:
					info = json.loads(self.service_account_json)
				except ValueError:
					frappe.throw(_("Service Account Key is not valid JSON. Paste the complete contents of the downloaded .json key file."))
				if info.get("type") != "service_account" or not info.get("private_key") or not info.get("client_email"):
					frappe.throw(_("This JSON is not a service account key (it must contain type = service_account, client_email and private_key)."))
				self.service_account_email = info["client_email"]
		if self.endpoint_url and not self.endpoint_url.startswith(("http://", "https://")):
			self.endpoint_url = "https://" + self.endpoint_url

		if self.storage_type == "Google Drive" and self.gdrive_auth != "Service Account":
			before = self.get_doc_before_save()
			# a refresh token only works with the client it was issued for
			if not self.client_id or not self.client_secret or (before and before.client_id != self.client_id):
				self.refresh_token = ""

	def get_problem(self):
		"""Why nothing can be uploaded to this storage ('' when it is ready)."""
		if not cint(self.enabled):
			return _("Storage {0} is disabled").format(self.name)
		required = {
			"Amazon S3 / S3 Compatible": ["bucket_name", "access_key_id", "secret_access_key"],
			"Server Folder": ["folder_path"],
			"SFTP Server": ["sftp_host", "sftp_username"],
			"Google Drive": ["gdrive_folder_id", "service_account_json"]
			if self.gdrive_auth == "Service Account"
			else ["gdrive_folder_id", "client_id", "client_secret", "refresh_token"],
		}.get(self.storage_type, [])
		missing = [_(self.meta.get_label(f)) for f in required if not self._has(f)]
		if not missing:
			return ""
		return _("Storage {0} is not complete. Missing: {1}").format(self.name, ", ".join(missing))

	def _has(self, fieldname):
		if self.meta.get_field(fieldname).fieldtype == "Password":
			return bool(self.get_password(fieldname, raise_exception=False))
		return bool(str(self.get(fieldname) or "").strip())

	def on_update(self):
		"""A running move read the old connection details: end it, and go on only with a usable storage."""
		s = frappe.get_doc("Integration Document Settings")
		if s.storage != self.name:
			return
		running = offload.is_locked("migrate")
		offload.request_stop()
		if not cint(s.enabled):
			return
		problem = self.get_problem()
		if problem:
			s.enabled = 0
			s.save(ignore_permissions=True)
			frappe.msgprint(
				_("{0}. Moving attachments has been disabled. Complete the storage and click Enable in {1} to go on.").format(
					problem, _("Integration Document Settings")),
				title=_("Moving attachments stopped"),
				indicator="orange",
			)
		elif running:
			offload.enqueue_migration()

	def on_trash(self):
		if frappe.db.exists("Integration File", {"storage": self.name, "status": "Uploaded"}):
			frappe.throw(_("Files are stored in {0}. Transfer them to another storage or bring them back first.").format(self.name))


def drive_folder_id(value):
	"""Accept a full Google Drive folder link and keep only the folder ID."""
	value = (value or "").strip()
	m = re.search(r"/folders/([A-Za-z0-9_-]+)", value) or re.search(r"[?&]id=([A-Za-z0-9_-]+)", value)
	return m.group(1) if m else value
