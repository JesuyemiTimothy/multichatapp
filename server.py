#!/usr/bin/env python3
"""
server.py
Replit-ready TCP chat server with accounts, groups, and real-time relay.
Protocol: JSON lines (newline-terminated). Clients send JSON commands.
Persistence: users.json and groups.json saved in working directory.
"""

import os
import socket
import threading
import json
import time
import hashlib
import binascii
from flask import Flask

# --- Flask setup for Replit ---
app = Flask(__name__)

@app.route('/')
def home():
    return "Chat server is running!"

def run_flask():
    port = int(os.environ.get("PORT", 5000))  # Replit assigns PORT automatically
    app.run(host="0.0.0.0", port=port)

# --- Socket server setup ---
HOST = "0.0.0.0"  # Listen on all interfaces
PORT = 12345      # Socket port for chat clients

USERS_FILE = "users.json"
GROUPS_FILE = "groups.json"

lock = threading.Lock()
clients = {}   # username -> (conn, addr)
sockets_to_user = {}  # conn -> username

# --------- Persistence helpers ----------
def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def save_json(path, data):
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(temp, path)

users = load_json(USERS_FILE, {})   # username -> {"salt":..., "pw_hash":...}
groups = load_json(GROUPS_FILE, {}) # groupname -> {"members":[username,...]}

# --------- Security helpers ----------
def make_salt():
    return binascii.hexlify(os.urandom(16)).decode()

def hash_password(salt, password):
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()

# --------- Networking helpers ----------
def send_json_raw(conn, obj):
    try:
        data = (json.dumps(obj) + "\n").encode("utf-8")
        conn.sendall(data)
    except Exception:
        pass

def broadcast_to_group(from_user, groupname, text):
    msg = {
        "type": "group_message",
        "group": groupname,
        "from": from_user,
        "text": text,
        "ts": int(time.time())
    }
    payload = (json.dumps(msg) + "\n").encode("utf-8")
    with lock:
        for member in groups.get(groupname, {}).get("members", []):
            if member in clients:
                c, _ = clients[member]
                try:
                    c.sendall(payload)
                except Exception:
                    pass

