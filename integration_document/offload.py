"""Move attachments to the external storage and keep every reference in step.

A moved file gets the URL /ifile/<id>/<file name>, where <id> is the name of its
Integration File record. The URL never changes again (not even when the files are
transferred to another storage), so links stay valid.

Flow for one physical file (several File records can share one file_url):
  1. upload it                          -> Integration File (refs_updated = 0)
  2. switch every reference to the new URL: File.file_url, every Attach / Attach
     Image field of every DocType, and links inside the rich text of the document
     the file is attached to                                 -> refs_updated = 1
  3. remove the local copy (old files at once, new uploads after a grace period)
"""

import mimetypes
import os
import re
import shutil
import time
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, get_files_path, getdate, now_datetime

PREFIX = "/ifile/"
REALTIME_EVENT = "integration_document_progress"
SETTINGS = "Integration Document Settings"
MAP = "Integration File"
BATCH = 50
LOCK_TTL = 3700  # longer than the upload of a single file may take
MAX_FAILURES_IN_A_ROW = 10
CONFLICT_RETRIES = 5
ALWAYS_EXCLUDED = {"Integration Storage", SETTINGS, "Integration Backup Log", MAP}
TEXT_TYPES = ("Text Editor", "HTML Editor", "Markdown Editor", "Text", "Long Text", "Small Text", "Code", "Data")


# ---------------------------------------------------------------- helpers
def get_settings():
	return frappe.get_cached_doc(SETTINGS)


def is_offloaded(url):
	return bool(url) and isinstance(url, str) and url.startswith(PREFIX)


def is_local(url):
	return bool(url) and isinstance(url, str) and url.startswith(("/files/", "/private/files/"))


def key_from_url(url):
	return url[len(PREFIX) :].split("/", 1)[0].split("?", 1)[0]


def local_path_for_url(url):
	if url.startswith("/private/files/"):
		return os.path.abspath(get_files_path(*url[len("/private/files/") :].split("/"), is_private=1))
	return os.path.abspath(get_files_path(*url[len("/files/") :].split("/")))


def storage_name_part(name):
	"""File name used inside the storage: keep letters/digits, replace the rest."""
	name = re.sub(r"[^\w.\-() ]+", "_", name or "file").strip(" .") or "file"
	return name[:180]


def url_name_part(name):
	return re.sub(r"[/\\?#%]", "_", name or "file")


def _lock(name, ttl=900):
	return frappe.cache.set(f"{frappe.local.site}:integration_document:lock:{name}", 1, nx=True, ex=ttl)


def _unlock(name):
	frappe.cache.delete(f"{frappe.local.site}:integration_document:lock:{name}")


def _keep_lock(name, ttl=None):
	"""Called for every file, so the lock of a killed worker expires soon."""
	frappe.cache.expire(f"{frappe.local.site}:integration_document:lock:{name}", ttl or LOCK_TTL)


def is_locked(name):
	return bool(frappe.cache.get(f"{frappe.local.site}:integration_document:lock:{name}"))


def _run_key():
	return f"{frappe.local.site}:integration_document:run"


def current_run():
	"""Number that changes whenever the running move has to stop. A job remembers the
	number it was started with and gives up as soon as it is no longer the current one."""
	return cint(frappe.cache.get(_run_key()))


def request_stop():
	"""Stop the running move / restore after the file it is working on, and drop queued ones."""
	frappe.cache.incr(_run_key())


def enqueue_migration(**kwargs):
	run = current_run()
	frappe.enqueue(
		"integration_document.offload.migrate_all",
		queue="long",
		timeout=12 * 3600,
		run=run,
		job_id=f"integration_document_migrate::{frappe.local.site}::{run}",
		deduplicate=True,
		enqueue_after_commit=True,
		**kwargs,
	)


def publish(stage, done=0, total=0, message=""):
	frappe.publish_realtime(
		REALTIME_EVENT,
		{"stage": stage, "done": done, "total": total, "message": message},
		doctype=SETTINGS,
		docname=SETTINGS,
	)


