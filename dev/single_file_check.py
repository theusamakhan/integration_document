"""Non-destructive check on a live site: moves ONE test file only, then cleans up.

Usage (from frappe-bench/sites):
  ../env/bin/python ../apps/integration_document/dev/single_file_check.py <site> <storage folder> <base_url>
The site's settings are not touched; no other attachment is moved.
"""

import os
import shutil
import sys

import frappe
import requests

site, folder, base_url = sys.argv[1], sys.argv[2], sys.argv[3]
frappe.init(site=site, sites_path=".")
frappe.connect()
frappe.set_user("Administrator")
from integration_document import offload  # noqa: E402
from integration_document.storage import get_backend  # noqa: E402

H = {"Host": site}


def check(cond, msg):
	print(("OK   " if cond else "FAIL ") + msg)
	if not cond:
		sys.exit(1)


name = "Integration Check Folder"
shutil.rmtree(folder, ignore_errors=True)
if not frappe.db.exists("Integration Storage", name):
	frappe.get_doc({"doctype": "Integration Storage", "storage_name": name, "storage_type": "Server Folder", "folder_path": folder}).insert()
from integration_document.api import test_connection  # noqa: E402

check(test_connection(name)["ok"], "storage connection")

content = b"integration document single file check " + frappe.generate_hash().encode()
f = frappe.get_doc({"doctype": "File", "file_name": f"idoc-check-{frappe.generate_hash(length=6)}.txt", "content": content, "is_private": 0}).insert()
frappe.db.commit()
old_url = f.file_url
with get_backend(name) as backend:
	m = offload.upload_url(old_url, backend, name, [frappe._dict(creation=f.creation)])
	m._oldest = f.creation
	offload.finalize([m], delete_local=True)
new_url = frappe.db.get_value("File", f.name, "file_url")
check(offload.is_offloaded(new_url), f"moved: {old_url} -> {new_url}")
frappe.clear_document_cache("File", f.name)
c = frappe.get_doc("File", f.name).get_content()
check((c.encode() if isinstance(c, str) else c) == content, "File.get_content() reads it back")

r = requests.get(base_url + new_url, headers=H, allow_redirects=False)
check(r.status_code == 200 and r.content == content, f"served over HTTP ({r.status_code})")
offload.remove_local_copy(m.name)
r = requests.get(base_url + old_url, headers=H, allow_redirects=False)
check(r.status_code == 301 and offload.key_from_url(new_url) in r.headers.get("Location", ""),
	f"old /files/ link redirects ({r.status_code} -> {r.headers.get('Location')})")

frappe.delete_doc("File", f.name)
frappe.db.commit()
offload.delete_remote(m.name)
check(frappe.db.get_value("Integration File", m.name, "status") == "Deleted", "deleted from storage with the File")
frappe.db.delete("Integration File", {"name": m.name})
frappe.delete_doc("Integration Storage", name)
frappe.db.commit()
shutil.rmtree(folder, ignore_errors=True)
print("SINGLE FILE CHECK PASSED (test data removed)")
