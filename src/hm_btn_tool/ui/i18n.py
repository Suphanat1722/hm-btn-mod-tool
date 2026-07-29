from __future__ import annotations

from enum import StrEnum


class UiLanguage(StrEnum):
    ENGLISH = "en"
    THAI = "th"

    @classmethod
    def parse(cls, value: object) -> UiLanguage:
        try:
            return cls(str(value))
        except ValueError:
            return cls.ENGLISH


ENGLISH: dict[str, str] = {
    "menu.settings": "Settings",
    "menu.language": "Language",
    "language.english": "English",
    "language.thai": "ไทย",
    "language.restart.title": "Restart required",
    "language.restart.message": (
        "The language will change after the application restarts."
    ),
    "language.restart.now": "Restart now",
    "language.restart.later": "Later",
    "nav.project": "Project",
    "nav.translation": "Translation",
    "nav.font": "Font",
    "nav.graphics": "Graphics",
    "nav.build": "Build",
    "nav.logs": "Logs",
    "common.browse": "Browse…",
    "common.open": "Open…",
    "common.save": "Save",
    "common.cancel": "Cancel",
    "common.ready": "Ready",
    "common.loading": "Loading…",
    "common.unavailable": "Unavailable",
    "common.fit": "Fit",
    "common.select_file": "Select file",
    "common.not_configured": "Not configured",
    "common.file_found": "File found",
    "common.not_ready": "Not ready",
    "project.title": "Project",
    "project.subtitle": (
        "Configure the workspace and verify the supported original USA ROM."
    ),
    "project.files": "Project files",
    "project.open": "Open…",
    "project.save": "Save",
    "project.inspect": "Verify ROM",
    "project.status": "Workflow status",
    "project.inspect_placeholder": "ROM verification results appear here.",
    "project.no_project": "No project open",
    "translation.title": "Translation",
    "translation.subtitle": (
        "Extract, refresh and validate CSV files. Edit text in Excel or LibreOffice."
    ),
    "translation.open_csv": "Open CSV",
    "translation.extract": "Extract",
    "translation.refresh": "Refresh",
    "translation.validate": "Validate translation",
    "translation.search": "Search ID / English / Thai / status",
    "translation.not_loaded": "CSV not loaded",
    "translation.issues": "Translation validation results",
    "font.title": "Font",
    "font.subtitle": "Build the 8×12 atlas and verify Thai glyphs before Build.",
    "font.settings": "Font settings",
    "font.file": "Font file",
    "font.size": "TTF/OTF size",
    "font.preview": "Create Preview",
    "font.fit": "Fit to window",
    "font.not_created": "Preview has not been created",
    "font.no_glyphs": (
        "No custom glyphs: translation_th is empty. The image shows the base atlas."
    ),
    "font.outdated": "Existing preview is out of date; create it again.",
    "font.existing": "Existing preview loaded",
    "font.base_preview": "Base atlas preview",
    "font.custom_count": "{count} custom glyphs",
    "graphics.title": "Graphics",
    "graphics.subtitle": (
        "Search, preview, export and composite assets; import only proven assets."
    ),
    "graphics.manifest_help": "Manifest is created by Scan ROM.",
    "graphics.overrides_help": "Overrides is created on the first PNG import.",
    "graphics.scan": "Scan ROM",
    "graphics.validate_overrides": "Validate Overrides",
    "graphics.search": "Search Asset ID / member / codec / group",
    "graphics.all_member": "All Members",
    "graphics.all_codec": "All Codecs",
    "graphics.all_status": "All Statuses",
    "graphics.all_width": "Any width",
    "graphics.all_height": "Any height",
    "graphics.export": "Export…",
    "graphics.composite": "Composite…",
    "graphics.import_identical": "Apply to identical assets",
    "graphics.import": "Import PNG…",
    "graphics.remove": "Remove Override",
    "graphics.open_output": "Open Output",
    "graphics.composite_warning": (
        "Composite images are for position inspection only and cannot be imported."
    ),
    "graphics.no_manifest": "Manifest not loaded",
    "graphics.loading_thumbnails": "Loading visible thumbnails…",
    "graphics.import_ready": "Import: available",
    "graphics.import_disabled": "Import: disabled — {reason}",
    "graphics.reason.generic_read_only": (
        "Generic/shared-palette assets remain read-only until runtime "
        "round-trip verification is complete."
    ),
    "graphics.reason.protected": (
        "This asset is protected and handled by a dedicated pipeline."
    ),
    "graphics.reason.candidate_read_only": (
        "This read-only candidate cannot be imported."
    ),
    "graphics.reason.unsupported": (
        "This asset codec or status does not support import."
    ),
    "graphics.select_asset": "Select a graphics asset.",
    "build.title": "Build",
    "build.subtitle": (
        "Validate every input before creating BIN/CUE/xdelta without modifying the original ROM."
    ),
    "build.output": "Output",
    "build.patch": "Create .xdelta",
    "build.accept_font": "I reviewed and accept the font warnings",
    "build.overwrite": "Overwrite existing output",
    "build.validate": "Validate before Build",
    "build.run": "Create BIN/CUE",
    "build.placeholder": "ROM, CSV, Font, Manifest and Overrides validation",
    "logs.title": "Logs",
    "logs.subtitle": "Track background jobs and detailed errors.",
    "logs.copy": "Copy",
    "logs.save": "Save Log…",
    "logs.clear": "Clear",
    "task.busy": "Another task is running. Wait or cancel it.",
    "task.failed": "Task failed",
    "task.cancelled": "Cancelled",
    "task.cancelling": "Cancelling safely…",
    "setup.title": "Set up a project",
    "setup.message": (
        "Create a workspace from an original USA ROM, open an existing project, "
        "or continue without one."
    ),
    "setup.create": "Create Project",
    "setup.open": "Open Existing",
    "setup.later": "Later",
    "setup.rom": "Original ROM BIN",
    "setup.workspace": "Workspace folder",
    "setup.invalid_rom": "The selected ROM is not the supported USA release.",
    "setup.exists": "A project already exists in this workspace. Open it instead.",
}