def excluded_doctypes(settings=None):
	settings = settings or get_settings()
	return ALWAYS_EXCLUDED | {r.document_type for r in (settings.excluded_doctypes or [])}


# ---------------------------------------------------------------- which files
def scope_filter(settings):
	"""Function telling whether an upload time is covered by 'Existing Attachments To Move'."""
	scope = settings.move_scope or "All Attachments"
	if scope == "All Attachments":
		return None
	since = get_datetime(settings.enabled_on) if settings.enabled_on else None
	in_range = date_filter(settings.from_date, settings.to_date) if scope == "Date Range" else None

	def covered(created):
		return bool((since and created >= since) or (in_range and in_range(created)))

	return covered


def date_filter(from_date, to_date):
	"""Both days are included."""
	start, end = getdate(from_date), getdate(to_date)
	return lambda created: start <= created.date() <= end


def pending_urls(url=None, limit=None, covered=None):
	"""[(file_url, [File rows])] still on this server that should be moved.
	`covered(creation)` limits the result to files uploaded at certain times."""
	s = get_settings()
	excluded = excluded_doctypes(s)
	cond, values = "", {}
	if url:
		cond, values = " and file_url = %(url)s", {"url": url}
	rows = frappe.db.sql(
		f"""select name, file_url, file_name, is_private, attached_to_doctype, attached_to_name,
			file_size, creation
		from `tabFile`
		where ifnull(is_folder, 0) = 0
			and (file_url like '/files/%%' or file_url like '/private/files/%%'){cond}
		order by creation""",
		values,
		as_dict=True,
	)
	groups, blocked = {}, set()
	for r in rows:
		groups.setdefault(r.file_url, []).append(r)
		if r.attached_to_doctype in excluded:
			blocked.add(r.file_url)
	min_size = cint(s.min_file_size_kb) * 1024
	out = []
	for u, rs in groups.items():
		if u in blocked:
			continue
		if covered and not any(covered(get_datetime(r.creation)) for r in rs):
			continue
		private = u.startswith("/private/")
		if (private and not cint(s.include_private)) or (not private and not cint(s.include_public)):
			continue
		if min_size and max(cint(r.file_size) for r in rs) < min_size:
			continue
		out.append((u, rs))
		if limit and len(out) >= limit:
			break
	return out


# ---------------------------------------------------------------- references
def attach_fields():
	"""[(doctype, fieldname, is_single)] of every Attach / Attach Image field."""
	cached = getattr(frappe.local, "integration_document_attach_fields", None)
	if cached is not None:
		return cached
	doctypes = {d.name: d for d in frappe.get_all("DocType", fields=["name", "issingle", "is_virtual"])}
	pairs = set()
	for r in frappe.get_all("DocField", filters={"fieldtype": ["in", ["Attach", "Attach Image"]]}, fields=["parent", "fieldname"]):
		pairs.add((r.parent, r.fieldname))
	for r in frappe.get_all("Custom Field", filters={"fieldtype": ["in", ["Attach", "Attach Image"]]}, fields=["dt", "fieldname"]):
		pairs.add((r.dt, r.fieldname))
	out = []
	for dt, field in sorted(pairs):
		d = doctypes.get(dt)
		if not d or cint(d.get("is_virtual")):
			continue
		if not cint(d.issingle) and not frappe.db.has_column(dt, field):
			continue
		out.append((dt, field, cint(d.issingle)))
	frappe.local.integration_document_attach_fields = out
	return out


