"""End-to-end test of integration_document on a throwaway site.

Usage (from frappe-bench/sites):
  ../env/bin/python ../apps/integration_document/dev/smoke_test.py <site> <storage folder> [base_url]

Uses a "Server Folder" storage (or the storage named in env IDOC_STORAGE), creates
attachments of several kinds, moves them, checks every reference, serves them over
HTTP, uploads a new file, deletes one, takes a backup and brings everything back.
"""

import io
import json
import os
import shutil
import sys
import time

import frappe
import requests

site, folder = sys.argv[1], sys.argv[2]
base_url = sys.argv[3] if len(sys.argv) > 3 else None
H = {"Host": site}  # frappe picks the site from the Host header
frappe.init(site=site, sites_path=".")
frappe.connect()
frappe.set_user("Administrator")

from integration_document import offload  # noqa: E402

passed = 0


def ok(msg):
	global passed
	passed += 1
	print("OK  ", msg)


def check(cond, msg):
	if not cond:
		print("FAIL", msg)
		sys.exit(1)
	ok(msg)


def png(color):
	from PIL import Image

	buf = io.BytesIO()
	Image.new("RGB", (40, 30), color).save(buf, format="PNG")
	return buf.getvalue()


def pdf(text):
	from PIL import Image, ImageDraw

	img = Image.new("RGB", (400, 200), "white")
	ImageDraw.Draw(img).text((20, 80), text, fill="black")
	buf = io.BytesIO()
	img.save(buf, format="PDF")
	return buf.getvalue()


def as_bytes(c):
	return c.encode() if isinstance(c, str) else c


def new_file(name, content, private=0, dt=None, dn=None, field=None):
	return frappe.get_doc({"doctype": "File", "file_name": name, "content": content, "is_private": private,
		"attached_to_doctype": dt, "attached_to_name": dn, "attached_to_field": field}).insert()


# ------------------------------------------------------------------ storage + settings
storage_name = os.environ.get("IDOC_STORAGE")
if not storage_name:
	storage_name = "Test Folder"
	shutil.rmtree(folder, ignore_errors=True)
	if not frappe.db.exists("Integration Storage", storage_name):
		frappe.get_doc({"doctype": "Integration Storage", "storage_name": storage_name,
			"storage_type": "Server Folder", "folder_path": folder, "root_folder": "erpnext"}).insert()
from integration_document.api import test_connection  # noqa: E402

res = test_connection(storage_name)
check(res["ok"], f"test connection: {res['message']}")

s = frappe.get_single("Integration Document Settings")
s.enabled = 0
s.storage = storage_name
s.move_scope = "All Attachments"
s.local_copy_grace_minutes = 0
s.delete_local_copy = 1
s.save()
frappe.db.commit()

# ------------------------------------------------------------------ attachments of several kinds
note = frappe.get_doc({"doctype": "Note", "title": f"idoc test {frappe.generate_hash(length=5)}", "public": 1}).insert()
img_bytes, pdf_bytes = png("red"), pdf("integration document test")
f_img = new_file(f"logo-{note.name}.png", img_bytes, 0, "Note", note.name)
f_pdf = new_file(f"contract-{note.name}.pdf", pdf_bytes, 1, "Note", note.name)
note.content = f'<p>see <img src="{f_img.file_url}"> and <a href="{f_pdf.file_url}">contract</a></p>'
note.save()

user = frappe.get_doc("User", "Administrator")
f_avatar = new_file(f"avatar-{note.name}.png", png("blue"), 0, "User", "Administrator", "user_image")
frappe.db.set_value("User", "Administrator", "user_image", f_avatar.file_url)

f_home = new_file(f"home-{note.name}.txt", b"plain text file in the File Manager", 1)
f_dup = new_file(f"copy-{note.name}.pdf", pdf_bytes, 1, "ToDo",
	frappe.get_doc({"doctype": "ToDo", "description": "idoc dup"}).insert().name)

lh = frappe.get_doc({"doctype": "Letter Head", "letter_head_name": f"LH {note.name}", "source": "Image"}).insert()
f_lh = new_file(f"lh-{note.name}.png", png("green"), 0, "Letter Head", lh.name, "image")

dms_doc = None
if "edms" in frappe.get_installed_apps():
	from edms.utils.files import create_document

	dms_doc = create_document(f"dms-{note.name}.pdf", pdf("dms integration test"))
frappe.db.commit()

def read_fresh(f):
	# read the way Frappe reads a saved file (v16 may return text for some binaries; compare like with like)
	frappe.clear_document_cache("File", f.name)
	return as_bytes(frappe.get_doc("File", f.name).get_content())


originals = {f.name: (f.file_url, read_fresh(f)) for f in (f_img, f_pdf, f_avatar, f_home, f_dup)}
ok("created attachments (public image, private pdf, avatar, home file, duplicate, letter head, DMS)")

# ------------------------------------------------------------------ move everything
s.reload()
s.enabled = 1
s.save()  # on_update queues migrate_all; run it here synchronously as well
frappe.db.commit()
offload.migrate_all()
for _ in range(120):  # the job queued by on_update may be doing the work in a worker
	if not offload.is_locked("migrate"):
		break
	time.sleep(1)
frappe.db.rollback()
moved = frappe.db.count("Integration File", {"status": "Uploaded"})
pending = len(offload.pending_urls())
check(moved >= 5 and not pending, f"all attachments moved ({moved} stored objects, {pending} pending)")


def url(f):
	return frappe.db.get_value("File", f.name, "file_url")


