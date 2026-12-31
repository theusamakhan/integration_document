"""Generate DocType JSON for the integration_document app.

Usage: python gen_doctypes.py .
JSON + __init__.py are always rewritten; .py/.js controllers only when missing.
"""
import json
import os
import sys

APP_ROOT = sys.argv[1]
MODULE = "Integration Document"
MODULE_DIR = os.path.join(APP_ROOT, "integration_document", "integration_document", "doctype")
TS = "2026-12-30 12:00:00.000000"


def scrub(s):
	return s.lower().replace(" ", "_").replace("-", "_")


def F(fieldname, fieldtype="Data", label=None, **kw):
	d = {"fieldname": fieldname, "fieldtype": fieldtype}
	if fieldtype not in ("Section Break", "Column Break", "Tab Break") or label:
		d["label"] = label if label is not None else fieldname.replace("_", " ").title()
	for k, v in kw.items():
		if isinstance(v, bool):
			v = 1 if v else 0
		d[k] = v
	return d


def SB(name, label=None, **kw):
	return F(name, "Section Break", label, **kw)


def CB(name):
	return F(name, "Column Break")


FULL = dict(read=1, write=1, create=1, delete=1, report=1, export=1, print=1, email=1, share=1)
P_SYS = {"role": "System Manager", **FULL}
P_SYS_RO = {"role": "System Manager", "read": 1, "delete": 1, "report": 1, "export": 1}
P_SINGLE = {"role": "System Manager", "read": 1, "write": 1, "create": 1, "print": 1, "email": 1, "share": 1}

S3 = 'eval:doc.storage_type=="Amazon S3 / S3 Compatible"'
GD = 'eval:doc.storage_type=="Google Drive"'
GD_SA = 'eval:doc.storage_type=="Google Drive" && doc.gdrive_auth=="Service Account"'
GD_OA = 'eval:doc.storage_type=="Google Drive" && doc.gdrive_auth=="OAuth (Google Account)"'
FO = 'eval:doc.storage_type=="Server Folder"'
SF = 'eval:doc.storage_type=="SFTP Server"'

DOCTYPES = []


def doctype(name, fields, perms=None, **kw):
	DOCTYPES.append((name, fields, perms, kw))


doctype("Integration Excluded DocType", [
	F("document_type", "Link", "Document Type", options="DocType", reqd=True, in_list_view=True),
], istable=1, editable_grid=1)

doctype("Integration Storage", [
	F("storage_name", "Data", "Storage Name", reqd=True, unique=True, in_list_view=True),
	F("storage_type", "Select", "Storage Type", reqd=True, in_list_view=True, in_standard_filter=True,
		options="Amazon S3 / S3 Compatible\nGoogle Drive\nServer Folder\nSFTP Server", default="Amazon S3 / S3 Compatible"),
	CB("cb0"),
	F("enabled", "Check", default="1", in_list_view=True),
	F("root_folder", "Data", "Root Folder", default="erpnext",
		description="Everything is stored below this folder: &lt;root folder&gt;/&lt;site&gt;/files/... and &lt;root folder&gt;/&lt;site&gt;/backups/..."),

	SB("s3_section", "Amazon S3 / S3 Compatible", depends_on=S3),
	F("bucket_name", "Data", "Bucket Name", mandatory_depends_on=S3),
	F("region", "Data", "Region", description="e.g. us-east-1, ap-south-1, me-central-1"),
	F("endpoint_url", "Data", "Endpoint URL",
		description="Leave empty for Amazon S3. For MinIO / Wasabi / DigitalOcean Spaces / Cloudflare R2 / Backblaze enter the endpoint, e.g. https://s3.wasabisys.com"),
	CB("cb_s3"),
	F("access_key_id", "Data", "Access Key ID", mandatory_depends_on=S3),
	F("secret_access_key", "Password", "Secret Access Key", mandatory_depends_on=S3),
	F("addressing_style", "Select", "Addressing Style", options="auto\nvirtual\npath", default="auto"),
	F("use_signed_redirect", "Check", "Serve Files Directly From S3", default="1",
		description="Browsers download files straight from S3 with a short-lived signed link (faster, no load on this server)."),
	F("signed_url_expiry", "Int", "Signed Link Validity (seconds)", default="300", depends_on="use_signed_redirect"),

	SB("gdrive_section", "Google Drive", depends_on=GD),
	F("gdrive_auth", "Select", "Authentication", options="OAuth (Google Account)\nService Account", default="OAuth (Google Account)",
		description="<b>OAuth (Google Account)</b>: files go into your own Google Drive (recommended for a normal Gmail / Drive folder). "
		"<b>Service Account</b>: only works with a folder inside a Shared Drive (Google Workspace), because service accounts have no storage of their own."),
	F("gdrive_folder_id", "Data", "Drive Folder (link or ID)",
		description="Paste the folder link, e.g. https://drive.google.com/drive/folders/1AbC...xyz (the ID is taken from it automatically). Enter <b>root</b> to use the top level of My Drive (OAuth only). When this is empty nothing is uploaded."),
	F("service_account_json", "Code", "Service Account Key (JSON)", options="JSON", depends_on=GD_SA,
		description="Google Cloud Console → IAM → Service Accounts → Keys → Add key → JSON. Paste the whole file here."),
	F("service_account_email", "Data", "Share The Folder With", read_only=True, depends_on=GD_SA,
		description="Taken from the key: give this e-mail 'Editor' access to the Drive folder."),
	F("client_id", "Data", "OAuth Client ID", depends_on=GD_OA),
	F("client_secret", "Password", "OAuth Client Secret", depends_on=GD_OA),
	F("refresh_token", "Password", "Refresh Token", read_only=True, depends_on=GD_OA),
	F("gdrive_help", "HTML", "Google Help", depends_on=GD_OA),
	F("authorize_google_drive", "Button", "Authorize Google Drive Access", depends_on=GD_OA),

	SB("folder_section", "Server Folder", depends_on=FO),
	F("folder_path", "Data", "Folder Path", mandatory_depends_on=FO,
		description="Absolute folder path on this server, e.g. /mnt/nas/erpnext-files. A network share (NFS / SMB / NAS) mounted on this server can be used too."),

	SB("sftp_section", "SFTP Server", depends_on=SF),
	F("sftp_host", "Data", "Host", mandatory_depends_on=SF),
	F("sftp_port", "Int", "Port", default="22"),
	F("sftp_path", "Data", "Remote Folder", default="/", description="Folder on the remote server, e.g. /data/erpnext"),
	CB("cb_sftp"),
	F("sftp_username", "Data", "Username", mandatory_depends_on=SF),
	F("sftp_password", "Password", "Password"),
	F("sftp_private_key", "Code", "Private Key (optional)", description="Paste an OpenSSH private key instead of a password."),

	SB("status_section", "Status"),
	F("last_test_status", "Small Text", "Last Connection Test", read_only=True),
	CB("cb_status"),
	F("last_tested_on", "Datetime", "Last Tested On", read_only=True),
], [P_SYS], autoname="field:storage_name", track_changes=1, title_field="storage_name")