def update_references(mapping):
	"""Replace old URLs by new ones everywhere. mapping = {old_url: new_url}."""
	if not mapping:
		return
	olds = list(mapping)
	in_ph = ", ".join(["%s"] * len(olds))
	case = " ".join(["when %s then %s"] * len(olds))
	case_vals = [v for o in olds for v in (o, mapping[o])]

	files = frappe.db.sql(
		f"select name, file_url, attached_to_doctype, attached_to_name from `tabFile` where file_url in ({in_ph})",
		olds,
		as_dict=True,
	)
	# 1. File records
	frappe.db.sql(
		f"update `tabFile` set file_url = case file_url {case} end where file_url in ({in_ph})",
		case_vals + olds,
	)
	for f in files:
		frappe.clear_document_cache("File", f.name)

	# 2. Attach / Attach Image fields of every DocType
	for dt, field, single in attach_fields():
		if single:
			frappe.db.sql(
				f"update `tabSingles` set value = case value {case} end "
				f"where doctype = %s and field = %s and value in ({in_ph})",
				case_vals + [dt, field] + olds,
			)
		else:
			frappe.db.sql(
				f"update `tab{dt}` set `{field}` = case `{field}` {case} end where `{field}` in ({in_ph})",
				case_vals + olds,
			)

	# 3. links inside the rich text of the documents the files are attached to
	done = set()
	for f in files:
		if f.attached_to_doctype and f.attached_to_name and (f.attached_to_doctype, f.attached_to_name, f.file_url) not in done:
			done.add((f.attached_to_doctype, f.attached_to_name, f.file_url))
			replace_in_text_fields(f.attached_to_doctype, f.attached_to_name, f.file_url, mapping[f.file_url])


def switch_references(mapping):
	"""update_references, repeated when another process changed one of the records at the same moment
	(MariaDB 11.6+ reports that as a conflict). Call it without uncommitted changes: a retry rolls back."""
	for attempt in range(1, CONFLICT_RETRIES + 1):
		try:
			return update_references(mapping)
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
			frappe.db.rollback()
			if attempt == CONFLICT_RETRIES:
				raise
			time.sleep(attempt)


def replace_in_text_fields(doctype, name, old, new):
	try:
		meta = frappe.get_meta(doctype)
	except Exception:
		return
	if meta.issingle or getattr(meta, "is_virtual", 0):
		return
	fields = [df.fieldname for df in meta.fields if df.fieldtype in TEXT_TYPES and frappe.db.has_column(doctype, df.fieldname)]
	if not fields:
		return
	values = frappe.db.get_value(doctype, name, fields, as_dict=True)
	if not values:
		return
	variants = {old, quote(old, safe="/:")}
	changes = {}
	for field, value in values.items():
		if not value or not isinstance(value, str):
			continue
		new_value = value
		for o in variants:
			new_value = new_value.replace(o, new)
		if new_value != value:
			changes[field] = new_value
	if changes:
		frappe.db.set_value(doctype, name, changes, update_modified=False)


# ---------------------------------------------------------------- upload
def upload_url(url, backend, storage, rows=None):
	"""Upload the file behind `url`; returns its Integration File doc (refs not updated yet),
	None when there is nothing to upload, False when the storage failed."""
	from integration_document.storage import StorageAuthError

	if not _lock(url):
		return None
	try:
		if not frappe.db.exists("File", {"file_url": url}):
			return None
		path = local_path_for_url(url)
		file_name = os.path.basename(path)
		if not os.path.isfile(path):
			record_failure(url, storage, _("The file is missing on this server"))
			return None
		key = frappe.generate_hash(length=12)
		private = url.startswith("/private/")
		now = now_datetime()
		st = frappe.get_cached_doc("Integration Storage", storage)
		root = (st.root_folder or "erpnext").strip("/ ") or "erpnext"
		remote_key = (
			f"{root}/{frappe.local.site}/files/{'private' if private else 'public'}/"
			f"{now:%Y/%m}/{key}/{storage_name_part(file_name)}"
		)
		content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
		remote_id = backend.upload(path, remote_key, content_type)

		frappe.db.delete(MAP, {"original_url": url, "status": "Failed"})
		doc = frappe.get_doc(
			{
				"doctype": MAP,
				"file_name": file_name,
				"status": "Uploaded",
				"storage": storage,
				"is_private": private,
				"file_size": os.path.getsize(path),
				"uploaded_on": now,
				"original_url": url,
				"new_url": f"{PREFIX}{key}/{url_name_part(file_name)}",
				"remote_key": remote_key,
				"remote_id": remote_id,
			}
		)
		doc.insert(ignore_permissions=True, set_name=key)
		frappe.db.commit()
		doc._oldest = min((get_datetime(r.creation) for r in rows), default=now) if rows else now
		return doc
	except StorageAuthError:
		frappe.db.rollback()
		raise
	except Exception:
		frappe.db.rollback()
		record_failure(url, storage, frappe.get_traceback())
		return False
	finally:
		_unlock(url)


