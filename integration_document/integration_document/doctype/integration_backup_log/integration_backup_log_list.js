frappe.listview_settings["Integration Backup Log"] = {
	get_indicator(doc) {
		const c = { Success: "green", Failed: "red", Running: "orange", Expired: "gray" }[doc.status];
		return [__(doc.status), c, "status,=," + doc.status];
	},
};
