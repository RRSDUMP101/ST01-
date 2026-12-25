# RRS Part List Studio

แอปพลิเคชันเดสก์ท็อป **Windows / macOS** สำหรับจัดทำ **Part List (BOM)** จากแบบ 2D ของ **ZWCAD (ZW2D)**
แล้วเชื่อมกับ **สโตร์ / คลังสินค้า / ฝ่ายผลิต** และ **Google Sheets**

![ภาพรวม](docs/screenshots/1_dashboard.png)

## ทำอะไรได้

| | นำเข้า | ส่งออก |
|---|---|---|
| **ZWCAD (ZW2D)** | แบบ `.dwg` / `.dxf` – อ่าน Title Block, ตาราง BOM (ACAD_TABLE หรือเส้น+ข้อความ), รูปคลี่ → น้ำหนัก/ระยะตัด, **รหัส/ชื่อ/ความหนา/จำนวนรายชิ้น** จากป้ายที่รูปคลี่ (`RRS-T-001` / `เฟรมบน` / `t3` / `16 ชิ้น`) พร้อมปรับความหนา (ตามแบบ / กำหนดเอง), **ซ้าย/ขวา** จากตำแหน่งที่วาง (คู่ในแนวนอน: ฝั่งซ้าย = L, ฝั่งขวา = R), บล็อกชิ้นส่วนมาตรฐาน · ไฟล์ CSV/TXT/Excel จาก `TABLEEXPORT` / Data Extraction | ตาราง Part List เป็น `.dxf` (และ `.dwg` เมื่อมี ODA File Converter) สำหรับ `INSERT` ลงแบบ · BOM `.csv/.xlsx` หัวตารางอังกฤษสำหรับ Data Link |
| **Google Sheets** | Part List, สต็อกสโตร์ | Part List, สต็อก, ผลตรวจวัตถุดิบ |
| **Excel / CSV** | BOM, สต็อกสโตร์ (Excel/CSV รองรับภาษาไทย UTF-8 และ TIS-620) | Part List ภาษาไทยพร้อมหัวงาน, ผลตรวจวัตถุดิบ, ใบขอซื้อ (ร่าง), ทะเบียนแบบ |

| **Express** | ทะเบียนสินค้า/ยอดคงเหลือ (Excel/CSV), รายงานแบบข้อความ (.txt) | ร่าง PD จ่ายวัตถุดิบเพื่อผลิต, ร่างใบขอซื้อ, สินค้าใหม่สำหรับเปิดรหัส |
| **ไฟล์ของบริษัท** | 7. Parts List All Model (แบบกระบะ + รูป, สต๊อกเหล็ก, อะไหล่กระบะ), 10. นับสต๊อค (.xls) | ไฟล์รูปแบบเดียวกัน (พร้อมรูป), ใบจ่ายเหล็ก |

นอกจากนี้: คลังแบบกระบะมาตรฐานพร้อมรูป, หลายแหล่งสต็อกพร้อมกัน, **สต็อกเหล็ก** (ไฟล์ทะเบียนเหล็ก: หนา กว้าง ยาว กก./แผ่น + ยอดจาก Express / คิวเลเซอร์ใช้ / เหลือหลังตัด), **ตารางเทียบรหัส** (Express ↔ รหัสนับสต็อก),
ตรวจวัตถุดิบเทียบสต็อก × จำนวนคัน (เหล็กแผ่นคิดเป็นจำนวนแผ่น) – **รหัสในแบบไม่ตรงกับสต็อกก็จับคู่ให้อัตโนมัติ**:
อ่านรหัสทีละหลัก (`RRS-T-039` = Toyota ชิ้น 039 → `RRS-A-039-NO1-PR`, A = ทุกยี่ห้อ) แล้วจากชื่อชิ้นส่วน
(เลขชิ้นส่วน รุ่น ความสูงคอก ความยาว ซ้าย/ขวา – รวมข้างจากตำแหน่งที่วางในแบบ) และตรวจให้ทันทีเมื่อนำเข้าไฟล์สต็อก, อัปเดตสถานะ *พร้อม / ขาด / รอสั่งซื้อ* กลับเข้า Part List,
เทียบยอด Express ↔ Google Sheet, ทะเบียนแบบพร้อมสถานะ, บันทึกงานเป็นไฟล์ `.rrspl`