def record_failure(url, storage, error):
	try:
		name = frappe.db.get_value(MAP, {"original_url": url, "status": "Failed"})
		data = {"error": (error or "")[-5000:], "storage": storage, "uploaded_on": now_datetime()}
		if name:
			frappe.db.set_value(MAP, name, data, update_modified=False)
		else:
			frappe.get_doc(
				{"doctype": MAP, "status": "Failed", "original_url": url, "file_name": url.rsplit("/", 1)[-1],
				 "is_private": url.startswith("/private/"), **data}
			).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()


def finalize(maps, delete_local=None):
	"""Switch all references of freshly uploaded files, then free the disk space."""
	maps = [m for m in maps if m]
	if not maps:
		return
	s = get_settings()
	switch_references({m.original_url: m.new_url for m in maps})
	frappe.db.sql(
		f"update `tab{MAP}` set refs_updated = 1 where name in ({', '.join(['%s'] * len(maps))})",
		[m.name for m in maps],
	)
	frappe.db.commit()
	if delete_local is None:
		delete_local = cint(s.delete_local_copy)
	if not delete_local:
		return
	grace = add_to_date(now_datetime(), minutes=-cint(s.local_copy_grace_minutes or 0))
	for m in maps:
		oldest = getattr(m, "_oldest", None)
		if oldest and get_datetime(oldest) <= grace:
			remove_local_copy(m.name)


def remove_local_copy(map_name):
	m = frappe.db.get_value(MAP, map_name, ["name", "original_url", "new_url", "status", "local_deleted", "refs_updated"], as_dict=True)
	if not m or m.status != "Uploaded" or m.local_deleted or not m.refs_updated:
		return
	# a File created meanwhile with the old URL (duplicate upload) follows the move too
	if frappe.db.exists("File", {"file_url": m.original_url}):
		switch_references({m.original_url: m.new_url})
	path = local_path_for_url(m.original_url)
	try:
		if os.path.isfile(path):
			os.remove(path)
	except OSError:
		frappe.log_error(title="Integration Document: could not remove local file")
		return
	frappe.db.set_value(MAP, m.name, "local_deleted", 1, update_modified=False)
	frappe.db.commit()


# ---------------------------------------------------------------- reading a moved file
def local_copy(url):
	"""Local path of a moved file (original if still there, else a cached download)."""
	from integration_document.storage import get_backend

	key = key_from_url(url)
	m = frappe.db.get_value(
		MAP, key, ["name", "original_url", "local_deleted", "storage", "remote_id", "file_name", "status"], as_dict=True
	)
	if not m or m.status not in ("Uploaded",):
		frappe.throw(_("File {0} was not found in the external storage").format(url), frappe.DoesNotExistError)
	if not m.local_deleted:
		p = local_path_for_url(m.original_url)
		if os.path.isfile(p):
			return p
	folder = os.path.abspath(frappe.get_site_path("private", "integration_cache", key))
	target = os.path.join(folder, storage_name_part(m.file_name))
	if os.path.isfile(target):
		try:
			os.utime(target)
		except OSError:
			pass
		return target
	os.makedirs(folder, exist_ok=True)
	tmp = f"{target}.{os.getpid()}.{int(time.time() * 1000)}.part"
	with get_backend(m.storage) as backend:
		backend.download(m.remote_id, tmp)
	os.replace(tmp, target)
	return target


