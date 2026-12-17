// Copyright (c) 2026, DeliveryDevs and contributors
const IDOC = "integration_document.api.";

frappe.ui.form.on("Integration Document Settings", {
	onload(frm) {
		frappe.realtime.off("integration_document_progress");
		frappe.realtime.on("integration_document_progress", (d) => {
			if (d.stage === "progress" && d.total) {
				frm.dashboard.show_progress(__("Moving attachments"), (d.done / d.total) * 100, `${d.done} / ${d.total} — ${d.message || ""}`);
			} else if (d.stage === "backup") {
				frm.dashboard.set_headline(`<span class="indicator blue">${frappe.utils.escape_html(d.message)}</span>`);
			} else if (d.stage === "done" || d.stage === "backup_done") {
				frm.dashboard.hide_progress(__("Moving attachments"));
				frappe.show_alert({ message: d.message, indicator: "green" });
				frm.reload_doc();
			}
		});
	},
	refresh(frm) {
		frm.events.render_status(frm);
		const grp = __("Actions");
		frm.add_custom_button(__("Move All Attachments Now"), () =>
			frappe.call(IDOC + "start_migration").then(() => {
				frappe.show_alert({ message: __("Started. Progress is shown above."), indicator: "green" });
				setTimeout(() => frm.events.render_status(frm), 1500);
			}), grp);
		frm.add_custom_button(__("Backup Now"), () =>
			frappe.call(IDOC + "backup_now").then(() => frappe.show_alert({ message: __("Backup started"), indicator: "green" })), grp);
		frm.add_custom_button(__("Retry Failed Files"), () =>
			frappe.call(IDOC + "retry_failed").then(() => frappe.show_alert({ message: __("Retrying"), indicator: "green" })), grp);
		frm.add_custom_button(__("Transfer Files From Other Storages"), () =>
			frappe.confirm(__("Copy every file kept in another storage to {0}? Links do not change.", [frm.doc.storage]), () =>
				frappe.call(IDOC + "start_migration", { transfer_other: 1 })), grp);
		frm.add_custom_button(__("Bring All Attachments Back To This Server"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Bring all attachments back"),
				fields: [
					{ fieldtype: "HTML", options: `<p>${__("Every moved file is downloaded back to this server and its original link is restored. Moving new files is switched off.")}</p>` },
					{ fieldname: "delete_remote_copy", fieldtype: "Check", label: __("Also delete the files from the storage") },
				],
				primary_action_label: __("Bring Back"),
				primary_action(v) {
					d.hide();
					frappe.call(IDOC + "start_restore", v).then(() => frm.reload_doc());
				},
			});
			d.show();
		}, grp);
		frm.add_custom_button(__("Moved Files"), () => frappe.set_route("List", "Integration File"), __("View"));
		frm.add_custom_button(__("Backup Log"), () => frappe.set_route("List", "Integration Backup Log"), __("View"));
		frm.add_custom_button(__("Storages"), () => frappe.set_route("List", "Integration Storage"), __("View"));
	},
	render_status(frm) {
		frappe.call(IDOC + "get_status").then((r) => {
			const s = r.message || {};
			const size = (b) => (b >= 1073741824 ? (b / 1073741824).toFixed(2) + " GB" : (b / 1048576).toFixed(1) + " MB");
			const box = (label, value, color) => `
				<div style="flex:1;min-width:150px;padding:12px 14px;border:1px solid var(--border-color);border-radius:8px">
					<div class="text-muted small">${label}</div>
					<div style="font-size:20px;font-weight:600;color:${color || "inherit"}">${value}</div>
				</div>`;
			frm.get_field("status_html").$wrapper.html(`
				<div style="display:flex;gap:10px;flex-wrap:wrap;margin:6px 0 4px">
					${box(__("Moved to storage"), `${s.moved || 0} <span class="text-muted small">(${size(s.moved_size || 0)})</span>`, "var(--green-600)")}
					${box(__("Still on this server"), s.pending || 0, s.pending ? "var(--orange-600)" : "")}
					${box(__("Failed"), s.failed || 0, s.failed ? "var(--red-600)" : "")}
					${box(__("Local copies kept (grace period)"), s.local_waiting || 0)}
					${box(__("Download cache"), size(s.cache_size || 0))}
				</div>
				${s.running ? `<div class="text-muted small">${__("Moving files right now...")}</div>` : ""}
				${s.backup_running ? `<div class="text-muted small">${__("Backup running...")}</div>` : ""}`);
		});
	},
});
