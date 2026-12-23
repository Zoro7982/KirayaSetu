"""Bilingual (English & Hindi) dictionary for non-technical users."""

from typing import Dict

TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "app_name": {"en": "KirayaSetu", "hi": "किरायासेतु"},
    "app_tagline": {
        "en": "Simple Tenant & Rent Register",
        "hi": "आसान किरायेदार और किराया रजिस्टर",
    },
    "lang_en": {"en": "English", "hi": "English"},
    "lang_hi": {"en": "हिन्दी", "hi": "हिन्दी"},
    "switch_lang": {"en": "हिन्दी में देखें", "hi": "Switch to English"},
    "logout": {"en": "Logout", "hi": "लॉग आउट"},
    "back": {"en": "Back", "hi": "वापस"},
    "save": {"en": "Save", "hi": "सेव करें"},
    "submit": {"en": "Submit", "hi": "जमा करें"},
    "cancel": {"en": "Cancel", "hi": "रद्द करें"},
    "edit": {"en": "Edit", "hi": "बदलें"},
    "delete": {"en": "Delete", "hi": "हटाएँ"},
    "approve": {"en": "Approve", "hi": "मंज़ूर करें"},
    "reject": {"en": "Reject", "hi": "अस्वीकार करें"},
    "view_doc": {"en": "View File", "hi": "फ़ाइल देखें"},
    "no_doc": {"en": "Not uploaded", "hi": "अपलोड नहीं है"},
    "call_now": {"en": "Call", "hi": "कॉल करें"},
    "search": {"en": "Search", "hi": "खोजें"},
    "filter": {"en": "Filter", "hi": "फ़िल्टर"},
    "all": {"en": "All", "hi": "सभी"},
    "file_rule_hint": {
        "en": "Only JPG or PDF allowed (max 2 MB)",
        "hi": "केवल JPG या PDF फ़ाइल (अधिकतम 2 MB)",
    },
    # Auth / Login / Registration
    "login_title": {"en": "Sign in", "hi": "साइन इन करें"},
    "mobile_number": {"en": "10-Digit Mobile Number (Contact)", "hi": "10 अंकों का मोबाइल नंबर (संपर्क)"},
    "pin_4_digit": {"en": "Password (min 8 characters)", "hi": "पासवर्ड (कम से कम 8 अक्षर)"},
    "login_btn": {"en": "Login", "hi": "लॉग इन करें"},
    "new_tenant_register": {
        "en": "New Tenant? Register Here",
        "hi": "नए किरायेदार हैं? यहाँ रजिस्टर करें",
    },
    "owner_register_small_link": {
        "en": "Owner of property? Register here..",
        "hi": "संपत्ति के मालिक हैं? यहाँ रजिस्टर करें..",
    },
    "owner_register_title": {
        "en": "Property Owner Registration",
        "hi": "संपत्ति मालिक पंजीकरण",
    },
    "owner_register_desc": {
        "en": "Register your property. Your Owner account will be activated after Admin approval.",
        "hi": "अपनी संपत्ति रजिस्टर करें। एडमिन की मंज़ूरी के बाद आपका मालिक खाता शुरू होगा।",
    },
    "create_owner_btn": {"en": "Register as Property Owner", "hi": "मालिक के रूप में रजिस्टर करें"},
    "register_tenant_btn": {"en": "Register as Tenant", "hi": "किरायेदार के रूप में रजिस्टर करें"},
    "property_name": {"en": "Building / Property Name", "hi": "मकान / बिल्डिंग का नाम"},
    "property_address": {"en": "Property Address", "hi": "मकान का पता"},
    "owner_id_label": {"en": "Owner ID", "hi": "मालिक आईडी"},
    "owner_contact_label": {"en": "Owner Contact", "hi": "मालिक का मोबाइल"},
    "owner_name_label": {"en": "Owner Name", "hi": "मालिक का नाम"},
    "subject_to_approval_badge": {
        "en": "Subject to Owner Approval",
        "hi": "मालिक की मंज़ूरी के अधीन",
    },
    "owner_approval_help": {
        "en": "For profile or co-resident approval, contact the Owner using the Owner ID & Phone below.",
        "hi": "प्रोफ़ाइल या नए सदस्य की मंज़ूरी के लिए नीचे दिए गए मालिक आईडी और मोबाइल पर संपर्क करें।",
    },
    # Navigation
    "nav_dashboard": {"en": "Home", "hi": "होम"},
    "nav_tenants": {"en": "Tenants", "hi": "किरायेदार"},
    "nav_approvals": {"en": "Approvals", "hi": "मंज़ूरी"},
    "nav_payments": {"en": "Payments", "hi": "भुगतान"},
    "nav_members": {"en": "People Living", "hi": "साथ रहने वाले"},
    "nav_notifications": {"en": "Alerts", "hi": "सूचनाएँ"},
    "nav_add_tenant": {"en": "+ Add Tenant", "hi": "+ नया किरायेदार"},
    # Owner Dashboard
    "total_tenants": {"en": "Total Tenants", "hi": "कुल किरायेदार"},
    "pending_approvals": {"en": "Pending Approvals", "hi": "मंज़ूरी बाकी"},
    "collected_this_month": {"en": "Collected This Month", "hi": "इस महीने प्राप्त किराया"},
    "expected_this_month": {"en": "Expected Monthly Rent", "hi": "कुल मासिक किराया"},
    "search_placeholder": {
        "en": "Search by name, room, mobile, or TEN-ID...",
        "hi": "नाम, कमरा, मोबाइल या ID से खोजें...",
    },
    "self_filled": {"en": "Self-Registered", "hi": "स्वयं भरा गया"},
    "owner_filled": {"en": "Owner-Filled", "hi": "मालिक द्वारा भरा गया"},
    "entry_mode_label": {"en": "Registration Entry Mode", "hi": "फॉर्म भरने का तरीका"},
    "owner_filled_opt": {
        "en": "Filled by Owner (Assisted entry)",
        "hi": "मालिक द्वारा भरा गया (सहायता से)",
    },
    "self_filled_opt": {
        "en": "Self-filled by Tenant",
        "hi": "किरायेदार द्वारा स्वयं भरा गया",
    },
    # Tenant Fields
    "full_name": {"en": "Full Name", "hi": "पूरा नाम"},
    "room_number": {"en": "Room / Flat Number", "hi": "कमरा / फ़्लैट नंबर"},
    "hometown": {"en": "Hometown / Village", "hi": "मूल निवास / गाँव / शहर"},
    "last_location": {"en": "Last Location Where Lived", "hi": "पिछला पता (जहाँ पहले रहते थे)"},
    "aadhaar_number": {"en": "Aadhaar Card Number (12 digits)", "hi": "आधार कार्ड नंबर (12 अंक)"},
    "aadhaar_upload": {"en": "Upload Aadhaar Card (JPG / PDF, max 2 MB)", "hi": "आधार कार्ड अपलोड करें (JPG / PDF, अधिकतम 2 MB)"},
    "secondary_id_type": {"en": "Other ID Type (Optional)", "hi": "अन्य पहचान पत्र (वैकल्पिक)"},
    "secondary_id_number": {"en": "Other ID Number", "hi": "अन्य पहचान पत्र नंबर"},
    "secondary_id_upload": {"en": "Upload Other ID (JPG / PDF, max 2 MB)", "hi": "अन्य पहचान पत्र अपलोड करें (JPG / PDF, अधिकतम 2 MB)"},
    "emergency_contact_title": {"en": "Emergency Contact Details", "hi": "आपातकालीन संपर्क (Emergency Contact)"},
    "emergency_contact_name": {"en": "Emergency Contact Name", "hi": "आपातकालीन संपर्क का नाम"},
    "emergency_contact_relation": {"en": "Relation (e.g. Brother, Father)", "hi": "रिश्ता (जैसे भाई, पिता)"},
    "emergency_contact_phone": {"en": "Emergency Contact Mobile (10 digits)", "hi": "आपातकालीन मोबाइल नंबर (10 अंक)"},
    # Owner POV vs Tenant POV for co-residents
    "num_people_tenant_pov": {
        "en": "Number of People Living With You *",
        "hi": "आपके साथ रहने वाले लोगों की संख्या *",
    },
    "num_people_owner_pov": {
        "en": "Number of People Living With Tenant *",
        "hi": "किरायेदार के साथ रहने वाले लोगों की संख्या *",
    },
    "people_living_with_you": {"en": "People Living With You", "hi": "आपके साथ रहने वाले लोग"},
    "people_living_with_tenant": {"en": "People Living With Tenant", "hi": "किरायेदार के साथ रहने वाले लोग"},
    "add_person_tenant_pov": {"en": "Add Person Living With You", "hi": "साथ रहने वाला नया सदस्य जोड़ें"},
    "add_person_owner_pov": {"en": "Add Person Living With Tenant", "hi": "किरायेदार के साथ रहने वाला सदस्य जोड़ें"},
    "total_occupants_owner_pov": {"en": "People Living in Tenant Room", "hi": "किरायेदार के कमरे में कुल लोग"},
    "total_occupants_tenant_pov": {"en": "Total People in Your Room", "hi": "कमरे में कुल लोग"},
    "monthly_rent": {"en": "Monthly Rent (₹)", "hi": "मासिक किराया (₹)"},
    "rent_due_day": {"en": "Rent Due Day of Month", "hi": "किराया देने की तारीख (1-28)"},
    "move_in_date": {"en": "Move-in Date", "hi": "रहने की शुरुआत की तारीख"},
    "set_login_pin_optional": {
        "en": "Login Email & Password (Optional)",
        "hi": "लॉग इन ईमेल और पासवर्ड (वैकल्पिक)",
    },
    # Statuses
    "status_approved": {"en": "Approved", "hi": "मंज़ूर"},
    "status_pending": {"en": "Pending Approval", "hi": "मंज़ूरी बाकी"},
    "status_rejected": {"en": "Needs Correction", "hi": "सुधार ज़रूरी"},
    "status_pending_add": {"en": "New Person — Pending Approval", "hi": "नया सदस्य — मंज़ूरी बाकी"},
    "status_pending_edit": {"en": "Edit — Pending Approval", "hi": "बदलाव — मंज़ूरी बाकी"},
    "status_pending_remove": {"en": "Removal — Pending Approval", "hi": "हटाना — मंज़ूरी बाकी"},
    "paid": {"en": "Paid", "hi": "पूरा जमा"},
    "partial": {"en": "Partial", "hi": "आंशिक जमा"},
    "unpaid": {"en": "Unpaid", "hi": "बकाया"},
    # Co-residents
    "person_name": {"en": "Person Full Name", "hi": "सदस्य का पूरा नाम"},
    "relation": {"en": "Relation", "hi": "रिश्ता"},
    "age": {"en": "Age", "hi": "उम्र"},
    "id_type": {"en": "ID Card Type", "hi": "पहचान पत्र का प्रकार"},
    "id_number": {"en": "ID Number (Enter manually)", "hi": "पहचान पत्र नंबर (यहाँ लिखें)"},
    "id_upload": {"en": "Upload ID (JPG / PDF, max 2 MB)", "hi": "पहचान पत्र अपलोड (JPG / PDF, अधिकतम 2 MB)"},
    "request_remove": {"en": "Request Removal", "hi": "हटाने का अनुरोध करें"},
    "submit_for_approval": {"en": "Submit for Owner Approval", "hi": "मालिक की मंज़ूरी के लिए भेजें"},
    # Rent & Notifications
    "fix_update_rent": {"en": "Fix / Update Monthly Rent", "hi": "मासिक किराया तय / अपडेट करें"},
    "new_rent_amount": {"en": "New Monthly Rent (₹)", "hi": "नया मासिक किराया (₹)"},
    "effective_from": {"en": "Effective From", "hi": "लागू होने की तारीख"},
    "rent_reason": {"en": "Reason / Note (Optional)", "hi": "कारण / नोट (वैकल्पिक)"},
    "rent_increase_notice": {
        "en": "Setting or updating rent records history and notifies the tenant. Future effective dates apply automatically from that IST date.",
        "hi": "किराया तय करने या बदलने पर इतिहास दर्ज होता है और किरायेदार को सूचना मिलती है। भविष्य की तारीख तय होने पर उस दिन से लागू होगा।",
    },
    "rent_history": {"en": "Rent Change History", "hi": "किराया बदलाव का इतिहास"},
    "mark_read": {"en": "Got It (Mark Read)", "hi": "पढ़ लिया"},
    # Payments & 18-minute window
    "log_payment": {"en": "Record a Payment Already Made", "hi": "पहले किया गया भुगतान दर्ज करें"},
    "record_already_made_hint": {
        "en": "Record rent you already paid to the Owner (this app does not initiate payments).",
        "hi": "मालिक को पहले दिया गया किराया यहाँ दर्ज करें (इस ऐप से ऑनलाइन भुगतान नहीं भेजा जाता)।",
    },
    "select_payment_method": {"en": "-- Select payment mode --", "hi": "-- भुगतान का तरीका चुनें --"},
    "billing_month": {"en": "For Month", "hi": "किस महीने का किराया"},
    "amount_paid": {"en": "Amount Paid (₹)", "hi": "जमा की गई राशि (₹)"},
    "payment_method": {"en": "Payment Mode", "hi": "भुगतान का तरीका"},
    "method_cash": {"en": "Cash handed to Owner", "hi": "मालिक को नकद दिया"},
    "method_upi": {"en": "UPI already transferred (PhonePe/GPay)", "hi": "UPI पहले भेज चुके हैं"},
    "method_bank_transfer": {"en": "Bank transfer already sent", "hi": "बैंक ट्रांसफर पहले भेज चुके हैं"},
    "method_other": {"en": "Other / Cheque already given", "hi": "अन्य ऑनलाइन / चेक दिया"},
    "payment_date": {"en": "Payment Date", "hi": "भुगतान की तारीख"},
    "transaction_id": {"en": "Transaction ID / Reference Number", "hi": "ट्रांजैक्शन नंबर (Transaction ID)"},
    "payment_screenshot": {"en": "Upload Payment Screenshot (JPG / PDF, max 2 MB)", "hi": "भुगतान स्क्रीनशॉट अपलोड (JPG / PDF, अधिकतम 2 MB)"},
    "view_screenshot": {"en": "View Screenshot", "hi": "स्क्रीनशॉट देखें"},
    "reference_note": {"en": "Note (Optional)", "hi": "नोट (वैकल्पिक)"},
    "cash_approval_hint": {
        "en": "All tenant-logged payments (Cash, UPI, Bank Transfer, Other) await Owner confirmation. Editable for 18 minutes before review.",
        "hi": "किरायेदार द्वारा दर्ज सभी भुगतान (नकद, यूपीआई, बैंक ट्रांसफर, अन्य) मालिक की पुष्टि तक लंबित रहते हैं। समीक्षा से पहले 18 मिनट तक सुधार संभव है।",
    },
    "editable_window_hint": {
        "en": "Editable for 18 minutes before Owner confirmation. Afterwards, only rejection or reversal with a reason is allowed (history is preserved).",
        "hi": "समीक्षा से पहले 18 मिनट तक भुगतान बदला जा सकता है। उसके बाद इतिहास सुरक्षित रहता है — केवल कारण सहित अस्वीकार या निरस्त किया जा सकता है।",
    },
    "locked_owner_only": {
        "en": "Edit window closed",
        "hi": "सुधार समय समाप्त",
    },
    "edit_payment": {"en": "Edit Payment", "hi": "भुगतान सुधारें"},
    "status_reversed": {"en": "Reversed", "hi": "निरस्त (रिवर्स)"},
    "rent_not_set": {"en": "Rent Not Set", "hi": "किराया तय नहीं"},
    "advance": {"en": "Advance Credit", "hi": "अग्रिम जमा"},
    "overdue": {"en": "Overdue", "hi": "तिथि से बकाया"},
    "net_balance_due": {"en": "Net Balance Due", "hi": "कुल देय बकाया"},
    "arrears_prior": {"en": "Previous Arrears", "hi": "पिछला बकाया"},
    "pending_approval_amt": {"en": "Awaiting Owner Confirmation", "hi": "मालिक की पुष्टि बाकी"},
    "as_of_label": {"en": "Updated (IST)", "hi": "अद्यतन समय (IST)"},
    "reverse_payment": {"en": "Reverse Payment", "hi": "भुगतान निरस्त करें"},
    "reason_required": {"en": "Reason (Required)", "hi": "कारण (अनिवार्य)"},
    "scheduled_for": {"en": "Scheduled from", "hi": "लागू तिथि"},
    "view_receipt": {"en": "Receipt & History", "hi": "रसीद व इतिहास"},
    "log_corrected_payment": {"en": "Log Corrected Payment", "hi": "सुधरा भुगतान दर्ज करें"},
    # ID Types
    "id_aadhaar": {"en": "Aadhaar Card", "hi": "आधार कार्ड"},
    "id_voter_id": {"en": "Voter ID", "hi": "वोटर आईडी"},
    "id_pan": {"en": "PAN Card", "hi": "पैन कार्ड"},
    "id_driving_license": {"en": "Driving License", "hi": "ड्राइविंग लाइसेंस"},
    "id_ration_card": {"en": "Ration Card", "hi": "राशन कार्ड"},
    "id_passport": {"en": "Passport", "hi": "पासपोर्ट"},
    "id_birth_certificate": {"en": "Birth Certificate", "hi": "जन्म प्रमाण पत्र"},
    "id_school_id": {"en": "School / College ID", "hi": "स्कूल / कॉलेज आईडी"},
    "id_other": {"en": "Other Govt ID", "hi": "अन्य सरकारी पहचान पत्र"},
    # Vacate, Old Tenants & Delete/Restore
    "nav_old_tenants": {"en": "Old Tenants", "hi": "पुराने किरायेदार"},
    "vacate_title": {"en": "Room Vacate Notice", "hi": "कमरा खाली करने की सूचना"},
    "vacate_date": {"en": "Vacate Date", "hi": "खाली करने की तारीख"},
    "vacate_reason": {"en": "Reason (Optional)", "hi": "कारण (वैकल्पिक)"},
    "set_vacate_btn": {"en": "Send Vacate Notice", "hi": "खाली करने की सूचना भेजें"},
    "confirm_vacated_btn": {"en": "Confirm Tenant Vacated", "hi": "खाली होने की पुष्टि करें"},
    "cancel_vacate_btn": {"en": "Cancel Vacate Notice", "hi": "सूचना रद्द करें"},
    "delete_tenant_btn": {"en": "Delete Tenant", "hi": "किरायेदार हटाएँ"},
    "delete_tenant_warning": {
        "en": "Warning: All data of this tenant will be removed from your view and the tenant's login account will be deleted.",
        "hi": "चेतावनी: इस किरायेदार का सारा डेटा हटा दिया जाएगा और किरायेदार का लॉग इन खाता डिलीट हो जाएगा।",
    },
    "confirm_delete_btn": {"en": "Yes, Delete Tenant & Account", "hi": "हाँ, किरायेदार व खाता हटाएँ"},
    "restore_tenant_btn": {"en": "Restore Tenant", "hi": "किरायेदार वापस लाएँ"},
    "nav_admin_deleted": {"en": "Deleted (2w)", "hi": "हटाए गए (2 सप्ताह)"},
    "admin_delete_tenant_btn": {"en": "Delete Permanently", "hi": "हमेशा के लिए हटाएँ"},
    "admin_delete_tenant_warning": {
        "en": "WARNING: This will permanently delete this tenant and ALL their data (profile, co-residents, payments, rent history, notifications, uploaded documents, and login account). This cannot be undone!",
        "hi": "चेतावनी: इससे यह किरायेदार और उनका सारा डेटा (प्रोफ़ाइल, सह-निवासी, भुगतान, किराया इतिहास, सूचनाएं, अपलोड दस्तावेज़ और लॉग इन खाता) हमेशा के लिए डिलीट हो जाएगा। इसे वापस नहीं लाया जा सकता!",
    },
    "admin_confirm_delete_btn": {"en": "Yes, Permanently Delete All Data", "hi": "हाँ, सारा डेटा हमेशा के लिए हटाएँ"},
    "nav_admin_non_active": {"en": "Non-Active", "hi": "निष्क्रिय खाते"},
    "admin_remove_owner_btn": {"en": "Remove Owner (Non-Active)", "hi": "मालिक हटाएँ (निष्क्रिय सूची में भेजें)"},
    "admin_remove_owner_warning": {
        "en": "WARNING: Moving this Owner to Non-Active Users will also disable and move all linked tenants and data to Non-Active Users.",
        "hi": "चेतावनी: इस मालिक को निष्क्रिय सूची में भेजने से इनसे जुड़े सभी किरायेदार व खाते भी निष्क्रिय हो जाएंगे और निष्क्रिय सूची में चले जाएंगे।",
    },
    "admin_confirm_remove_owner_btn": {"en": "Yes, Move Owner & Tenants to Non-Active", "hi": "हाँ, मालिक व किरायेदारों को निष्क्रिय करें"},
    "admin_restore_owner_btn": {"en": "Restore Owner & Tenants", "hi": "मालिक व किरायेदार वापस बहाल करें"},
    "admin_perm_delete_owner_btn": {"en": "Delete Owner & All Data Permanently", "hi": "मालिक व सारा जुड़ा डेटा हमेशा के लिए हटाएँ"},
    "admin_perm_delete_owner_warning": {
        "en": "CRITICAL WARNING: This will permanently delete this Owner AND ALL linked tenants, co-residents, payments, rent history, uploaded documents, and login accounts. This cannot be undone!",
        "hi": "गंभीर चेतावनी: इससे यह मालिक और इनसे जुड़े सभी किरायेदार, सह-निवासी, भुगतान, किराया इतिहास, अपलोड दस्तावेज़ व लॉग इन खाते हमेशा के लिए डिलीट हो जाएंगे। इसे वापस नहीं लाया जा सकता!",
    },
    "tenant_delete_unapproved_btn": {"en": "Delete Profile & Change Owner", "hi": "प्रोफ़ाइल हटाएँ व मकान मालिक बदलें"},
    "tenant_delete_unapproved_warning": {
        "en": "Warning: Your unapproved profile, uploaded documents, and login account will be permanently deleted so you can register again under a different Owner ID. Continue?",
        "hi": "चेतावनी: आपकी लंबित/अस्वीकृत प्रोफ़ाइल, अपलोड दस्तावेज़ और लॉग इन खाता हटा दिया जाएगा ताकि आप नए मकान मालिक आईडी से फिर से पंजीकरण कर सकें। क्या आप आगे बढ़ना चाहते हैं?",
    },
    "vacated_readonly_msg": {
        "en": "This tenant has vacated. Profile editing, rent updates, and transactions are disabled; you can view records or delete the tenant below.",
        "hi": "यह किरायेदार कमरा खाली कर चुके हैं। प्रोफ़ाइल बदलना या नया लेनदेन जोड़ना बंद है; आप केवल रिकॉर्ड पढ़ सकते हैं या नीचे से खाता हटा सकते हैं।",
    },
    "admin_create_owner": {"en": "+ Create Owner", "hi": "+ नया मकान मालिक बनाएँ"},
    "admin_create_tenant": {"en": "+ Create Tenant", "hi": "+ नया किरायेदार बनाएँ"},
    "admin_edit_profile": {"en": "View / Edit Profile", "hi": "प्रोफ़ाइल देखें / बदलें"},
    "admin_impersonate": {"en": "Impersonate User", "hi": "यूज़र के रूप में खोलें"},
    "admin_return_to_admin": {"en": "Exit Impersonation (Back to Admin)", "hi": "एडमिन पैनल पर वापस जाएँ"},
    "continue_with_google": {"en": "Continue with Google", "hi": "Google से जारी रखें"},
    "or_divider": {"en": "or", "hi": "या"},
    "email_or_mobile": {"en": "Email Address", "hi": "ईमेल पता"},
    "password_or_pin": {"en": "Password", "hi": "पासवर्ड"},
    "email_label": {"en": "Email Address", "hi": "ईमेल पता"},
    "password_label": {"en": "Password (min 8 characters)", "hi": "पासवर्ड (कम से कम 8 अक्षर)"},
    "forgot_password_link": {"en": "Forgot password? Reset by email", "hi": "पासवर्ड भूल गए? ईमेल से रीसेट करें"},
    "forgot_password_title": {"en": "Reset Password by Email", "hi": "ईमेल से पासवर्ड रीसेट करें"},
    "reset_password_title": {"en": "Set New Password", "hi": "नया पासवर्ड सेट करें"},
    "email_verify_title": {"en": "Verify Your Email Address", "hi": "अपना ईमेल पता सत्यापित करें"},
    "email_verify_old_sub": {
        "en": "To keep your account secure and enable Email / Google Sign-In, please register and verify your email address before continuing.",
        "hi": "अपने खाते को सुरक्षित रखने और ईमेल / गूगल लॉग इन शुरू करने के लिए, कृपया आगे बढ़ने से पहले अपना ईमेल दर्ज कर सत्यापित करें।",
    },
    "email_verify_pending_sub": {
        "en": "We sent a verification link to your email inbox. Open your email and click the verification link to log in automatically.",
        "hi": "हमने आपके ईमेल इनबॉक्स में एक सत्यापन लिंक भेजा है। सीधे लॉग इन होने के लिए अपने ईमेल में उस लिंक पर क्लिक करें।",
    },
    "new_password_optional": {
        "en": "Set New Password (optional, min 8 chars)",
        "hi": "नया पासवर्ड सेट करें (वैकल्पिक, कम से कम 8 अक्षर)",
    },
    "otp_code_label": {"en": "6-Digit Verification Code", "hi": "6-अंकीय सत्यापन कोड"},
    "verify_code_btn": {"en": "Verify Email Code", "hi": "कोड सत्यापित करें"},
    "send_verify_btn": {"en": "Send Verification Email", "hi": "सत्यापन ईमेल भेजें"},
    "resend_email_btn": {"en": "Resend Email", "hi": "ईमेल दोबारा भेजें"},
    "check_verified_btn": {"en": "I Clicked the Link — Check Now", "hi": "मैंने लिंक खोला — अभी जाँचें"},
    "link_google_verify": {"en": "Or Verify Instantly with Google", "hi": "या Google से तुरंत सत्यापित करें"},
    "google_complete_title": {"en": "Complete Google Registration", "hi": "Google पंजीकरण पूरा करें"},
    "google_complete_sub": {"en": "Confirm whether you are registering as a Tenant or Property Owner.", "hi": "पुष्टि करें कि आप किरायेदार के रूप में जुड़ रहे हैं या मकान मालिक के रूप में।"},
    "admin_locked_accounts": {"en": "Locked Accounts (Brute-Force Protection)", "hi": "लॉक किए गए खाते (पासवर्ड सुरक्षा)"},
    "admin_unlock_btn": {"en": "Remove Lock", "hi": "लॉक हटाएँ"},
    "no_locked_accounts": {"en": "No accounts are currently locked or failing login.", "hi": "वर्तमान में कोई खाता लॉक नहीं है।"},
    # Phase 3: Approved IDs (R04), Privacy/Consent (B15), Lockout Recovery (B03), ID Reveal (J01/D10)
    "primary_id_type": {"en": "Approved ID Card Type *", "hi": "मान्य पहचान पत्र का प्रकार *"},
    "primary_id_number": {"en": "ID Card Number *", "hi": "पहचान पत्र नंबर *"},
    "primary_id_upload": {"en": "Upload Approved ID (JPG / PDF, max 2 MB)", "hi": "मान्य पहचान पत्र अपलोड करें (JPG / PDF, अधिकतम 2 MB)"},
    "privacy_notice_title": {"en": "Privacy Notice & Data Retention", "hi": "गोपनीयता सूचना और डेटा संरक्षण नियम"},
    "privacy_policy_link": {"en": "Privacy & Data Policy", "hi": "गोपनीयता नीति"},
    "privacy_consent_label": {
        "en": "I agree to store my identity and rent records securely for tenancy verification and billing, per the Privacy Notice.",
        "hi": "मैं किरायेदारी सत्यापन और बिलिंग के लिए अपने पहचान व किराया रिकॉर्ड सुरक्षित रखने की सहमति देता/देती हूँ।",
    },
    "reveal_ids_btn": {"en": "Reveal Full ID Numbers", "hi": "पूरा पहचान पत्र नंबर देखें"},
    "masked_id_note": {"en": "ID numbers are masked here. Open Reveal on your detail screen if needed.", "hi": "यहाँ पहचान पत्र नंबर छिपाए गए हैं। ज़रूरत होने पर विवरण स्क्रीन से पूरा नंबर देखें।"},
    "lockout_recovery_help": {
        "en": "Wait for the cooldown timer to expire, reset your password via email, or contact your Property Owner / Admin to unlock 24-hour locks.",
        "hi": "कृपया टाइमर समाप्त होने की प्रतीक्षा करें, ईमेल से पासवर्ड रीसेट करें, या 24-घंटे का लॉक हटाने के लिए मकान मालिक / एडमिन से संपर्क करें।",
    },
    "show_pwd": {"en": "Show", "hi": "दिखाएँ"},
    "hide_pwd": {"en": "Hide", "hi": "छिपाएँ"},
    "create_account_heading": {"en": "New to KirayaSetu?", "hi": "KirayaSetu पर नए हैं?"},
    "live_alone_choice": {"en": "I live alone (0 others)", "hi": "मैं अकेले रहता/रहती हूँ (0 लोग)"},
    "live_with_others_choice": {"en": "Others live with me", "hi": "मेरे साथ अन्य लोग रहते हैं"},
    "quick_actions": {"en": "Quick Actions", "hi": "त्वरित कार्य"},
}


def get_lang(raw: str | None) -> str:
    return "hi" if raw == "hi" else "en"


def t(key: str, lang: str = "en") -> str:
    lang_code = get_lang(lang)
    entry = TRANSLATIONS.get(key)
    if not entry:
        return key
    return entry.get(lang_code, entry.get("en", key))


def id_type_label(id_type: str | None, lang: str = "en") -> str:
    if not id_type:
        return "-"
    return t(f"id_{id_type}", lang)


def payment_method_label(method: str | None, lang: str = "en") -> str:
    if not method:
        return "-"
    return t(f"method_{method}", lang)