doctype("Integration Document Settings", [
	F("enabled", "Check", "Move Attachments to External Storage", read_only=True,
		description="Use the <b>Enable</b> / <b>Disable</b> button at the top. When enabled, attachments of every module (ERPNext, Document Management, HR, ...) are moved to the storage below and their links are changed to the new location."),
	F("storage", "Link", "Storage", options="Integration Storage"),
	F("move_scope", "Select", "Existing Attachments To Move", options="All Attachments\nDate Range\nNew Attachments Only", default="All Attachments",
		description="Attachments uploaded after the process was enabled are always included."),
	F("from_date", "Date", "From Date", depends_on='eval:doc.move_scope=="Date Range"', mandatory_depends_on='eval:doc.move_scope=="Date Range"'),
	F("to_date", "Date", "To Date", depends_on='eval:doc.move_scope=="Date Range"', mandatory_depends_on='eval:doc.move_scope=="Date Range"'),
	F("enabled_on", "Datetime", "Enabled On", read_only=True, depends_on="enabled"),
	F("status_html", "HTML", "Status"),

	SB("upload_section", "Attachment Options", collapsible=1),
	F("auto_upload", "Check", "Upload New Attachments Automatically", default="1"),
	F("delete_local_copy", "Check", "Remove Local Copy After Upload", default="1",
		description="Frees the disk space on this server. Recently uploaded files are kept locally for the grace period below."),
	F("local_copy_grace_minutes", "Int", "Keep New Uploads Locally For (minutes)", default="15", depends_on="delete_local_copy"),
	F("cache_hours", "Int", "Keep Downloaded Copies For (hours)", default="24",
		description="Files read by the server (previews, OCR, PDF) are cached locally for this long."),
	CB("cb_up"),
	F("include_private", "Check", "Include Private Files", default="1"),
	F("include_public", "Check", "Include Public Files", default="1"),
	F("min_file_size_kb", "Int", "Only Files Larger Than (KB)", default="0"),
	F("excluded_doctypes", "Table MultiSelect", "Never Move Attachments Of", options="Integration Excluded DocType",
		description="Attachments of these document types stay on this server (Letter Head / Print Format images are kept local so printing works without a login)."),

	SB("backup_section", "Backup"),
	F("backup_enabled", "Check", "Enable Scheduled Backup"),
	F("backup_storage", "Link", "Backup Storage", options="Integration Storage",
		description="Leave empty to use the attachment storage above."),
	F("move_files_before_backup", "Check", "Move Attachments Before Every Backup", default="1",
		description="First moves all pending attachments to the storage (so the backup already contains the new file paths), then takes the backup."),
	F("include_files_in_backup", "Check", "Include Local Files in Backup", default="0",
		description="Files that are already in the external storage are not duplicated; this only adds whatever is still on this server."),
	CB("cb_bk"),
	F("backup_frequency", "Select", "Frequency", options="Daily\nEvery 12 Hours\nEvery 6 Hours\nHourly\nWeekly", default="Daily"),
	F("backup_hour", "Int", "Run At Hour (0-23)", default="2", depends_on='eval:["Daily","Weekly"].includes(doc.backup_frequency)'),
	F("keep_backups", "Int", "Number of Backups to Keep", default="7"),
	F("last_backup_on", "Datetime", "Last Backup On", read_only=True),
	F("last_backup_status", "Data", "Last Backup Status", read_only=True),
], [P_SINGLE], issingle=1, track_changes=1)

