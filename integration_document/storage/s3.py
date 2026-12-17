from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint

from integration_document.storage.base import StorageBackend


class S3Backend(StorageBackend):
	def __init__(self, doc):
		super().__init__(doc)
		import boto3
		from botocore.config import Config

		self.bucket = (doc.bucket_name or "").strip()
		if not self.bucket:
			frappe.throw(_("Bucket Name is required"))
		region = (doc.region or "").strip() or None
		endpoint = (doc.endpoint_url or "").strip() or None
		if not endpoint and region:
			# regional endpoint: signed links of newer AWS regions fail on the global one
			endpoint = f"https://s3.{region}.amazonaws.com"
		self.client = boto3.client(
			"s3",
			endpoint_url=endpoint,
			region_name=region,
			aws_access_key_id=(doc.access_key_id or "").strip(),
			aws_secret_access_key=self.secret("secret_access_key"),
			config=Config(signature_version="s3v4", s3={"addressing_style": doc.addressing_style or "auto"},
				retries={"max_attempts": 5, "mode": "standard"}),
		)

	def test(self):
		self.client.head_bucket(Bucket=self.bucket)
		key = self.clean_key(f"{self.doc.root_folder or 'erpnext'}/.integration-test")
		self.client.put_object(Bucket=self.bucket, Key=key, Body=b"ok")
		self.client.delete_object(Bucket=self.bucket, Key=key)
		return _("Connected to bucket {0} (read / write OK)").format(self.bucket)

	def upload(self, local_path, key, content_type=None):
		key = self.clean_key(key)
		extra = {"ContentType": content_type} if content_type else {}
		self.client.upload_file(local_path, self.bucket, key, ExtraArgs=extra)
		return key

	def download(self, remote_id, dest_path):
		self.client.download_file(self.bucket, remote_id, dest_path)

	def delete(self, remote_id):
		self.client.delete_object(Bucket=self.bucket, Key=remote_id)

	def signed_url(self, remote_id, filename=None, content_type=None, inline=True):
		if not cint(self.doc.use_signed_redirect):
			return None
		params = {"Bucket": self.bucket, "Key": remote_id}
		if filename:
			disp = "inline" if inline else "attachment"
			params["ResponseContentDisposition"] = f"{disp}; filename*=UTF-8''{quote(filename)}"
		if content_type:
			params["ResponseContentType"] = content_type
		return self.client.generate_presigned_url(
			"get_object", Params=params, ExpiresIn=cint(self.doc.signed_url_expiry) or 300
		)
