// Copyright (c) 2026, DeliveryDevs and contributors
frappe.ui.form.on("Integration Storage", {
	refresh(frm) {
		const redirect = `${frappe.urllib.get_base_url()}/api/method/integration_document.api.google_callback`;
		frm.set_df_property(
			"gdrive_help",
			"options",
			`<div class="small" style="margin:4px 0 10px;line-height:1.7">
				<b>${__("One-time setup in Google Cloud Console")}</b> (console.cloud.google.com)
				<ol style="padding-left:18px;margin:4px 0">
					<li>${__("Create a project (or pick one) → <b>APIs & Services → Library</b> → enable <b>Google Drive API</b>.")}</li>
					<li>${__("<b>OAuth consent screen</b>: User type <b>External</b>, fill app name + your e-mail, add your Gmail as a <b>Test user</b>. Later click <b>Publish app</b> so the access does not expire after 7 days.")}</li>
					<li>${__("<b>Credentials → Create credentials → OAuth client ID</b> → type <b>Web application</b> → Authorized redirect URI:")}<br>
						<code style="user-select:all">${redirect}</code></li>
					<li>${__("Copy the <b>Client ID</b> and <b>Client Secret</b> into this form and <b>Save</b>.")}</li>
					<li>${__("Click <b>Authorize Google Drive Access</b>, log in with the Google account that owns the folder and allow access.")}</li>
					<li>${__("Click <b>Test Connection</b>.")}</li>
				</ol>
			</div>`
		);
		if (!frm.is_new()) {
			frm.add_custom_button(__("Test Connection"), () => {
				frappe.call({
					method: "integration_document.api.test_connection",
					args: { storage: frm.doc.name },
					freeze: true,
					freeze_message: __("Connecting..."),
				}).then((r) => {
					const res = r.message || {};
					frappe.msgprint({
						title: res.ok ? __("Connection OK") : __("Connection failed"),
						indicator: res.ok ? "green" : "red",
						message: frappe.utils.escape_html(res.message || ""),
					});
					frm.reload_doc();
				});
			}).addClass("btn-primary");
		}
	},
	authorize_google_drive(frm) {
		if (frm.is_dirty() || frm.is_new()) {
			frappe.msgprint(__("Please save first."));
			return;
		}
		frappe.call("integration_document.api.google_auth_url", { storage: frm.doc.name }).then((r) => {
			if (r.message) window.location.href = r.message;
		});
	},
});
