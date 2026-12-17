import json

import frappe

CARD = "Attachment Storage"
LINKS = [
	("Integration Document Settings", "Attachment Storage Settings"),
	("Integration Storage", "Storage Locations"),
	("Integration File", "Moved Files"),
	("Integration Backup Log", "Backup Log"),
]
DEFAULT_EXCLUDED = ["Letter Head", "Print Format"]


def after_install():
	setup_settings()
	add_to_integrations_workspace()


def after_migrate():
	add_to_integrations_workspace()


def before_uninstall():
	"""Refuse to uninstall while attachments live only in external storage:
	their links (/ifile/...) would stop working once the app is gone."""
	moved = frappe.db.count("Integration File", {"status": "Uploaded"})
	if moved:
		frappe.throw(
			f"{moved} attachment(s) are still in external storage. Open Attachment Storage Settings, "
			"run Actions > Bring All Back and wait for it to finish, then uninstall the app.",
			title="Bring Attachments Back First",
		)


def setup_settings():
	s = frappe.get_single("Integration Document Settings")
	if not s.excluded_doctypes:
		for dt in DEFAULT_EXCLUDED:
			if frappe.db.exists("DocType", dt):
				s.append("excluded_doctypes", {"document_type": dt})
		s.flags.ignore_mandatory = True
		s.save(ignore_permissions=True)


def add_to_integrations_workspace():
	"""Show our links on the standard Integrations workspace (next to S3 Backup Settings / Google Drive)."""
	if not frappe.db.exists("Workspace", "Integrations"):
		return
	try:
		ws = frappe.get_doc("Workspace", "Integrations")
		existing = {(l.type, l.label) for l in ws.links}
		changed = False
		if ("Card Break", CARD) not in existing:
			ws.append("links", {"type": "Card Break", "label": CARD, "link_count": len(LINKS)})
			changed = True
		for dt, label in LINKS:
			row = next((l for l in ws.links if l.type == "Link" and l.link_to == dt), None)
			if not row:
				ws.append("links", {"type": "Link", "label": label, "link_type": "DocType", "link_to": dt, "onboard": 0})
				changed = True
			elif row.label != label:
				row.label = label
				changed = True
		content = json.loads(ws.content or "[]")
		if not any(b.get("type") == "card" and (b.get("data") or {}).get("card_name") == CARD for b in content):
			content.append({"id": "idoc_card", "type": "card", "data": {"card_name": CARD, "col": 4}})
			ws.content = json.dumps(content)
			changed = True
		if changed:
			# keep our card's links together right after the card break
			card_idx = next(i for i, l in enumerate(ws.links) if l.type == "Card Break" and l.label == CARD)
			ours = [l for l in ws.links if l.type == "Link" and l.link_to in dict(LINKS)]
			others = [l for l in ws.links if l not in ours]
			pos = others.index(ws.links[card_idx]) + 1
			ws.links = others[:pos] + ours + others[pos:]
			for i, l in enumerate(ws.links, 1):
				l.idx = i
			ws.flags.ignore_links = True
			# never export the standard workspace to frappe's files in developer mode
			prev = frappe.flags.in_migrate
			frappe.flags.in_migrate = True
			try:
				ws.save(ignore_permissions=True)
			finally:
				frappe.flags.in_migrate = prev
	except Exception:
		frappe.log_error(title="Integration Document: could not update the Integrations workspace")