ระบบงานผลิต / สโตร์ ([docs/PRODUCTION_SYSTEM.md](docs/PRODUCTION_SYSTEM.md)):
1. **เลือกรุ่นย่อย** (รุ่นรถ / คอก 84-80-60-40 / ความยาว) ตอนสร้าง Part List หรืองานผลิตจากแบบกระบะ → ได้รหัส Express ทันที
2. **ควบคุมการตั้งรหัส** – ตรวจรหัส Express ที่ผิดรูปแบบ, ตั้งรหัสใหม่ตามกฎเดียวกัน กันรหัสซ้ำ
3. **ใบเบิก/รับ** PD · OU · FR · RR · AJ จากแบบ × จำนวนคัน พร้อม **ประวัติการเคลื่อนไหว** (บัตรสินค้า) และร่างสำหรับคีย์ Express
4. **งานผลิต (SO)** – ติดตามรายชิ้น รอตัด → รอพับ → รอเหยียบปิด → รอเชื่อม → เสร็จ · **ความพร้อมประกอบ** ต่อกลุ่ม ·
   **ใบงาน QR** (A6) · ใบจัดชุด · สแกนใบงานด้วยเครื่องสแกน USB
5. **ตัดเหล็ก / เลเซอร์** จากรูปคลี่ใน DWG – คลังรูปคลี่ตามรหัส → ตัดตามงานผลิตที่เปิดอยู่ → ตรวจก่อนตัด →
   โปรแกรมตัด LC… → ไฟล์ DXF สำหรับเครื่องเลเซอร์ + ใบสั่งตัด → คิวเลเซอร์ → บันทึกตัดเสร็จ ([docs/LASER_CUTTING.md](docs/LASER_CUTTING.md))
6. **Min / Max จากยอดใช้จริง** + เตือนสั่งซื้อ / ใบขอซื้อตามจุดสั่งซื้อ
7. **เทียบ Rev.** แบบ / Part List – เพิ่ม ตัด จำนวน ขนาด วัสดุ รูปคลี่
8. **ชิ้นส่วนพร้อมประกอบ แยก 10 กลุ่มประกอบ** – สต็อก 6 ช่องต่อรหัส (พร้อม · จอง · ใช้ได้ · ระหว่างผลิต · จะได้ · ขาด),
   ตำแหน่งเก็บ, ป้าย QR ชั้นวาง
9. **ตรวจและแก้แบบก่อนส่งตัด** – ต่อมุมที่ต่อไม่สนิท ตัดเส้นเกิน ลบเส้นซ้ำ แยกเส้นพับ ลบตัวเลข `90` ที่ลืมลบ อัตโนมัติ ·
   ใส่ **Mark** (รหัส, เส้นพับ) · **Nest** (ระยะห่างตามความหนา, หมุนชิ้นที่วาดเอียง) · **Gap / micro-joint** ([docs/PRE_CUT_CHECK.md](docs/PRE_CUT_CHECK.md))
10. **แอปมือถือ Android · iPhone · iPad** (หน้า *มือถือ & AR* – สแกน QR บนจอแล้วใช้ได้เลย ผ่าน Wi-Fi ในโรงงาน ไม่ต้องลงแอปจาก Store · เปิด **ออนไลน์จากทุกที่** ได้ด้วยลิงก์ Cloudflare / Tailscale ที่คอมเปิดให้เอง)
    – ติดตามการผลิต: คิวสถานี บันทึกเสร็จ 2 แตะ บันทึกเสีย (ทำใหม่อัตโนมัติ) แจ้งปัญหา (Andon) ·
    **AR Inventory Scanning**: ส่องป้าย QR หลายใบพร้อมกัน เห็นสต็อก/สเปกลอยบนป้าย นับด้วยการแตะภาพหรือนับอัตโนมัติ → ใบปรับยอด AJ ·
    **AR-Guided Picking**: ลูกศรนำไปช่องที่ต้องหยิบตามใบจัดชุด ภาพ 3 มิติของชิ้นจากรูปคลี่ เตือนเมื่อหยิบผิดรุ่น/ผิดข้าง → ใบ PD
    ([docs/MOBILE_APP.md](docs/MOBILE_APP.md))

