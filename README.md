# HM BTN Mod Tool

เครื่องมือสำหรับแก้ไข **Harvest Moon: Back to Nature (USA)** บน Windows
โปรเจกต์นี้เริ่มจากงานแปลภาษาไทย แต่โครงสร้างถูกออกแบบให้รองรับงานม็อดส่วนอื่น
เช่น ฟอนต์ กราฟิก และ patch ของตัวเกม

Repository นี้มีเฉพาะซอร์สโค้ด ไม่มี ROM ไม่มีไฟล์ที่ดึงออกมาจากเกม
และไม่มีงานแปลสำเร็จรูป ผู้ใช้ต้องมีแผ่นหรือ disc image ที่ได้มาอย่างถูกต้องเอง

## ทำอะไรได้บ้าง

- ดึงข้อความบทสนทนา เมนูระบบใน `SLUS_011.15` และข้อความใน overlay
  ออกมาเป็น CSV แล้วนำกลับไปสร้างเกมได้
- แก้คำแปลผ่าน GUI พร้อม undo/redo, validation และระบบสำรองไฟล์
- ค้นหาคำภาษาไทยแบบตัดคำ และไฮไลต์ตำแหน่งที่พบ
- ใส่ฟอนต์ภาษาไทยและดูตัวอย่างก่อน build
- สแกน ดูตัวอย่าง และ export กราฟิกที่โปรแกรมรู้จัก
- import กราฟิกกลับเข้าเกมเฉพาะ format ที่ผ่านการทดสอบแล้ว
- สร้าง BIN/CUE ชุดใหม่โดยไม่เขียนทับ ROM ต้นฉบับ
- สร้าง VCDIFF patch สำหรับแจกจ่ายโดยไม่ต้องแจกไฟล์เกม

มีทั้งหน้าต่าง GUI สำหรับใช้งานทั่วไป และ CLI สำหรับงานที่ต้องการทำซ้ำหรือ
นำไปต่อกับ script

## ขอบเขตปัจจุบัน

เวอร์ชัน `1.0.0` รองรับเฉพาะเกมโซน USA ที่มี SHA-256 ต่อไปนี้:

```text
41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de
```

ROM คนละ revision หรือไฟล์ที่ถูกแก้มาก่อนจะไม่ผ่านการตรวจสอบ

กราฟิกบางรายการจะแสดงสถานะ `candidate-readonly` รายการเหล่านี้ดูตัวอย่างและ
export ได้ แต่ยัง import กลับไม่ได้จนกว่าจะพิสูจน์การ encode แบบ round-trip
และทดสอบใน emulator ครบ

## ดาวน์โหลด

ดาวน์โหลด `HM_BTN_Mod_Tool_Windows_x64.zip` จากหน้า
[Releases](../../releases/latest) แล้วแตก ZIP ทั้งโฟลเดอร์ จากนั้นเปิด:

```text
HM_BTN_Mod_Tool_GUI.exe
```

Portable release ไม่ต้องติดตั้ง Python รองรับ Windows 10/11 แบบ 64-bit

