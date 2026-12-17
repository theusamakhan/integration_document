# Integration Document

A Frappe / ERPNext app (v15 and v16) that moves **every attachment** of the site to an
external storage and backs the site up there.

* Storages: **Amazon S3 / S3-compatible** (MinIO, Wasabi, DigitalOcean Spaces, Cloudflare R2, Backblaze),
  **Google Drive** (service account or Google account), **Server Folder** (local disk or a mounted NAS / NFS / SMB share)
  and **SFTP Server**.
* Covers attachments of every module and app: ERPNext, HR, Document Management (edms), File Manager uploads,
  e-mail attachments, images in rich text, Attach / Attach Image fields, ...
* After a file is uploaded, every reference is switched to its new URL `/ifile/<id>/<file name>`
  (File records, all Attach / Attach Image fields, links inside the rich text of the attached document),
  then the local copy is removed (new uploads after a grace period).
* Moved files keep working everywhere: the File controller reads them from the storage
  (previews, PDF, OCR, Data Import, Document Management), browsers are served through `/ifile/...`
  with the same permission rules as private files (S3 can hand out short-lived signed links).
* Backup: first moves every pending attachment (so the dump already has the new paths), then takes the
  Frappe backup and uploads it to `<root>/<site>/backups/<timestamp>/`, keeping the last N backups.
* Reversible: *Bring All Attachments Back To This Server* restores every file and its original link.

## Setup

1. **Integration Storage** → New: choose the type, fill in the bucket / folder / credentials → *Test Connection*.
2. **Integration Document Settings** (also linked on the *Integrations* workspace): tick
   *Move Attachments to External Storage*, select the storage, save. All existing attachments are moved
   in the background; new uploads follow automatically.
3. Optional: *Enable Scheduled Backup*, frequency and number of backups to keep, or *Backup Now*.

### Google Drive
* Service account: create a key (JSON) and paste it; share the target folder with the service account e-mail.
  Use a folder inside a **Shared Drive** (service accounts have no storage quota of their own).
* Google account (OAuth): create an OAuth client (Web application), add the redirect URI shown on the form,
  enter Client ID / Secret, save, click *Authorize Google Drive Access*.

## Install

```bash
bench get-app integration_document <path-or-git-url>
bench --site <site> install-app integration_document
```
