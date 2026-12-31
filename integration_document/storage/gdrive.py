"""Google Drive (REST v3) with a service account or an OAuth refresh token."""

import json
import os
import time

import frappe
import requests
from frappe import _

from integration_document.storage import StorageAuthError
from integration_document.storage.base import StorageBackend

SCOPE = "https://www.googleapis.com/auth/drive"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER_MIME = "application/vnd.google-apps.folder"
COMMON = {"supportsAllDrives": "true"}


def redirect_uri():
	return frappe.utils.get_url("/api/method/integration_document.api.google_callback")


class GoogleDriveBackend(StorageBackend):
	def __init__(self, doc):
		super().__init__(doc)
		self._token, self._expiry = None, 0
		from integration_document.integration_document.doctype.integration_storage.integration_storage import drive_folder_id

		self.root_id = drive_folder_id(doc.gdrive_folder_id) or "root"
		self.session = requests.Session()

	# ------------------------------------------------------------ auth
	def token(self):
		if self._token and time.time() < self._expiry - 60:
			return self._token
		if self.doc.gdrive_auth == "Service Account":
			from google.auth.transport.requests import Request
			from google.oauth2 import service_account

			if not (self.doc.service_account_json or "").strip():
				frappe.throw(_("Paste the Service Account Key (the contents of the downloaded .json key file), "
					"or switch Authentication to 'OAuth (Google Account)' to use your own Google Drive."))
			try:
				info = json.loads(self.doc.service_account_json)
			except ValueError:
				frappe.throw(_("Service Account Key is not valid JSON"))
			creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
			creds.refresh(Request())
			self._token = creds.token
			self._expiry = creds.expiry.timestamp() if creds.expiry else time.time() + 3000
		else:
			refresh = self.secret("refresh_token")
			if not refresh:
				frappe.throw(_("Google Drive is not authorized yet. Click 'Authorize Google Drive Access'."))
			r = requests.post(TOKEN_URL, data={
				"client_id": (self.doc.client_id or "").strip(), "client_secret": self.secret("client_secret"),
				"refresh_token": refresh, "grant_type": "refresh_token"}, timeout=30)
			self._raise(r)
			data = r.json()
			self._token, self._expiry = data["access_token"], time.time() + int(data.get("expires_in", 3600))
		return self._token

	def _headers(self, extra=None):
		h = {"Authorization": f"Bearer {self.token()}"}
		h.update(extra or {})
		return h

	@staticmethod
	def _raise(r):
		if r.status_code < 400:
			return
		reason, msg = "", ""
		try:
			data = r.json()
			err = data.get("error", {})
			if isinstance(err, dict):
				msg = err.get("message", "")
				reason = ((err.get("errors") or [{}])[0]).get("reason", "")
			else:
				reason, msg = err, data.get("error_description") or err
		except Exception:
			msg = r.text[:300]
		hints = {
			"storageQuotaExceeded": "Service accounts have no storage of their own: use a folder inside a Shared Drive, "
				"or switch Authentication to 'OAuth (Google Account)' to store files in your own Drive.",
			"notFound": "The folder was not found or is not shared with this account. Check the folder link and its sharing.",
			"invalid_grant": "The Google authorization has expired or was revoked. Click 'Authorize Google Drive Access' again.",
			"insufficientFilePermissions": "This account may only view the folder. Give it 'Editor' access.",
		}
		hint = hints.get(reason) or (hints["notFound"] if r.status_code == 404 else "")
		text = f"Google Drive error {r.status_code}: {msg}" + (f" — {hint}" if hint else "")
		if r.status_code == 401 or reason in ("invalid_grant", "invalid_client", "deleted_client", "unauthorized_client"):
			raise StorageAuthError(text)
		raise Exception(text)

	def _req(self, method, url, headers=None, timeout=120, retries=5, **kw):
		for attempt in range(retries):
			r = self.session.request(method, url, headers=self._headers(headers), timeout=timeout, **kw)
			if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
				time.sleep(2**attempt)
				continue
			return r
		return r

	# ------------------------------------------------------------ folders
	def _folder_id(self, folder):
		"""Find or create a folder path below the root folder, cached in redis."""
		parent = self.root_id
		path = ""
		for part in [p for p in folder.split("/") if p]:
			path = f"{path}/{part}"
			ck = f"integration_document:gdrive:{self.name}:{self.root_id}:{path}"
			cached = frappe.cache.get_value(ck)
			if cached:
				parent = cached
				continue
			q = (f"name = '{part.replace(chr(39), chr(92) + chr(39))}' and '{parent}' in parents "
				f"and mimeType = '{FOLDER_MIME}' and trashed = false")
			r = self._req("GET", f"{API}/files", params={**COMMON, "q": q, "fields": "files(id)",
				"includeItemsFromAllDrives": "true", "pageSize": 1})
			self._raise(r)
			files = r.json().get("files") or []
			if files:
				fid = files[0]["id"]
			else:
				r = self._req("POST", f"{API}/files", params={**COMMON, "fields": "id"},
					json={"name": part, "mimeType": FOLDER_MIME, "parents": [parent]})
				self._raise(r)
				fid = r.json()["id"]
			frappe.cache.set_value(ck, fid, expires_in_sec=7 * 24 * 3600)
			parent = fid
		return parent

	# ------------------------------------------------------------ interface
	def test(self):
		r = self._req("GET", f"{API}/files/{self.root_id}", params={**COMMON, "fields": "id,name,mimeType"})
		self._raise(r)
		name = r.json().get("name")
		tmp = frappe.get_site_path("private", "integration_test.txt")
		with open(tmp, "w") as f:
			f.write("ok")
		try:
			fid = self.upload(tmp, f"{self.doc.root_folder or 'erpnext'}/.integration-test.txt", "text/plain")
			self.delete(fid)
		finally:
			os.remove(tmp)
		return _("Connected to Google Drive folder '{0}' (read / write OK)").format(name)

	def upload(self, local_path, key, content_type=None):
		key = self.clean_key(key)
		folder, name = key.rsplit("/", 1) if "/" in key else ("", key)
		parent = self._folder_id(folder)
		ct = content_type or "application/octet-stream"
		size = os.path.getsize(local_path)
		r = self._req("POST", UPLOAD, params={**COMMON, "uploadType": "resumable"},
			headers={"X-Upload-Content-Type": ct, "X-Upload-Content-Length": str(size)},
			json={"name": name, "parents": [parent]})
		self._raise(r)
		location = r.headers["Location"]
		with open(local_path, "rb") as f:
			r = self._req("PUT", location, data=f, headers={"Content-Type": ct, "Content-Length": str(size)}, timeout=3600, retries=1)
		self._raise(r)
		return r.json()["id"]

	def download(self, remote_id, dest_path):
		r = self._req("GET", f"{API}/files/{remote_id}", params={**COMMON, "alt": "media"}, stream=True, timeout=3600)
		self._raise(r)
		with open(dest_path, "wb") as f:
			for chunk in r.iter_content(1024 * 1024):
				f.write(chunk)

	def delete(self, remote_id):
		r = self._req("DELETE", f"{API}/files/{remote_id}", params=COMMON)
		if r.status_code not in (200, 204, 404):
			self._raise(r)

	def close(self):
		self.session.close()
