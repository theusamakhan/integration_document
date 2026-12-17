"""Serves moved attachments at /ifile/<id>/<file name>.

Public files are served to everyone, private files only to users that may read
one of the File records using them (same rule as /private/files/...).
Old links /files/<name> of moved public files are redirected to the new URL.
"""

import mimetypes
import os
from urllib.parse import quote

import frappe
from frappe.website.page_renderers.base_renderer import BaseRenderer
from werkzeug.utils import redirect
from werkzeug.wrappers import Response
from werkzeug.wsgi import wrap_file

from integration_document import offload

INLINE_TYPES = {
	"application/pdf", "text/plain", "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
	"video/mp4", "video/webm", "audio/mpeg", "audio/wav", "audio/ogg",
}


class IntegrationFileRenderer(BaseRenderer):
	def can_render(self):
		if self.path.startswith("ifile/"):
			return True
		if self.path.startswith("files/"):
			return bool(self._moved_public())
		return False

	def _moved_public(self):
		return frappe.db.get_value(
			offload.MAP, {"original_url": "/" + self.path, "status": "Uploaded", "local_deleted": 1}, "new_url"
		)

	def render(self):
		if self.path.startswith("files/"):
			return redirect(quote(self._moved_public(), safe="/"), 301)

		parts = self.path.split("/")
		key = parts[1] if len(parts) > 1 else ""
		m = frappe.db.get_value(
			offload.MAP, key, ["name", "status", "new_url", "file_name", "storage"], as_dict=True
		)
		if not m or m.status != "Uploaded":
			raise frappe.PageDoesNotExistError
		files = frappe.get_all("File", filters={"file_url": m.new_url}, fields=["name", "is_private"])
		if not files:
			raise frappe.PageDoesNotExistError
		private = all(f.is_private for f in files)
		if private and not any(frappe.get_doc("File", f.name).is_downloadable() for f in files):
			if frappe.session.user == "Guest":
				return redirect("/login?redirect-to=" + quote("/" + self.path), 302)
			raise frappe.PermissionError

		content_type = mimetypes.guess_type(m.file_name or "")[0] or "application/octet-stream"
		inline = not frappe.form_dict.get("download") and (
			content_type in INLINE_TYPES or (content_type == "image/svg+xml" and not private)
		)

		storage = frappe.get_cached_doc("Integration Storage", m.storage)
		if storage.storage_type == "Amazon S3 / S3 Compatible" and storage.use_signed_redirect:
			from integration_document.storage import get_backend

			url = get_backend(storage).signed_url(
				frappe.db.get_value(offload.MAP, key, "remote_id"), m.file_name, content_type, inline
			)
			if url:
				response = redirect(url, 302)
				response.headers["Cache-Control"] = "no-store"
				return response

		path = offload.local_copy(m.new_url)
		response = Response(
			wrap_file(frappe.local.request.environ, open(path, "rb")),
			mimetype=content_type,
			direct_passthrough=True,
		)
		response.headers["Content-Length"] = str(os.path.getsize(path))
		response.headers["Content-Disposition"] = (
			f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(m.file_name or 'file')}"
		)
		response.headers["X-Content-Type-Options"] = "nosniff"
		response.headers["Cache-Control"] = "private, max-age=3600" if private else "public, max-age=86400"
		return response
