# Copyright (c) 2026, DeliveryDevs and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, getdate, now_datetime

from integration_document import offload


class IntegrationDocumentSettings(Document):
	def validate(self):
		before = self.get_doc_before_save()
		was_enabled = before and cint(before.enabled)
		if cint(self.enabled) and not self.storage:
			if not was_enabled:
				frappe.throw(_("Select the Storage the attachments should be moved to"))
			# the storage was removed from a running process: that means stop
			self.enabled = 0
			frappe.msgprint(_("No Storage is selected any more, so moving attachments has been disabled."), indicator="orange")
		if cint(self.enabled):
			problem = frappe.get_doc("Integration Storage", self.storage).get_problem()
			if problem:
				frappe.throw(problem)
			if not was_enabled:
				self.enabled_on = now_datetime()
		if self.move_scope == "Date Range":
			if not (self.from_date and self.to_date):
				frappe.throw(_("Select From Date and To Date"))
			if getdate(self.from_date) > getdate(self.to_date):
				frappe.throw(_("From Date cannot be after To Date"))
		if cint(self.backup_enabled) and not (self.backup_storage or self.storage):
			if not (before and cint(before.backup_enabled)):
				frappe.throw(_("Select a Backup Storage"))
			# the storage the backups went to was removed: that must not block saving (and so stopping)
			self.backup_enabled = 0
			frappe.msgprint(_("No Backup Storage is left, so the scheduled backup has been disabled."), indicator="orange")
		if self.backup_hour is not None and not 0 <= cint(self.backup_hour) <= 23:
			frappe.throw(_("Run At Hour must be between 0 and 23"))
		if cint(self.backup_enabled) and self.has_value_changed("backup_storage") and self.backup_storage:
			problem = frappe.get_doc("Integration Storage", self.backup_storage).get_problem()
			if problem:
				frappe.throw(problem)

	def on_update(self):
		before = self.get_doc_before_save()
		was_enabled = before and cint(before.enabled)
		changed = not before or any(
			str(before.get(f) or "") != str(self.get(f) or "") for f in ("storage", "move_scope", "from_date", "to_date")
		)
		if (was_enabled and not cint(self.enabled)) or (before and before.storage != self.storage) or (was_enabled and changed):
			offload.request_stop()
		if cint(self.enabled) and (not was_enabled or changed):
			offload.enqueue_migration()
			frappe.msgprint(
				_("Moving attachments to {0} has started in the background.").format(self.storage),
				alert=True,
				indicator="green",
			)
