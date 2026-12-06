"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)

tkinter UI: 피어 목록, 파일 보내기, 받기 수락 창, 전송 진행률.

[스레드 규칙]
tkinter 는 메인 스레드에서만 다뤄야 한다. 그런데 수락 요청(서버 스레드)과
진행률(다운로드 스레드)은 다른 스레드에서 온다. 그래서 다른 스레드는 할 일을
큐에 넣기만 하고, 메인 스레드가 100ms 마다 큐를 비우며 화면을 바꾼다.
  - ask_accept(), update_progress(), set_status() 는 다른 스레드에서 불러도 안전하다.

다른 모듈과 연결 (main.py):
  ui = FileDropUI(my_name, get_peers=discovery.peers, on_send=client.send_file)
  http.on_offer = ui.ask_accept
  client.on_progress = ui.update_progress
  ui.run()                                    # 메인 스레드에서 마지막에

단독 실행 (가짜 피어/전송으로 화면만 확인):
  python ui.py
"""
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


class FileDropUI:
    def __init__(self, my_name, get_peers, on_send, on_close=None):
        self.get_peers = get_peers          # () -> 피어 목록
        self.on_send = on_send              # (peer, path) -> None, 별도 스레드에서 호출됨
        self.on_close = on_close
        self.q = queue.Queue()              # 다른 스레드 -> 메인 스레드 작업 큐
        self.rows = {}                      # 전송 key -> 진행률 위젯
        self.peer_by_id = {}

        self.root = tk.Tk()
        self.root.title(f"LAN File Drop - {my_name}")
        self.root.geometry("560x480")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.build(my_name)
        self.root.after(100, self.drain_queue)
        self.root.after(200, self.refresh_peers)

    # ------------------------------------------------------------ 화면 구성

    def build(self, my_name):
        ttk.Label(self.root, text=f"내 이름: {my_name}", font=("", 11, "bold")).pack(anchor="w", padx=10, pady=6)

        box = ttk.LabelFrame(self.root, text="같은 네트워크의 기기")
        box.pack(fill="both", expand=True, padx=10, pady=4)
        self.tree = ttk.Treeview(box, columns=("name", "addr"), show="headings", height=6,
                                 selectmode="browse")
        self.tree.heading("name", text="이름")
        self.tree.heading("addr", text="주소")
        self.tree.pack(fill="both", expand=True, padx=6, pady=6)
        self.empty_label = ttk.Label(box, text="기기를 찾는 중...", foreground="gray")

        ttk.Button(self.root, text="파일 보내기...", command=self.send_clicked).pack(anchor="e", padx=10)

        self.xfer_box = ttk.LabelFrame(self.root, text="전송")
        self.xfer_box.pack(fill="both", expand=True, padx=10, pady=6)

        self.status = ttk.Label(self.root, text="준비", relief="sunken", anchor="w")
        self.status.pack(fill="x", side="bottom")

    # ------------------------------------------------------------ 다른 스레드가 부르는 함수

    def ask_accept(self, offer):
        """받기 수락 여부를 묻고 True/False 반환. 서버 스레드에서 부르고, 사용자가 답할 때까지 기다린다.
        offer = {"from": 보낸 사람 이름, "name": 파일 이름, "size": 바이트, ...}"""
        done = threading.Event()
        result = {"ok": False}

        def ask():                          # 메인 스레드에서 실행됨
            msg = (f"{offer.get('from', '알 수 없음')}님이 파일을 보내려 합니다.\n\n"
                   f"{offer.get('name')}  ({human_size(offer.get('size', 0))})\n\n받으시겠습니까?")
            result["ok"] = messagebox.askyesno("파일 받기", msg, parent=self.root)
            done.set()

        self.q.put(ask)
        done.wait()                          # 사용자가 버튼을 누를 때까지 이 스레드는 대기
        return result["ok"]

    def update_progress(self, key, label, received, total):
        """key: 전송마다 고유한 값(file_id 등), label: 화면에 보일 이름"""
        self.q.put(lambda: self.set_progress(key, label, received, total))

    def set_status(self, text):
        self.q.put(lambda: self.status.config(text=text))

    def run(self):
        self.root.mainloop()

    # ------------------------------------------------------------ 메인 스레드에서 실행

    def drain_queue(self):
        while not self.q.empty():
            self.q.get()()
        self.root.after(100, self.drain_queue)

    def refresh_peers(self):
        """1초마다 피어 목록을 다시 그린다. 선택해 둔 피어는 유지한다."""
        selected = self.tree.selection()
        peers = self.get_peers()
        self.tree.delete(*self.tree.get_children())
        for p in peers:
            self.tree.insert("", "end", iid=p["id"], values=(p["name"], f"{p['ip']}:{p['port']}"))
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        if peers:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.peer_by_id = {p["id"]: p for p in peers}
        self.root.after(1000, self.refresh_peers)

    def send_clicked(self):
        sel = self.tree.selection()
        if not sel:
            self.status.config(text="먼저 목록에서 받을 기기를 고르세요")
            return
        peer = self.peer_by_id[sel[0]]
        path = filedialog.askopenfilename(title=f"{peer['name']}에게 보낼 파일")
        if not path:
            return
        self.status.config(text=f"{peer['name']}에게 전송 요청 중...")
        # 해시 계산·네트워크는 오래 걸리니 별도 스레드에서 (메인 스레드에서 하면 화면이 멈춤)
        threading.Thread(target=self.safe_send, args=(peer, path), daemon=True).start()

    def safe_send(self, peer, path):
        try:
            self.on_send(peer, path)
        except Exception as e:
            self.set_status(f"전송 실패: {e}")

    def set_progress(self, key, label, received, total):
        row = self.rows.get(key)
        if row is None:                      # 처음 보는 전송이면 줄을 하나 만든다
            frame = ttk.Frame(self.xfer_box, padding=(6, 4))
            frame.pack(fill="x")
            ttk.Label(frame, text=label, width=28, anchor="w").pack(side="left")
            bar = ttk.Progressbar(frame, maximum=100)
            bar.pack(side="left", fill="x", expand=True, padx=6)
            text = ttk.Label(frame, width=18, anchor="e")
            text.pack(side="left")
            row = self.rows[key] = {"bar": bar, "text": text}
        pct = 100 * received / total if total else 100
        row["bar"]["value"] = pct
        if received >= total:
            row["text"].config(text=f"완료 {human_size(total)}")
        else:
            row["text"].config(text=f"{pct:4.0f}%  {human_size(received)}")

    def close(self):
        if self.on_close:
            self.on_close()
        self.root.destroy()


# ---------------------------------------------------------------- 단독 실행 (데모)

def demo():
    peers = [
        {"name": "팀원-노트북", "ip": "192.168.0.21", "port": 8080, "id": "demo1"},
        {"name": "보광-PC", "ip": "192.168.0.12", "port": 8080, "id": "demo2"},
    ]

    def fake_transfer(key, label, total):
        got = 0
        while got < total:
            time.sleep(0.1)
            got = min(total, got + 800 * 1024)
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


if __name__ == "__main__":
    demo()