def map_exists(url):
	return bool(frappe.db.exists(MAP, {"name": key_from_url(url), "status": "Uploaded"}))


# ---------------------------------------------------------------- deleting
def on_file_deleted(file_doc):
	"""Called when a File with a moved URL is deleted: drop the stored object when unused."""
	if frappe.db.exists("File", {"file_url": file_doc.file_url, "name": ["!=", file_doc.name]}):
		return
	frappe.enqueue(
		"integration_document.offload.delete_remote",
		queue="short",
		key=key_from_url(file_doc.file_url),
		enqueue_after_commit=True,
	)


def delete_remote(key):
	from integration_document.storage import get_backend

	m = frappe.db.get_value(MAP, key, ["name", "status", "new_url", "storage", "remote_id", "original_url", "local_deleted"], as_dict=True)
	if not m or m.status != "Uploaded" or frappe.db.exists("File", {"file_url": m.new_url}):
		return
	try:
		with get_backend(m.storage) as backend:
			backend.delete(m.remote_id)
	except Exception:
		frappe.log_error(title=f"Integration Document: could not delete {m.remote_id}")
	shutil.rmtree(frappe.get_site_path("private", "integration_cache", key), ignore_errors=True)
	if not m.local_deleted and not frappe.db.exists("File", {"file_url": m.original_url}):
		p = local_path_for_url(m.original_url)
		if os.path.isfile(p):
			os.remove(p)
	frappe.db.set_value(MAP, key, {"status": "Deleted", "local_deleted": 1}, update_modified=False)
	frappe.db.commit()


# ---------------------------------------------------------------- jobs
def offload_file(file_name):
	"""Background job for one new attachment."""
	s = get_settings()
	if not (cint(s.enabled) and s.storage and cint(s.auto_upload)):
		return
	url = frappe.db.get_value("File", file_name, "file_url")
	if not is_local(url):
		return
	pending = pending_urls(url=url)
	if not pending:
		return
	from integration_document.storage import get_backend

	if frappe.get_cached_doc("Integration Storage", s.storage).get_problem():
		return
	with get_backend(s.storage, write=True) as backend:
		finalize([upload_url(url, backend, s.storage, pending[0][1])])


def migrate_all(transfer_other=False, run=None, from_date=None, to_date=None, urls=None):
	"""Move the attachments that are still on this server. Returns the number moved.

	Without arguments the files selected in the settings are moved, and only while the
	process is enabled. A date range (or a list of urls) is a one-time request of the
	user and also works while the process is disabled."""
	from integration_document.storage import StorageAuthError, get_backend

	if run is None:
		run = current_run()
	one_time = bool(from_date and to_date)
	if not _lock_migrate(run):
		return 0
	moved = failed = in_a_row = done = 0
	stopped = ""
	try:
		s = get_settings()
		if run != current_run() or not s.storage or not (cint(s.enabled) or one_time):
			return 0
		problem = frappe.get_cached_doc("Integration Storage", s.storage).get_problem()
		if problem:
			publish("done", 0, 0, problem)
			return 0
		repair_references()
		pending = pending_urls(covered=date_filter(from_date, to_date) if one_time else (None if urls else scope_filter(s)))
		if urls:
			wanted = set(urls)
			pending = [p for p in pending if p[0] in wanted]
		total = len(pending)
		publish("start", 0, total, _("Moving {0} file(s) to {1}").format(total, s.storage))
		with get_backend(s.storage, write=True) as backend:
			for start in range(0, total, BATCH):
				maps = []
				try:
					for url, rows in pending[start : start + BATCH]:
						if run != current_run():
							stopped = _("Stopped")
							break
						_keep_lock("migrate")
						m = upload_url(url, backend, s.storage, rows)
						done += 1
						if m:
							maps.append(m)
						else:
							failed += 1
						in_a_row = in_a_row + 1 if m is False else 0
						if in_a_row >= MAX_FAILURES_IN_A_ROW:
							backend.test()  # raises when the storage itself is the problem
							in_a_row = 0
						publish("progress", done, total, url.rsplit("/", 1)[-1])
				except Exception as e:
					# the storage is unreachable or refuses us: do not try every other file as well
					frappe.db.rollback()
					stopped = _("Stopped because of a storage error: {0}").format(str(e)[:300])
					if not isinstance(e, StorageAuthError):
						frappe.log_error(title="Integration Document: moving attachments stopped")
				finalize(maps)  # files that are already uploaded always get their new links
				moved += len(maps)
				if stopped:
					break
			if transfer_other and not stopped:
				moved += transfer_to_storage(s.storage, run)
				if run != current_run():
					stopped = _("Stopped")
		message = _("{0} file(s) moved, {1} failed").format(moved, failed)
		publish("done", total, total, f"{stopped}. {message}" if stopped else message)
	finally:
		_unlock("migrate")
	return moved


