"""The mobile app inside the program: MobileService on the data of the program, the HTTPS server for the phones,
and the Qt glue - the server threads run their calls on the main thread, changes made on the PC reach the phones."""

from __future__ import annotations

import importlib
import threading

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot

from ..core import ports
from ..core import tunnel as tunnels
from ..core.awake import Awake
from ..core.joining import LinkInfo
from ..core.mobile import MobileService
from ..core.mobile_server import Busy, MobileServer
from ..core.shelf import NotSaved
from . import photos
from .state import AppState


CLEAR_AFTER = 40_000  # ms


WAITING, STARTED, ABANDONED = "waiting", "started", "abandoned"


class _Job:
    """One call for the main thread. Who asked may give up only while it has not started: a phone that was told "busy"
    sends the same again, and that must not be done twice."""

    def __init__(self, fn, args, kw):
        self.fn, self.args, self.kw = fn, args, kw
        self.state = WAITING
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.value = None
        self.error: BaseException | None = None

    def give_up(self) -> bool:
        """It will never run. False: too late, it is running or done."""
        with self.lock:
            if self.state == WAITING:
                self.state = ABANDONED
            return self.state == ABANDONED

    def run(self) -> None:
        with self.lock:
            if self.state != WAITING:
                return
            self.state = STARTED
        try:
            self.value = self.fn(*self.args, **self.kw)
        except BaseException as e:  # noqa: BLE001 - raised again on the server thread
            self.error = e
        finally:
            self.done.set()


class MainThreadExecutor(QObject):
    """executor(fn, *args) from any thread: fn runs on the thread of this object (the Qt main thread).

    Busy when it did not begin within `timeout` s: then it is taken back and never runs. When it did begin, the answer is
    waited for `more` s longer; Busy after that means "not known yet" - the same request id finds the answer later."""

    _run = Signal(object)

    def __init__(self, timeout: float = 15.0, more: float = 60.0):
        super().__init__()
        self.timeout, self.more = timeout, more
        self._run.connect(self._exec)

    @Slot(object)
    def _exec(self, job: _Job) -> None:
        job.run()

    def __call__(self, fn, *args, **kw):
        if QThread.currentThread() is self.thread():
            return fn(*args, **kw)
        job = _Job(fn, args, kw)
        self._run.emit(job)
        if not job.done.wait(self.timeout) and (job.give_up() or not job.done.wait(self.more)):
            raise Busy("the program is busy")
        if job.error is not None:
            raise job.error
        return job.value