for f in (f_img, f_pdf, f_avatar, f_home, f_dup):
	check(offload.is_offloaded(url(f)), f"{f.file_name} -> {url(f)}")
	old_path = offload.local_path_for_url(originals[f.name][0])
	check(not os.path.exists(old_path), f"local copy removed: {originals[f.name][0]}")
check(url(f_dup) == url(f_pdf), "duplicate File records share one stored object")
check(frappe.db.get_value("User", "Administrator", "user_image") == url(f_avatar), "User.user_image (Attach Image) updated")
content = frappe.db.get_value("Note", note.name, "content")
check(url(f_img) in content and url(f_pdf) in content and "/files/" not in content, "links inside the Note's rich text updated")
check(url(f_lh).startswith("/files/"), "Letter Head attachment stays local (excluded)")

m = frappe.get_doc("Integration File", offload.key_from_url(url(f_pdf)))
stored = os.path.join(folder, *m.remote_key.split("/"))
check(os.path.isfile(stored) and open(stored, "rb").read() == pdf_bytes, f"stored in folder: {m.remote_key}")

for f in (f_img, f_pdf, f_home):
	frappe.clear_document_cache("File", f.name)
	c = as_bytes(frappe.get_doc("File", f.name).get_content())
	check(c == originals[f.name][1], f"File.get_content() of moved {f.file_name}")

if dms_doc:
	dfile = frappe.db.get_value("DMS Document", dms_doc.name, "latest_file")
	df_url = frappe.db.get_value("DMS Document File", dfile, "file")
	check(offload.is_offloaded(df_url), f"DMS Document File.file updated -> {df_url}")
	from edms.utils.files import get_file_content

	check(get_file_content(frappe.get_doc("DMS Document File", dfile))[:4] == b"%PDF", "DMS can still read its moved file")

# ------------------------------------------------------------------ HTTP
if base_url:
	r = requests.get(base_url + url(f_img), allow_redirects=False, headers=H)
	if r.status_code != 200:
		print(r.status_code, r.headers, r.text[:300])
	check(r.status_code == 200 and r.content == img_bytes, "public file served to guests via /ifile/")
	r = requests.get(base_url + originals[f_img.name][0], allow_redirects=False, headers=H)
	if r.status_code == 500 and "Werkzeug" in r.headers.get("Server", ""):
		print("SKIP old /files/ link redirect: the development server serves /files/ itself (works behind nginx)")
	else:
		check(r.status_code == 301 and r.headers["Location"].endswith(url(f_img).split("/")[-1].replace(" ", "%20")),
			"old public link /files/... redirects to the new URL")
	r = requests.get(base_url + url(f_pdf), allow_redirects=False, headers=H)
	check(r.status_code in (302, 403) and r.content != pdf_bytes, "private file NOT served to guests")
	sess = requests.Session()
	sess.headers.update(H)
	sess.post(base_url + "/api/method/login", json={"usr": "Administrator", "pwd": os.environ.get("IDOC_ADMIN_PWD", "admin")})
	r = sess.get(base_url + url(f_pdf))
	check(r.status_code == 200 and r.content == pdf_bytes and r.headers["Content-Type"] == "application/pdf",
		"private file served to a logged-in user")

	# a new upload through the normal upload API moves automatically (background worker)
	r = sess.post(base_url + "/api/method/upload_file", files={"file": ("new-upload.txt", b"uploaded later")},
		data={"is_private": "1", "doctype": "Note", "docname": note.name})
	new_name = r.json()["message"]["name"]
	for _ in range(60):
		time.sleep(2)
		frappe.db.rollback()
		if offload.is_offloaded(frappe.db.get_value("File", new_name, "file_url")):
			break
	check(offload.is_offloaded(frappe.db.get_value("File", new_name, "file_url")), "new upload was moved automatically")

# ------------------------------------------------------------------ delete
del_key = offload.key_from_url(url(f_home))
del_remote = frappe.db.get_value("Integration File", del_key, "remote_key")
frappe.delete_doc("File", f_home.name)
frappe.db.commit()
offload.delete_remote(del_key)  # normally a background job
check(not os.path.exists(os.path.join(folder, *del_remote.split("/"))), "deleting the File deletes the stored object")
check(frappe.db.get_value("Integration File", del_key, "status") == "Deleted", "Integration File marked Deleted")

# ------------------------------------------------------------------ backup
s.reload()
s.backup_enabled = 1
s.keep_backups = 2
s.save()
frappe.db.commit()
from integration_document.backup import run_backup  # noqa: E402

run_backup("smoke test")
log = frappe.get_last_doc("Integration Backup Log")
check(log.status == "Success", f"backup uploaded to {log.remote_folder}")
files = json.loads(log.backup_files)
check(any(f["file"].endswith(".sql.gz") for f in files), "backup contains the database dump")
check(all(os.path.isfile(os.path.join(folder, *(f["remote_id"].split("/")))) for f in files), "backup files exist in the storage")

# ------------------------------------------------------------------ bring everything back
restored = offload.restore_all()
check(restored >= 4, f"restore_all brought back {restored} file(s)")
for f in (f_img, f_pdf, f_avatar):
	u = url(f)
	check(offload.is_local(u), f"{f.file_name} is local again: {u}")
	frappe.clear_document_cache("File", f.name)
	check(as_bytes(frappe.get_doc("File", f.name).get_content()) == originals[f.name][1], f"content intact: {f.file_name}")
check(frappe.db.get_value("User", "Administrator", "user_image") == url(f_avatar), "User.user_image restored")
check("/ifile/" not in frappe.db.get_value("Note", note.name, "content"), "Note rich text links restored")
frappe.db.set_value("User", "Administrator", "user_image", None)
frappe.db.commit()
print(f"ALL {passed} CHECKS PASSED")
