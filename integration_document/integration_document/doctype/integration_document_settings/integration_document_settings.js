// Copyright (c) 2026, DeliveryDevs and contributors
const IDOC = "integration_document.api.";

frappe.ui.form.on("Integration Document Settings", {
	onload(frm) {
		frappe.realtime.off("integration_document_progress");
		frappe.realtime.on("integration_document_progress", (d) => {
			if (["start", "progress"].includes(d.stage) && !frm.idoc_running) {
				frm.idoc_running = true;
				frm.events.add_stop_button(frm);
			}
			if (d.stage === "progress" && d.total) {
				frm.dashboard.show_progress(__("Moving attachments"), (d.done / d.total) * 100, `${d.done} / ${d.total} — ${d.message || ""}`);
			} else if (d.stage === "backup") {
				frm.dashboard.set_headline(`<span class="indicator blue">${frappe.utils.escape_html(d.message)}</span>`);
			} else if (d.stage === "done" || d.stage === "backup_done") {
				frm.dashboard.hide_progress(__("Moving attachments"));
				frappe.show_alert({ message: frappe.utils.escape_html(d.message), indicator: "green" }, 10);
				// do not throw away what the user is typing
				if (frm.is_dirty()) frm.events.render_status(frm);
				else frm.reload_doc();
			}
		});
	},
	refresh(frm) {
		frm.idoc_running = false;
		frm.events.render_status(frm);
		if (cint(frm.doc.enabled)) {
			frm.add_custom_button(__("Disable"), () => frm.events.disable_process(frm)).addClass("btn-danger");
		} else {
			frm.add_custom_button(__("Enable"), () => frm.events.enable_process(frm)).addClass("btn-success");
		}
		const grp = __("Actions");
		frm.add_custom_button(__("Move Attachments By Date"), () => frm.events.move_by_date(frm), grp);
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
	needs_save(frm) {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Please save first."));
			return true;
		}
		if (!frm.doc.storage) {
			frappe.msgprint(__("Select a Storage and save first."));
			return true;
		}
		return false;
	},
	enable_process(frm) {
		if (frm.events.needs_save(frm)) return;
		const is_range = 'eval:doc.move_scope=="Date Range"';
		const d = new frappe.ui.Dialog({
			title: __("Move attachments to {0}", [frm.doc.storage]),
			fields: [
				{ fieldname: "move_scope", fieldtype: "Select", label: __("Existing Attachments To Move"), reqd: 1,
					options: ["All Attachments", "Date Range", "New Attachments Only"], default: frm.doc.move_scope || "All Attachments",
					description: __("Attachments uploaded from now on are always included.") },
				{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), default: frm.doc.from_date, depends_on: is_range, mandatory_depends_on: is_range },
				{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), default: frm.doc.to_date, depends_on: is_range, mandatory_depends_on: is_range },
			],
			primary_action_label: __("Enable"),
			primary_action(v) {
				frappe.call({ method: IDOC + "enable", args: v, freeze: true, freeze_message: __("Checking the storage...") }).then(() => {
					d.hide();
					frm.reload_doc();
				});
			},
		});
		d.show();
	},
	disable_process(frm) {
		frappe.confirm(__("Stop moving attachments? Files that were already moved stay in the storage and keep working."), () =>
			frappe.call(IDOC + "disable").then(() => {
				frappe.show_alert({ message: __("Disabled. Nothing more is moved."), indicator: "orange" });
				frm.reload_doc();
			}));
	},
	add_stop_button(frm) {
		const label = __("Stop Now");
		frm.remove_custom_button(label);
		frm.add_custom_button(label, () =>
			frappe.call(IDOC + "stop").then(() => {
				frappe.show_alert({ message: __("Stopping after the current file"), indicator: "orange" });
				setTimeout(() => frm.events.render_status(frm), 2000);
			})).addClass("btn-warning");
	},
	move_by_date(frm) {
		if (frm.events.needs_save(frm)) return;
		const count = () => {
			const { from_date, to_date } = d.get_values(true) || {};
			const $info = d.get_field("info").$wrapper.empty();
			if (!from_date || !to_date || from_date > to_date) return;
			frappe.call(IDOC + "count_date_range", { from_date, to_date }).then((r) =>
				$info.html(`<p class="text-muted">${__("{0} attachment(s) uploaded in this period are still on this server.", [r.message || 0])}</p>`));
		};
		const d = new frappe.ui.Dialog({
			title: __("Move attachments by date"),
			fields: [
				{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), reqd: 1, onchange: count },
				{ fieldname: "cb", fieldtype: "Column Break" },
				{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), reqd: 1, onchange: count },
				{ fieldname: "sb", fieldtype: "Section Break" },
				{ fieldname: "info", fieldtype: "HTML" },
			],
			primary_action_label: __("Move"),
			primary_action(v) {
				frappe.call(IDOC + "move_date_range", { from_date: v.from_date, to_date: v.to_date }).then(() => {
					d.hide();
					frappe.show_alert({ message: __("Started. Progress is shown above."), indicator: "green" });
					setTimeout(() => frm.events.render_status(frm), 1500);
				});
			},
		});
		d.show();
	},
	render_status(frm) {
		frappe.call(IDOC + "get_status").then((r) => {
			const s = r.message || {};
			frm.idoc_running = !!s.running;
			if (s.running) frm.events.add_stop_button(frm);
			else frm.remove_custom_button(__("Stop Now"));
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
				${s.problem ? `<div class="small" style="color:var(--red-600)">${frappe.utils.escape_html(s.problem)}</div>` : ""}
				${s.running ? `<div class="text-muted small">${__("Moving files right now...")}</div>` : ""}
				${s.backup_running ? `<div class="text-muted small">${__("Backup running...")}</div>` : ""}`);
		});
	},
});