11. **ผู้ช่วย** (F1 บนคอม · ปุ่ม **?** บนมือถือ) – สอนผู้ใช้ใหม่ทีละขั้นโดยชี้ปุ่มจริงบนจอ ถามเป็นภาษาไทยได้ (*เบิกของยังไง*,
    *เสาหลังขวา 84 เหลือกี่ต้น*) ทำงานในเครื่องทั้งหมด ไม่ส่งข้อมูลออก
12. **งานวันนี้ของสโตร์** – รอยืนยัน รอหยิบ รอรับ ของขาด อยู่หน้าเดียว · **ค้นหาอัจฉริยะ** สลับคำได้ ไม่ต้องใส่ขีด
13. **ยอดแม่นและไม่ขาดของ** – **ทยอยนับสต็อก** วันละไม่กี่รายการตามช่องเก็บ · **แจ้งเตือน** งานขาดของ / ต่ำกว่า Min / PO เลยกำหนด ·
    **ติดตาม PO** ใบขอซื้อ → PO ใน Express → รับบางส่วน → ค้างรับ (คอมและมือถือ)
14. **แดชบอร์ดสโตร์** – ของค้างนาน ใช้บ่อย ยอดติดลบ ของเข้า/ออกรายเดือน ความคืบหน้าการนับ (คอมและมือถือ นับเป็นรายการและชิ้น ไม่มีมูลค่าเงิน) ·
    **มุมมองการ์ดพร้อมรูปชิ้นงาน** (ไม่มีรูปจริงใช้ภาพเสมือนจริง กดรูปเพื่อขยายและซูม) ·
    **รูปจริงคมชัด** ทั้งคอมและมือถือ: รูปเล็กหรือเบลอปรับให้คมขึ้นเองในเครื่อง (รูปเดิมไม่ถูกแก้ กด *ดูรูปเดิม* ได้) หรือดึงรูปขนาดเต็มจากไฟล์ต้นฉบับ · เบิก / รับ / นับ / ขอซื้อได้จากการ์ด · **ค้นหาด้วยเสียง** บนมือถือ (*อาร์อาร์เอส ที ศูนย์สองสอง* → RRS-T-022)

รายละเอียดการวิเคราะห์ระบบ DWG ↔ สโตร์ ↔ ผลิต: [docs/DWG_INTEGRATION.md](docs/DWG_INTEGRATION.md)
การเชื่อม Express / Google Sheet / ไฟล์ Excel ของบริษัท: [docs/EXPRESS_INTEGRATION.md](docs/EXPRESS_INTEGRATION.md) · คีย์เข้า Express อัตโนมัติ: [docs/EXPRESS_AUTOMATION.md](docs/EXPRESS_AUTOMATION.md) · สิทธิ์และความปลอดภัย: [docs/SECURITY.md](docs/SECURITY.md)
การออกแบบหน้าจอ: [docs/UI_DESIGN.md](docs/UI_DESIGN.md)
ปรับเมนูให้เป็นเส้นทางงานเดียว 6 ขั้น + ปุ่มขั้นต่อไป: [docs/UI_FLOW_REDESIGN.md](docs/UI_FLOW_REDESIGN.md)
ระบบสต็อกชิ้นส่วนรอประกอบ + การผลิตถึงประกอบ (กลุ่มประกอบ, ใบงาน QR, ความพร้อมประกอบ – ระยะ 1 ทำแล้ว): [docs/STOCK_PRODUCTION_DESIGN.md](docs/STOCK_PRODUCTION_DESIGN.md)
จากแบบ DWG สู่เครื่องตัดเลเซอร์: [docs/LASER_CUTTING.md](docs/LASER_CUTTING.md)
แอปมือถือ (ติดตามการผลิต · AR นับสต็อก · หยิบของนำทางด้วย AR): [docs/MOBILE_APP.md](docs/MOBILE_APP.md)
คอมหลายเครื่องใช้ข้อมูลชุดเดียวกัน (เครื่องหลัก + คอมเครื่องอื่น): [docs/MULTI_PC.md](docs/MULTI_PC.md)
ตรวจและแก้แบบก่อนส่งตัด · Mark · Nest · Gap: [docs/PRE_CUT_CHECK.md](docs/PRE_CUT_CHECK.md)

