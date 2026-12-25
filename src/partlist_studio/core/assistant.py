"""ผู้ช่วย: help for a person who has never used the program, on the PC and on the phone.

Ask in plain Thai ("เบิกของยังไง", "เสาหน้า 60 ขวา เหลือกี่ต้น", "วันนี้ต้องทำอะไร") and get a short answer with steps the
program can walk through, pointing at the real buttons. Everything is answered on this computer from the topics below
and the data of the program: no question and no company data goes out to any service.

A step names what to press: on the PC page / tab / target (the words on the button, "menu:…" for the menu bar, "@name"
for a field of the page), on the phone route / find (words on the screen, "css:…" for a field). The tests open every
page and check that each of them is really there, so the help cannot fall behind the program.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .digits import arabic
from .mobile_care import BUY_ROLES


@dataclass(frozen=True)
class Step:
    text: str
    page: str = ""
    tab: str = ""  # beginning of the tab's title
    target: str = ""
    route: str = ""
    find: str = ""


@dataclass(frozen=True)
class Topic:
    key: str
    title: str
    words: tuple[str, ...]  # what people call it; words with a space may stand apart in the question
    say: str
    pc: tuple[Step, ...] = ()
    phone: tuple[Step, ...] = ()
    related: tuple[str, ...] = field(default=())


S = Step
TOPICS: list[Topic] = [
    Topic("drawing", "นำเข้าแบบ DWG / DXF", ("นำเข้าแบบ", "เปิดแบบ", "ใส่แบบ", "dwg", "dxf", "zwcad", "autocad", "แบบ 2d", "เพิ่ม แบบ", "ไฟล์แบบ"),
          "โปรแกรมอ่านรหัส ชื่อ ความหนา และจำนวนจากไฟล์แบบให้เอง แล้วใส่ลงใน Part List",
          (S("กดปุ่มนี้แล้วเลือกไฟล์แบบ (เลือกหลายไฟล์ได้ หรือลากไฟล์มาวางบนหน้าต่าง)", "drawings", target="นำเข้าแบบ DWG/DXF"),
           S("ตรวจรายการที่อ่านได้ในหน้าต่างที่ขึ้นมา แล้วกด เพิ่มเข้า Part List", "drawings"),
           S("รายการทั้งหมดมาอยู่ที่หน้านี้ ตรวจและแก้ได้โดยดับเบิลคลิกที่ช่อง", "parts", target="ตรวจวัตถุดิบเทียบสต็อก")),
          related=("partlist", "job")),
    Topic("partlist", "ตรวจและแก้ Part List", ("part list", "partlist", "พาร์ทลิสต์", "รายการชิ้นส่วน", "แก้รายการ", "เพิ่มแถว", "ลบแถว", "ใส่วัสดุ", "เปลี่ยนวัสดุ"),
          "ดับเบิลคลิกที่ช่องเพื่อแก้ เลือกหลายแถวได้ด้วย Shift หรือ Ctrl",
          (S("ถ้ามีแถวที่ยังไม่มีวัสดุ เลือกแถวแล้วกดปุ่มนี้", "parts", target="เปลี่ยนวัสดุ"),
           S("เพิ่มรายการที่ไม่มีในแบบด้วยปุ่มนี้", "parts", target="+ เพิ่มแถว"),
           S("ใส่จำนวนคันที่ช่องนี้ ทุกหน้าจะคูณให้เอง", "dashboard", target="@build_qty"),
           S("ครบแล้วกดตรวจว่าของในสโตร์พอหรือไม่", "parts", target="ตรวจวัตถุดิบเทียบสต็อก")), related=("check", "job")),
    Topic("check", "ตรวจว่าวัตถุดิบพอไหม", ("วัตถุดิบ พอ", "ของพอไหม", "ของ พอ", "ตรวจวัตถุดิบ", "เทียบสต็อก", "ของขาด", "ขาดอะไร", "ขาดของ"),
          "โปรแกรมเทียบ Part List กับยอดในสโตร์ แล้วบอกว่าอะไรพอ อะไรขาด",
          (S("กดปุ่มนี้เพื่อตรวจ", "parts", target="ตรวจวัตถุดิบเทียบสต็อก"),
           S("ผลอยู่ที่นี่: เขียว = พอ แดง = ขาด", "stock", "ตรวจวัตถุดิบ"),
           S("ของที่ขาด ออกใบขอซื้อได้จากปุ่มนี้", "stock", "ตรวจวัตถุดิบ", "ส่งออกใบขอซื้อ")),
          (S("แตะ ขาด / ต่ำกว่า Min เพื่อดูเฉพาะของที่ต้องเพิ่ม", route="stock", find="ขาด / ต่ำกว่า Min"),), ("minmax", "job")),
    Topic("job", "เปิดงานผลิต (SO)", ("เปิดงาน", "สร้างงาน", "งานใหม่", "เปิด so", "งานผลิต", "ออกใบงาน", "สั่งผลิต"),
          "เปิดงานจาก Part List ที่เตรียมไว้ หรือเลือกจากแบบกระบะมาตรฐาน",
          (S("กดปุ่มนี้ แล้วเลือกว่าจะเปิดจาก Part List หรือจากแบบกระบะ", "production", target="+ เปิดงานผลิต"),
           S("ใส่เลขที่ SO ลูกค้า และกำหนดส่ง งานจะขึ้นในรายการด้านซ้าย", "production", target="@list"),
           S("พิมพ์ใบงานที่มี QR ให้หน้างานสแกนบันทึก", "production", "ชิ้นส่วน", "พิมพ์ใบงาน (QR)")),
          (S("ดูงานที่เปิดอยู่ได้ที่นี่ (เปิดงานใหม่ต้องทำที่คอม)", route="prod?tab=jobs"),), ("record", "laser")),
    Topic("record", "บันทึกว่าทำเสร็จแล้ว (ตัด พับ เชื่อม ทำสี)", ("บันทึกงาน", "ทำเสร็จ", "พับเสร็จ", "เชื่อมเสร็จ", "ทำสีเสร็จ", "ผ่านขั้น", "บันทึก พับ", "บันทึก เชื่อม", "บันทึกผลิต", "ส่งงาน"),
          "บันทึกจำนวนที่ผ่านแต่ละขั้น ชิ้นงานจะไปรอขั้นถัดไปให้เอง",
          (S("เลือกงานทางซ้าย", "production", target="@list"),
           S("เลือกชิ้นที่ทำเสร็จ แล้วกดปุ่มนี้ (ทำเสร็จบางส่วนให้กด บันทึกจำนวน…)", "production", "ชิ้นส่วน", "ผ่านขั้นถัดไป")),
          (S("เลือกชิ้นจากคิวของสถานี หรือสแกน QR บนใบงาน", route="prod", find="css:.queue-card"),
           S("ใส่จำนวน แล้วกดปุ่ม เสร็จ… ด้านล่าง", find="css:.sheet .btn-xl")), ("scrap", "ticket")),
    Topic("scrap", "บันทึกชิ้นเสีย", ("ชิ้นเสีย", "งานเสีย", "ทำเสีย", "ของเสีย", "พับผิด", "ตัดผิด", "ทำใหม่"),
          "ชิ้นที่เสียจะถูกหักออก และกลับไปรอทำใหม่ตั้งแต่ขั้นแรก",
          (S("เปิดมือถือที่จับคู่ไว้ สแกน QR บนใบงาน แล้วกด เสีย… (บนคอมให้ลดจำนวนที่ผ่านในช่องของขั้นนั้น)", "production", "ชิ้นส่วน"),),
          (S("เลือกชิ้นที่เสีย หรือสแกนใบงาน", route="prod", find="css:.queue-card"),
           S("กด เสีย… ใส่จำนวนและสาเหตุ", find="เสีย…")), ("problem",)),
    Topic("ticket", "พิมพ์ใบงาน QR", ("ใบงาน", "พิมพ์ qr", "พิมพ์ใบงาน", "ticket", "คิวอาร์ งาน"),
          "ใบงานมี QR ของแต่ละชิ้น หน้างานใช้มือถือสแกนแล้วบันทึกได้ทันที",
          (S("เลือกงานทางซ้าย", "production", target="@list"),
           S("กดพิมพ์ใบงาน", "production", "ชิ้นส่วน", "พิมพ์ใบงาน (QR)"))),
    Topic("laser", "วางแผนตัดเลเซอร์", ("เลเซอร์", "วางแผนตัด", "แผนตัด", "ตัดเหล็ก", "วางชิ้นงาน", "nesting", "โปรแกรมตัด", "แผ่นเหล็ก กี่แผ่น"),
          "โปรแกรมจัดชิ้นงานลงแผ่นให้ประหยัดเหล็กที่สุด และทำไฟล์ให้เครื่องเลเซอร์",
          (S("กดคำนวณ โปรแกรมดึงชิ้นที่รอตัดจากงานที่เปิดอยู่", "nesting", "วางแผนตัด", "คำนวณแผนตัด"),
           S("ดูว่ามีอะไรต้องแก้ก่อนตัดที่แท็บนี้", "nesting", "ตรวจก่อนตัด"),
           S("ถูกต้องแล้วสร้างโปรแกรมตัด", "nesting", "วางแผนตัด", "สร้างโปรแกรมตัด")), related=("cutdone",)),
    Topic("cutdone", "บันทึกว่าตัดแล้ว", ("ตัดเสร็จ", "ตัดแล้ว", "บันทึกตัด", "บันทึก ตัด", "คิวเลเซอร์"),
          "บันทึกแล้วชิ้นงานจะไปรอขั้นพับ และหักแผ่นเหล็กให้",
          (S("เลือกโปรแกรมที่ตัดเสร็จในคิว", "nesting", "คิวเลเซอร์"),
           S("กดปุ่มนี้ แล้วตรวจจำนวน", "nesting", "คิวเลเซอร์", "บันทึกตัดแล้ว")), related=("record",)),
    Topic("template", "ใช้แบบกระบะมาตรฐาน", ("แบบกระบะ", "แบบมาตรฐาน", "all model", "รุ่นกระบะ", "คอกสูง", "พื้นเรียบ"),
          "แบบที่ทำบ่อยเก็บไว้พร้อมรูป เลือกแล้วเปิดงานได้เลยโดยไม่ต้องนำเข้าแบบใหม่",
          (S("เลือกแบบทางซ้าย แล้วกดปุ่มนี้", "models", target="สร้างงานผลิต (SO) จากแบบนี้"),
           S("ยังไม่มีแบบในรายการ ให้นำเข้าไฟล์ Parts List All Model ก่อน", "models", target="นำเข้าไฟล์ Parts List All Model")), related=("job",)),
    Topic("stock_import", "นำเข้ายอดสต็อก", ("นำเข้าสต็อก", "นำเข้า สต็อก", "ไฟล์สต็อก", "ทะเบียนสินค้า", "ใส่ยอด", "อัปเดตสต็อก", "ไฟล์นับ"),
          "นำเข้าไฟล์นับสต๊อค หรือทะเบียนสินค้าจาก Express ได้ โปรแกรมจำแนกไฟล์ให้เอง",
          (S("กดปุ่มนี้แล้วเลือกไฟล์ Excel / CSV", "stock", "สต็อกสโตร์", "นำเข้าไฟล์สต็อก"),
           S("ไฟล์จาก Express นำเข้าที่หน้านี้", "express", target="นำเข้าไฟล์จาก Express")), related=("find_item", "location")),
    Topic("find_item", "หาของ และดูยอดคงเหลือ", ("หาของ", "ค้นหา", "ยอดคงเหลือ", "ดูสต็อก", "เช็คสต็อก", "ดูยอด", "ของอยู่ไหน", "เหลือเท่าไหร่", "เหลือกี่"),
          "พิมพ์คำไหนก่อนก็ได้ ไม่ต้องใส่ขีด เช่น เสาหน้า 60 ขวา หรือ rrsa017 หรือถามผมตรงนี้ก็ได้",
          (S("พิมพ์รหัสหรือชื่อในช่องนี้", "stock", "สต็อกสโตร์", "@stock_search"),
           S("กดปุ่มนี้เพื่อเห็นรูปชิ้นงาน ยอดใช้ได้ และช่องเก็บ", "stock", "สต็อกสโตร์", "@view_buttons.cards"),
           S("ดูว่าอยู่ช่องไหน จองให้งานไหน ที่แท็บนี้", "stock", "ชิ้นส่วนพร้อมประกอบ")),
          (S("พิมพ์รหัสหรือชื่อในช่องนี้", route="stock", find="css:.search input"),
           S("หรือพูดแทนพิมพ์ กดไมโครโฟน", find="css:.search .mic"),
           S("หรือสแกนป้ายที่ชั้นวาง", find="css:.search .solid")), ("voice", "cards", "location")),
    Topic("cards", "ดูสต็อกแบบการ์ดพร้อมรูป", ("การ์ด", "รูปสินค้า", "รูปชิ้นงาน", "รูปชิ้นส่วน", "ดูรูป", "ภาพ สต็อก", "รูป สต็อก", "หน้าตา ของ", "ภาพจำลอง", "ภาพเสมือนจริง", "ขยายรูป", "ซูมรูป", "ขยาย", "ซูม", "ดูรูปใหญ่"),
          "เห็นรูป ยอดใช้ได้ ช่องเก็บ และป้ายสี (พอ / ขาด / สั่งแล้ว) รหัสที่ยังไม่มีรูปจริงใช้ภาพเสมือนจริง มีป้ายบอกไว้ กดรูปเพื่อขยายและซูมดูได้",
          (S("ที่หน้า สโตร์ / พร้อมประกอบ กดปุ่มนี้สลับเป็นการ์ด (กลับเป็นตารางได้ที่ปุ่มข้าง ๆ)", "stock", "สต็อกสโตร์", "@view_buttons.cards"),
           S("เลือกดูเฉพาะที่ขาด หรือยังไม่ตั้งช่องเก็บได้ที่นี่", "stock", "สต็อกสโตร์", "@show_what"),
           S("แตะการ์ด แล้วเบิก รับ นับ หรือขอซื้อจากแผงทางขวาได้เลย", "stock", "สต็อกสโตร์", "@views"),
           S("กดรูปในแผงทางขวา (หรือดับเบิลคลิกการ์ด) เพื่อขยาย หมุนล้อเมาส์เพื่อซูม ลากเพื่อเลื่อนดู", "stock", "สต็อกสโตร์", "@views")),
          (S("แตะรายการ เพื่อดูรูปจริงหรือภาพ 3 มิติ", route="stock", find="css:.item-row"),), ("find_item", "issue", "count")),
    Topic("sharp_picture", "ทำให้รูปชิ้นงานคมชัด", ("รูปเบลอ", "รูปไม่ชัด", "ภาพไม่ชัด", "ภาพเบลอ", "คมชัด", "รูปแตก", "รูปเล็ก", "รูปเดิม", "ความละเอียด รูป", "รูป ชัด", "ปรับ รูป", "ไฟล์ต้นฉบับ"),
          "รูปที่เล็กหรือเบลอ โปรแกรมปรับให้คมขึ้นเองและเก็บรูปเดิมไว้ กด “ดูรูปเดิม” ในรูปขยายได้ ถ้าเบลอมาก ถ่ายใหม่หรือใช้รูปจากไฟล์ต้นฉบับจะชัดที่สุด",
          (S("มีไฟล์ Parts List All Model ต้นฉบับที่รูปยังใหญ่ กดปุ่มนี้แล้วเลือกไฟล์ โปรแกรมจับคู่รูปให้เอง", "models", target="รูปคมชัดจากไฟล์ต้นฉบับ…"),
           S("ที่การ์ดสต็อก กดรูปทางขวาเพื่อขยายดู", "stock", "สต็อกสโตร์", "@views")),
          (S("แตะรายการที่รูปไม่ชัด แล้วแตะแท็บ รูปจริง แตะรูปเพื่อขยาย หรือกด ถ่ายรูปใหม่", route="stock", find="css:.item-row"),),
          ("cards", "find_item")),
    Topic("voice", "ค้นหาด้วยเสียง", ("ด้วยเสียง", "เสียง", "ไมโครโฟน", "ไมค์", "พูด ค้นหา", "พูดแทนพิมพ์", "สั่งด้วยเสียง", "voice"),
          "ใช้บนมือถือ พูดรหัสหรือชื่อของก็ได้ เช่น “เสาหน้า หกสิบ ขวา” หรือ “อาร์อาร์เอส ที ศูนย์สองสอง” ต้องมีอินเทอร์เน็ต เพราะโทรศัพท์แปลงเสียงเป็นตัวหนังสือ",
          phone=(S("กดไมโครโฟน แล้วพูดรหัสหรือชื่อของ", route="stock", find="css:.search .mic"),
                 S("ถ้าเครื่องฟังในแอปไม่ได้ ใช้ไมโครโฟนบนแป้นพิมพ์แทน แตะช่องนี้แล้วกดไมโครโฟนที่แป้นพิมพ์", find="css:.search input")), related=("find_item",)),
    Topic("board", "แดชบอร์ดสโตร์", ("แดชบอร์ด", "dashboard", "ภาพรวมสโตร์", "ภาพรวม สโตร์", "ค้างนาน", "ค้างสต็อก", "ไม่เคลื่อนไหว", "ของนิ่ง", "dead stock", "ใช้บ่อย",
                                          "ติดลบ", "ยอดติดลบ", "ของเข้าออก", "ของเข้า ของออก", "เข้าออก", "สรุปสโตร์", "กราฟ", "รายงานสโตร์"),
          "ดูของค้างนาน ของที่ใช้บ่อย ยอดติดลบ และของเข้า/ออกแต่ละเดือน นับเป็นรายการและชิ้น ไม่มีมูลค่าเงิน",
          (S("แตะช่องนี้ดูของที่ไม่เคลื่อนไหวเกิน 6 เดือน", "board", target="@tiles.still"),
           S("ยอดติดลบ คือเบิกหรือขายแล้วแต่ไม่มีใบรับ ควรนับแล้วปรับยอด", "board", target="@tiles.minus"),
           S("เลือกเรื่องที่จะดูในตารางได้ที่นี่", "board", target="@kind"),
           S("เลือกแถว แล้วกดปุ่มนี้เพื่อเปิดรายการในสต็อก", "board", target="@open_btn"),
           S("หรือกดปุ่มนี้ เพื่อดูสต็อกทุกรายการเป็นการ์ดพร้อมรูป", "board", target="@cards_btn")),
          (S("แตะตัวเลขเพื่อดูรายการ", route="board", find="css:.board-tiles"),
           S("แตะเดือนเพื่ออ่านตัวเลข แล้วแตะ ดูรายการ", find="css:.months")), ("count", "minmax", "alert")),
    Topic("issue", "เบิกของ", ("เบิก", "จ่ายของ", "จ่ายวัตถุดิบ", "ใบเบิก", "เอาของออก", "pd", "ou", "ตัดสต็อก"),
          "มือถือส่งใบเบิกได้ทันที ยอดสต็อกเปลี่ยนเมื่อสโตร์ยืนยันแล้ว",
          (S("เบิกให้งานที่เปิดไว้: เลือกงาน แล้วกดปุ่มนี้ โปรแกรมร่างใบ PD ให้ครบ", "production", "ชิ้นส่วน", "สร้างใบเบิก/รับ"),
           S("เบิกอย่างอื่น: กด ใบใหม่ แล้วเลือก PD (เข้างาน) หรือ OU (ใช้ภายใน)", "movements", "เอกสาร", "ใบใหม่"),
           S("ตรวจจำนวน แล้วกดบันทึก ยอดจึงถูกตัด", "movements", "เอกสาร", "บันทึก (ตัด/รับสต็อก)")),
          (S("เลือก เบิกไปผลิต หรือ เบิกใช้ภายใน", route="docs", find="เบิกไปผลิต"),
           S("พิมพ์ชื่อหรือรหัส แล้วแตะของที่จะเบิก", find="css:.search input"),
           S("ใส่จำนวน แล้วกดส่ง รอสโตร์ยืนยัน", find="css:.btn-xl")), ("pick", "confirm", "express")),
    Topic("receive_buy", "รับของที่ซื้อเข้าสโตร์", ("รับของ", "รับสินค้า", "ของเข้า", "รับเข้า", "ใบรับ", "rr", "ของมาส่ง", "รับเหล็ก"),
          "นับของจริงเทียบใบส่งของก่อน แล้วค่อยบันทึกรับเข้า",
          (S("กด ใบใหม่ แล้วเลือก RR – รับสินค้า (ซื้อ)", "movements", "เอกสาร", "ใบใหม่"),
           S("เพิ่มบรรทัด พิมพ์รหัส ชื่อกับหน่วยขึ้นให้เอง แล้วใส่จำนวน", "movements", "เอกสาร", "+ บรรทัด"),
           S("กดบันทึก ยอดสต็อกเพิ่มทันที", "movements", "เอกสาร", "บันทึก (ตัด/รับสต็อก)")),
          (S("เลือก รับสินค้าที่ซื้อ", route="docs", find="รับสินค้าที่ซื้อ"),
           S("พิมพ์ชื่อหรือรหัส แล้วแตะของที่รับ", find="css:.search input"),
           S("ใส่จำนวนที่นับได้จริง แล้วกดส่ง", find="css:.btn-xl")), ("order", "receive_made", "location")),
    Topic("order", "รับของตาม PO และดูของค้างรับ", ("po", "ใบสั่งซื้อ", "ค้างรับ", "สั่งไว้", "ของที่สั่ง", "ของมาหรือยัง", "ของมายัง", "รับบางส่วน", "มาไม่ครบ", "ติดตาม สั่ง",
                                                 "รับ ตาม po"),
          "โปรแกรมอ่าน PO จาก Express มาให้เอง บอกว่ามาแล้วเท่าไร เหลืออะไร และใบไหนเลยกำหนด",
          (S("แตะช่องนี้ดู PO ที่ของยังมาไม่ครบ ใบที่เลยกำหนดอยู่บนสุด", "today", target="@tiles.po"),
           S("เลือกใบ แล้วกดปุ่มนี้ โปรแกรมร่างใบรับจากรายการที่ค้างให้ แก้จำนวนตามที่นับได้แล้วกดบันทึก", "today", target="@main"),
           S("ค้นหาใบอื่น หรือดูใบที่รับครบแล้วได้ที่นี่", "stock", "ใบสั่งซื้อ", "@find")),
          (S("หาใบด้วยเลขที่ PO ชื่อร้าน หรือชื่อของ แล้วแตะที่ใบ", route="orders", find="css:.search input"),
           S("นับของจริงแล้วใส่จำนวนทีละรายการ (มาครบกด มาครบทุกรายการ)", find="มาครบทุกรายการ"),
           S("กดส่งใบรับของ รอยืนยันแล้วยอดเข้าสต็อก", find="css:.btn-xl")), ("receive_buy", "request")),
    Topic("request", "ทำใบขอซื้อ", ("ใบขอซื้อ", "ขอซื้อ", "pr", "สั่งของ", "ให้จัดซื้อ"),
          "ขอซื้อของที่ขาดหรือต่ำกว่า Min แล้วติดตามได้จนของมาครบ",
          (S("แตะช่องนี้ดูของที่ขาดและของที่ต่ำกว่า Min", "today", target="@tiles.low"),
           S("เลือกหลายแถวได้ แล้วกดปุ่มนี้ โปรแกรมแยกใบตามร้านที่ซื้อครั้งล่าสุดให้", "today", target="@main"),
           S("ขอซื้อของอย่างอื่น กดปุ่มนี้", "stock", "ใบสั่งซื้อ", "ใบขอซื้อใหม่"),
           S("ออก PO ใน Express แล้ว ใส่เลขที่ PO ที่นี่ (ถ้าพิมพ์เลขที่ใบขอซื้อในช่อง อ้างอิง ของ PO โปรแกรมจับคู่ให้เอง)", "stock", "ใบสั่งซื้อ",
             "ใส่เลขที่ PO")), related=("order", "minmax")),
    Topic("alert", "แถบเตือนของขาด", ("แจ้งเตือน", "แถบเตือน", "แถบสีส้ม", "การ์ดสีเหลือง", "เตือน"),
          "เตือนเมื่อของที่งานต้องใช้ขาด ของต่ำกว่า Min หรือ PO เพิ่งเลยกำหนด หายไปเองเมื่อจัดการแล้ว",
          (S("แถบอยู่ด้านบนของทุกหน้า กด ดูของที่ขาด เพื่อไปที่รายการ (ไม่ต้องเตือนวันนี้ = ซ่อนถึงพรุ่งนี้)", "today", target="@tiles.low"),
           S("ให้เตือนตรง ตั้ง Min จากยอดที่ใช้จริงก่อน", "stock", "Min / Max", "คำนวณ Min / Max")),
          (S("อยู่บนหน้าแรก แตะรายการเพื่อเปิดของชิ้นนั้นหรือ PO ใบนั้น", route="home"),), ("minmax", "request")),
    Topic("receive_made", "รับชิ้นงานที่ผลิตเสร็จเข้าสโตร์", ("รับชิ้นงาน", "ผลิตเสร็จ", "fr", "รับ ผลิต", "งานเสร็จ เข้าสโตร์"),
          "ชิ้นที่ผ่านทุกขั้นแล้วจะขึ้นรอรับเข้าให้เอง ไม่ต้องพิมพ์รายการ",
          (S("แตะช่องนี้เพื่อดูชิ้นงานที่รอรับ", "today", target="@tiles.receive"),
           S("เลือกงาน แล้วกดปุ่มนี้ โปรแกรมร่างใบ FR ให้", "today", target="@main"),
           S("ตรวจจำนวน แล้วกดบันทึก", "movements", "เอกสาร", "บันทึก (ตัด/รับสต็อก)")),
          (S("แตะช่อง รอรับเข้า แล้วแตะงาน", route="today", find="รอรับเข้า"),
           S("ตรวจจำนวน แล้วกดรับเข้า", find="css:#td-receive")), ("confirm",)),
    Topic("count", "นับสต็อก", ("นับสต็อก", "นับของ", "ตรวจนับ", "ปรับยอด", "ยอดไม่ตรง", "aj", "นับ ชิ้น"),
          "นับทีละรายการ กดยืนยันแล้วยอดเปลี่ยนทันที ถ้าส่งเป็นรายการยาว บัญชีตรวจและยืนยันที่คอมก่อน",
          (S("แตะช่องนี้ดูรายการที่โปรแกรมเลือกให้นับวันนี้ เรียงตามช่องเก็บ เดินรอบเดียว", "today", target="@tiles.count"),
           S("นับแล้วกดปุ่มนี้ ใส่จำนวนที่นับได้ (พิมพ์ใบนับไปถือได้จากปุ่มข้าง ๆ)", "today", target="@main"),
           S("รายการนับที่มือถือส่งมารออยู่ที่นี่ เลือกแล้วกดยืนยัน", "mobile", "งานจากมือถือ", "ยืนยัน → บันทึกเอกสาร"),
           S("นับเหล็กโดยไม่ใช้มือถือ ทำที่ปุ่มนี้", "stock", "สต็อกเหล็ก", "ตรวจนับ → ใบปรับยอด")),
          (S("รายการของวันนี้อยู่บนสุด กด เริ่มนับ แล้วใส่ยอดทีละช่อง รายการถัดไปขึ้นมาเอง", route="count", find="css:.count-today"),
           S("หรือกดสแกน แล้วส่องป้ายที่ชั้นวาง แตะการ์ดเพื่อใส่ยอด", route="count", find="สแกนนับด้วย AR"),
           S("ไม่มีป้าย ก็ค้นหารายการแล้วกด นับรายการนี้ ใส่จำนวน กดบันทึก แล้วกดยืนยัน", route="count", find="ค้นหารายการ"),
           S("ถ้าเลือกเก็บไว้ในรายการนับ นับครบแล้วกลับมาหน้านี้ กด ส่งผลนับ", route="count")), ("labels", "confirm")),
    Topic("pick", "หยิบของให้งาน", ("หยิบของ", "จัดชุด", "จัดของ", "ใบจัดชุด", "kitting", "เตรียมของ", "หยิบ ประกอบ"),
          "มือถือพาเดินไปทีละช่องตามเส้นทาง และเตือนถ้าหยิบผิดรุ่นหรือผิดข้าง",
          (S("แตะช่องนี้ดูงานที่พร้อมหยิบ", "today", target="@tiles.pick"),
           S("ไม่ใช้มือถือ พิมพ์ใบจัดชุดได้จากปุ่มนี้", "production", "ความพร้อมประกอบ", "ใบจัดชุด (Excel)")),
          (S("เลือกงานที่จะหยิบ", route="pick", find="css:.job-row"),
           S("กดเริ่ม แล้วเดินตามลูกศรบนจอ", find="css:.pick-hero .btn-lg"),
           S("หยิบครบแล้วกลับมาหน้านี้ กด ส่ง")), ("confirm", "ready")),
    Topic("location", "ตั้งตำแหน่งเก็บของ", ("ตำแหน่งเก็บ", "ตั้งตำแหน่ง", "ช่องเก็บ", "ชั้นวาง", "ย้ายช่อง", "ย้ายของ", "เก็บไว้ไหน", "ใส่ช่อง"),
          "ทำด้วยมือถือเร็วที่สุด: สแกนป้ายช่อง แล้วแตะของที่อยู่ในช่องนั้น",
          (S("แตะช่องนี้ดูของที่ยังไม่มีตำแหน่ง", "today", target="@tiles.place"),
           S("เลือกหลายแถวได้ แล้วกดปุ่มนี้", "today", target="@main"),
           S("พิมพ์ป้ายไปติดหน้าช่อง", "mobile", "ผังสโตร์", "พิมพ์ป้ายตำแหน่ง")),
          (S("ส่องป้ายช่อง แล้วแตะการ์ดเพื่อเลือกช่อง จากนั้นส่องหรือค้นหาของทีละชิ้น", route="scan?mode=place"),), ("labels",)),
    Topic("labels", "พิมพ์ป้าย QR", ("พิมพ์ป้าย", "ป้าย qr", "ป้ายชั้นวาง", "ป้ายสินค้า", "ป้ายช่อง", "สติกเกอร์", "ทำป้าย"),
          "ป้ายสินค้าใช้สแกนนับและหยิบ ป้ายช่องใช้นำทางและตั้งตำแหน่ง",
          (S("ป้ายของสินค้าแต่ละรหัส", "stock", "ชิ้นส่วนพร้อมประกอบ", "พิมพ์ป้ายชั้นวาง (QR)"),
           S("ป้ายใหญ่ของแต่ละช่อง", "mobile", "ผังสโตร์", "พิมพ์ป้ายตำแหน่ง")), related=("location", "count")),
    Topic("confirm", "ยืนยันรายการที่มือถือส่งมา", ("ยืนยัน", "อนุมัติ", "รออนุมัติ", "มือถือส่งมา", "รอตรวจ", "รอยืนยัน", "ยืนยัน ใบ"),
          "ยอดสต็อกเปลี่ยนตอนที่กดยืนยันเท่านั้น ตรวจจำนวนก่อนทุกครั้ง",
          (S("รายการที่รออยู่ที่ช่องนี้", "today", target="@tiles.confirm"),
           S("เลือกแถว ดูรายละเอียดด้านล่าง แล้วกดยืนยัน (หรือ ไม่ใช้)", "mobile", "งานจากมือถือ", "ยืนยัน → บันทึกเอกสาร")),
          (S("แตะรายการที่รอยืนยัน ตรวจยอดก่อนและหลัง แล้วกดยืนยัน (เฉพาะเครื่องที่ได้รับสิทธิ์)", route="today", find="รอยืนยัน"),), ("right",)),
    Topic("right", "ให้มือถือยืนยันเองได้", ("ให้สิทธิ์", "สิทธิ์ยืนยัน", "สิทธิ์ มือถือ", "เปลี่ยนบทบาท", "ยืนยันบนมือถือ"),
          "ให้เฉพาะคนที่รับผิดชอบสโตร์ ทุกครั้งที่ยืนยันบันทึกชื่อเครื่องไว้ในประวัติ",
          (S("เลือกเครื่อง ตั้งบทบาทเป็น สโตร์ หรือ วางแผน ก่อน", "mobile", "อุปกรณ์", "เปลี่ยนบทบาท"),
           S("แล้วกดปุ่มนี้", "mobile", "อุปกรณ์", "ให้ / ถอนสิทธิ์ยืนยัน"))),
    Topic("phone", "เชื่อมต่อมือถือ", ("เชื่อมต่อมือถือ", "มือถือ", "จับคู่", "ลงแอป", "ติดตั้งแอป", "โทรศัพท์", "ต่อมือถือ", "เครื่องใหม่"),
          "ใช้ได้ทั้ง Android และ iPhone ไม่ต้องโหลดจากสโตร์ มือถือต้องอยู่ Wi-Fi เดียวกับคอม",
          (S("กดเปิดใช้งาน", "mobile", "เชื่อมต่อมือถือ", "@toggle_btn"),
           S("เอามือถือสแกน QR นี้ แล้วทำตามหน้าจอมือถือ", "mobile", "เชื่อมต่อมือถือ", "@qr"),
           S("เครื่องที่จับคู่แล้วอยู่ที่นี่ ตั้งบทบาทให้ตรงกับงานของคนนั้น", "mobile", "อุปกรณ์", "เปลี่ยนบทบาท")), related=("online", "right")),
    Topic("many_pcs", "ใช้คอมหลายเครื่องพร้อมกัน",
          ("หลายเครื่อง", "หลายคอม", "คอม 2 เครื่อง", "สองเครื่อง", "คอม อีกเครื่อง", "คอมเครื่องอื่น", "เครื่องหลัก", "ใช้พร้อมกัน", "เปิดพร้อมกัน",
           "ข้อมูล ไม่ตรงกัน", "ข้อมูลร่วมกัน", "แชร์ข้อมูล", "เชื่อมคอม", "เพิ่มคอม", "รหัสเชื่อม", "ดูได้อย่างเดียว"),
          "เลือกคอมที่เปิดทั้งวันเป็นเครื่องหลัก 1 เครื่อง คอมอื่นและมือถือใช้ข้อมูลของเครื่องนั้น ใครบันทึกอะไรทุกเครื่องเห็นตรงกัน "
          "ถ้าติดต่อเครื่องหลักไม่ได้ จะดูได้อย่างเดียวจนกว่าจะเชื่อมได้",
          (S("ที่คอมที่เปิดทั้งวัน เลือก เครื่องนี้เป็นเครื่องหลัก", "settings", target="@sharing.choices.main"),
           S("เลือกว่าคอมเครื่องนั้นทำอะไรได้ แล้วกด + เพิ่มคอม จะได้รหัสเชื่อม ใช้ได้ 15 นาที", "settings", target="@sharing.add_btn"),
           S("ที่คอมอีกเครื่อง เลือกข้อนี้ กดค้นหาเครื่องหลัก แล้วใส่รหัส ข้อมูลเดิมของเครื่องนั้นเก็บไว้ครบ", "settings",
             target="@sharing.choices.joined")), related=("main_pc_off", "phone", "users")),
    Topic("main_pc_off", "ติดต่อเครื่องหลักไม่ได้",
          ("ติดต่อเครื่องหลัก", "เครื่องหลัก เสีย", "เครื่องหลัก ดับ", "เครื่องหลัก ปิด", "เครื่องหลัก พัง", "หาเครื่องหลักไม่เจอ", "ไม่พบเครื่องหลัก",
           "เชื่อมเครื่องหลักไม่ได้", "เลิกใช้ร่วมกัน"),
          "ดูว่าเครื่องหลักเปิดอยู่ เปิดโปรแกรมไว้ และต่อเครือข่ายเดียวกัน โปรแกรมเชื่อมใหม่ให้เอง ระหว่างนี้ดูและค้นหาได้ แต่บันทึกไม่ได้",
          (S("ที่คอมที่เชื่อมไว้ อยากให้ลองทันที กด ลองเชื่อมตอนนี้", "settings", target="@sharing.try_btn"),
           S("เครื่องหลักเปลี่ยนที่อยู่หรือพอร์ต กด เปลี่ยนที่อยู่… แล้วใส่ที่อยู่ใหม่ ไม่ต้องใช้รหัส", "settings", target="@sharing.where_btn"),
           S("ปุ่ม เครื่องหลักเสีย – ใช้เครื่องนี้แทน… ใช้เฉพาะเมื่อเครื่องหลักเสียและจะไม่ใช้อีก สำเนาในเครื่องนี้จะเป็นข้อมูลหลักแทน", "settings",
             target="@sharing.over_btn")), related=("many_pcs", "phone")),
    Topic("port", "พอร์ตมีโปรแกรมอื่นใช้อยู่", ("พอร์ต", "port", "8443", "8080"),
          "พอร์ตแอป (8443) ใช้กับมือถือและคอมทุกเครื่อง พอร์ตหน้าติดตั้ง (8080) ใช้ตอนลงแอปมือถือ มีที่เครื่องหลักเครื่องเดียว คอมอื่นไม่ต้องเปิดพอร์ต",
          (S("ปิดโปรแกรมที่ใช้พอร์ตนั้นก่อน ถ้าปิดไม่ได้ เปลี่ยนเลขตรงนี้", "mobile", "เชื่อมต่อมือถือ", "@port"),
           S("กดปุ่มนี้ แล้วเปิดที่อยู่ใหม่ที่มือถือ คอมที่เชื่อมไว้กด เปลี่ยนที่อยู่ ในหน้าตั้งค่า", "mobile", "เชื่อมต่อมือถือ", "ใช้พอร์ตใหม่")),
          related=("phone", "many_pcs")),
    Topic("online", "ใช้มือถือนอกโรงงาน", ("นอกโรงงาน", "ออนไลน์", "ใช้ที่บ้าน", "เน็ตมือถือ", "นอกสถานที่", "ลิงก์ชั่วคราว"),
          "เปิดลิงก์ชั่วคราวจากคอม คอมต้องเปิดโปรแกรมไว้ตลอดที่ใช้งาน",
          (S("กดเปิดออนไลน์ รอสักครู่จนลิงก์ขึ้น", "mobile", "เชื่อมต่อมือถือ", "@online_btn"),
           S("เชิญเครื่องที่ยังไม่เคยจับคู่จากปุ่มนี้", "mobile", "เชื่อมต่อมือถือ", "@invite_btn")), related=("phone",)),
    Topic("express", "คีย์เข้า Express", ("express", "เอ็กซ์เพรส", "คีย์", "autokey", "คีย์อัตโนมัติ", "บัญชี"),
          "โปรแกรมพิมพ์ใบที่บันทึกแล้วเข้า Express ให้ทีละใบ และเก็บเลขที่กลับมาให้",
          (S("ดูว่ามีใบไหนรอคีย์", "today", target="@tiles.express"),
           S("ครั้งแรกลองกับตัวอย่างก่อน", "express", target="ฝึกคีย์ (ตัวอย่าง)"),
           S("เปิด Express ไว้ แล้วกดปุ่มนี้ ทำตามที่หน้าต่างบอก", "express", target="คีย์เข้า Express อัตโนมัติ")), related=("draft",)),
    Topic("draft", "แก้หรือบันทึกเอกสารร่าง", ("เอกสารร่าง", "ใบร่าง", "แก้ใบ", "แก้เอกสาร", "ยกเลิกใบ", "ยกเลิกเอกสาร", "ลบใบ", "บันทึกผิด", "คีย์ผิด"),
          "ใบร่างแก้ได้อิสระ ใบที่บันทึกแล้วแก้ไม่ได้ ต้องยกเลิกแล้วทำใหม่ ยอดจะคืนให้เอง",
          (S("เลือกใบทางซ้าย ใบร่างแก้ตัวเลขในตารางได้เลย", "movements", "เอกสาร", "@docs"),
           S("ถูกต้องแล้วกดบันทึก", "movements", "เอกสาร", "บันทึก (ตัด/รับสต็อก)"),
           S("ใบที่บันทึกผิด เลือกแล้วกดยกเลิก ยอดเบิก / รับในใบงานคืนด้วย", "movements", "เอกสาร", "ยกเลิกเอกสาร"),
           S("ถ้ามีใบเก่าที่ยกเลิกแล้วแต่ใบงานยังนับ ปุ่มเตือนจะขึ้นด้านบน กดดูรายการก่อน แล้วค่อยยืนยันแก้ยอด", "movements")),
          (S("ดูเอกสารทั้งหมดได้ที่นี่ (แก้และยกเลิกทำที่คอม)", route="docs?tab=docs"),)),
    Topic("minmax", "ของใกล้หมด และจุดสั่งซื้อ", ("min", "max", "จุดสั่งซื้อ", "ใกล้หมด", "ของหมด", "สั่งซื้อ", "ซื้ออะไร", "ต้องสั่ง"),
          "โปรแกรมคิดจากยอดที่ใช้จริง ว่าควรสั่งเมื่อไรและสั่งเท่าไร",
          (S("กดคำนวณ", "stock", "Min / Max", "คำนวณ Min / Max"),
           S("ตรวจแล้วใช้ค่าที่แนะนำ", "stock", "Min / Max", "ใช้ Min / Max ที่แนะนำ"),
           S("ทำใบขอซื้อของที่ถึงจุดสั่งซื้อ", "stock", "Min / Max", "ทำใบขอซื้อ")),
          (S("แตะ ขาด / ต่ำกว่า Min", route="stock", find="ขาด / ต่ำกว่า Min"),), ("request", "check")),
    Topic("ready", "ดูว่างานไหนพร้อมประกอบ", ("พร้อมประกอบ", "ประกอบได้", "ประกอบ คัน", "ความพร้อม"),
          "ดูได้ทั้งงานว่าชิ้นส่วนมาครบกี่เปอร์เซ็นต์ และยังรออะไร",
          (S("เลือกงาน แล้วดูแท็บนี้", "production", "ความพร้อมประกอบ"),),
          (S("เลือกงาน แล้วดูว่าเหลืออะไร", route="prod?tab=jobs"),), ("pick",)),
    Topic("problem", "แจ้งปัญหา", ("แจ้งปัญหา", "เครื่องเสีย", "เครื่องพัง", "แจ้งซ่อม", "มีปัญหา", "ติดขัด", "เครื่อง เสีย"),
          "แจ้งแล้วขึ้นที่คอมทันที หัวหน้าเห็นและปิดเรื่องเมื่อแก้แล้ว",
          (S("เรื่องที่แจ้งมาอยู่ที่นี่ แก้แล้วกดปุ่มนี้", "mobile", "งานจากมือถือ", "แก้แล้ว"),),
          (S("กดปุ่มนี้ เลือกเรื่อง แล้วกดส่ง", route="home", find="แจ้งปัญหา"),)),
    Topic("users", "ผู้ใช้และสิทธิ์", ("ผู้ใช้", "รหัสผ่าน", "pin", "ล็อกหน้าจอ", "สลับผู้ใช้", "เพิ่มคน", "สิทธิ์ผู้ใช้"),
          "ตั้งชื่อผู้ใช้และสิทธิ์ของแต่ละคน เพื่อให้รู้ว่าใครบันทึกอะไร",
          (S("เปิดเมนูนี้ แล้วเลือก ผู้ใช้และสิทธิ์…", target="menu:ผู้ใช้"),)),
    Topic("save", "บันทึกและเปิดงาน", ("บันทึกไฟล์", "เซฟ", "save", "เปิดไฟล์", "ไฟล์หาย", "สำรองข้อมูล", "backup"),
          "งานผลิต สต็อก และเอกสาร บันทึกให้เองทุกครั้ง ส่วน Part List กด Ctrl+S เพื่อบันทึกเป็นไฟล์",
          (S("เปิด บันทึก และดูไฟล์ล่าสุดได้จากเมนูนี้", target="menu:ไฟล์"),)),
    Topic("update", "อัปเดตโปรแกรมเป็นรุ่นล่าสุด", ("อัปเดตโปรแกรม", "อัพเดทโปรแกรม", "อัปเดตแอป", "รุ่นใหม่", "รุ่นล่าสุด", "เวอร์ชั่น", "เวอร์ชัน", "version", "patch", "แพตช์"),
          "โปรแกรมดาวน์โหลดรุ่นล่าสุดให้เองเบื้องหลัง แล้วติดตั้งตอนปิดโปรแกรม ข้อมูลเดิมอยู่ครบ",
          (S("อยากได้ทันที กดปุ่มนี้ ถ้ามีรุ่นใหม่จะมีปุ่ม อัปเดตแล้วเปิดใหม่ ขึ้นมา", "settings", target="ตรวจหารุ่นใหม่"),),
          related=("save",)),
    Topic("sheets", "เชื่อม Google Sheets", ("google", "ชีต", "sheet", "กูเกิล"),
          "ดึงและส่งสต็อกกับ Google Sheet ของบริษัท ตั้งค่าครั้งแรกครั้งเดียว",
          (S("เลือกไฟล์กุญแจที่ได้จาก Google", "sheets", target="เลือกไฟล์"),
           S("แชร์ชีตให้อีเมลนี้ แล้วกดทดสอบ", "sheets", target="ทดสอบการเชื่อมต่อ"))),
]
BY_KEY = {t.key: t for t in TOPICS}

# งานของผู้ใช้: what a person who starts chooses, and the first things to learn, in order
JOBS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "store": ("สโตร์ / คลังสินค้า", "รับ เบิก นับ จัดของ", ("stock_import", "phone", "find_item", "location", "issue", "count", "order", "confirm")),
    "plan": ("ธุรการ / วางแผน", "แบบ Part List เปิดงาน", ("drawing", "partlist", "job", "ticket", "check")),
    "make": ("ฝ่ายผลิต / เลเซอร์", "ตัด พับ เชื่อม บันทึกงาน", ("laser", "cutdone", "record", "scrap")),
    "account": ("บัญชี / จัดซื้อ", "Express ใบเอกสาร สั่งซื้อ", ("draft", "confirm", "express", "minmax", "request")),
    "look": ("ดูอย่างเดียว", "ดูยอด ดูสถานะงาน", ("find_item", "ready")),
}
PHONE_JOBS = {  # role of the phone → what it does most
    "store": ("location", "issue", "receive_buy", "order", "count", "pick", "confirm"),
    "planner": ("confirm", "ready", "order", "issue", "location"),
    "station": ("record", "scrap", "problem", "issue"),
    "viewer": ("find_item", "ready"),
}

# หน้านี้ใช้ทำอะไร: page of the PC / screen of the phone → (what it is for, the topics of it)
PAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    "dashboard": ("ภาพรวมของงาน และ ขั้นต่อไป ที่ควรทำ ใส่ข้อมูลหัว Part List กับจำนวนคันที่นี่", ("drawing", "job", "phone")),
    "today": ("ทุกอย่างที่รอสโตร์ทำวันนี้ แตะช่องด้านบน แล้วกดปุ่มสีน้ำเงิน", ("confirm", "pick", "receive_made", "count", "order", "request")),
    "board": ("ภาพรวมของในสโตร์: ของค้างนาน ใช้บ่อย ยอดติดลบ ของเข้า/ออก แตะตัวเลขเพื่อดูรายการ", ("board", "count", "minmax")),
    "drawings": ("นำเข้าไฟล์แบบ แล้วโปรแกรมอ่านชิ้นส่วนให้", ("drawing", "partlist")),
    "parts": ("รายการชิ้นส่วนของงาน ตรวจและแก้ให้ถูกก่อนเปิดงานผลิต", ("partlist", "check", "job")),
    "production": ("งานที่เปิดอยู่ทั้งหมด และแต่ละชิ้นถึงขั้นไหนแล้ว", ("job", "record", "ticket", "ready")),
    "nesting": ("จัดชิ้นงานลงแผ่นเหล็ก ทำไฟล์ตัด และบันทึกเมื่อตัดเสร็จ", ("laser", "cutdone")),
    "stock": ("ยอดของในสโตร์ ช่องเก็บ และของที่ต้องสั่งซื้อ", ("find_item", "cards", "stock_import", "location", "minmax", "order", "labels")),
    "movements": ("ใบเบิก ใบรับ และใบปรับยอด ยอดสต็อกเปลี่ยนเมื่อกดบันทึก", ("issue", "receive_buy", "draft", "express")),
    "models": ("แบบกระบะที่ทำบ่อย พร้อมรูป เลือกแล้วเปิดงานได้เลย", ("template", "job", "sharp_picture")),
    "express": ("ส่งเอกสารเข้า Express และนำทะเบียนสินค้าเข้ามา", ("express", "stock_import")),
    "sheets": ("ดึงและส่งข้อมูลกับ Google Sheet", ("sheets",)),
    "mobile": ("เปิดให้มือถือเชื่อมต่อ และยืนยันสิ่งที่มือถือส่งมา", ("phone", "confirm", "right", "online", "labels")),
    "settings": ("ตั้งค่าโปรแกรม และการใช้คอมหลายเครื่อง ปกติไม่ต้องแก้", ("many_pcs", "main_pc_off", "users", "update")),
}
PHONE_PAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    "home": ("หน้าแรก รวมปุ่มที่ใช้บ่อยและงานที่ต้องทำ", ()),
    "today": ("ทุกอย่างที่รอสโตร์ทำวันนี้ แตะรายการเพื่อทำต่อ", ("confirm", "receive_made", "pick", "count", "order")),
    "board": ("ภาพรวมของในสโตร์ แตะตัวเลข แท่งกราฟ หรือเดือน เพื่อดูรายการ", ("board", "count")),
    "orders": ("ของที่สั่งไว้ ยังมาไม่ครบ แตะใบเพื่อรับของตามที่นับได้จริง", ("order", "receive_buy")),
    "prod": ("งานผลิตและคิวของแต่ละสถานี แตะชิ้นเพื่อบันทึกว่าทำเสร็จ", ("record", "scrap", "ready")),
    "stock": ("ค้นหาของ ดูยอด และดูว่าอยู่ช่องไหน", ("find_item", "voice", "location", "issue")),
    "pick": ("เลือกงาน แล้วมือถือพาไปหยิบทีละช่อง", ("pick",)),
    "docs": ("ส่งใบเบิกหรือใบรับให้สโตร์ยืนยัน", ("issue", "receive_buy")),
    "count": ("รายการที่ควรนับวันนี้ และรายการที่นับไว้แต่ยังไม่ส่ง", ("count",)),
    "settings": ("ชื่อ สถานี และการตั้งค่าของเครื่องนี้", ()),
}

_TONES = str.maketrans("", "", "่้๊๋์ํ็")
_ASK_DATA = ("เหลือเท่าไหร่", "เหลือเท่าไร", "คงเหลือ", "เหลือกี่", "เหลือ", "มีกี่", "มีเท่าไหร่", "มีเท่าไร", "อยู่ที่ไหน", "อยู่ตรงไหน", "อยู่ไหน", "อยู่ช่องไหน",
             "ช่องไหน", "กี่ชิ้น", "กี่ต้น", "กี่ตัว", "กี่อัน", "กี่แผ่น", "ยอดของ", "ยอด")
_FILLER = ("หน่อย", "ครับ", "ค่ะ", "คะ", "คับ", "นะ", "บ้าง", "ตอนนี้", "ไหม", "มั้ย", "ในสต็อก", "ในสโตร์", "สต็อก", "ช่วย", "ขอดู", "อยากรู้", "อยากทราบ", "ดู", "ขอ",
           "หาของ", "หา", "ชิ้น", "ของ", "?")
_TODAY = ("วันนี้ ทำ", "วันนี้มี", "มีอะไรค้าง", "งานค้าง", "ต้องทำอะไร", "ทำอะไรต่อ", "ทำอะไรก่อน", "ขั้นต่อไป", "งานวันนี้")
_START = ("เริ่มต้น", "เริ่มยังไง", "เริ่มใช้", "ใช้ยังไง", "ใช้ไม่เป็น", "ใช้งานยังไง", "มือใหม่", "ครั้งแรก", "สอนใช้", "ทำอะไรได้", "ไม่รู้จะ")
_HOW_MANY = re.compile(r"(เหลือ|มี)?กี่(ต้น|ชิ้น|ตัว|อัน|แผ่น|เส้น|ท่อน|ชุด|ใบ|กล่อง)?")
_CODE = re.compile(r"[a-z]{1,4}[-\s]?[a-z]?[-\s]?\d{2,}[\w-]*|\d{2,}-[a-z]\d+[\w-]*", re.I)


def plain(text: str) -> str:
    """Letters and digits only, no tone marks: 'เบิก ของ' = 'เบิกของ', 'สต็อก' = 'สตอก'."""
    return re.sub(r"[^0-9a-zก-๙]+", "", arabic(str(text or "")).lower().translate(_TONES).replace("สตอค", "สตอก"))


def _has(phrase: str, question: str) -> int:
    """How much of the question the phrase explains (0: not in it); its words may stand apart, in any order. A short
    Latin word (pd, rr, min) counts only as a word of its own."""
    size = 0
    for word in phrase.split():
        w = plain(word)
        if not w:
            continue
        if re.fullmatch(r"[a-z]{1,4}", w):
            if not re.search(rf"(?<![a-z]){w}(?![a-z])", question.lower()):
                return 0
        elif w not in plain(question):
            return 0
        size += len(w)
    return size


def rank(question: str, page: str = "") -> list[tuple[int, Topic]]:
    """The topics the question may be about, best first."""
    here = {**PAGES, **PHONE_PAGES}.get(page, ("", ()))[1]
    out = []
    for i, t in enumerate(TOPICS):
        hits = sorted((_has(w, question) for w in (*t.words, t.title)), reverse=True)
        score = hits[0] * 3 + sum(h for h in hits[1:3] if h)
        if score:
            out.append((score + (2 if t.key in here else 0), -i, t))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [(s, t) for s, _i, t in out]


def _any(phrases, question: str) -> bool:
    return any(_has(p, question) for p in phrases)


def _step(s: Step, phone: bool) -> dict:
    return {"text": s.text, "route": s.route, "find": s.find} if phone else \
        {"text": s.text, "page": s.page, "tab": s.tab, "target": s.target}


def brief(keys, phone: bool = False) -> list[dict]:
    """Titles to choose from; on the phone only what the phone can do."""
    return [{"key": k, "title": BY_KEY[k].title} for k in keys if BY_KEY[k].phone or not phone]


def topic(key: str, phone: bool = False) -> dict:
    t = BY_KEY[key]
    steps = t.phone if phone else t.pc
    say = t.say + ("" if steps else " – เรื่องนี้ทำที่คอม" if phone else " – เรื่องนี้ทำที่มือถือ")
    if phone and not steps:  # still useful to read what is done on the PC
        lines = [{"text": f"{i}. {s.text}"} for i, s in enumerate(t.pc, 1)]
    else:
        lines = []
    return {"kind": "topic", "key": t.key, "title": t.title, "say": say, "steps": [_step(s, phone) for s in steps],
            "lines": lines, "more": brief(t.related, phone)}


# ---- answers from the data of the program ------------------------------------------------------------------------------
def _jobs(service, question: str) -> dict | None:
    q = plain(question)
    for job in service.state.jobs:
        no = plain(job.job_no)
        if len(no) >= 4 and no in q:
            j = service.job_json(job)
            waiting = " · ".join(f"รอ{s} {n:g}" for s, n in j["waiting"].items() if n) or \
                ("ผลิตครบแล้ว" if j["progress"] >= 1 else "")
            lines = [{"text": f"ผลิตไปแล้ว {j['progress']:.0%} · พร้อมประกอบ {j['ready_pct']:.0%}", "sub": waiting}]
            if j["due_text"]:
                lines.append({"text": f"กำหนดส่ง {j['due_text']}" + (" – เลยกำหนดแล้ว" if j["overdue"] else "")})
            return {"kind": "data", "title": f"{job.job_no} · {job.title or job.model}", "say": job.status, "lines": lines, "steps": [],
                    "open": {"page": "production", "job": job.job_no, "route": f"prod/job/{job.job_no}", "text": "เปิดงานนี้"},
                    "more": brief(("record", "ready"))}
    return None


def _order(service, question: str, phone: bool, role: str) -> dict | None:
    """What came of a PO / ใบขอซื้อ that is named in the question (a phone of the store or the planner; never prices)."""
    q = plain(question)
    if phone and role not in BUY_ROLES:
        return None
    for o in service.orders():
        if any(len(plain(no)) >= 6 and plain(no) in q for no in (o.no, o.pr_no) if no):
            j = service.order_json(o, lines=True)
            when = f"เลยกำหนด ค้างมา {o.days} วัน" if o.late else f"น่าจะมาภายใน {j['expected']}" if o.is_open and j["expected"] else ""
            left = [x for x in j["items"] if x["left"] > 0]
            lines = [{"text": f"{x['code'] or x['name']} – ค้างรับ {x['left']:,} จาก {x['ordered']:,} {x['unit']}".rstrip(), "sub": x["name"]} for x in left[:5]]
            return {"kind": "data", "title": f"{o.no} · {o.vendor}", "say": " · ".join(x for x in (o.status, when) if x), "lines": lines, "steps": [],
                    "open": {"page": "stock", "order": o.no, "route": f"orders/{o.no}", "text": "เปิดใบนี้"}, "more": brief(("order",), phone)}
    return None


def _items(service, question: str) -> dict | None:
    rest = _HOW_MANY.sub(" ", question)
    for w in sorted((*_ASK_DATA, *_FILLER), key=len, reverse=True):
        rest = rest.replace(w, " ")
    rest = " ".join(rest.split())
    if len(plain(rest)) < 2:
        return None
    rows = service.search(rest, limit=6)
    if not rows:
        return None
    lines = [{"text": f"{r['code']} – เหลือ {r['on_hand']:,} {r['unit']}".rstrip(),
              "sub": " · ".join(x for x in (r["name"], f"ช่อง {r['location']}" if r["location"] else "ยังไม่ได้ตั้งช่อง",
                                            f"ขาด {r['short']:,}" if r["short"] else "", service.ordered_text(r["code"])) if x),
              "open": {"page": "stock", "find": r["code"], "route": f"stock/item/{r['code']}"}} for r in rows[:5]]
    return {"kind": "data", "title": "พบในสโตร์" + (f" {len(rows[:5])} รายการ" if len(rows) > 1 else ""),
            "say": "" if len(rows) <= 5 else "มีมากกว่านี้ – พิมพ์ชื่อให้ละเอียดขึ้น", "lines": lines, "steps": [],
            "more": brief(("issue", "location"))}


def _today(service, phone: bool) -> dict:
    t = service.today()
    rows = [s for s in t["sections"] if s["count"]]
    lines = [{"text": f"{s['title']} {s['count']:,}", "open": {"page": "today", "section": s["key"], "route": f"today?show={s['key']}"}} for s in rows]
    return {"kind": "data", "title": "งานที่รออยู่ตอนนี้", "say": "" if lines else "ไม่มีงานค้างในสโตร์ครับ", "lines": lines, "steps": [],
            "more": brief(("confirm", "pick", "receive_made"), phone)}


def start(phone: bool = False, role: str = "") -> dict:
    if phone:
        keys = PHONE_JOBS.get(role, PHONE_JOBS["station"])
        return {"kind": "start", "title": "เริ่มต้นใช้งาน", "say": "เลือกสิ่งที่จะทำ แล้วผมจะพาไปทีละขั้น", "lines": [], "steps": [], "more": brief(keys, True)}
    return {"kind": "start", "title": "เริ่มต้นใช้งาน", "say": "คุณทำงานส่วนไหนครับ เลือกแล้วผมจะเรียงสิ่งที่ควรลองให้ก่อนหลัง", "lines": [], "steps": [],
            "more": [{"key": f"job:{k}", "title": f"{name} – {what}"} for k, (name, what, _t) in JOBS.items()]}


def answer(service, question: str, page: str = "", phone: bool = False, role: str = "") -> dict:
    """The answer to a question typed in plain Thai."""
    question = " ".join(str(question or "").split())[:200]
    if not question:
        return start(phone, role)
    known = _jobs(service, question) or _order(service, question, phone, role)
    if known is not None:
        return known
    ranked = rank(question, page)
    if _any(_TODAY, question) and not (ranked and ranked[0][0] >= 15):
        return _today(service, phone)
    asks = any(plain(w) in plain(question) for w in _ASK_DATA)
    if asks or _CODE.search(question):
        found = _items(service, question)
        if found is not None:
            return found
    if ranked and (ranked[0][0] >= 9 or not _any(_START, question)):
        out = topic(ranked[0][1].key, phone)
        others = [t.key for s, t in ranked[1:4] if s * 2 >= ranked[0][0]]
        out["more"] = brief(dict.fromkeys([*others, *(m["key"] for m in out["more"])]), phone)[:4]
        return out
    if _any(_START, question):
        return start(phone, role)
    found = _items(service, question)  # only the name of a part
    if found is not None:
        return found
    keys = ({**PAGES, **PHONE_PAGES}.get(page, ("", ()))[1] if not phone else ()) or PHONE_JOBS.get(role, ("find_item", "issue", "count", "phone"))
    return {"kind": "none", "title": "ยังไม่แน่ใจว่าหมายถึงเรื่องไหน", "say": "ลองพิมพ์สั้น ๆ เช่น เบิกของ นับสต็อก หรือพิมพ์รหัสสินค้า หรือเลือกจากนี้ได้เลย",
            "lines": [], "steps": [], "more": brief(keys, phone)}


def page_help(page: str, phone: bool = False, role: str = "") -> dict:
    """หน้านี้ใช้ทำอะไร."""
    say, keys = (PHONE_PAGES if phone else PAGES).get(page, ("", ()))
    return {"kind": "page", "title": "หน้านี้ใช้ทำอะไร", "say": say, "lines": [], "steps": [],
            "more": brief(keys or (PHONE_JOBS.get(role, PHONE_JOBS["station"]) if phone else ("drawing", "issue")), phone)}


# ---- รายการที่ควรลอง: ticked by itself from what is in the program ---------------------------------------------------------
def done(service, key: str) -> bool:
    state = service.state
    docs = state.ledger.docs
    pl = getattr(state, "partlist", None)
    queue = getattr(state, "cut_queue", None)
    checks = {
        "drawing": lambda: bool(pl and pl.drawings), "partlist": lambda: bool(pl and pl.parts), "job": lambda: bool(state.jobs),
        "stock_import": lambda: bool(state.stock.items), "phone": lambda: bool(service.data.devices),
        "location": lambda: bool(state.catalog.locations) or any(i.location for i in state.stock.items),
        "issue": lambda: any(d.doc_type in ("PD", "OU") for d in docs), "count": lambda: bool(service.counts.last) or any(s.kind == "count" for s in service.data.inbox),
        "confirm": lambda: any(s.doc_no for s in service.data.inbox), "express": lambda: any(d.express_no for d in docs),
        "draft": lambda: any(d.status != "ร่าง" for d in docs), "record": lambda: any(j.log for j in state.jobs),
        "laser": lambda: bool(queue and queue.programs),
        "cutdone": lambda: bool(queue and len(queue.programs) > len(queue.open_programs())),
        "order": lambda: any(d.doc_type == "RR" and d.ref for d in docs), "request": lambda: bool(state.requests.requests),
        "minmax": lambda: any(i.min_qty or i.max_qty for i in state.stock.items),
    }
    return bool(checks[key]()) if key in checks else False


def lessons(service, job: str, learned=()) -> list[dict]:
    """The list of a job: done by the data of the program, or walked through with the assistant."""
    return [{"key": k, "title": BY_KEY[k].title, "done": k in learned or done(service, k)} for k in JOBS[job][2]]

