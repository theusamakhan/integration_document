# Copyright (c) 2026, DeliveryDevs and contributors
# For license information, please see license.txt

import json
import os
import re

import frappe
from frappe import _
from frappe.model.document import Document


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

	def on_trash(self):
		if frappe.db.exists("Integration File", {"storage": self.name, "status": "Uploaded"}):
			frappe.throw(_("Files are stored in {0}. Transfer them to another storage or bring them back first.").format(self.name))


def drive_folder_id(value):
	"""Accept a full Google Drive folder link and keep only the folder ID."""
	value = (value or "").strip()
	m = re.search(r"/folders/([A-Za-z0-9_-]+)", value) or re.search(r"[?&]id=([A-Za-z0-9_-]+)", value)
	return m.group(1) if m else value
