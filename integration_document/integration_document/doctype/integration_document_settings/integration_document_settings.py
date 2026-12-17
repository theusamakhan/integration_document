# Copyright (c) 2026, DeliveryDevs and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class IntegrationDocumentSettings(Document):
	def validate(self):
		if cint(self.enabled) and not self.storage:
			frappe.throw(_("Select the Storage the attachments should be moved to"))
		if cint(self.backup_enabled) and not (self.backup_storage or self.storage):
			frappe.throw(_("Select a Backup Storage"))
		if self.backup_hour is not None and not 0 <= cint(self.backup_hour) <= 23:
			frappe.throw(_("Run At Hour must be between 0 and 23"))
		for f in ("storage", "backup_storage"):
			if self.get(f) and not frappe.db.get_value("Integration Storage", self.get(f), "enabled"):
				frappe.throw(_("Storage {0} is disabled").format(self.get(f)))

	def on_update(self):
		before = self.get_doc_before_save()
		newly = cint(self.enabled) and self.storage and (
			not before or not cint(before.enabled) or before.storage != self.storage
		)
		if newly:
			# a storage was just given: move all existing attachments there now
			frappe.enqueue(
				"integration_document.offload.migrate_all",
				queue="long",
				timeout=12 * 3600,
				job_id=f"integration_document_migrate::{frappe.local.site}",
				deduplicate=True,
				enqueue_after_commit=True,
			)
			frappe.msgprint(
				_("Moving all attachments to {0} has started in the background.").format(self.storage),
				alert=True,
				indicator="green",
			)
