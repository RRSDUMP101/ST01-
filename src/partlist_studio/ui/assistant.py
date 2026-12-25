"""ผู้ช่วย on the PC: a panel that answers questions in plain Thai, and a guide that points at the real button of each
step and goes on by itself when it is pressed (core/assistant.py has the topics; nothing leaves this computer)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

from ..core import assistant as brain
from . import theme
from .widgets import button
from .workflow import next_action

WIDTH = 372


def _clean(text: str) -> str:
    return text.replace("&&", "&").strip()


def _by_name(root, path: str):
    """'tiles.receive' → root.tiles['receive']; None when the page has no such thing."""
    here = root
    for part in path.split("."):
        here = here.get(part) if isinstance(here, dict) else getattr(here, part, None)
        if here is None:
            return None
    return here if isinstance(here, QWidget) else None


class Ring(QWidget):
    """An orange frame around the thing to press; clicks go through it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.beat = 0
        self.hide()

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        glow = QColor(theme.ACCENT)
        glow.setAlpha(70 if self.beat % 2 else 130)
        p.setPen(QPen(glow, 8))
        p.drawRoundedRect(self.rect().adjusted(5, 5, -5, -5), 11, 11)
        p.setPen(QPen(QColor(theme.ACCENT), 3))
        p.drawRoundedRect(self.rect().adjusted(5, 5, -5, -5), 9, 9)


