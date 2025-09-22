#!/usr/bin/env python3
"""
client_tk.py
Tkinter client for the Railway-hosted chat server.
Sends/receives JSON lines. Supports register/login/create/join groups and real-time group chat.
"""

import socket
import threading
import json
import tkinter as tk
from tkinter import simpledialog, messagebox, scrolledtext

# Put your Railway host and port here AFTER you deploy the server
HOST = "REPLACE_WITH_RAILWAY_HOST"   # e.g. "your-app.up.railway.app"
PORT = 12345                         # railway will show the port or map via hostname

RECV_BUF = 4096

# --- Networking helpers ---
def send_json(sock, obj):
    try:
        sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))
    except Exception:
        pass

class ChatClient:
    def __init__(self, root):
        self.root = root
        root.title("TkChat (Accounts & Groups)")
        root.geometry("920x600")
        self.sock = None
        self.username = None

        if not self.connect_and_auth():
            root.destroy()
            return

        # UI
        top = tk.Frame(root)
        top.pack(fill=tk.X, padx=8, pady=6)
        tk.Label(top, text=f"Connected to {HOST}:{PORT}", font=("Helvetica", 10)).pack(side=tk.LEFT)

        left = tk.Frame(root, width=260, bg="#F7F7F7")
        left.pack(side=tk.LEFT, fill=tk.Y)

        tk.Label(left, text="Groups", bg="#F7F7F7", font=("Helvetica", 12, "bold")).pack(pady=6)
        self.groups_listbox = tk.Listbox(left)
        self.groups_listbox.pack(padx=8, pady=6, fill=tk.BOTH, expand=True)
        self.groups_listbox.bind("<<ListboxSelect>>", self.on_group_select)

        btns = tk.Frame(left, bg="#F7F7F7")
        btns.pack(pady=6)
        tk.Button(btns, text="Create", command=self.create_group).pack(side=tk.LEFT, padx=4)
        tk.Button(btns, text="Join", command=self.join_group).pack(side=tk.LEFT, padx=4)
        tk.Button(btns, text="Refresh", command=self.request_list_groups).pack(side=tk.LEFT, padx=4)

        right = tk.Frame(root, bg="#FFF")
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        self.chat_title = tk.Label(right, text="Select group", bg="#FFF", font=("Helvetica", 14))
        self.chat_title.pack(anchor="w", padx=8, pady=6)

        self.chat_area = scrolledtext.ScrolledText(right, state='disabled', wrap='word', font=("Helvetica", 11))
        self.chat_area.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)

        bottom = tk.Frame(right)
        bottom.pack(fill=tk.X, padx=8, pady=6)
        self.entry = tk.Entry(bottom, font=("Helvetica", 12))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0,6))
        self.entry.bind("<Return>", self.send_message)
        tk.Button(bottom, text="Send", width=10, command=self.send_message).pack(side=tk.LEFT)

        self.current_group = None

        # Start receiver thread
        self.running = True
        t = threading.Thread(target=self.receiver_loop, daemon=True)
        t.start()

        # get initial group list
        self.request_list_groups()

        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def connect_and_auth(self):
        # prompt host/port override or use defaults
        global HOST, PORT
        if HOST.startswith("REPLACE_WITH"):
            # ask user for host and port if not set
            h = simpledialog.askstring("Server Host", "Enter server host (e.g. your-app.up.railway.app):", parent=self.root)
            if not h:
                return False
            HOST = h.strip()
            p = simpledialog.askinteger("Server Port", "Enter server port (or 0 if not required):", parent=self.root, initialvalue=PORT)
            if p is not None and p != 0:
                PORT = p

        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((HOST, PORT))
            self.sock.settimeout(0.5)
        except Exception as e:
            messagebox.showerror("Connect Error", f"Could not connect to {HOST}:{PORT}\n{e}")
            return False

        # Auth loop (allow register or login)
        while True:
            choice = simpledialog.askstring("Login or Register", "Type 'login' or 'register':", parent=self.root)
            if not choice:
                return False
            choice = choice.strip().lower()
            if choice not in ("login","register"):
                continue
            username = simpledialog.askstring(choice.title(), "Username:", parent=self.root)
            if not username:
                continue
            password = simpledialog.askstring(choice.title(), "Password:", parent=self.root, show="*")
            if not password:
                continue
            if choice == "register":
                send_json(self.sock, {"type":"register","username":username,"password":password})
                # wait briefly for response
                try:
                    data = self.sock.recv(RECV_BUF).decode("utf-8", errors="replace")
                    for line in data.split("\n"):
                        if not line.strip(): continue
                        obj = json.loads(line)
                        if obj.get("type") == "register_resp":
                            if obj.get("ok"):
                                messagebox.showinfo("Registered", "Registration successful. Please login now.")
                            else:
                                messagebox.showerror("Register Failed", obj.get("msg",""))
                            break
                except Exception:
                    messagebox.showinfo("Info", "Registered (no immediate server reply). Try login.")
                continue
            else:  # login
                send_json(self.sock, {"type":"login","username":username,"password":password})
                # wait for login_resp
                buf = ""
                t0 = time.time()
                got = False
                while time.time() - t0 < 3:
                    try:
                        part = self.sock.recv(RECV_BUF)
                        if not part:
                            break
                        buf += part.decode("utf-8", errors="replace")
                    except socket.timeout:
                        pass
                    except Exception:
                        break
                    # parse
                    while "\n" in buf:
                        line, buf = buf.split("\n",1)
                        if not line.strip(): continue
                        try:
                            obj = json.loads(line)
                        except:
                            continue
                        if obj.get("type") == "login_resp":
                            if obj.get("ok"):
                                self.username = username
                                messagebox.showinfo("Login", "Login successful.")
                                # if server sent state, it will be handled later by receiver loop; but we can fetch groups
                                return True
                            else:
                                messagebox.showerror("Login Failed", obj.get("msg",""))
                                got = True
                                break
                    if got:
                        break
                # loop to allow reattempt
                continue

    def receiver_loop(self):
        buf = ""
        while self.running:
            try:
                data = self.sock.recv(RECV_BUF)
                if not data:
                    self.append_text("[SYSTEM] Disconnected from server.\n")
                    break
                buf += data.decode("utf-8", errors="replace")
                while "\n" in buf:
                    line, buf = buf.split("\n",1)
                    if not line.strip(): continue
                    try:
                        obj = json.loads(line)
                    except:
                        continue
                    self.handle_server_message(obj)
            except (OSError, ConnectionResetError):
                break
            except Exception:
                continue
        self.running = False

    def handle_server_message(self, obj):
        t = obj.get("type")
        if t == "state":
            groups = obj.get("groups",[])
            self.root.after(0, lambda: self.update_groups_list(groups))
            return
        if t == "list_groups_resp":
            groups = obj.get("groups", [])
            self.root.after(0, lambda: self.update_groups_list(groups))
            return
        if t in ("create_group_resp","join_group_resp"):
            self.request_list_groups()
            self.append_text(f"[SYSTEM] {obj.get('msg','')}\n")
            return
        if t == "group_message":
            group = obj.get("group")
            frm = obj.get("from")
            text = obj.get("text")
            pretty = f"[{group}] {frm}: {text}\n"
            self.append_text(pretty)
            return
        if t == "error":
            self.append_text(f"[ERROR] {obj.get('message')}\n")
            return
        self.append_text(str(obj) + "\n")

    def append_text(self, text):
        def _():
            self.chat_area['state'] = 'normal'
            self.chat_area.insert(tk.END, text)
            self.chat_area.see(tk.END)
            self.chat_area['state'] = 'disabled'
        self.root.after(0, _)

    def request_list_groups(self):
        send_json(self.sock, {"type":"list_groups"})

    def update_groups_list(self, groups):
        self.groups_listbox.delete(0, tk.END)
        for g in groups:
            self.groups_listbox.insert(tk.END, g)

    def on_group_select(self, evt=None):
        sel = self.groups_listbox.curselection()
        if not sel:
            return
        g = self.groups_listbox.get(sel[0])
        self.current_group = g
        self.chat_title.config(text=f"Group: {g}")
        self.chat_area['state'] = 'normal'
        self.chat_area.delete('1.0', tk.END)
        self.chat_area['state'] = 'disabled'

    def create_group(self):
        name = simpledialog.askstring("Create group", "Group name:", parent=self.root)
        if not name: return
        send_json(self.sock, {"type":"create_group","group":name.strip()})

    def join_group(self):
        sel = self.groups_listbox.curselection()
        if not sel:
            name = simpledialog.askstring("Join group", "Group name to join:", parent=self.root)
            if not name: return
            group = name.strip()
        else:
            group = self.groups_listbox.get(sel[0])
        send_json(self.sock, {"type":"join_group","group":group})

    def send_message(self, event=None):
        text = self.entry.get().strip()
        if not text or not self.current_group:
            return
        send_json(self.sock, {"type":"group_message","group":self.current_group,"text":text})
        self.entry.delete(0, tk.END)
        # show locally
        self.append_text(f"[{self.current_group}] {self.username}: {text}\n")

    def on_close(self):
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except:
            pass
        self.root.destroy()


# --- bootstrap ---
if __name__ == "__main__":
    import time
    root = tk.Tk()
    app = ChatClient(root)
    root.mainloop()
