# ฟอนต์มาตรฐานของเอกสาร RRS

- **Sarabun** – เนื้อหา ตาราง หมายเหตุ (400 · 400 italic · 600 · 700)
- **Kanit** – หัวเรื่อง h1–h4 และเลขในวงกลมบนภาพ 3D (400 · 500 · 600)
- ไฟล์ woff2 ชุดภาษาไทย + ละติน จาก @fontsource 5.3.1 (Google Fonts) · สัญญาอนุญาต SIL OFL 1.1 (`OFL-Sarabun.txt`, `OFL-Kanit.txt`) ใช้และแจกจ่ายในเอกสารได้
- `fonts.css` ถูกใส่ใน `<style>` ของทุกเล่มผ่าน `warranty_booklet/common.py` (`FONTS`) และอ้างไฟล์ด้วย `../fonts/` จาก `docs/<เล่ม>/booklet.html`
- สัญลักษณ์ที่ Sarabun/Kanit ไม่มี (❶ ✓ ✕ ≥ ⚠) ใช้ฟอนต์สำรอง Noto Sans Thai / Noto Sans / DejaVu ตามลำดับ
