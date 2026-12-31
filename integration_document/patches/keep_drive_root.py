import frappe


def execute():
	"""An empty Drive Folder used to mean the root of My Drive; now it means 'not set up'.
	Keep storages that are in use working by writing the root down."""
	for name in frappe.get_all(
		"Integration Storage",
		filters={
			"storage_type": "Google Drive",
			"gdrive_auth": ["!=", "Service Account"],
			"enabled": 1,
			"client_id": ["is", "set"],
			"gdrive_folder_id": ["is", "not set"],
		},
		pluck="name",
	):
		frappe.db.set_value("Integration Storage", name, "gdrive_folder_id", "root", update_modified=False)