THAI: dict[str, str] = {
    **ENGLISH,
    "menu.settings": "ตั้งค่า",
    "menu.language": "ภาษา",
    "language.restart.title": "ต้องเริ่มโปรแกรมใหม่",
    "language.restart.message": "ภาษาจะเปลี่ยนหลังจากเริ่มโปรแกรมใหม่",
    "language.restart.now": "เริ่มใหม่ตอนนี้",
    "language.restart.later": "ภายหลัง",
    "nav.project": "โปรเจกต์",
    "nav.translation": "คำแปล",
    "nav.font": "ฟอนต์",
    "nav.graphics": "กราฟิก",
    "nav.build": "สร้างเกม",
    "nav.logs": "บันทึก",
    "common.browse": "เลือก…",
    "common.open": "เปิด…",
    "common.save": "บันทึก",
    "common.cancel": "ยกเลิก",
    "common.ready": "พร้อมใช้งาน",
    "common.loading": "กำลังโหลด…",
    "common.unavailable": "ไม่พร้อมใช้งาน",
    "common.fit": "พอดี",
    "common.select_file": "เลือกไฟล์",
    "common.not_configured": "ยังไม่ตั้งค่า",
    "common.file_found": "พบไฟล์",
    "common.not_ready": "ยังไม่พร้อม",
    "project.title": "โปรเจกต์",
    "project.subtitle": "ตั้งค่าไฟล์งานและตรวจว่า ROM ต้นฉบับตรงกับรุ่น USA ที่รองรับ",
    "project.files": "ไฟล์โปรเจกต์",
    "project.open": "เปิด…",
    "project.save": "บันทึก",
    "project.inspect": "ตรวจ ROM",
    "project.status": "สถานะ Workflow",
    "project.inspect_placeholder": "ผลการตรวจ ROM จะแสดงที่นี่",
    "project.no_project": "ยังไม่ได้เปิดโปรเจกต์",
    "translation.title": "คำแปล",
    "translation.subtitle": (
        "ดึง รีเฟรช และตรวจ CSV; การแก้ข้อความยังทำใน Excel หรือ LibreOffice"
    ),
    "translation.open_csv": "เปิด CSV",
    "translation.extract": "ดึงใหม่",
    "translation.refresh": "รีเฟรช",
    "translation.validate": "ตรวจคำแปล",
    "translation.search": "ค้นหา ID / English / ไทย / status",
    "translation.not_loaded": "ยังไม่ได้โหลด CSV",
    "translation.issues": "ผลการตรวจคำแปล",
    "font.title": "ฟอนต์",
    "font.subtitle": "สร้าง atlas 8×12 และตรวจ glyph ภาษาไทยก่อน Build",
    "font.settings": "การตั้งค่าฟอนต์",
    "font.file": "ไฟล์ฟอนต์",
    "font.size": "ขนาด TTF/OTF",
    "font.preview": "สร้าง Preview",
    "font.fit": "พอดีหน้าต่าง",
    "font.not_created": "ยังไม่ได้สร้าง preview",
    "font.no_glyphs": ("ไม่มี custom glyph: ช่อง translation_th ยังว่าง ภาพนี้เป็น base atlas"),
    "font.outdated": "Preview เดิมเก่ากว่าไฟล์ต้นทาง กรุณาสร้างใหม่",
    "font.existing": "โหลด Preview เดิมแล้ว",
    "font.base_preview": "Base atlas preview",
    "font.custom_count": "Custom glyph {count} ตัว",
    "graphics.title": "กราฟิก",
    "graphics.subtitle": (
        "ค้นหา Preview/Export/Composite และ Import เฉพาะ asset ที่พิสูจน์แล้ว"
    ),
    "graphics.manifest_help": "Manifest สร้างจากปุ่ม Scan ROM",
    "graphics.overrides_help": "Overrides สร้างเมื่อ Import PNG ครั้งแรก",
    "graphics.scan": "Scan ROM",
    "graphics.validate_overrides": "ตรวจ Overrides",
    "graphics.search": "ค้นหา Asset ID / member / codec / group",
    "graphics.all_member": "ทุก Member",
    "graphics.all_codec": "ทุก Codec",
    "graphics.all_status": "ทุก Status",
    "graphics.all_width": "กว้างทั้งหมด",
    "graphics.all_height": "สูงทั้งหมด",
    "graphics.export": "ส่งออก…",
    "graphics.composite": "Composite…",
    "graphics.import_identical": "ใช้กับภาพที่เหมือนกัน",
    "graphics.import": "Import PNG…",
    "graphics.remove": "ลบ Override",
    "graphics.open_output": "เปิด Output",
    "graphics.composite_warning": ("Composite เป็นภาพตรวจตำแหน่งเท่านั้น ไม่ใช่ไฟล์ Import"),
    "graphics.no_manifest": "ยังไม่ได้โหลด manifest",
    "graphics.loading_thumbnails": "กำลังโหลด Thumbnail ที่มองเห็น…",
    "graphics.import_ready": "Import: พร้อมใช้งาน",
    "graphics.import_disabled": "Import: ปิด — {reason}",
    "graphics.reason.generic_read_only": (
        "Asset แบบ generic/shared-palette ยังเป็น read-only "
        "จนกว่าจะพิสูจน์ runtime round-trip ครบ"
    ),
    "graphics.reason.protected": ("Asset นี้ถูกป้องกันและจัดการโดย pipeline เฉพาะ"),
    "graphics.reason.candidate_read_only": (
        "Asset นี้เป็น read-only candidate จึงยัง Import ไม่ได้"
    ),
    "graphics.reason.unsupported": ("Codec หรือสถานะของ asset นี้ยังไม่รองรับการ Import"),
    "graphics.select_asset": "กรุณาเลือก Graphics asset",
    "build.title": "สร้างเกม",
    "build.subtitle": ("ตรวจทุก input ก่อนสร้าง BIN/CUE/xdelta โดยไม่แก้ ROM ต้นฉบับ"),
    "build.output": "Output",
    "build.patch": "สร้าง .xdelta",
    "build.accept_font": "ตรวจและยอมรับคำเตือนฟอนต์แล้ว",
    "build.overwrite": "เขียนทับ output เดิม",
    "build.validate": "ตรวจสอบก่อน Build",
    "build.run": "สร้าง BIN/CUE",
    "build.placeholder": "ผลตรวจ ROM, CSV, Font, Manifest และ Overrides",
    "logs.title": "บันทึก",
    "logs.subtitle": "ติดตามงานและรายละเอียดข้อผิดพลาด",
    "logs.copy": "คัดลอก",
    "logs.save": "บันทึก Log…",
    "logs.clear": "ล้างหน้าจอ",
    "task.busy": "มีงานกำลังทำอยู่ กรุณารอหรือกดยกเลิก",
    "task.failed": "งานล้มเหลว",
    "task.cancelled": "ยกเลิกแล้ว",
    "task.cancelling": "กำลังยกเลิกอย่างปลอดภัย…",
    "setup.title": "ตั้งค่าโปรเจกต์",
    "setup.message": (
        "สร้าง workspace จาก ROM USA ต้นฉบับ เปิดโปรเจกต์เดิม หรือเข้าโปรแกรมโดยยังไม่สร้างโปรเจกต์"
    ),
    "setup.create": "สร้างโปรเจกต์",
    "setup.open": "เปิดโปรเจกต์เดิม",
    "setup.later": "ภายหลัง",
    "setup.rom": "ROM BIN ต้นฉบับ",
    "setup.workspace": "โฟลเดอร์ Workspace",
    "setup.invalid_rom": "ROM ที่เลือกไม่ใช่รุ่น USA ที่รองรับ",
    "setup.exists": "มีโปรเจกต์อยู่ใน workspace นี้แล้ว กรุณาเปิดโปรเจกต์เดิม",
}


CATALOGS = {
    UiLanguage.ENGLISH: ENGLISH,
    UiLanguage.THAI: THAI,
}


def text(language: UiLanguage, key: str, **values: object) -> str:
    template = CATALOGS.get(language, ENGLISH).get(key, ENGLISH.get(key, key))
    return template.format(**values)


def ascii_number(value: int) -> str:
    return f"{value:,}"
