"""File controller that understands attachments moved to an external storage.

Moved files have file_url = /ifile/<id>/<name>. Frappe treats them like remote
files (so validation passes), while get_content() / get_full_path() read a local
copy, so every feature that reads attachments (previews, PDF, OCR, Data Import,
Document Management, ...) keeps working.
"""

from frappe.core.doctype.file.file import File

from integration_document import offload


class IntegrationFileController(File):
	def _offloaded(self):
		return offload.is_offloaded(self.file_url)

	@property
	def is_remote_file(self):
		if self._offloaded():
			return True
		return super().is_remote_file

	def get_full_path(self):
		if self._offloaded():
			return offload.local_copy(self.file_url)
		return super().get_full_path()

	def exists_on_disk(self):
		if self._offloaded():
			return offload.map_exists(self.file_url)
		return super().exists_on_disk()

	def validate_file_on_disk(self):
		if self._offloaded():
			return True
		return super().validate_file_on_disk()

	def _delete_file_on_disk(self):
		if self._offloaded():
			offload.on_file_deleted(self)
			if self.thumbnail_url:
				self.delete_file_from_filesystem(only_thumbnail=True)
			return
		return super()._delete_file_on_disk()