# --------- Client handler ----------
def handle_client(conn, addr):
    conn.settimeout(0.2)
    buffer = ""
    username = None
    try:
        while True:
            try:
                data = conn.recv(4096)
                if not data:
                    raise ConnectionError()
                buffer += data.decode("utf-8", errors="replace")
            except socket.timeout:
                pass
            except ConnectionError:
                break

            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    send_json_raw(conn, {"type":"error","message":"invalid json"})
                    continue

                typ = obj.get("type")

                # ---- Registration ----
                if typ == "register":
                    uname = obj.get("username","").strip()
                    pw = obj.get("password","")
                    if not uname or not pw:
                        send_json_raw(conn, {"type":"register_resp","ok":False,"msg":"username & password required"})
                        continue
                    with lock:
                        if uname in users:
                            send_json_raw(conn, {"type":"register_resp","ok":False,"msg":"username exists"})
                        else:
                            salt = make_salt()
                            users[uname] = {"salt":salt, "pw_hash":hash_password(salt,pw)}
                            save_json(USERS_FILE, users)
                            send_json_raw(conn, {"type":"register_resp","ok":True,"msg":"registered"})
                    continue

                # ---- Login ----
                if typ == "login":
                    uname = obj.get("username","").strip()
                    pw = obj.get("password","")
                    if not uname or not pw:
                        send_json_raw(conn, {"type":"login_resp","ok":False,"msg":"username & password required"})
                        continue
                    with lock:
                        if uname not in users:
                            send_json_raw(conn, {"type":"login_resp","ok":False,"msg":"no such user"})
                        else:
                            rec = users[uname]
                            if rec["pw_hash"] == hash_password(rec["salt"], pw):
                                username = uname
                                clients[username] = (conn, addr)
                                sockets_to_user[conn] = username
                                send_json_raw(conn, {"type":"login_resp","ok":True,"msg":"welcome"})
                                # send groups this user is in
                                user_groups = [g for g,meta in groups.items() if username in meta.get("members",[])]
                                send_json_raw(conn, {"type":"state","groups":user_groups})
                                # announce presence
                                for g in user_groups:
                                    broadcast_to_group("[SERVER]", g, f"{username} has come online.")
                            else:
                                send_json_raw(conn, {"type":"login_resp","ok":False,"msg":"bad password"})
                    continue

                if username is None:
                    send_json_raw(conn, {"type":"error","message":"not authenticated"})
                    continue

                # ---- Create group ----
                if typ == "create_group":
                    group = obj.get("group","").strip()
                    if not group:
                        send_json_raw(conn, {"type":"create_group_resp","ok":False,"msg":"group name required"})
                        continue
                    with lock:
                        if group in groups:
                            send_json_raw(conn, {"type":"create_group_resp","ok":False,"msg":"group exists"})
                        else:
                            groups[group] = {"members":[username]}
                            save_json(GROUPS_FILE, groups)
                            send_json_raw(conn, {"type":"create_group_resp","ok":True,"msg":"group created"})
                    continue

                # ---- Join group ----
                if typ == "join_group":
                    group = obj.get("group","").strip()
                    if not group:
                        send_json_raw(conn, {"type":"join_group_resp","ok":False,"msg":"group name required"})
                        continue
                    with lock:
                        if group not in groups:
                            send_json_raw(conn, {"type":"join_group_resp","ok":False,"msg":"no such group"})
                        else:
                            if username not in groups[group]["members"]:
                                groups[group]["members"].append(username)
                                save_json(GROUPS_FILE, groups)
                            send_json_raw(conn, {"type":"join_group_resp","ok":True,"msg":"joined","group":group})
                            broadcast_to_group("[SERVER]", group, f"{username} joined {group}.")
                    continue

                # ---- Leave group ----
                if typ == "leave_group":
                    group = obj.get("group","").strip()
                    with lock:
                        if group in groups and username in groups[group]["members"]:
                            groups[group]["members"].remove(username)
                            save_json(GROUPS_FILE, groups)
                            send_json_raw(conn, {"type":"leave_group_resp","ok":True,"msg":"left"})
                            broadcast_to_group("[SERVER]", group, f"{username} left {group}.")
                        else:
                            send_json_raw(conn, {"type":"leave_group_resp","ok":False,"msg":"not a member"})
                    continue

                # ---- List groups ----
                if typ == "list_groups":
                    with lock:
                        send_json_raw(conn, {"type":"list_groups_resp","groups":list(groups.keys())})
                    continue

                # ---- Group message ----
                if typ == "group_message":
                    group = obj.get("group","").strip()
                    text = obj.get("text","")
                    if not group or not text:
                        send_json_raw(conn, {"type":"error","message":"group and text required"})
                        continue
                    with lock:
                        if group not in groups or username not in groups[group]["members"]:
                            send_json_raw(conn, {"type":"error","message":"not a member of group"})
                        else:
                            broadcast_to_group(username, group, text)
                    continue

                # unknown
                send_json_raw(conn, {"type":"error","message":"unknown command"})

    except (ConnectionError, OSError):
        pass
    finally:
        with lock:
            if username and username in clients:
                del clients[username]
            if conn in sockets_to_user:
                sockets_to_user.pop(conn, None)
            user_groups = [g for g,meta in groups.items() if username in meta.get("members",[])] if username else []
            for g in user_groups:
                broadcast_to_group("[SERVER]", g, f"{username} has gone offline.")
        try:
            conn.close()
        except:
            pass

# --------- Server starter ----------
def start_server():
    print(f"Starting server on {HOST}:{PORT}")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((HOST, PORT))
    sock.listen(100)
    try:
        while True:
            conn, addr = sock.accept()
            t = threading.Thread(target=handle_client, args=(conn, addr), daemon=True)
            t.start()
    except KeyboardInterrupt:
        print("Server shutting down...")
    finally:
        save_json(USERS_FILE, users)
        save_json(GROUPS_FILE, groups)
        sock.close()

if __name__ == "__main__":
  threading.Thread(target=run_flask, daemon=True).start()
  start_server()