def _lock_migrate(run):
	"""Get the lock; a stopped job may need a moment to finish its last file."""
	for _attempt in range(300):
		if _lock("migrate", ttl=LOCK_TTL):
			frappe.cache.set(_run_key() + ":active", run)
			return True
		if cint(frappe.cache.get(_run_key() + ":active")) == run or run != current_run():
			return False  # the same run is already at work, or we were stopped meanwhile
		time.sleep(1)
	return False


def repair_references():
	"""Finish files whose upload completed but whose references were not switched (crash)."""
	names = frappe.get_all(MAP, filters={"status": "Uploaded", "refs_updated": 0}, pluck="name")
	for start in range(0, len(names), BATCH):
		maps = [frappe.get_doc(MAP, n) for n in names[start : start + BATCH]]
		finalize(maps, delete_local=False)


def purge_local_copies():
	s = get_settings()
	if not cint(s.delete_local_copy):
		return
	before = add_to_date(now_datetime(), minutes=-cint(s.local_copy_grace_minutes or 0))
	for name in frappe.get_all(
		MAP, filters={"status": "Uploaded", "local_deleted": 0, "refs_updated": 1, "uploaded_on": ["<", before]}, pluck="name"
	):
		remove_local_copy(name)


def cleanup_cache():
	s = get_settings()
	base = frappe.get_site_path("private", "integration_cache")
	if not os.path.isdir(base):
		return
	limit = time.time() - max(cint(s.cache_hours), 1) * 3600
	for root, dirs, files in os.walk(base, topdown=False):
		for f in files:
			p = os.path.join(root, f)
			try:
				if os.path.getmtime(p) < limit:
					os.remove(p)
			except OSError:
				pass
		if root != base:
			try:
				os.rmdir(root)
			except OSError:
				pass


def transfer_to_storage(storage, run):
	"""Move files kept in other storages to `storage`. URLs do not change."""
	from integration_document.storage import get_backend

	names = frappe.get_all(MAP, filters={"status": "Uploaded", "storage": ["!=", storage]}, pluck="name")
	total, moved = len(names), 0
	st = frappe.get_cached_doc("Integration Storage", storage)
	root = (st.root_folder or "erpnext").strip("/ ") or "erpnext"
	with get_backend(storage, write=True) as target:
		for i, name in enumerate(names, 1):
			if run != current_run():
				break
			_keep_lock("migrate")
			m = frappe.get_doc(MAP, name)
			try:
				path = local_copy(m.new_url)
				key = f"{root}/{frappe.local.site}/files/{'private' if m.is_private else 'public'}/" \
					f"{get_datetime(m.uploaded_on):%Y/%m}/{m.name}/{storage_name_part(m.file_name)}"
				remote_id = target.upload(path, key, mimetypes.guess_type(m.file_name)[0])
				old_storage, old_id = m.storage, m.remote_id
				m.db_set({"storage": storage, "remote_id": remote_id, "remote_key": key}, update_modified=False)
				frappe.db.commit()
				try:
					with get_backend(old_storage) as old:
						old.delete(old_id)
				except Exception:
					pass
				moved += 1
			except Exception:
				frappe.db.rollback()
				frappe.log_error(title=f"Integration Document: transfer of {m.name} failed")
			publish("progress", i, total, _("Transferring {0}").format(m.file_name))
	return moved


