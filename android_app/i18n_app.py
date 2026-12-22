"""Bilingual (English & Hindi) dictionary for KirayaSetu Android app."""

from typing import Dict

TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "app_name": {"en": "KirayaSetu", "hi": "किरायासेतु"},
    "tagline": {"en": "Simple Tenant & Rent Manager", "hi": "आसान किरायेदार और किराया प्रबंधन"},
    "login": {"en": "Login", "hi": "लॉग इन करें"},
    "register_tenant": {"en": "Register as Tenant", "hi": "नए किरायेदार? यहाँ रजिस्टर करें"},
    "owner_reg_link": {"en": "Owner of property? Register here..", "hi": "मकान मालिक हैं? यहाँ रजिस्टर करें.."},
    "register_owner": {"en": "Property Owner Registration", "hi": "मकान मालिक पंजीकरण"},
    "logout": {"en": "Logout", "hi": "लॉग आउट"},
    "mobile": {"en": "10-digit Mobile Number (Contact)", "hi": "10 अंकों का मोबाइल नंबर (संपर्क)"},
    "pin": {"en": "Password (min 8 chars)", "hi": "पासवर्ड (कम से कम 8 अक्षर)"},
    "full_name": {"en": "Full Name", "hi": "पूरा नाम"},
    "property_name": {"en": "House / Building Name", "hi": "मकान / बिल्डिंग का नाम"},
    "property_addr": {"en": "Property Address", "hi": "मकान का पता"},
    "select_owner": {"en": "Select Property / Owner", "hi": "मकान / मालिक चुनें"},
    "hometown": {"en": "Hometown / Village", "hi": "मूल निवास / गाँव"},
    "last_location": {"en": "Previous Address", "hi": "पिछला पता"},
    "aadhaar": {"en": "Aadhaar Number (12 digits)", "hi": "आधार नंबर (12 अंक)"},
    "pick_aadhaar": {"en": "Upload Aadhaar (JPG/PDF <= 2MB)", "hi": "आधार अपलोड (JPG/PDF <= 2MB)"},
    "sec_id_type": {"en": "Secondary ID (Optional)", "hi": "दूसरा पहचान पत्र (वैकल्पिक)"},
    "sec_id_num": {"en": "Secondary ID Number", "hi": "दूसरे आईडी का नंबर"},
    "pick_sec_id": {"en": "Upload Secondary ID (JPG/PDF)", "hi": "दूसरा आईडी अपलोड (JPG/PDF)"},
    "em_name": {"en": "Emergency Contact Name", "hi": "आपातकालीन संपर्क का नाम"},
    "em_rel": {"en": "Relation (Father/Brother...)", "hi": "रिश्ता (पिता/भाई...)"},
    "em_phone": {"en": "Emergency Mobile (10 digits)", "hi": "आपातकालीन मोबाइल (10 अंक)"},
    "num_people_tenant": {"en": "Number of people living with you (0+)", "hi": "आपके साथ कितने लोग रह रहे हैं (0+)"},
    "num_people_owner": {"en": "Number of people living with tenant (0+)", "hi": "किरायेदार के साथ कितने लोग रहते हैं (0+)"},
    "save_submit": {"en": "Save & Submit", "hi": "सेव करें और भेजें"},
    "room_number": {"en": "Room / Flat Number", "hi": "कमरा / फ्लैट नंबर"},
    "monthly_rent": {"en": "Monthly Rent (₹)", "hi": "मासिक किराया (₹)"},
    "rent_due_day": {"en": "Rent Due Day (1-28)", "hi": "किराया तारीख (1-28)"},
    "subject_to_approval": {"en": "Subject to Owner Approval", "hi": "मकान मालिक की मंज़ूरी के अधीन"},
    "owner_id": {"en": "Owner ID", "hi": "मालिक आईडी"},
    "call_owner": {"en": "Call Owner", "hi": "मालिक को कॉल करें"},
    "nav_tenants": {"en": "Tenants", "hi": "किरायेदार"},
    "nav_approvals": {"en": "Approvals", "hi": "मंज़ूरी"},
    "nav_payments": {"en": "Payments", "hi": "भुगतान"},
    "nav_old_tenants": {"en": "Old Tenants", "hi": "पुराने किरायेदार"},
    "nav_home": {"en": "Home", "hi": "होम"},
    "nav_people": {"en": "People", "hi": "सदस्य"},
    "nav_alerts": {"en": "Alerts", "hi": "सूचनाएं"},
    "add_tenant": {"en": "+ Add Tenant", "hi": "+ नया किरायेदार जोड़ें"},
    "search_hint": {"en": "Search name, room, phone...", "hi": "नाम, कमरा, मोबाइल से खोजें..."},
    "log_payment": {"en": "Log Monthly Payment", "hi": "मासिक किराया दर्ज करें"},
    "amount_paid": {"en": "Amount Paid (₹ whole number)", "hi": "भुगतान राशि (₹ पूर्ण संख्या)"},
    "billing_month": {"en": "Month (YYYY-MM)", "hi": "महीना (YYYY-MM)"},
    "payment_method": {"en": "Mode of Payment", "hi": "भुगतान का तरीका"},
    "txn_id": {"en": "Transaction ID (Mandatory)", "hi": "ट्रांजैक्शन नंबर (जरूरी)"},
    "pick_ss": {"en": "Upload Screenshot (JPG/PDF <= 2MB)", "hi": "स्क्रीनशॉट अपलोड (JPG/PDF <= 2MB)"},
    "note": {"en": "Note (Optional)", "hi": "नोट (वैकल्पिक)"},
    "edit_18m_note": {"en": "Editable for 18 minutes after logging. All tenant payments remain pending until Owner approval.", "hi": "दर्ज करने के 18 मिनट तक बदलाव संभव है। सभी किरायेदार भुगतान मालिक की मंज़ूरी तक लंबित रहते हैं।"},
    "vacate_title": {"en": "Room Vacate Notice", "hi": "कमरा खाली करने की सूचना"},
    "vacate_date": {"en": "Vacate Date (YYYY-MM-DD)", "hi": "खाली करने की तिथि (YYYY-MM-DD)"},
    "vacate_reason": {"en": "Reason (Optional)", "hi": "कारण (वैकल्पिक)"},
    "set_vacate": {"en": "Set / Send Vacate Date", "hi": "तिथि तय करें / भेजें"},
    "cancel_vacate": {"en": "Cancel Vacate Notice", "hi": "सूचना रद्द करें"},
    "confirm_vacated": {"en": "Confirm Tenant Vacated", "hi": "खाली करने की पुष्टि करें"},
    "delete_tenant": {"en": "Delete Tenant", "hi": "किरायेदार हटाएँ"},
    "delete_warning": {"en": "All tenant data will be removed from your view and the tenant's login account will be permanently deleted.", "hi": "किरायेदार का सारा डेटा आपकी सूची से हट जाएगा और उनका लॉग इन खाता डिलीट हो जाएगा।"},
    "restore_tenant": {"en": "Restore to Owner (2w Backup)", "hi": "वापस बहाल करें (2 सप्ताह बैकअप)"},
    "admin_delete_tenant": {"en": "Delete Permanently", "hi": "हमेशा के लिए हटाएँ"},
    "admin_delete_warning": {"en": "WARNING: This will permanently delete this tenant and ALL their data (profile, co-residents, payments, uploaded files, and login account). This cannot be undone!", "hi": "चेतावनी: इससे यह किरायेदार और उनका सारा डेटा (प्रोफ़ाइल, सदस्य, भुगतान, अपलोड फ़ाइलें व लॉग इन खाता) हमेशा के लिए डिलीट हो जाएगा। इसे वापस नहीं लाया जा सकता!"},
    "nav_non_active": {"en": "Non-Active", "hi": "निष्क्रिय"},
    "admin_remove_owner": {"en": "Remove Owner (Non-Active)", "hi": "मालिक हटाएँ (निष्क्रिय करें)"},
    "admin_remove_owner_warn": {"en": "WARNING: Moving this Owner to Non-Active Users will disable and move all linked tenants and data to Non-Active.", "hi": "चेतावनी: इस मालिक को निष्क्रिय करने से इनसे जुड़े सभी किरायेदार व खाते भी निष्क्रिय सूची में चले जाएंगे।"},
    "admin_restore_owner": {"en": "Restore Owner", "hi": "मालिक वापस लाएँ"},
    "admin_perm_delete_owner": {"en": "Delete Owner & All Data", "hi": "मालिक व सारा डेटा हटाएँ"},
    "admin_perm_delete_owner_warn": {"en": "CRITICAL WARNING: Permanently deletes this Owner AND ALL linked tenants, co-residents, payments, uploaded files, and login accounts. Cannot be undone!", "hi": "गंभीर चेतावनी: यह मालिक और इनसे जुड़े सभी किरायेदार, सदस्य, भुगतान, अपलोड फ़ाइलें व लॉग इन खाते हमेशा के लिए डिलीट कर देगा!"},
    "tenant_delete_unapproved": {"en": "Delete Profile & Change Owner", "hi": "प्रोफ़ाइल हटाएँ व मालिक बदलें"},
    "tenant_delete_unapproved_warn": {"en": "WARNING: Your unapproved profile, uploaded files, and login will be deleted so you can register again under a different Owner ID. Continue?", "hi": "चेतावनी: आपकी लंबित/अस्वीकृत प्रोफ़ाइल, फ़ाइलें व लॉग इन हटा दिया जाएगा ताकि आप नए मकान मालिक आईडी के साथ फिर से रजिस्टर कर सकें।"},
    "approve": {"en": "Approve", "hi": "मंज़ूर"},
    "reject": {"en": "Reject", "hi": "अस्वीकार"},
    "continue_google": {"en": "Continue with Google", "hi": "Google से जारी रखें"},
    "email_or_mobile": {"en": "Email Address", "hi": "ईमेल पता"},
    "password_or_pin": {"en": "Password", "hi": "पासवर्ड"},
    "email_addr": {"en": "Email Address", "hi": "ईमेल पता"},
    "password_min6": {"en": "Password (min 8 chars)", "hi": "पासवर्ड (कम से कम 8 अक्षर)"},
    "forgot_password": {"en": "Forgot password? Reset by email", "hi": "पासवर्ड भूल गए? ईमेल से रीसेट करें"},
    "verify_email_title": {"en": "Verify Email Address", "hi": "ईमेल पता सत्यापित करें"},
    "otp_code": {"en": "6-Digit Verification Code", "hi": "6-अंकीय सत्यापन कोड"},
    "remove_lock": {"en": "Remove Lock", "hi": "लॉक हटाएँ"},
}


def t(key: str, lang: str = "en") -> str:
    entry = TRANSLATIONS.get(key)
    if not entry:
        return key
    return entry.get(lang, entry["en"])


def payment_method_label(mode: str, lang: str = "en") -> str:
    labels = {
        "cash": {"en": "Cash", "hi": "नकद (Cash)"},
        "upi": {"en": "UPI (GPay/PhonePe/Paytm)", "hi": "UPI / ऑनलाइन"},
        "bank_transfer": {"en": "Bank Transfer", "hi": "बैंक ट्रांसफर"},
        "other": {"en": "Other Online", "hi": "अन्य ऑनलाइन"},
    }
    return labels.get(mode, labels["other"]).get(lang, mode)


def id_type_label(id_type: str) -> str:
    return {
        "aadhaar": "Aadhaar Card",
        "pan": "PAN Card",
        "voter_id": "Voter ID",
        "driving_license": "Driving License",
        "passport": "Passport",
        "ration_card": "Ration Card",
        "school_id": "School/College ID",
    }.get(id_type or "", id_type or "ID")