doctype("Integration File", [
	F("file_name", "Data", "File Name", in_list_view=True, read_only=True),
	F("status", "Select", "Status", options="Uploaded\nFailed\nRestored\nDeleted", in_list_view=True, in_standard_filter=True, read_only=True),
	F("storage", "Link", "Storage", options="Integration Storage", in_list_view=True, in_standard_filter=True, read_only=True),
	F("is_private", "Check", "Is Private", read_only=True),
	CB("cb0"),
	F("file_size", "Int", "File Size (bytes)", read_only=True),
	F("uploaded_on", "Datetime", "Uploaded On", read_only=True),
	F("local_deleted", "Check", "Local Copy Removed", read_only=True),
	F("refs_updated", "Check", "References Updated", read_only=True),
	SB("loc_section", "Location"),
	F("original_url", "Data", "Original URL", read_only=True, search_index=1, length=500),
	F("new_url", "Data", "New URL", read_only=True, search_index=1, length=500),
	F("remote_key", "Small Text", "Path in Storage", read_only=True),
	F("remote_id", "Data", "Remote ID", read_only=True, length=500),
	F("error", "Small Text", "Error", read_only=True),
], [P_SYS_RO], autoname="hash", title_field="file_name", in_create=1, sort_field="creation")

doctype("Integration Backup Log", [
	F("status", "Select", "Status", options="Running\nSuccess\nFailed\nExpired", in_list_view=True, in_standard_filter=True, read_only=True),
	F("storage", "Link", "Storage", options="Integration Storage", in_list_view=True, read_only=True),
	F("triggered_by", "Data", "Triggered By", read_only=True),
	CB("cb0"),
	F("started_on", "Datetime", "Started On", in_list_view=True, read_only=True),
	F("finished_on", "Datetime", "Finished On", read_only=True),
	F("files_moved", "Int", "Attachments Moved Before Backup", read_only=True),
	F("total_size", "Int", "Backup Size (bytes)", read_only=True),
	SB("files_section", "Files"),
	F("remote_folder", "Data", "Folder in Storage", read_only=True, length=500),
	F("backup_files", "Code", "Uploaded Files", options="JSON", read_only=True),
	F("error", "Code", "Error", read_only=True),
], [P_SYS_RO], autoname="hash", in_create=1, sort_field="creation")


def build(name, fields, perms, kw):
	d = {
		"actions": [], "creation": TS, "doctype": "DocType", "engine": "InnoDB",
		"field_order": [f["fieldname"] for f in fields], "fields": fields,
		"index_web_pages_for_search": 0, "links": [], "modified": TS, "modified_by": "Administrator",
		"module": MODULE, "name": name, "owner": "Administrator",
		"permissions": [] if kw.get("istable") else (perms or [P_SYS]),
		"sort_field": "modified", "sort_order": "DESC", "states": [],
	}
	for k, v in kw.items():
		if v is not None:
			d[k] = v
	if kw.get("istable"):
		d.pop("sort_field", None); d.pop("sort_order", None); d["track_changes"] = 0
	if kw.get("autoname") == "hash":
		d["naming_rule"] = "Random"
	elif str(kw.get("autoname", "")).startswith("field:"):
		d["naming_rule"] = "By fieldname"
	return d


def write(path, content, overwrite=True):
	if not overwrite and os.path.exists(path):
		return
	with open(path, "w", encoding="utf-8", newline="\n") as f:
		f.write(content)


for name, fields, perms, kw in DOCTYPES:
	folder = os.path.join(MODULE_DIR, scrub(name))
	os.makedirs(folder, exist_ok=True)
	write(os.path.join(folder, "__init__.py"), "")
	write(os.path.join(folder, scrub(name) + ".json"), json.dumps(build(name, fields, perms, kw), indent=1, sort_keys=True) + "\n")
	write(os.path.join(folder, scrub(name) + ".py"),
		f"# Copyright (c) 2026, DeliveryDevs and contributors\n# For license information, please see license.txt\n\nfrom frappe.model.document import Document\n\n\nclass {name.replace(' ', '')}(Document):\n\tpass\n",
		overwrite=False)
print("generated", len(DOCTYPES), "doctypes")