class Guide(QFrame):
    """One step at a time: what to do, next to the thing itself."""

    def __init__(self, window, assistant):
        super().__init__(window)
        self.setObjectName("GuideBubble")
        self.setFixedWidth(330)
        self.window_, self.assistant = window, assistant
        self.topic: dict = {}
        self.at = 0
        self._target: QWidget | None = None
        self._rect = QRect()  # inside the target; empty = all of it
        self._linked: list = []
        self.ring = Ring(window)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 12, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        self.count = QLabel()
        self.count.setObjectName("GuideCount")
        self.count.setWordWrap(True)
        top.addWidget(self.count, 1)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("GuideClose")
        self.close_btn.setToolTip("เลิกพาทำ (Esc)")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.stop)
        top.addWidget(self.close_btn)
        lay.addLayout(top)
        self.text = QLabel()
        self.text.setObjectName("GuideText")
        self.text.setWordWrap(True)
        lay.addWidget(self.text)
        self.note = QLabel()
        self.note.setObjectName("GuideNote")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        self.back_btn = button("‹ ย้อน")
        self.back_btn.clicked.connect(lambda: self.show_step(self.at - 1))
        row.addWidget(self.back_btn)
        row.addStretch(1)
        self.next_btn = button("ต่อไป ›", "accent")
        self.next_btn.clicked.connect(self._next)
        row.addWidget(self.next_btn)
        lay.addLayout(row)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(15, 34, 56, 110))
        self.setGraphicsEffect(shadow)
        self.timer = QTimer(self)  # follows the page: scrolled, resized, another tab
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._follow)
        self.hide()

    # ---- the walk ------------------------------------------------------------------------------
    def start(self, topic: dict) -> None:
        self.topic = topic
        self.show_step(0)

    def stop(self) -> None:
        self._unlink()
        self.timer.stop()
        self.ring.hide()
        self.hide()
        self.topic = {}

    def _next(self) -> None:
        t = self._target
        if isinstance(t, QPushButton) and t.isCheckable() and not t.isChecked() and t.isVisible():
            t.click()  # a tile only shows its list: the next step is about that list (its click goes on by itself)
        else:
            self.show_step(self.at + 1)

    def show_step(self, at: int) -> None:
        steps = self.topic.get("steps") or []
        if at >= len(steps):
            done = self.topic
            self.stop()
            self.assistant.learned(done)
            return
        self._unlink()
        self.at = max(0, at)
        step = steps[self.at]
        w = self.window_
        if step["page"]:
            w.go(step["page"])
        self._target, self._rect = self.find(step)
        self.count.setText(f"{self.topic['title']} · ขั้นที่ {self.at + 1} จาก {len(steps)}")
        name = step["target"]
        named = f"“{name.removeprefix('menu:')}”" if name and not name.startswith("@") else f"แท็บ “{step['tab']}”" if step["tab"] and not name else ""
        self.text.setText(step["text"] + (f"\n{named}" if named else ""))
        self.back_btn.setEnabled(self.at > 0)
        self.next_btn.setText("เสร็จแล้ว ✓" if self.at == len(steps) - 1 else "ต่อไป ›")
        self._link()
        self._reveal()
        self.show()
        self.adjustSize()
        self._follow()
        QTimer.singleShot(60, self._follow)  # a page just opened is laid out by then
        self.timer.start()

    def find(self, step: dict) -> tuple[QWidget | None, QRect]:
        """The widget a step points at, and the part of it (a tab, a menu)."""
        w = self.window_
        name = step["target"]
        if name.startswith("menu:"):
            bar = w.menuBar()
            for act in bar.actions():
                if _clean(act.text()) == name[5:]:
                    return bar, bar.actionGeometry(act)
            return None, QRect()
        page = w.pages.get(step["page"])
        if page is None:
            return None, QRect()
        tabs, index = getattr(page, "tabs", None), -1
        if step["tab"] and isinstance(tabs, QTabWidget):
            index = next((i for i in range(tabs.count()) if _clean(tabs.tabText(i)).startswith(step["tab"])), -1)
            if index < 0:
                return None, QRect()
            tabs.setCurrentIndex(index)
        if not name:
            return (tabs.tabBar(), tabs.tabBar().tabRect(index)) if index >= 0 else (None, QRect())
        inside = tabs.widget(index) if index >= 0 else page
        if name.startswith("@"):
            return _by_name(inside, name[1:]) or _by_name(page, name[1:]), QRect()
        for root in (inside, page):
            found = [b for b in root.findChildren(QPushButton) if _clean(b.text()).startswith(name)]
            if found:
                return next((b for b in found if b.isVisibleTo(w)), found[0]), QRect()
        return None, QRect()

    # ---- goes on when the thing is pressed --------------------------------------------------------------
    def _link(self) -> None:
        t = self._target
        if not isinstance(t, QPushButton):
            return
        if t.menu() is not None:
            signal = t.menu().triggered
        else:
            signal = t.clicked
        at = self.at

        def pressed(*_a):
            # after what the button does (its window is closed by then)
            QTimer.singleShot(0, lambda: self.show_step(at + 1) if self.topic and self.at == at else None)
        signal.connect(pressed)
        self._linked.append((signal, pressed))

    def _unlink(self) -> None:
        for signal, slot in self._linked:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass  # the button is gone
        self._linked.clear()

    # ---- the place of the frame and the bubble ---------------------------------------------------------
    def _reveal(self) -> None:
        """Scroll the page until the target is on screen."""
        here = self._target
        while here is not None and here is not self.window_:
            here = here.parentWidget()
            if isinstance(here, QScrollArea):
                here.ensureWidgetVisible(self._target, 40, 60)

    def _where(self) -> QRect:
        t = self._target
        try:
            if t is None or not t.isVisible():
                return QRect()
            rect = self._rect if not self._rect.isEmpty() else t.rect()
            box = QRect(t.mapTo(self.window_, rect.topLeft()), rect.size())
            seen = t.visibleRegion().boundingRect().translated(t.mapTo(self.window_, QPoint(0, 0)))
        except RuntimeError:  # rebuilt by its page
            self._target = None
            return QRect()
        return box.intersected(seen)

    def _follow(self) -> None:
        if not self.topic:
            return
        box = self._where()
        w = self.window_
        step = self.topic["steps"][self.at]
        note = ""
        if step["page"] and w.current_page() != step["page"]:
            note = "คุณอยู่คนละหน้า – กดปุ่มด้านล่างเพื่อกลับมาขั้นนี้"
        elif isinstance(self._target, QPushButton) and self._target.isVisibleTo(w) and not self._target.isEnabled():
            tip = self._target.toolTip().split("\n", 1)[0]
            note = "ปุ่มนี้ยังกดไม่ได้ – เลือกแถวหรือเตรียมข้อมูลก่อน" + (f" ({tip})" if tip else "")
        elif self._target is not None and not self._target.isVisibleTo(w):
            note = "ปุ่มนี้ยังไม่ขึ้น – ทำขั้นก่อนหน้าก่อน หรือปุ่มนี้มีเฉพาะตอนที่ต้องใช้"
        away = note.startswith("คุณอยู่")
        self.back_btn.setText("กลับมาขั้นนี้" if away else "‹ ย้อน")
        if away != bool(self.back_btn.property("away")):
            self.back_btn.setProperty("away", away)
            self.back_btn.clicked.disconnect()
            self.back_btn.clicked.connect(lambda: self.show_step(self.at if away else self.at - 1))
        self.back_btn.setEnabled(away or self.at > 0)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.adjustSize()
        size = self.sizeHint().expandedTo(self.size())
        area = w.rect().adjusted(12, 12, -12, -12)
        if box.isEmpty() or away:
            self.ring.hide()
            self.move(area.right() - size.width(), area.bottom() - size.height() - 24)
        else:
            self.ring.setGeometry(box.adjusted(-9, -9, 9, 9))
            self.ring.beat += 1
            self.ring.update()
            self.ring.show()
            self.ring.raise_()
            self.move(self._beside(box, size, area))
        self.raise_()

    @staticmethod
    def _beside(box: QRect, size, area: QRect) -> QPoint:
        gap = 16
        x = max(area.left(), min(box.center().x() - size.width() // 2, area.right() - size.width()))
        y = max(area.top(), min(box.center().y() - size.height() // 2, area.bottom() - size.height()))
        if box.bottom() + gap + size.height() <= area.bottom():
            return QPoint(x, box.bottom() + gap)
        if box.top() - gap - size.height() >= area.top():
            return QPoint(x, box.top() - gap - size.height())
        if box.right() + gap + size.width() <= area.right():
            return QPoint(box.right() + gap, y)
        if box.left() - gap - size.width() >= area.left():
            return QPoint(box.left() - gap - size.width(), y)
        return QPoint(area.right() - size.width(), area.bottom() - size.height())  # over a big table: its corner


class AssistantPanel(QFrame):
    """The panel on the right of the window: ask, read, be led."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("AssistantPanel")
        self.window_, self.state = window, window.state
        self.service = window.mobile_hub.service
        self.back: list = []
        self._now = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QFrame()
        head.setObjectName("AssistantHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 10, 8, 10)
        title = QLabel("ผู้ช่วย")
        title.setObjectName("AssistantTitle")
        hl.addWidget(title, 1)
        self.home_btn = QPushButton("หน้าแรก")
        self.home_btn.setObjectName("AssistantHeadBtn")
        self.home_btn.clicked.connect(self.home)
        close = QPushButton("✕")
        close.setObjectName("AssistantHeadBtn")
        close.setToolTip("ปิด (Esc) – กด F1 เรียกอีกครั้ง")
        close.clicked.connect(self.hide)
        for b in (self.home_btn, close):
            b.setCursor(Qt.PointingHandCursor)
            hl.addWidget(b)
        lay.addWidget(head)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("AssistantScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.scroll, 1)
        ask = QHBoxLayout()
        ask.setContentsMargins(12, 8, 12, 12)
        self.input = QLineEdit()
        self.input.setPlaceholderText("พิมพ์ถาม เช่น เบิกของยังไง")
        self.input.setMaxLength(200)
        self.input.returnPressed.connect(self.ask)
        ask.addWidget(self.input, 1)
        go = button("ถาม", "primary")
        go.clicked.connect(self.ask)
        ask.addWidget(go)
        lay.addLayout(ask)
        self.guide = Guide(window, self)
        window.installEventFilter(self)
        window.nav.currentItemChanged.connect(self._page_changed)
        self.hide()

    # ---- what the person did before, per user of the program --------------------------------------------
    def _key(self, name: str) -> str:
        return f"assistant/{self.state.actor.id}/{name}"

    def _get(self, name: str) -> str:
        return str(self.state.settings.get(self._key(name), "") or "")

    def _set(self, name: str, value: str) -> None:
        self.state.settings.set(self._key(name), value)

    @property
    def lessons_done(self) -> set[str]:
        return {k for k in self._get("learned").split(",") if k}

    def welcome(self) -> None:
        """The first time this person uses the program: say hello and ask what they do."""
        if self._get("seen") or (self.state.signin_on and self.state.actor.id == "viewer"):
            return
        self._set("seen", "1")
        self.open()

    # ---- open and close --------------------------------------------------------------------------------
    def toggle(self) -> None:
        self.hide() if self.isVisible() else self.open()

    def open(self) -> None:
        self.guide.stop()
        self.home()
        self._place()
        self.show()
        self.raise_()
        self.input.setFocus()

    def _place(self) -> None:
        w = self.window_
        top = w.centralWidget().geometry().top()
        height = w.centralWidget().height()
        self.setGeometry(w.width() - min(WIDTH, w.width()), top, min(WIDTH, w.width()), height)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Resize and self.isVisible():
            self._place()
        elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            if self.guide.isVisible():
                self.guide.stop()
            elif self.isVisible():
                self.hide()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def _page_changed(self, *_args) -> None:
        if self.isVisible() and self._now == "home":
            self.home()

    # ---- what is shown -----------------------------------------------------------------------------------
    def _fresh(self) -> QVBoxLayout:
        body = QWidget()
        body.setObjectName("AssistantBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        self.scroll.setWidget(body)
        return lay

    @staticmethod
    def _label(lay, text: str, name: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName(name)
        lab.setWordWrap(True)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(lab)
        return lab

    @staticmethod
    def _choice(lay, text: str, run, kind: str = "AssistantChoice") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(kind)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: run())
        lay.addWidget(b)
        return b

    def home(self) -> None:
        self._now = "home"
        self.back.clear()
        self.home_btn.setVisible(False)
        lay = self._fresh()
        job = self._get("job")
        if job not in brain.JOBS:
            who = self.state.actor.label if self.state.signin_on else ""
            self._label(lay, f"สวัสดีครับ {who}".strip(), "AssistantBig")
            self._label(lay, "ผมช่วยสอนใช้โปรแกรมและพาทำทีละขั้นได้ คุณทำงานส่วนไหนครับ", "AssistantSay")
            for key, (name, what, _t) in brain.JOBS.items():
                self._choice(lay, f"{name}\n{what}", lambda k=key: self.set_job(k))
            self._label(lay, "คำถามและข้อมูลอยู่ในเครื่องนี้เท่านั้น", "AssistantSmall")
            lay.addStretch(1)
            return
        nxt = next_action(self.state)
        self._label(lay, "ทำต่อจากตรงนี้", "AssistantHeading")
        self._choice(lay, f"{nxt.text}  ›", self._run_next, "AssistantMain")
        page = brain.page_help(self.window_.current_page())
        if page["say"]:
            self._label(lay, "หน้านี้ใช้ทำอะไร", "AssistantHeading")
            self._label(lay, page["say"], "AssistantSay")
            for m in page["more"]:
                self._choice(lay, m["title"], lambda k=m["key"]: self.topic(k))
        todo = brain.lessons(self.service, job, self.lessons_done)
        done = sum(1 for t in todo if t["done"])
        self._label(lay, f"สิ่งที่ควรลอง – {brain.JOBS[job][0]} ({done}/{len(todo)})", "AssistantHeading")
        bar = QProgressBar()
        bar.setObjectName("AssistantBar")
        bar.setRange(0, len(todo))
        bar.setValue(done)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        lay.addWidget(bar)
        for t in todo:
            self._choice(lay, ("✓  " if t["done"] else "○  ") + t["title"], lambda k=t["key"]: self.topic(k),
                         "AssistantDone" if t["done"] else "AssistantChoice")
        self._choice(lay, "เปลี่ยนส่วนงานของฉัน", lambda: self.set_job(""), "AssistantLink")
        lay.addStretch(1)

    def set_job(self, key: str) -> None:
        self._set("job", key)
        self.home()

    def _run_next(self) -> None:
        self.hide()
        self.window_.run_next()

    def ask(self) -> None:
        question = self.input.text().strip()
        if not question:
            return
        self.input.clear()
        self.show_answer(brain.answer(self.service, question, self.window_.current_page()), question)

    def topic(self, key: str) -> None:
        if key.startswith("job:"):
            self.set_job(key[4:])
        else:
            self.show_answer(brain.topic(key))

    def show_answer(self, a: dict, question: str = "", back: bool = False) -> None:
        if not back and isinstance(self._now, tuple):
            self.back.append(self._now)
        self._now = (a, question)
        self.home_btn.setVisible(True)
        lay = self._fresh()
        if self.back:
            self._choice(lay, "‹ คำตอบก่อนหน้า", self._previous, "AssistantLink")
        if question:
            self._label(lay, question, "AssistantAsked")
        self._label(lay, a["title"], "AssistantBig")
        if a["say"]:
            self._label(lay, a["say"], "AssistantSay")
        for line in a["lines"]:
            text = line["text"] + (f"\n{line['sub']}" if line.get("sub") else "")
            if line.get("open"):
                self._choice(lay, text, lambda o=line["open"]: self.open_place(o))
            else:
                self._label(lay, text, "AssistantSay")
        if a.get("open"):
            self._choice(lay, f"{a['open']['text']}  ›", lambda: self.open_place(a["open"]), "AssistantMain")
        for i, step in enumerate(a["steps"], 1):
            name = step["target"].removeprefix("menu:")
            named = f"  “{name}”" if name and not name.startswith("@") else ""
            self._label(lay, f"{i}.  {step['text']}{named}", "AssistantStep")
        if a["steps"]:
            self._choice(lay, "พาทำทีละขั้น  ›", lambda: self.lead(a), "AssistantMain")
        if a["more"]:
            self._label(lay, "เรื่องที่เกี่ยวข้อง" if a["kind"] in ("topic", "data") else "เลือกจากนี้", "AssistantHeading")
            for m in a["more"]:
                self._choice(lay, m["title"], lambda k=m["key"]: self.topic(k))
        lay.addStretch(1)

    def _previous(self) -> None:
        if self.back:
            a, question = self.back.pop()
            self.show_answer(a, question, back=True)

    # ---- doing it ------------------------------------------------------------------------------------------
    def lead(self, a: dict) -> None:
        self.hide()
        self.guide.start(a)

    def learned(self, a: dict) -> None:
        """A walk is finished: tick it, and offer the next thing to try."""
        self._set("learned", ",".join(sorted(self.lessons_done | {a["key"]})))
        job = self._get("job")
        left = [t for t in brain.lessons(self.service, job, self.lessons_done) if not t["done"]] if job in brain.JOBS else []
        self.back.clear()
        self._now = None
        self._place()
        self.show()
        self.raise_()
        self.show_answer({"kind": "done", "title": "เรียบร้อยครับ", "say": f"จบเรื่อง {a['title']} แล้ว ลืมเมื่อไรกด F1 ถามได้เสมอ",
                          "lines": [], "steps": [], "more": left[:3] or a["more"][:3]})

    def open_place(self, place: dict) -> None:
        """Go where an answer points: a page, with its section, its job or its search."""
        w = self.window_
        w.go(place["page"])
        page = w.pages[place["page"]]
        if place.get("order"):
            self.window_.pages["today"].open_order(place["order"])
        if place.get("section"):
            page.show_section(place["section"])
        elif place.get("job"):
            page._select_job(place["job"])
        elif place.get("find"):
            page.tabs.setCurrentIndex(0)
            page.stock_search.setText(place["find"])
        self.hide()