def restore_all(delete_remote_copy=False, run=None):
	"""Bring every moved file back to this server and restore the original links."""
	from integration_document.storage import get_backend

	if run is None:
		run = current_run()
	if run != current_run():
		return 0
	if not _lock("migrate", ttl=LOCK_TTL):
		frappe.throw(_("Another move / restore is running"))
	frappe.cache.set(_run_key() + ":active", run)
	restored = 0
	try:
		names = frappe.get_all(MAP, filters={"status": "Uploaded"}, pluck="name", order_by="creation")
		total = len(names)
		publish("start", 0, total, _("Bringing {0} file(s) back").format(total))
		for start in range(0, total, BATCH):
			mapping, done = {}, []
			for i, name in enumerate(names[start : start + BATCH], start=start + 1):
				if run != current_run():
					break
				_keep_lock("migrate")
				m = frappe.get_doc(MAP, name)
				try:
					target_url = m.original_url
					path = local_path_for_url(target_url)
					if m.local_deleted or not os.path.isfile(path):
						if os.path.exists(path):
							# the name was taken by a newer upload: use a unique name
							base, ext = os.path.splitext(os.path.basename(path))
							target_url = f"{target_url.rsplit('/', 1)[0]}/{base}-{m.name}{ext}"
							path = local_path_for_url(target_url)
						src = local_copy(m.new_url)
						os.makedirs(os.path.dirname(path), exist_ok=True)
						shutil.copyfile(src, path)
					mapping[m.new_url] = target_url
					done.append((m, target_url))
				except Exception:
					frappe.log_error(title=f"Integration Document: restore of {m.name} failed")
				publish("progress", i, total, m.file_name)
			switch_references(mapping)
			for m, target_url in done:
				if delete_remote_copy:
					try:
						with get_backend(m.storage) as backend:
							backend.delete(m.remote_id)
					except Exception:
						pass
				shutil.rmtree(frappe.get_site_path("private", "integration_cache", m.name), ignore_errors=True)
				m.db_set({"status": "Restored", "original_url": target_url, "local_deleted": 0}, update_modified=False)
				restored += 1
			frappe.db.commit()
			if run != current_run():
				break
		publish("done", total, total, _("{0} file(s) are back on this server").format(restored))
	finally:
		_unlock("migrate")
	return restored


def get_status():
	cache_dir = frappe.get_site_path("private", "integration_cache")
	cache_size = 0
	if os.path.isdir(cache_dir):
		for root, _dirs, files in os.walk(cache_dir):
			for f in files:
				try:
					cache_size += os.path.getsize(os.path.join(root, f))
				except OSError:
					pass
	stats = frappe.db.sql(
		f"select status, count(*), coalesce(sum(file_size), 0) from `tab{MAP}` group by status", as_list=True
	)
	by = {r[0]: (r[1], r[2]) for r in stats}
	s = get_settings()
	return {
		"enabled": cint(s.enabled),
		"problem": frappe.get_cached_doc("Integration Storage", s.storage).get_problem() if s.storage else "",
		"pending": len(pending_urls()),
		"moved": by.get("Uploaded", (0, 0))[0],
		"moved_size": by.get("Uploaded", (0, 0))[1],
		"failed": by.get("Failed", (0, 0))[0],
		"local_waiting": frappe.db.count(MAP, {"status": "Uploaded", "local_deleted": 0}),
		"cache_size": cache_size,
		"running": is_locked("migrate"),
		"backup_running": is_locked("backup"),
	}
