# Transport Distance (ระบบคำนวณและพิมพ์เส้นทางขนส่งวัสดุ 10 จุด)

เว็บแอปพลิเคชันสำหรับเปิดเส้นทาง Google Maps และพิมพ์เอกสารเส้นทางขนส่งวัสดุทั้ง 10 จุด (5 กลุ่ม) เป็นไฟล์ PDF รวม 10 หน้า (A4 แนวนอน) พร้อมไฟล์สรุประยะทาง Excel (`.csv`) อัตโนมัติ

> พัฒนาโดย: นายมานิตย์ ชูศรีจันทร์ ตำแหน่ง วิศวกรโยธาชำนาญการ

## โครงสร้างไฟล์

- `index.html` — หน้าเว็บหลัก (Modern Dark UI)
- `Logo_SBPAO.png` — โลโก้หน่วยงาน
- `pdf_helper.py` — โปรแกรม Python Backend (`127.0.0.1:8787`) สำหรับเปิด Google Maps ด้วย Playwright, บันทึก PDF รวม 10 หน้า และสรุประยะทางเป็นไฟล์ `.csv`
- `Start_PDF_Helper.bat` — สคริปต์สำหรับรัน `pdf_helper.py` ผ่าน Python
- `requirements.txt` — ไลบรารีที่ต้องใช้สำหรับการรันหรือ Build `.exe`
- `Transport_PDF_Helper.exe` — ไฟล์โปรแกรมสำเร็จรูปสำหรับ Windows (แนะนำให้อัปโหลดแนบใน **GitHub Releases**)

## ฟีเจอร์หลัก

1. **เปิดลิงก์ Google Maps (10 จุด)** — เปิดลิงก์เส้นทาง Google Maps ครบทุก Route จากแหล่งวัสดุและจุดอ้างอิงทั้ง 10 จุดไปยังพิกัดปลายทาง
2. **พิมพ์เส้นทางทั้ง 10 จุด (PDF)** — เชื่อมต่อกับ `Transport_PDF_Helper.exe` (`http://127.0.0.1:8787`) เพื่อเลือกโฟลเดอร์ปลายทาง, แสดงความคืบหน้า, บันทึกไฟล์ PDF รวม 1 ไฟล์ (10 หน้า A4 แนวนอน) คู่กับไฟล์ `.csv` สรุประยะทาง และสามารถคัดลอกตารางลง Google Sheets ได้ทันที

## วิธีใช้งานสำหรับผู้ใช้ทั่วไป (Windows)

1. ดาวน์โหลด `Transport_PDF_Helper.exe` จากหน้า [Releases](https://github.com/Manit-Ch/saraburi-transport/releases/latest) (หรือเปิดจากในโฟลเดอร์โปรแกรม)
2. ดับเบิลคลิกเปิด `Transport_PDF_Helper.exe` ทิ้งไว้
3. เปิด `index.html` (หรือหน้า GitHub Pages) วางพิกัดปลายทาง แล้วกดปุ่มที่ต้องการใช้งาน

## วิธีรันและ Build จากซอร์สโค้ด (สำหรับผู้พัฒนา)

```powershell
pip install -r requirements.txt
python pdf_helper.py
```

สร้างไฟล์ `.exe` เดี่ยวด้วย PyInstaller:

```powershell
pyinstaller --onefile --noconsole --name Transport_PDF_Helper pdf_helper.py
```