ถ้ายังไม่มีไฟล์ในหน้า Releases สามารถรันจาก source ตามหัวข้อ
[Development](#development) ได้

## เริ่มโปรเจกต์ใหม่

1. เปิด `HM_BTN_Mod_Tool_GUI.exe`
2. เลือก BIN ของเกมเวอร์ชัน USA
3. เลือกโฟลเดอร์ว่างสำหรับ workspace
4. เปิดหน้า **Text** แล้ว extract ข้อความ
5. แก้ `translation_th`, `status` และ `note` จากในตาราง
6. กด Save แล้ว Validate ก่อน build
7. เปิดหน้า **Build** เพื่อสร้าง BIN/CUE และ VCDIFF patch

โปรแกรมไม่แก้ ROM ต้นฉบับ งานทั้งหมดอยู่ใน workspace ที่เลือก
ไฟล์สำรองและ recovery draft จะอยู่ในโฟลเดอร์ `.hm-btn` ของ workspace

อย่าย้ายเฉพาะไฟล์ `hm-btn-project.json` ออกจาก workspace เพราะ path ของ CSV,
font profile และ graphics manifest อ้างอิงจากตำแหน่งไฟล์โปรเจกต์

### ข้อความ UI ที่มีพื้นที่จำกัด

ข้อความจาก `SLUS_011.15` และ overlay บางรายการต้องอยู่ในช่องขนาดเดิมของเกม
หลัง Validate ตารางจะแสดง `Length` ในรูปแบบ `ใช้จริง/ความจุ` และทำสีแดงกับ
แถวที่ยาวเกิน

เปิด **Issues only** เพื่อดูเฉพาะรายการที่ต้องแก้ แล้วลดความยาว
`translation_th` โดยรักษา `{NL}` และ control token รูปแบบ `{XXXX}` ไว้
กด Save และ Validate อีกครั้งก่อน Build

## ใช้งานผ่าน CLI

หลังติดตั้ง package แล้ว ดูคำสั่งทั้งหมดได้ด้วย:

```powershell
hm-btn --help
```

ตัวอย่าง workflow:

```powershell
hm-btn rom inspect "D:\Games\HM_BTN_USA.bin"
hm-btn project init "D:\Games\HM_BTN_USA.bin" "D:\Mods\hm-btn-th"
hm-btn text extract "D:\Mods\hm-btn-th\hm-btn-project.json"
hm-btn graphics scan "D:\Mods\hm-btn-th\hm-btn-project.json"
hm-btn project validate "D:\Mods\hm-btn-th\hm-btn-project.json"
hm-btn project build "D:\Mods\hm-btn-th\hm-btn-project.json"
```

คำสั่งเก่าจากเวอร์ชัน `0.5.x` ดูได้ที่
[CLI migration guide](docs/CLI_MIGRATION.md)

## Development

ต้องใช้ Python 3.11 ขึ้นไป

```powershell
git clone https://github.com/Suphanat1722/hm-btn-mod-tool.git
cd hm-btn-mod-tool
python -m pip install -e ".[dev]"
```

เปิด GUI:

```powershell
hm-btn-gui
```

รัน tests ที่ไม่ต้องใช้ ROM:

```powershell
python -m pytest -m "not rom"
ruff format --check .
ruff check .
```

Integration tests ที่ใช้ ROM จะถูก skip ตามปกติ ถ้าต้องการรันให้วาง BIN
ที่รองรับไว้ในโฟลเดอร์ `ROM` ซึ่งอยู่ระดับเดียวกับ repository แล้วใช้:

```powershell
python -m pytest -m rom
```

ห้าม commit ROM, workspace, translation CSV, generated patch หรือไฟล์ใน
`build/` และ `dist/`

## โครงสร้างโค้ด

```text
src/hm_btn_tool/
├── application/   use cases ของโปรเจกต์
├── domain/        กฎและข้อมูลที่ไม่ผูกกับ UI
├── features/      text, font, graphics และ patching
├── ui/            Qt models, widgets และหน้าต่างหลัก
├── cli.py         command-line interface
├── disc.py        อ่านและเขียน Mode 2 BIN
└── project.py     project schema และ path resolution
```

รายละเอียดเพิ่มเติม:

- [Architecture](docs/ARCHITECTURE.md)
- [Project format](docs/PROJECT_FORMAT.md)
- [Contributing](CONTRIBUTING.md)
- [Publishing](docs/PUBLISHING.md)
- [Security policy](SECURITY.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)

## สร้าง Portable release

```powershell
python -m pip install -e ".[dev,release]"
powershell -ExecutionPolicy Bypass -File scripts/build_portable.ps1
powershell -ExecutionPolicy Bypass -File scripts/verify_release.ps1 `
  -Archive dist/HM_BTN_Mod_Tool_Windows_x64.zip
```

เมื่อ push tag รูปแบบ `v*` GitHub Actions จะรัน tests, build โปรแกรมบน Windows,
ตรวจว่า ZIP ไม่มีข้อมูลเกมปะปน แล้วแนบ ZIP กับ SHA-256 ไว้ใน GitHub Releases

## License

ซอร์สโค้ดใช้ [MIT License](LICENSE)

HM BTN Mod Tool เป็นโปรเจกต์ของชุมชนและไม่มีความเกี่ยวข้องกับผู้พัฒนา
ผู้จัดจำหน่าย หรือเจ้าของลิขสิทธิ์ของเกม รายละเอียด license ของ dependency
และฟอนต์ที่รวมมากับโปรแกรมอยู่ใน
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
