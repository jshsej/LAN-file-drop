"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)

tkinter UI: 피어 목록, 파일 보내기, 받기 수락 창, 전송 진행률.

[스레드 규칙]
tkinter 는 메인 스레드에서만 다뤄야 한다. 그런데 수락 요청(B 의 서버 스레드)과
진행률(C 의 다운로드 스레드)은 다른 스레드에서 온다. 그래서 다른 스레드는 할 일을
큐에 넣기만 하고, 메인 스레드가 100ms 마다 큐를 비우며 화면을 바꾼다.
  - ask_accept(), update_progress(), set_status() 는 어느 스레드에서 불러도 안전하다.

다른 모듈과 연결:
  ui = FileDropUI(my_name, get_peers=discovery.peers, on_send=client.send_file)
  server = FileServer(..., on_offer=ui.ask_accept)          # B
  client 는 ui.update_progress(key, label, received, total) 호출  # C
  ui.run()                                                   # 메인 스레드에서 마지막에

단독 실행:
  python ui.py --demo                 # 가짜 피어/전송으로 화면만 확인
  python ui.py --live --name 보광      # 실제 디스커버리 + UI (전송은 C 파트 연결 전)
"""
import argparse
import queue
import socket
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

ACCEPT_TIMEOUT = 30   # 초. 이 안에 응답이 없으면 거절로 처리


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


class FileDropUI:
    def __init__(self, my_name: str, get_peers, on_send, on_close=None):
        self.get_peers = get_peers          # () -> list[dict]
        self.on_send = on_send              # (peer: dict, path: str) -> None, 별도 스레드에서 호출됨
        self.on_close = on_close
        self._q: queue.Queue = queue.Queue()
        self._main_thread = threading.get_ident()
        self._rows: dict[str, dict] = {}    # 전송 key -> 진행률 위젯

        self.root = tk.Tk()
        self.root.title(f"LAN File Drop - {my_name}")
        self.root.geometry("560x480")
        self.root.minsize(460, 380)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._build(my_name)
        self.root.after(100, self._drain_queue)
        self.root.after(200, self._refresh_peers)

    # ------------------------------------------------------------ 화면 구성

    def _build(self, my_name: str) -> None:
        pad = {"padx": 10, "pady": 6}
        ttk.Label(self.root, text=f"내 이름: {my_name}", font=("", 11, "bold")).pack(anchor="w", **pad)

        box = ttk.LabelFrame(self.root, text="같은 네트워크의 기기")
        box.pack(fill="both", expand=True, padx=10, pady=4)
        self.tree = ttk.Treeview(box, columns=("name", "addr"), show="headings", height=6,
                                 selectmode="browse")
        self.tree.heading("name", text="이름")
        self.tree.heading("addr", text="주소")
        self.tree.column("name", width=220)
        self.tree.column("addr", width=200)
        self.tree.pack(fill="both", expand=True, padx=6, pady=6)
        self.tree.bind("<Double-1>", lambda e: self._send_clicked())
        self.empty_label = ttk.Label(box, text="기기를 찾는 중...", foreground="gray")

        btns = ttk.Frame(self.root)
        btns.pack(fill="x", padx=10)
        self.send_btn = ttk.Button(btns, text="파일 보내기...", command=self._send_clicked)
        self.send_btn.pack(side="right")

        self.xfer_box = ttk.LabelFrame(self.root, text="전송")
        self.xfer_box.pack(fill="both", expand=True, padx=10, pady=6)
        self.xfer_empty = ttk.Label(self.xfer_box, text="진행 중인 전송이 없습니다", foreground="gray")
        self.xfer_empty.pack(pady=8)

        self.status = ttk.Label(self.root, text="준비", relief="sunken", anchor="w")
        self.status.pack(fill="x", side="bottom")

    # ------------------------------------------------------------ 스레드 안전 API

    def ask_accept(self, offer: dict) -> bool:
        """받기 수락 여부를 묻고 True/False 반환. 다른 스레드에서 부르면 응답까지 기다린다.
        offer = {"from": 보낸 사람 이름, "name": 파일 이름, "size": 바이트}"""
        if threading.get_ident() == self._main_thread:
            raise RuntimeError("ask_accept 는 네트워크 스레드에서 불러야 함 (메인 스레드면 화면이 멈춤)")
        done = threading.Event()
        result = {"ok": False}
        self._q.put(lambda: self._show_accept_dialog(offer, result, done))
        done.wait(ACCEPT_TIMEOUT + 2)
        return result["ok"]

    def update_progress(self, key: str, label: str, received: int, total: int) -> None:
        """key: 전송마다 고유한 값(file_id 등), label: 화면에 보일 이름"""
        self._q.put(lambda: self._set_progress(key, label, received, total))

    def set_status(self, text: str) -> None:
        self._q.put(lambda: self.status.config(text=text))

    def run(self) -> None:
        self.root.mainloop()

    # ------------------------------------------------------------ 메인 스레드 내부

    def _drain_queue(self) -> None:
        try:
            while True:
                self._q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def _refresh_peers(self) -> None:
        selected = self._selected_peer()
        peers = self.get_peers()
        self.tree.delete(*self.tree.get_children())
        for p in peers:
            self.tree.insert("", "end", iid=p["id"], values=(p["name"], f"{p['ip']}:{p['port']}"))
        if selected and self.tree.exists(selected["id"]):
            self.tree.selection_set(selected["id"])
        if peers:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self._peers_cache = {p["id"]: p for p in peers}
        self.root.after(1000, self._refresh_peers)

    def _selected_peer(self) -> dict | None:
        sel = self.tree.selection()
        if not sel:
            return None
        return getattr(self, "_peers_cache", {}).get(sel[0])

    def _send_clicked(self) -> None:
        peer = self._selected_peer()
        if not peer:
            self.status.config(text="먼저 목록에서 받을 기기를 고르세요")
            return
        path = filedialog.askopenfilename(title=f"{peer['name']}에게 보낼 파일")
        if not path:
            return
        self.status.config(text=f"{peer['name']}에게 전송 요청 중...")
        threading.Thread(target=self._safe_send, args=(peer, path), daemon=True).start()

    def _safe_send(self, peer: dict, path: str) -> None:
        try:
            self.on_send(peer, path)
        except Exception as e:
            self.set_status(f"전송 실패: {e}")

    def _show_accept_dialog(self, offer: dict, result: dict, done: threading.Event) -> None:
        win = tk.Toplevel(self.root)
        win.title("파일 받기")
        win.resizable(False, False)
        win.transient(self.root)
        msg = (f"{offer.get('from', '알 수 없음')}님이 파일을 보내려 합니다.\n\n"
               f"{offer.get('name', '?')}  ({human_size(offer.get('size', 0))})")
        ttk.Label(win, text=msg, justify="left", padding=16).pack()
        remain = ttk.Label(win, foreground="gray")
        remain.pack()

        def finish(ok: bool):
            if done.is_set():
                return
            result["ok"] = ok
            done.set()
            win.destroy()
            self.status.config(text=f"{offer.get('name')} {'받기 수락' if ok else '거절'}")

        row = ttk.Frame(win, padding=12)
        row.pack()
        ttk.Button(row, text="거절", command=lambda: finish(False)).pack(side="left", padx=6)
        ttk.Button(row, text="받기", command=lambda: finish(True)).pack(side="left", padx=6)
        win.protocol("WM_DELETE_WINDOW", lambda: finish(False))

        deadline = time.monotonic() + ACCEPT_TIMEOUT

        def tick():
            if done.is_set():
                return
            left = int(deadline - time.monotonic())
            if left <= 0:
                finish(False)
                return
            remain.config(text=f"{left}초 후 자동 거절")
            self.root.after(500, tick)  # 수락 창이 닫힌 뒤에도 done을 검사하고 안전하게 마치도록 한다.
        tick()
        # 메인 창 가운데에 띄우기
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.focus_force()

    def _set_progress(self, key: str, label: str, received: int, total: int) -> None:
        row = self._rows.get(key)
        if row is None:
            self.xfer_empty.pack_forget()
            frame = ttk.Frame(self.xfer_box, padding=(6, 4))
            frame.pack(fill="x")
            name = ttk.Label(frame, text=label, width=28, anchor="w")
            name.pack(side="left")
            bar = ttk.Progressbar(frame, maximum=100)
            bar.pack(side="left", fill="x", expand=True, padx=6)
            text = ttk.Label(frame, width=18, anchor="e")
            text.pack(side="left")
            row = self._rows[key] = {"bar": bar, "text": text}
        pct = 100.0 * received / total if total else 0
        row["bar"]["value"] = pct
        if total and received >= total:
            row["text"].config(text=f"완료 {human_size(total)}")
        else:
            row["text"].config(text=f"{pct:4.0f}%  {human_size(received)}")

    def _close(self) -> None:
        if self.on_close:
            try:
                self.on_close()
            except Exception as e:
                print(f"[ui] 종료 처리 오류: {e}")
        self.root.destroy()


# ---------------------------------------------------------------- 단독 실행

def _demo() -> None:
    peers = [
        {"name": "팀원-노트북", "ip": "192.168.0.21", "port": 8080, "id": "demo1"},
        {"name": "보광-PC", "ip": "192.168.0.12", "port": 8080, "id": "demo2"},
    ]

    def fake_transfer(key, label, total, speed=8 * 1024 * 1024):
        got = 0
        while got < total:
            time.sleep(0.1)
            got = min(total, got + speed // 10)
            ui.update_progress(key, label, got, total)
        ui.set_status(f"{label} 완료")

    def fake_send(peer, path):
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        fake_transfer(f"up-{time.time()}", f"↑ {name} → {peer['name']}", 60 * 1024 * 1024)

    def fake_incoming():
        time.sleep(2)
        offer = {"from": "팀원-노트북", "name": "발표자료.pdf", "size": 120 * 1024 * 1024}
        if ui.ask_accept(offer):
            fake_transfer("down-1", f"↓ {offer['name']}", offer["size"])

    ui = FileDropUI("데모", lambda: peers, fake_send)
    threading.Thread(target=fake_incoming, daemon=True).start()
    ui.run()


def _live(name: str, port: int) -> None:
    from discovery import Discovery
    d = Discovery(name, port)

    def send_stub(peer, path):
        print(f"[C 파트 연결 전] send_offer({peer['name']} {peer['ip']}:{peer['port']}, {path})")
        ui.set_status("전송 기능은 C 파트(http_client) 연결 후 동작합니다")

    ui = FileDropUI(d.name, d.peers, send_stub, on_close=d.stop)
    d.start()
    ui.set_status(f"{d.ip} 에서 알리는 중 (id={d.id})")
    ui.run()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="가짜 데이터로 화면 확인")
    mode.add_argument("--live", action="store_true", help="실제 디스커버리 + UI")
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    if args.live:
        _live(args.name, args.port)
    else:
        _demo()