class MobileHub(QObject):
    changed = Signal()  # devices, inbox or the server changed: the page shows it again
    event = Signal(str, object)  # something a phone did: kind ('problem', 'count', 'pick', 'device', 'record' …), payload
    online_changed = Signal()  # the link from outside the factory (its state comes from the tunnel's thread)
    download_progress = Signal(int, int)  # cloudflared being downloaded: bytes, total
    _downloaded = Signal()  # from the download thread: open the tunnel on the main thread
    _shortened = Signal(str, str)  # (long link, short link) from the thread that asked is.gd
    invite_shortened = Signal(str, str)  # (invitation link, its short link - "" when none) for the invitation dialog

    service_changed = Signal()  # this PC joined / left the main PC: .service and .folder are those of the other data

    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self._make_service()
        self.executor = MainThreadExecutor()
        self.server: MobileServer | None = None
        self.error = ""
        self.notice = ""  # another port than the chosen one is in use
        self.other_program = ""  # the port is taken by this program, opened by another user of this PC: its address
        self._setup_taken = 0  # the port of the setup page that was not free
        self.awake = Awake()
        self.tunnel: tunnels.Tunnel | None = None
        self.online_error = ""
        self.downloading = False
        self.online_changed.connect(self._online_now)
        self._downloaded.connect(self.start_online)
        self._shortened.connect(self._short_now)
        self.short_url = ""
        self._short_for = ""
        for signal in (state.jobs_changed, state.stock_changed, state.ledger_changed, state.catalog_changed,
                       state.laser_changed, state.models_changed, state.orders_changed):
            signal.connect(self._pc_changed)
        self._warming = QTimer(self)  # the pictures of the Part Lists are looked at little by little
        self._warming.setInterval(120)
        self._warming.timeout.connect(self._warm)
        state.models_changed.connect(self._warm_soon)
        photos.use(self.service.sharp)
        self._clearing = QTimer(self)  # the real pictures are made clearer when the program has been open for a while
        self._clearing.setSingleShot(True)
        self._clearing.setInterval(CLEAR_AFTER)
        self._clearing.timeout.connect(self._clear_all)
        state.models_changed.connect(self._clearing.start)
        self._clearing.start()
        self._role = (state.role, self.folder)
        state.link_changed.connect(self._role_now)
        QCoreApplication.instance().aboutToQuit.connect(self._quitting)

    def _make_service(self) -> None:
        """MobileService on the data in use; on a joined PC the one that sends every change to the main PC."""
        kind = MobileService
        if self.state.role == "joined":
            try:
                kind = getattr(importlib.import_module("..pc_link", __name__), "RemoteService", MobileService)
            except ModuleNotFoundError as e:
                if not str(e.name).endswith("pc_link"):
                    raise
        self.folder = self.state.data_dir() / "mobile"
        self.service = kind(self.state, self.folder, on_event=self._on_event)

    @Slot()
    def _quitting(self) -> None:
        self.service.sharp.stop()
        self.awake.off()

    # ---- what this PC is (alone / main / joined) -----------------------------------------------------------
    @property
    def joined(self) -> bool:
        return self.state.role == "joined"

    @Slot()
    def _role_now(self) -> None:
        before, self._role = self._role, (self.state.role, self.state.data_dir() / "mobile")
        if self._role[1] != before[1]:
            self.stop()  # a joined PC opens no port and no link to the outside
            self.service.sharp.stop()
            self._make_service()
            photos.use(self.service.sharp)
            self.service_changed.emit()
        if self._role[0] == "main" and before[0] != "main":
            QTimer.singleShot(0, self._start_main)  # the other PCs come through the same server
        self._stay_awake()
        self.changed.emit()

    @Slot()
    def _start_main(self) -> None:
        if self.state.role == "main" and not self.running and not self.start():
            self.state.notify(f"เปิดการเชื่อมต่อของเครื่องหลักไม่ได้: {self.error}")

    def _stay_awake(self) -> None:
        self.awake.set(self.running and self.state.role == "main")

    def main_pc(self) -> tuple[str, str]:
        """(name, address of the mobile app) of the main PC, on a joined one."""
        link = self._main()
        return (link.host or link.addresses[0], f"https://{link.addresses[0]}:{link.port}/") if link else ("", "")

    def main_setup_url(self) -> str:
        """The page of the main PC that helps a phone to install the app (its port may be another one there)."""
        link = self._main()
        return f"http://{link.addresses[0]}:{link.http_port}/" if link else ""

    def _main(self) -> LinkInfo | None:
        if not self.joined:
            return None
        return getattr(self.state.link, "info", None) or LinkInfo.load(self.state.base_dir())

    @Slot()
    def _pc_changed(self) -> None:
        self.service.bump("pc")

    @Slot()
    def _warm_soon(self) -> None:
        if self.running:
            self._warming.start()

    @Slot()
    def _warm(self) -> None:
        if not self.running or self.service.warm_pictures():
            self._warming.stop()

    @Slot()
    def _clear_all(self) -> None:
        threading.Thread(target=self.service.sharp.tidy, daemon=True, name="photo-tidy").start()
        self.service.sharp.ask_all(self.service.real_pictures())

    def _on_event(self, kind: str, payload) -> None:
        self.event.emit(kind, payload)
        if kind not in ("record", "scrap"):
            self.changed.emit()

    # ---- the server ----------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.server is not None and self.server.running

    def option(self, key: str):
        if key in ("autostart", "online_auto") and self.joined:
            return False
        if key == "autostart" and self.state.role == "main":
            return True  # the others can do nothing without it
        return self.service.data.option(key)

    def set_options(self, **values) -> None:
        self.service.data.options.update(values)
        self.service.save()

    def start(self) -> bool:
        if self.running:
            return True
        self.error = self.notice = self.other_program = ""
        self._setup_taken = 0
        if self.joined:
            self.error = "เครื่องนี้ใช้ข้อมูลร่วมกับเครื่องหลัก – มือถือเชื่อมต่อกับเครื่องหลักโดยตรง"
            self.changed.emit()
            return False
        try:
            port, http_port = self._ports()
            server = MobileServer(self.service, self.folder / "certs", self.executor, port=port, http_port=http_port)
            server.start()
        except (OSError, NotSaved) as e:
            self.error = str(e)
            self.changed.emit()
            return False
        self.server = server
        if http_port == 0:
            self._say_setup_port(server.http_port)
        if not self.service.pairing_open:
            self.service.new_pair_code()
        self._warm_soon()
        self._stay_awake()
        self.changed.emit()
        return True

    def _ports(self) -> tuple[int, int]:
        """The ports to open: the chosen ones, or others when another program has them. OSError says why not.
        The app's port changes by itself only when nobody would look for the program at the old one."""
        port, http_port = int(self.option("port")), int(self.option("http_port"))
        if port and not ports.soon_free(port):
            if ports.is_this_program(port):
                self.other_program = f"https://127.0.0.1:{port}/"
                raise OSError(f"โปรแกรมนี้เปิดใช้พอร์ต {port} อยู่แล้วบนเครื่องนี้ (อาจเปิดโดยผู้ใช้อื่นของเครื่อง) – "
                              "ปิดที่นั่นก่อน หรือให้ชุดนี้ใช้ข้อมูลร่วมกัน")
            other = ports.next_free(port, but=http_port) if self._nobody_knows_the_port() else 0
            if not other:
                raise OSError(f"พอร์ต {port} มีโปรแกรมอื่นใช้อยู่ – ปิดโปรแกรมนั้น หรือเปลี่ยนพอร์ต "
                              "(มือถือและคอมที่จับคู่แล้วต้องเปิดที่อยู่ใหม่)")
            self.set_options(port=other)
            self.notice = f"พอร์ต {port} มีโปรแกรมอื่นใช้อยู่ – แอปใช้พอร์ต {other} แทน"
            port = other
        if http_port and (http_port == port or not ports.soon_free(http_port)):
            taken, http_port = http_port, ports.next_free(http_port, but=port)  # 0: whatever the system gives
            self._setup_taken = taken
            if http_port:
                self._say_setup_port(http_port)
        return port, http_port

    def _nobody_knows_the_port(self) -> bool:
        """No phone or PC is paired, and no tunnel of the company points to it."""
        return all(d.revoked for d in self.service.data.devices) and self.option("online_mode") == tunnels.QUICK

    def _say_setup_port(self, port: int) -> None:
        if self._setup_taken and port:
            text = f"พอร์ต {self._setup_taken} มีโปรแกรมอื่นใช้อยู่ – ครั้งนี้หน้าติดตั้งใช้พอร์ต {port} แทน"
            self.notice = " · ".join(x for x in (self.notice, text) if x)

    def stop(self) -> None:
        self.stop_online()
        if self.server is not None:
            self.server.stop()
        self.server = None
        self._stay_awake()
        self.changed.emit()

    # ---- ใช้จากนอกโรงงาน (ออนไลน์) --------------------------------------------------------------------------
    @property
    def online(self) -> bool:
        return self.tunnel is not None and self.tunnel.state == tunnels.ON and bool(self.tunnel.public_url)

    @property
    def online_state(self) -> str:
        if self.downloading:
            return tunnels.STARTING
        return self.tunnel.state if self.tunnel is not None else (tunnels.ERROR if self.online_error else tunnels.OFF)

    def online_url(self) -> str:
        return self.tunnel.public_url if self.online else ""

    def needs_download(self) -> bool:
        return self.option("online_mode") != tunnels.OWN and tunnels.find_cloudflared(self.folder) is None

    def start_online(self) -> bool:
        """Open the link from outside (the server must be on). cloudflared missing: download it first (a thread)."""
        self.online_error = ""
        if not self.running and not self.start():
            self.online_error = self.error
            self.online_changed.emit()
            return False
        if self.tunnel is not None and self.tunnel.running:
            return True
        if self.needs_download():
            if not self.downloading:
                self.downloading = True
                threading.Thread(target=self._download, daemon=True, name="cloudflared-download").start()
            self.online_changed.emit()
            return True
        self.tunnel = tunnels.Tunnel(self.folder, self.server.port, self.option("online_mode"),
                                     self.option("online_token"), self.option("online_url"),
                                     on_change=self.online_changed.emit)
        self.tunnel.start()
        self.online_changed.emit()
        return self.tunnel.state != tunnels.ERROR

    def _download(self) -> None:
        try:
            tunnels.download_cloudflared(self.folder, lambda done, total: self.download_progress.emit(done, total))
        except Exception as e:  # noqa: BLE001 - shown on the page
            self.online_error = f"ดาวน์โหลด cloudflared ไม่ได้: {e or type(e).__name__} · {tunnels.install_hint()}"
            self.downloading = False
            self.online_changed.emit()
            return
        self.downloading = False
        self._downloaded.emit()

    def stop_online(self) -> None:
        if self.tunnel is not None:
            self.tunnel.on_change = None
            self.tunnel.stop()
        self.tunnel = None
        self.online_error = ""
        self._online_now()

    @Slot()
    def _online_now(self) -> None:
        """The tunnel's state on the main thread: the phones learn the link (hello / settings), the page shows it."""
        url = self.online_url()
        if self.tunnel is not None and self.tunnel.state == tunnels.ERROR:
            self.online_error = self.tunnel.error
        if url != self._short_for:  # a new link: shorten it (the long one of a quick tunnel only)
            self._short_for, self.short_url = url, ""
            if url and self.option("online_short") and self.option("online_mode") == tunnels.QUICK:
                threading.Thread(target=self._shorten, args=(url,), daemon=True, name="shorten").start()
        if self.service.online_url != url or self.service.online_short != self.short_url:
            self.service.online_url, self.service.online_short = url, self.short_url
            self.service.bump("online")
        self.changed.emit()

    def _shorten(self, url: str) -> None:
        self._shortened.emit(url, tunnels.shorten(url + "/"))

    @Slot(str, str)
    def _short_now(self, url: str, short: str) -> None:
        if url == self._short_for and url == self.online_url():
            self.short_url = short
            self._online_now()

    def reshorten(self) -> None:
        """The short-link option changed: shorten the link again (or drop the short one)."""
        self._short_for = ""
        self._online_now()

    def invite_link(self, code: str) -> str:
        """The link of an invitation (one phone, from anywhere): the app online with the code."""
        return f"{self.online_url()}/?pair={code}" if self.online and code else ""

    def shorten_invite(self, code: str) -> bool:
        """Ask for a short link of an invitation (a thread; invite_shortened gives it). False: not shortened (the
        option is off, or the link is the company's own and short already)."""
        link = self.invite_link(code)
        if not link or not self.option("online_short") or self.option("online_mode") != tunnels.QUICK:
            return False
        threading.Thread(target=lambda: self.invite_shortened.emit(link, tunnels.shorten(link)), daemon=True,
                         name="shorten-invite").start()
        return True

    def share_url(self) -> str:
        """The link to send: the short one when there is one."""
        return self.short_url or (self.online_url() + "/" if self.online else "")

    def restart(self) -> bool:
        was_online = self.tunnel is not None and self.tunnel.running
        self.stop()
        ok = self.start()
        if ok and was_online:
            self.start_online()
        return ok

    def addresses(self) -> list[str]:
        return self.server.addresses if self.server is not None else []

    def setup_url(self, ip: str | None = None) -> str:
        if self.server is None:
            return ""
        return self.server.setup_url(ip, self.service.pair_code if self.service.pairing_open else "")

    def app_url(self, ip: str | None = None) -> str:
        return self.server.app_url(ip) if self.server is not None else ""

    def pending(self) -> int:
        return sum(1 for s in self.service.data.inbox if s.is_open)
