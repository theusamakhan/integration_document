frappe.listview_settings["Integration File"] = {
	get_indicator(doc) {
		const c = { Uploaded: "green", Failed: "red", Restored: "blue", Deleted: "gray" }[doc.status];
		return [__(doc.status), c, "status,=," + doc.status];
	},
};