## ติดตั้ง / รัน

### ดาวน์โหลดรุ่นล่าสุด (ลิงก์ถาวร ไม่ต้องล็อกอิน)
| เครื่อง | ไฟล์ |
|---|---|
| Windows ไม่ต้องติดตั้ง | [RRS-PartListStudio-Portable.exe](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-Portable.exe) · [zip รหัส `rrs`](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-Portable-password-rrs.zip) |
| Windows แบบติดตั้ง | [RRS-PartListStudio-Setup.exe](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-Setup.exe) |
| Mac ชิป Intel | [.dmg](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-macOS-x64.dmg) · [.zip](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-macOS-x64.zip) |
| Mac ชิป Apple (M1 ขึ้นไป) | [.dmg](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-macOS-arm64.dmg) · [.zip](https://github.com/rrsdump101/st01-/releases/latest/download/RRS-PartListStudio-macOS-arm64.zip) |

**อัปเดตเองอัตโนมัติ:** ทุกครั้งที่ push เข้าสาขาหลักและผ่านการทดสอบทั้งหมด GitHub จะสร้างรุ่นใหม่ (`0.1.<เลขรอบ>`) ให้เอง
โปรแกรมที่เปิดอยู่ตรวจทุก 3 ชั่วโมง ดาวน์โหลดเบื้องหลัง ลองเปิดรุ่นใหม่ก่อน แล้วติดตั้งตอนปิดโปรแกรม
ถ้ารุ่นใหม่เปิดไม่ขึ้นจะกลับมารุ่นเดิมให้เอง ปิดหรือสั่งเองได้ที่ *ตั้งค่า › อัปเดตโปรแกรม*
(repo ต้องเป็น public ถ้าเปลี่ยนเป็น private โปรแกรมจะดาวน์โหลดรุ่นใหม่ไม่ได้)

### ติดตั้งบน Windows (แนะนำ)
1. ดาวน์โหลด **`RRS-PartListStudio-Setup.exe`** จากตารางด้านบน
2. ดับเบิลคลิก → Next → Install
   (ไม่ต้องใช้สิทธิ์ Administrator · ถ้า Windows SmartScreen เตือน ให้กด *More info → Run anyway* เพราะโปรแกรมยังไม่ได้ลงลายเซ็นดิจิทัล)
3. เปิดโปรแกรมจากไอคอน **RRS Part List Studio** บนเดสก์ท็อปหรือเมนู Start

ตัวติดตั้งมี **ตัวแปลง DWG (LibreDWG dwg2dxf)** ในตัว จึงเปิดไฟล์ `.dwg` ได้ทันที
(ถ้าติดตั้ง ODA File Converter ไว้ด้วย โปรแกรมจะเลือกใช้ ODA ก่อน) · ดับเบิลคลิกไฟล์งาน `.rrspl` จะเปิดในโปรแกรมให้อัตโนมัติ

แบบไม่ต้องติดตั้ง:
* **`RRS-PartListStudio-Portable.exe`** – ไฟล์ .exe ไฟล์เดียว ดับเบิลคลิกได้เลย (เปิดครั้งแรกช้ากว่าปกติเล็กน้อย)
* `RRS-PartListStudio-Windows-x64` (ในหน้า Actions › Artifacts ไม่อัปเดตเอง) – โฟลเดอร์โปรแกรม: **คลิกขวาที่ zip → Extract All ก่อน** แล้วเปิด `RRS Part List Studio.exe`
  (ถ้าเปิดจากใน zip โดยตรงจะขึ้น *Failed to load Python DLL … python312.dll*)

### ติดตั้งบน macOS (macOS 11 Big Sur ขึ้นไป)
1. ดาวน์โหลด `.dmg` จากตารางด้านบนให้ตรงกับเครื่อง (ดูชิปได้ที่เมนู  → About This Mac)
2. ดับเบิลคลิกไฟล์ `.dmg` → **ลากไอคอน RRS Part List Studio ไปวางที่ Applications**
   (ใน `.dmg` มีไฟล์ *วิธีเปิดครั้งแรก (อ่านก่อน).txt* ภาษาไทย)
3. เปิดครั้งแรก: แอปยังไม่ได้ลงทะเบียนนักพัฒนากับ Apple macOS จึงจะเตือน ให้ทำอย่างใดอย่างหนึ่ง
   * คลิกขวาที่แอปใน Applications → **Open** → **Open**
   * หรือ macOS 15 ขึ้นไป: เปิดแล้วกด Done → **System Settings → Privacy & Security** → เลื่อนลง กด **Open Anyway**
   * ถ้าขึ้นว่า "is damaged": เปิด Terminal แล้วพิมพ์ `xattr -cr "/Applications/RRS Part List Studio.app"`
4. ครั้งต่อไปเปิดจาก Launchpad หรือ Applications ได้ตามปกติ

ตัว macOS มี **ตัวแปลง DWG (LibreDWG dwg2dxf)** ในตัวเหมือน Windows จึงเปิดไฟล์ `.dwg` ได้ทันที
(แบบไม่ต้องติดตั้ง: ดาวน์โหลด `RRS-PartListStudio-macOS-arm64` / `-x64` เป็น zip ที่มี `.app` อยู่ข้างใน)

สาขาอื่นที่ไม่ใช่สาขาหลักสร้างเฉพาะ Windows และไม่ออกรุ่นใหม่ (ต้องการ macOS: **Actions → test-and-build → Run workflow**)

### รันจากซอร์สโค้ด (ต้องมี Python 3.10+)
* Windows: ดับเบิลคลิก `scripts\run_windows.bat`
* macOS: ดับเบิลคลิก `scripts/run_macos.command`
* หรือ: `pip install -e .` แล้วพิมพ์ `partlist-studio`

### Build เอง
* Windows: `scripts\build_windows.bat` → `dist\RRS Part List Studio\RRS Part List Studio.exe`
* macOS: `scripts/build_macos.sh` → `dist/RRS Part List Studio.app` (สร้างตัวแปลง DWG ให้ด้วย ใช้เวลาครั้งแรกไม่กี่นาที)
  ใช้ Python 3.12 · ติดตั้ง PySide6 6.7.3 / numpy ที่สร้างสำหรับ macOS 11 (`scripts/macos_deps.sh`) แล้วตรวจด้วย
  `tools/macho_min_os.py` ว่าทุกไฟล์ในแอปเปิดได้บน macOS 11 – รุ่นใหม่ของ PySide6 เปิดได้เฉพาะ macOS รุ่นใหม่มาก

### อ่านไฟล์ DWG
DWG เป็นรูปแบบปิด ต้องแปลงเป็น DXF ก่อนอ่าน: ตัวติดตั้ง Windows และ macOS มี LibreDWG ในตัวแล้ว ·
ใช้ **[ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)** (ฟรี, แม่นยำกว่า) ได้ โดยกด *ค้นหาอัตโนมัติ* ในหน้า **ตั้งค่า** ·
หรือใน ZWCAD ใช้ *Save As → DXF* แล้วนำเข้า DXF โดยตรง
LibreDWG เป็นซอฟต์แวร์ GPLv3 (ไฟล์สัญญาอนุญาตอยู่ในโฟลเดอร์ `libredwg` ของโปรแกรม)

### Google Sheets
1. Google Cloud Console → เปิด *Google Sheets API* และ *Google Drive API*
2. เลือกอย่างใดอย่างหนึ่ง
   * **Service Account** (แนะนำสำหรับเครื่องสำนักงาน): สร้าง key JSON แล้ว **แชร์ Google Sheet ให้อีเมล Service Account** (ผู้แก้ไข)
   * **OAuth Client (Desktop app)**: ดาวน์โหลด JSON – ครั้งแรกจะเปิดเบราว์เซอร์ให้ล็อกอิน
3. หน้า **Google Sheets** ในโปรแกรม → เลือกไฟล์ JSON → วางลิงก์ชีต → *ทดสอบการเชื่อมต่อ*

อย่า commit ไฟล์ credentials เข้า Git (`.gitignore` กันไว้แล้ว)

## ขั้นตอนใช้งาน

0. ครั้งแรก: นำเข้า **7. Parts List All Model** (หน้า แบบกระบะ), **10. นับสต๊อค** (หน้า สโตร์) และไฟล์จาก **Express**
   แล้วสร้าง **ตารางเทียบรหัส** (หน้า Express) – ข้อมูลถูกเก็บไว้ในเครื่อง ใช้ต่อได้ทุกงาน
   · นำเข้า *รายงานรายละเอียดสินค้า (STMASR0200)* แล้วกด **ใช้รหัส Express กับแบบกระบะ** / **Parts List All Model (รหัส Express)**
1. **ภาพรวม** – กรอก SO, ลูกค้า, รุ่นรถ, แบบงาน, จำนวนคันที่ผลิต · หรือเลือก **แบบกระบะ** → สร้าง Part List จากแบบ
2. **นำเข้าแบบ DWG/DXF** (เลือกหลายไฟล์ หรือ ลากไฟล์มาวาง) → ตรวจรายการที่อ่านได้ ติ๊กเลือก แก้ไข → *เพิ่มเข้า Part List*
3. **Part List** – แก้ไขแถวสีแดง/เหลือง (ไม่มีรหัส/ชื่อ, จำนวน 0, ไม่ระบุวัสดุ, รหัสซ้ำ)
4. **สโตร์ / คลังสินค้า** – นำเข้าไฟล์สต็อกล่าสุดของสโตร์ (หรือดึงจาก Google Sheet) → *ตรวจวัตถุดิบเทียบสต็อก*
   → *อัปเดตสถานะใน Part List* → *ส่งออกใบขอซื้อ (ร่าง)* ให้จัดซื้อ
5. **ส่งต่อ** – ส่ง Part List / ผลตรวจขึ้น Google Sheet, ส่งออก Excel ให้ฝ่ายผลิต, ส่งออกตาราง DXF กลับไปวางในแบบ ZWCAD
6. **บันทึก** (`Ctrl/⌘+S`) เป็นไฟล์ `.rrspl`

ไฟล์ตัวอย่างอยู่ใน `samples/` (สร้างใหม่ได้ด้วย `python tools/make_samples.py`)

## โครงสร้างโปรเจกต์

```
src/partlist_studio/
  core/            ตรรกะทั้งหมด (ไม่ขึ้นกับหน้าจอ ทดสอบได้)
    models.py        Part, PartList, ข้อมูลงาน, ทะเบียนแบบ
    dwg_io.py        DWG→DXF, อ่าน Title Block/BOM/รูปคลี่, ส่งออกตาราง DXF/DWG
    steel.py         สต็อกเหล็ก: แผ่น/เส้น/ท่อ ขนาด น้ำหนัก ยอด คิวเลเซอร์ใช้ เหลือหลังตัด
    sides.py         ซ้าย/ขวา จากตำแหน่งที่วางในแบบ (คู่ในแนวนอน: ฝั่งซ้าย = L, ฝั่งขวา = R)
    partlist_io.py   นำเข้า/ส่งออกตาราง (ZWCAD TABLEEXPORT, Excel, CSV)
    mapping.py       จับคู่หัวตาราง ไทย/อังกฤษ/จีน → ช่องข้อมูล
    stock.py         สต็อกสโตร์, ตรวจวัตถุดิบ, ใบขอซื้อ
    express.py       Express: รายงานข้อความ/รายละเอียดสินค้า (STMASR0200), ร่าง PD/สินค้าใหม่, เทียบยอด, ตรวจรหัส
    express_codes.py ให้แบบกระบะใช้รหัสเต็มใน Express (ชื่อ + รุ่น + ความสูงคอก + ซ้าย/ขวา), เลือกรุ่นย่อย
    code_rules.py    กฎรหัสสินค้า: ตรวจรหัส Express ที่ผิดรูปแบบ, ตั้งรหัสใหม่
    movements.py     ใบเบิก/รับ (PD OU FR RR AJ) และประวัติการเคลื่อนไหวสินค้า
    production.py    งานผลิต (SO): สถานะรายชิ้นตามขั้นตอน, เอกสารของงาน, วัตถุดิบต่อชิ้น
    nesting.py       วางแผนตัดแผ่นเหล็กจากรูปคลี่ (MaxRects), Excel + DXF
    laser.py         ตัดเลเซอร์: คลังรูปคลี่, สิ่งที่ต้องตัดจากงานผลิต, ตรวจก่อนตัด, โปรแกรมตัด/คิว, ไฟล์ DXF สำหรับเครื่อง
    catalog.py       ประเภทสินค้า, 10 กลุ่มประกอบ, สต็อก 6 ช่อง, ความพร้อมประกอบ, ใบจัดชุด, ใบงาน, ป้ายชั้นวาง
    qr.py            ข้อความใน QR ของใบงาน/ป้ายชั้นวาง/ป้ายตำแหน่ง และการอ่านกลับ
    mobile.py        แอปมือถือ: สิ่งที่มือถืออ่าน/บันทึก (คิวสถานี เสีย ปัญหา สแกน นับ หยิบ → AJ/PD), เครื่องที่จับคู่
    express_po.py    อ่าน PO จากโฟลเดอร์ข้อมูล Express (อ่านอย่างเดียว) · purchasing.py ใบขอซื้อ → PO → ค้างรับ
    cycle_count.py   ทยอยนับสต็อก: เลือกรายการของวัน จำการนับล่าสุด · mobile_care.py ใช้บนมือถือและคอม
    mobile_store.py  งานสโตร์บนมือถือ: ตำแหน่งเก็บ ยืนยัน · store_today.py งานวันนี้ของสโตร์
    assistant.py     ผู้ช่วย: หัวข้อ ขั้นตอน ตอบคำถามภาษาไทย · smart_search.py ค้นหาสลับคำ/ไม่สนขีด
    mobile_server.py เซิร์ฟเวอร์ HTTPS ของแอปมือถือ + หน้าติดตั้งใบรับรอง
    shelf.py         ข้อมูลทั้งหมดเป็นระเบียน: เทียบ รับการเปลี่ยนจากคอมเครื่องอื่น เขียนไฟล์
    pc_api.py        เครื่องหลัก: คำขอจากคอมเครื่องอื่น · pc_devices.py เครื่องที่เชื่อมและเซสชัน
    pc_client.py     คอมเครื่องอื่น: เชื่อมและส่งซ้ำอย่างปลอดภัย · joining.py เก็บข้อมูลเดิมก่อนเชื่อม
    cancelled_docs.py ใบที่ยกเลิกแล้วแต่ใบงานยังนับ · ports.py พอร์ต · awake.py กันเครื่องหลักหลับ
    tunnel.py        ลิงก์ออนไลน์ของแอปมือถือ (cloudflared: ลิงก์ชั่วคราว / โทเคน · หรือลิงก์ของเอง)
    certs.py         ใบรับรองของเครื่องนี้ (HTTPS ในโรงงาน) · store_map.py ผังสโตร์ + ทิศไปยังช่อง (AR)
    replenish.py     Min / Max จากยอดใช้จริง, เตือนสั่งซื้อ
    revision.py      เทียบ Rev. แบบ / Part List
    item_form.py     ฟอร์มทะเบียนสินค้า Express (Excel/Google Sheet พร้อมสูตร)
    partlist_express.py  Parts List All Model (รหัส Express) – ทุกแบบ + รูป + ฟอร์มเปิดรหัสใหม่
    company_files.py ไฟล์ Excel ของบริษัท (แบบกระบะ+รูป, นับสต๊อค, สต๊อกเหล็ก, อะไหล่กระบะ)
    xref.py          ตารางเทียบรหัสระหว่างระบบ
    gsheets.py       Google Sheets (gspread)
    tabular.py       อ่าน/เขียน CSV/TXT/XLSX/XLS
  ui/              หน้าจอ PySide6 (Qt)
  resources/mobile/ แอปมือถือ (เว็บแอป Preact + AR: อ่าน QR, ติดตามป้าย, ภาพ 3 มิติ, นับอัตโนมัติ)
tests/             pytest (core + UI แบบ headless)
packaging/         PyInstaller spec + ไอคอน
scripts/           รัน/build บน Windows, macOS
docs/              การออกแบบ UI, การวิเคราะห์ระบบ DWG, ภาพหน้าจอ
```

## พัฒนา

```
pip install -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen python -m pytest      # Linux/CI ไม่มีจอ
python tools/screenshots.py                      # อัปเดตภาพหน้าจอใน docs/
```
