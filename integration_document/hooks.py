app_name = "integration_document"
app_title = "Integration Document"
app_publisher = "DeliveryDevs"
app_description = "Move all attachments to S3 / Google Drive / server folder / SFTP and back up the site there"
app_email = "erp@deliverydevs.com"
app_license = "mit"
required_apps = ["frappe"]

after_install = "integration_document.install.after_install"
after_migrate = "integration_document.install.after_migrate"
before_uninstall = "integration_document.install.before_uninstall"

# Attachments that were moved keep working everywhere: the File controller
# reads them from the storage, and /ifile/<id>/<name> serves them to browsers.
override_doctype_class = {
	"File": "integration_document.overrides.file.IntegrationFileController",
}

page_renderer = ["integration_document.renderer.IntegrationFileRenderer"]

doc_events = {
	"File": {
		"after_insert": "integration_document.events.file_after_insert",
	},
}

scheduler_events = {
	"hourly_long": [
		"integration_document.tasks.hourly",
	],
	"cron": {
		"*/15 * * * *": [
			"integration_document.tasks.check_scheduled_backup",
		],
	},
}
