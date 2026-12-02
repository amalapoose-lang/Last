import telebot, subprocess, os, zipfile, tempfile, shutil, time, sqlite3, json, logging, threading, re, sys, atexit, psutil, signal
from telebot import types
from datetime import datetime, timedelta
from flask import Flask
from threading import Thread

from famgateway import FamGateway, FamGatewayError

# ===== FLASK =====
app = Flask('')
@app.route('/')
def home(): return "✅ Bot is running"
def run_flask(): app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 8080)))
def keep_alive(): Thread(target=run_flask, daemon=True).start()

# ===== CONFIG =====
# Set these values in Render -> Environment. Do not hard-code credentials here.
BOT_TOKEN = os.environ.get('9024074649:AAENcQRBR9lbQoGmWqroSy3EeQRtHiLk30U', '').strip()
OWNER_ID = int(os.environ.get('7904713268', '7904713268'))
ADMIN_ID = int(os.environ.get('7904713268', str(OWNER_ID)))
YOUR_USERNAME = os.environ.get('@Colffov', 'Coldfov').strip()
UPDATE_CHANNEL = os.environ.get('UPDATE_CHANNEL', '').strip()
MAX_BOTS_PER_USER = int(os.environ.get('MAX_BOTS_PER_USER', '10'))
FAM_API_KEY = os.environ.get('fam_c824633fd654a25d4026b9fe9e391f0883e6b783', '').strip()

if not BOT_TOKEN:
    raise RuntimeError('Missing BOT_TOKEN environment variable. Add it in Render -> Environment.')
if not FAM_API_KEY:
    raise RuntimeError('Missing FAM_API_KEY environment variable. Add it in Render -> Environment.')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_BOTS_DIR = os.path.join(BASE_DIR, 'upload_bots')
IROTECH_DIR = os.path.join(BASE_DIR, 'inf')
DB_PATH = os.path.join(IROTECH_DIR, 'bot_data.db')
os.makedirs(UPLOAD_BOTS_DIR, exist_ok=True)
os.makedirs(IROTECH_DIR, exist_ok=True)

bot = telebot.TeleBot(BOT_TOKEN)
fg = FamGateway(api_key=FAM_API_KEY)

bot_scripts = {}
user_files = {}
active_users = set()
admin_ids = {ADMIN_ID, OWNER_ID}
DB_LOCK = threading.Lock()

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger(__name__)

def small_caps(text):
    mapping = {
        'a': 'ᴀ', 'b': 'ʙ', 'c': 'ᴄ', 'd': 'ᴅ', 'e': 'ᴇ', 'f': 'ꜰ', 'g': 'ɢ', 'h': 'ʜ', 'i': 'ɪ', 'j': 'ᴊ', 'k': 'ᴋ', 'l': 'ʟ', 'm': 'ᴍ', 'n': 'ɴ', 'o': 'ᴏ', 'p': 'ᴘ', 'q': 'ǫ', 'r': 'ʀ', 's': 'ꜱ', 't': 'ᴛ', 'u': 'ᴜ', 'v': 'ᴠ', 'w': 'ᴡ', 'x': 'x', 'y': 'ʏ', 'z': 'ᴢ',
        'A': 'ᴀ', 'B': 'ʙ', 'C': 'ᴄ', 'D': 'ᴅ', 'E': 'ᴇ', 'F': 'ꜰ', 'G': 'ɢ', 'H': 'ʜ', 'I': 'ɪ', 'J': 'ᴊ', 'K': 'ᴋ', 'L': 'ʟ', 'M': 'ᴍ', 'N': 'ɴ', 'O': 'ᴏ', 'P': 'ᴘ', 'Q': 'ǫ', 'R': 'ʀ', 'S': 'ꜱ', 'T': 'ᴛ', 'U': 'ᴜ', 'V': 'ᴠ', 'W': 'ᴡ', 'X': 'x', 'Y': 'ʏ', 'Z': 'ᴢ'
    }
    return ''.join(mapping.get(c, c) for c in text)

def init_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS user_files (user_id INTEGER, file_name TEXT, file_type TEXT, PRIMARY KEY (user_id, file_name))''')
    c.execute('''CREATE TABLE IF NOT EXISTS active_users (user_id INTEGER PRIMARY KEY, username TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_plans (user_id INTEGER PRIMARY KEY, plan_name TEXT, expiry_time REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS transactions (order_id TEXT PRIMARY KEY, user_id INTEGER, plan_name TEXT, amount REAL, status TEXT, utr TEXT, timestamp REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS removed_plans (user_id INTEGER PRIMARY KEY, plan_name TEXT, expiry_time REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS plan_settings (plan_id TEXT PRIMARY KEY, name TEXT, price REAL, days INTEGER)''')
    c.execute('''CREATE TABLE IF NOT EXISTS admin_stopped (user_id INTEGER, file_name TEXT, PRIMARY KEY (user_id, file_name))''')
    try: c.execute('ALTER TABLE active_users ADD COLUMN username TEXT')
    except sqlite3.OperationalError: pass
    c.execute("INSERT OR IGNORE INTO plan_settings VALUES ('1m', '1 MONTH', 19, 30)")
    c.execute("INSERT OR IGNORE INTO plan_settings VALUES ('3m', '3 MONTHS', 50, 90)")
    c.execute("INSERT OR IGNORE INTO plan_settings VALUES ('6m', '6 MONTHS', 100, 180)")
    c.execute('INSERT OR IGNORE INTO active_users (user_id, username) VALUES (?, ?)', (OWNER_ID, 'Owner'))
    conn.commit()
    conn.close()

def load_data():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    c = conn.cursor()
    c.execute('SELECT user_id, file_name, file_type FROM user_files')
    for uid, fn, ft in c.fetchall():
        user_files.setdefault(uid, []).append((fn, ft))
    c.execute('SELECT user_id FROM active_users')
    active_users.update(r[0] for r in c.fetchall())
    conn.close()

init_db()
load_data()

def save_user_file(uid, fn, ft='py'):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO user_files VALUES (?,?,?)', (uid, fn, ft))
        conn.commit()
        conn.close()
        if uid not in user_files: user_files[uid] = []
        user_files[uid] = [(n,t) for n,t in user_files[uid] if n!=fn]
        user_files[uid].append((fn, ft))

def remove_user_file(uid, fn):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('DELETE FROM user_files WHERE user_id=? AND file_name=?', (uid, fn))
        conn.commit()
        conn.close()
        if uid in user_files:
            user_files[uid] = [(n,t) for n,t in user_files[uid] if n!=fn]
            if not user_files[uid]: del user_files[uid]

def add_active_user(uid, username):
    active_users.add(uid)
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO active_users (user_id, username) VALUES (?, ?)', (uid, username))
        conn.commit()
        conn.close()

def get_username(uid):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT username FROM active_users WHERE user_id=?', (uid,))
    row = c.fetchone()
    conn.close()
    return row[0] if row and row[0] else "Unknown"

def get_plans():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT plan_id, name, price, days FROM plan_settings')
    plans = c.fetchall()
    conn.close()
    return plans

def get_active_plan(uid):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT plan_name, expiry_time FROM user_plans WHERE user_id=?', (uid,))
    row = c.fetchone()
    conn.close()
    if row:
        plan_name, expiry_time = row
        if time.time() < expiry_time:
            return plan_name, expiry_time
        else:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('DELETE FROM user_plans WHERE user_id=?', (uid,))
            conn.commit()
            conn.close()
            stop_user_bots(uid)
            return None, None
    return None, None

def stop_user_bots(uid):
    for key, info in list(bot_scripts.items()):
        if info.get('uid') == uid:
            kill_proc(info)
            if key in bot_scripts: del bot_scripts[key]
    try: bot.send_message(uid, small_caps("⚠️ YOUR SUBSCRIPTION HAS EXPIRED. ALL BOTS HAVE BEEN STOPPED."))
    except: pass

def activate_plan(uid, plan_name, days):
    now = time.time()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT expiry_time FROM user_plans WHERE user_id=?', (uid,))
    row = c.fetchone()
    base_time = now
    if row and row[0] > now: base_time = row[0]
    expiry_time = base_time + (days * 24 * 60 * 60)
    c.execute('INSERT OR REPLACE INTO user_plans VALUES (?, ?, ?)', (uid, plan_name, expiry_time))
    conn.commit()
    conn.close()
    return expiry_time

def check_expiries():
    while True:
        time.sleep(60)
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('SELECT user_id, expiry_time FROM user_plans')
            all_plans = c.fetchall()
            conn.close()
            for uid, exp in all_plans:
                if time.time() > exp:
                    conn = sqlite3.connect(DB_PATH)
                    c = conn.cursor()
                    c.execute('DELETE FROM user_plans WHERE user_id=?', (uid,))
                    conn.commit()
                    conn.close()
                    stop_user_bots(uid)
        except Exception: pass
threading.Thread(target=check_expiries, daemon=True).start()

def cleanup_pending_transactions():
    while True:
        time.sleep(60)
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            ten_mins_ago = time.time() - 600
            c.execute('DELETE FROM transactions WHERE status="pending" AND timestamp < ?', (ten_mins_ago,))
            conn.commit()
            conn.close()
        except Exception as e: print(f"Cleanup error: {e}")
threading.Thread(target=cleanup_pending_transactions, daemon=True).start()

def requires_subscription(func):
    def wrapper(message, *args, **kwargs):
        uid = message.from_user.id
        if uid in admin_ids: return func(message, *args, **kwargs)
        plan_name, expiry_time = get_active_plan(uid)
        if plan_name: return func(message, *args, **kwargs)
        else:
            plans = get_plans()
            sub_text = small_caps("❌ ACCESS DENIED!\n\nNO ACTIVE SUBSCRIPTION.\n\nSELECT A PLAN BELOW:")
            kb = types.InlineKeyboardMarkup(row_width=1)
            for p in plans:
                kb.add(types.InlineKeyboardButton(small_caps(f"{p[1]} - {int(p[2])} INR"), callback_data=f'buy_{p[0]}'))
            bot.reply_to(message, sub_text, reply_markup=kb, parse_mode='Markdown')
    return wrapper

def is_running(uid, fn):
    key = f"{uid}_{fn}"
    info = bot_scripts.get(key)
    if info and info.get('process'):
        try:
            p = psutil.Process(info['process'].pid)
            if p.is_running() and p.status() != psutil.STATUS_ZOMBIE: return True
            else:
                if key in bot_scripts: del bot_scripts[key]
        except Exception:
            if key in bot_scripts: del bot_scripts[key]
    return False

def kill_proc(info):
    if not info: return
    if 'log_file' in info and info['log_file'] and not info['log_file'].closed:
        try: info['log_file'].close()
        except: pass
    p = info.get('process')
    if p and p.pid:
        try:
            parent = psutil.Process(p.pid)
            children = parent.children(recursive=True)
            for child in children:
                try: os.kill(child.pid, signal.SIGKILL)
                except: pass
            try: os.kill(parent.pid, signal.SIGKILL)
            except: pass
            try: parent.wait(timeout=3)
            except: pass
        except psutil.NoSuchProcess: pass
        except Exception as e: print(f"kill_proc error: {e}")
    if p and p.pid:
        try: os.system(f"kill -9 {p.pid} 2>/dev/null")
        except: pass

def main_kb(uid):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = ["📤 Uᴘʟᴏᴀᴅ", "📂 Mʏ Fɪʟᴇꜱ"]
    buttons += ["💰 Sᴜʙꜱᴄʀɪᴘᴛɪᴏɴ", "🚚 Hɪꜱᴛᴏʀʏ"]
    buttons += ["🌟 Aᴄᴛɪᴠᴇ Pʟᴀɴꜱ", "📢 Uᴘᴅᴀᴛᴇꜱ", "📞 Oᴡɴᴇʀ"]
    if uid in admin_ids: buttons.append("👑 Aᴅᴍɪɴ Pᴀɴᴇʟ")
    kb.add(*[types.KeyboardButton(b) for b in buttons])
    return kb

def file_buttons(uid, fn, running):
    kb = types.InlineKeyboardMarkup(row_width=2)
    if running:
        kb.row(types.InlineKeyboardButton("🔴 Sᴛᴏᴘ", callback_data=f'stop_{uid}_{fn}'),
               types.InlineKeyboardButton("🔄 Rᴇꜱᴛᴀʀᴛ", callback_data=f'restart_{uid}_{fn}'))
    else:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('SELECT 1 FROM admin_stopped WHERE user_id=? AND file_name=?', (uid, fn))
        if c.fetchone():
            kb.row(types.InlineKeyboardButton("⛔ ADMIN STOPPED", callback_data='none'))
        else:
            kb.row(types.InlineKeyboardButton("🟢 Sᴛᴀʀᴛ", callback_data=f'start_{uid}_{fn}'))
        conn.close()
    kb.row(types.InlineKeyboardButton("🗑️ Dᴇʟᴇᴛᴇ", callback_data=f'del_{uid}_{fn}'),
           types.InlineKeyboardButton("📜 Lᴏɢꜱ", callback_data=f'logs_{uid}_{fn}'))
    kb.add(types.InlineKeyboardButton("🔙 Bᴀᴄᴋ", callback_data='back_main'))
    return kb

def get_folder(uid):
    p = os.path.join(UPLOAD_BOTS_DIR, str(uid))
    os.makedirs(p, exist_ok=True)
    return p

def install_pip(mod, msg):
    pkg = mod
    try:
        bot.reply_to(msg, small_caps(f"INSTALLING {mod}..."))
        r = subprocess.run([sys.executable, '-m', 'pip', 'install', pkg], capture_output=True, text=True)
        if r.returncode == 0:
            bot.reply_to(msg, small_caps(f"✅ {mod} INSTALLED."))
            return True
        else:
            bot.reply_to(msg, small_caps(f"❌ FAILED: {r.stderr[:200]}"))
            return False
    except: return False

def run_script(script, uid, folder, fname, msg, attempt=1):
    if uid not in admin_ids:
        plan, _ = get_active_plan(uid)
        if not plan:
            try: bot.send_message(uid, small_caps("❌ NO ACTIVE SUBSCRIPTION. BOT CANNOT START."))
            except: pass
            return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT 1 FROM admin_stopped WHERE user_id=? AND file_name=?', (uid, fname))
    if c.fetchone():
        bot.send_message(uid, small_caps(f"❌ {fname} HAS BEEN STOPPED BY ADMIN. YOU CANNOT START IT."))
        conn.close()
        return
    conn.close()
    key = f"{uid}_{fname}"
    if attempt > 2: return
    if is_running(uid, fname):
        try: bot.reply_to(msg, small_caps(f"⚠️ {fname} IS ALREADY RUNNING."))
        except: pass
        return
    try:
        if not os.path.exists(script): return
        if attempt == 1:
            check = subprocess.Popen([sys.executable, script], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, preexec_fn=os.setsid)
            try:
                _, err = check.communicate(timeout=5)
                if check.returncode != 0 and err:
                    m = re.search(r"ModuleNotFoundError: No module named '(.+?)'", err)
                    if m:
                        mod = m.group(1)
                        if install_pip(mod, msg):
                            time.sleep(2)
                            threading.Thread(target=run_script, args=(script, uid, folder, fname, msg, attempt+1)).start()
                            return
                        else: return
            except subprocess.TimeoutExpired:
                try: os.killpg(os.getpgid(check.pid), signal.SIGKILL)
                except: check.kill()
                check.communicate()
        log = os.path.join(folder, f"{os.path.splitext(fname)[0]}.log")
        lf = open(log, 'w', encoding='utf-8')
        proc = subprocess.Popen([sys.executable, script], cwd=folder, stdout=lf, stderr=lf, stdin=subprocess.PIPE, preexec_fn=os.setsid)
        bot_scripts[key] = {'process': proc, 'log_file': lf, 'file_name': fname, 'uid': uid}
        bot.reply_to(msg, small_caps(f"✅ STARTED {fname} (PID:{proc.pid})"))
    except Exception as e:
        try: bot.reply_to(msg, small_caps(f"❌ ERROR: {str(e)[:150]}"))
        except: pass

@bot.message_handler(commands=['start','help'])
def welcome(m):
    uid = m.from_user.id
    username = m.from_user.username if m.from_user.username else "No Username"
    add_active_user(uid, username)
    plan, expiry = get_active_plan(uid)
    if plan:
        exp_date = datetime.fromtimestamp(expiry).strftime('%d-%m-%Y')
        plan_info = f"✅ {plan} (EXPIRES: {exp_date})"
    else:
        plan_info = "❌ NO ACTIVE PLAN"
    welcome_text = (
        f"{small_caps('WELCOME TO THE ULTIMATE BOT HOSTING!')}\n\n"
        f"🆔 {small_caps('ID:')} `{uid}`\n"
        f"🤖 {small_caps('LIMIT:')} `0/{MAX_BOTS_PER_USER}`\n"
        f"💎 {small_caps('PLAN:')} {plan_info}\n\n"
        f"{small_caps('CHOOSE AN OPTION:')}"
    )
    bot.reply_to(m, welcome_text, reply_markup=main_kb(uid), parse_mode='Markdown')

@bot.message_handler(func=lambda m: m.text in ["📤 Uᴘʟᴏᴀᴅ", "📤 Upload"])
@requires_subscription
def upload_cmd(m):
    uid = m.from_user.id
    flist = user_files.get(uid, [])
    if len(flist) >= MAX_BOTS_PER_USER:
        bot.reply_to(m, small_caps(f"❌ LIMIT REACHED ({len(flist)}/{MAX_BOTS_PER_USER}).\nDELETE A BOT FIRST."))
        return
    bot.reply_to(m, small_caps("SEND .PY, .JS, OR .ZIP FILE."))

@bot.message_handler(func=lambda m: m.text in ["📂 Mʏ Fɪʟᴇꜱ", "📂 My Files"])
@requires_subscription
def files_cmd(m):
    uid = m.from_user.id
    flist = user_files.get(uid, [])
    if not flist:
        bot.reply_to(m, small_caps("NO FILES."))
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for fn, ft in flist:
        st = "🟢" if is_running(uid, fn) else "🔴"
        kb.add(types.InlineKeyboardButton(small_caps(f"{st} {fn} ({ft})"), callback_data=f'file_{uid}_{fn}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='back_main'))
    bot.reply_to(m, small_caps("YOUR FILES:"), reply_markup=kb)

# ===== ADMIN PANEL =====
@bot.message_handler(func=lambda m: m.text in ["👑 Aᴅᴍɪɴ Pᴀɴᴇʟ", "👑 ADMIN PANEL"] and m.from_user.id in admin_ids)
def admin_panel(m):
    txt = (
        f"👑 {small_caps('ADMIN CONTROL PANEL')} 👑\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{small_caps('MANAGE USERS AND SETTINGS:')}"
    )
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(small_caps("✅ ACTIVE USERS"), callback_data='admin_view_active'),
        types.InlineKeyboardButton(small_caps("🛑 REMOVED USERS"), callback_data='admin_view_removed'),
        types.InlineKeyboardButton(small_caps("⚙️ ADMIN CONTROL (MANUAL)"), callback_data='admin_control'),
        types.InlineKeyboardButton(small_caps("🎁 ADMIN PLAINS (CUSTOM DAYS)"), callback_data='admin_custom_plans'),
        types.InlineKeyboardButton(small_caps("💰 SUBSCRIPTION EDIT"), callback_data='admin_edit_sub'),
        types.InlineKeyboardButton(small_caps("📢 LIVE NOTIFICATIONS"), callback_data='admin_live_notif'),
        types.InlineKeyboardButton(small_caps("📁 DATABASE"), callback_data='admin_database'),
        types.InlineKeyboardButton(small_caps("⚙️ BOT CONTROL"), callback_data='admin_bot_control')
    )
    bot.reply_to(m, txt, reply_markup=kb, parse_mode='Markdown')

# ===== ADMIN CUSTOM PLANS =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_custom_plans')
def admin_custom_plans(c):
    if c.from_user.id not in admin_ids: return
    txt = f"🎁 {small_caps('ADMIN PLAINS')}\n\n{small_caps('GIVE CUSTOM DAYS ACCESS TO ANY USER:')}"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(small_caps("➕ GIVE CUSTOM DAYS"), callback_data='admin_give_days'),
        types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back')
    )
    try: bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data == 'admin_give_days')
def admin_give_days(c):
    if c.from_user.id not in admin_ids: return
    msg = bot.send_message(c.message.chat.id, small_caps("SEND USER CHAT ID TO GIVE ACCESS:"))
    bot.register_next_step_handler(msg, process_give_days_id)

def process_give_days_id(m):
    if m.from_user.id not in admin_ids: return
    try: target_user = int(m.text.strip())
    except:
        bot.reply_to(m, small_caps("❌ INVALID ID. SEND NUMBERS ONLY."))
        return
    msg = bot.send_message(m.chat.id, small_caps(f"USER: {target_user}\n\nHOW MANY DAYS OF ACCESS DO YOU WANT TO GIVE? (SEND A NUMBER)"))
    bot.register_next_step_handler(msg, process_give_days_amount, target_user)

def process_give_days_amount(m, target_user):
    if m.from_user.id not in admin_ids: return
    try:
        days = int(m.text.strip())
        if days <= 0: raise ValueError
    except:
        bot.reply_to(m, small_caps("❌ INVALID NUMBER OF DAYS. SEND A POSITIVE NUMBER."))
        return
    expiry_time = activate_plan(target_user, f"{days} DAYS (ADMIN)", days)
    exp_str = datetime.fromtimestamp(expiry_time).strftime('%d-%m-%Y %H:%M')
    bot.reply_to(m, small_caps(f"✅ SUCCESSFULLY GAVE {days} DAYS ACCESS TO USER {target_user}.\n\nEXPIRES ON: {exp_str}"))
    class FakeC:
        def __init__(self, m):
            self.from_user = m.from_user
            self.message = m
            self.id = "fake_id"
        def __getattr__(self, name): return lambda *args, **kwargs: None
    admin_back(FakeC(m))

# ===== ADMIN DATABASE =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_database')
def admin_database(c):
    if c.from_user.id not in admin_ids: return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT DISTINCT user_id FROM user_files')
    users = c_db.fetchall()
    conn.close()
    if not users:
        bot.answer_callback_query(c.id, small_caps("NO FILES IN DATABASE."), show_alert=True)
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for (user_id,) in users:
        uname = get_username(user_id)
        kb.add(types.InlineKeyboardButton(small_caps(f"👤 {user_id} ({uname})"), callback_data=f'admin_db_user_{user_id}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back'))
    try: bot.edit_message_text(f"📁 {small_caps('DATABASE - ALL USERS')}\n\n{small_caps('CLICK ON A USER TO VIEW FILES:')}", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_db_user_'))
def admin_db_user_files(c):
    if c.from_user.id not in admin_ids: return
    user_id = int(c.data.split('_')[3])
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT file_name, file_type FROM user_files WHERE user_id=?', (user_id,))
    files = c_db.fetchall()
    conn.close()
    uname = get_username(user_id)
    kb = types.InlineKeyboardMarkup(row_width=1)
    for fn, ft in files:
        kb.add(types.InlineKeyboardButton(small_caps(f"📄 {fn} ({ft})"), callback_data=f'admin_dl_file_{user_id}_{fn}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_database'))
    try: bot.edit_message_text(f"📁 {small_caps('USER FILES')}\n👤 {small_caps('ID:')} {user_id}\n🔗 {small_caps('USERNAME:')} @{uname}\n\n{small_caps('CLICK TO DOWNLOAD:')}", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_dl_file_'))
def admin_download_file(c):
    if c.from_user.id not in admin_ids: return
    parts = c.data.split('_', 4)
    user_id = int(parts[3])
    file_name = parts[4]
    file_path = os.path.join(get_folder(user_id), file_name)
    if os.path.exists(file_path):
        try:
            with open(file_path, 'rb') as f:
                bot.send_document(c.message.chat.id, f)
        except Exception as e:
            bot.answer_callback_query(c.id, small_caps(f"❌ ERROR: {e}"), show_alert=True)
    else:
        bot.answer_callback_query(c.id, small_caps("❌ FILE NOT FOUND."), show_alert=True)

# ===== ADMIN BOT CONTROL (FIXED) =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_bot_control')
def admin_bot_control(c):
    if c.from_user.id not in admin_ids: return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT DISTINCT user_id FROM user_files')
    users = c_db.fetchall()
    conn.close()
    if not users:
        bot.answer_callback_query(c.id, small_caps("NO BOTS FOUND."), show_alert=True)
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for (user_id,) in users:
        uname = get_username(user_id)
        kb.add(types.InlineKeyboardButton(small_caps(f"👤 {user_id} ({uname})"), callback_data=f'admin_ctrl_user_{user_id}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back'))
    try: bot.edit_message_text(f"⚙️ {small_caps('BOT CONTROL - SELECT USER')}", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_ctrl_user_'))
def admin_ctrl_user_bots(c):
    if c.from_user.id not in admin_ids: return
    user_id = int(c.data.split('_')[3])
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT file_name FROM user_files WHERE user_id=?', (user_id,))
    files = c_db.fetchall()
    conn.close()
    uname = get_username(user_id)
    kb = types.InlineKeyboardMarkup(row_width=1)
    for (file_name,) in files:
        running = is_running(user_id, file_name)
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT 1 FROM admin_stopped WHERE user_id=? AND file_name=?', (user_id, file_name))
        admin_stopped = c_db.fetchone()
        conn.close()
        status = "🟢 RUNNING" if running else ("🔴 STOPPED BY ADMIN" if admin_stopped else "🔴 STOPPED")
        
        # Fix for underscores in filename
        safe_fn = file_name.replace('_', '|||')
        kb.add(types.InlineKeyboardButton(small_caps(f"{status} | {file_name}"), callback_data=f'admin_ctrl_bot_{user_id}_{safe_fn}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_bot_control'))
    try: bot.edit_message_text(f"⚙️ {small_caps('BOTS FOR USER')} {user_id} (@{uname})", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_ctrl_bot_'))
def admin_ctrl_single_bot(c):
    if c.from_user.id not in admin_ids: return
    parts = c.data.split('_', 3)
    user_id = int(parts[3])
    safe_fn = parts[4]
    file_name = safe_fn.replace('|||', '_')
    
    running = is_running(user_id, file_name)
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT 1 FROM admin_stopped WHERE user_id=? AND file_name=?', (user_id, file_name))
    admin_stopped = c_db.fetchone()
    conn.close()
    
    kb = types.InlineKeyboardMarkup(row_width=1)
    safe_fn_out = file_name.replace('_', '|||')
    
    if running:
        kb.add(types.InlineKeyboardButton(small_caps("🔴 STOP BOT"), callback_data=f'admin_force_stop_{user_id}_{safe_fn_out}'))
    else:
        if admin_stopped:
            kb.add(types.InlineKeyboardButton(small_caps("🟢 START BOT (UNLOCK)"), callback_data=f'admin_force_start_{user_id}_{safe_fn_out}'))
        else:
            kb.add(types.InlineKeyboardButton(small_caps("🟢 START BOT"), callback_data=f'admin_force_start_{user_id}_{safe_fn_out}'))
            
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data=f'admin_ctrl_user_{user_id}'))
    try: bot.edit_message_text(small_caps(f"MANAGING BOT:\n📄 {file_name}\n👤 USER: {user_id}\n\nCHOOSE ACTION:"), c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_force_stop_'))
def admin_force_stop(c):
    if c.from_user.id not in admin_ids: return
    parts = c.data.split('_', 3)
    user_id = int(parts[3])
    safe_fn = parts[4]
    file_name = safe_fn.replace('|||', '_')
    
    key = f"{user_id}_{file_name}"
    if key in bot_scripts:
        kill_proc(bot_scripts[key])
        del bot_scripts[key]
        
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('INSERT OR REPLACE INTO admin_stopped VALUES (?, ?)', (user_id, file_name))
    conn.commit()
    conn.close()
    
    bot.answer_callback_query(c.id, small_caps("✅ BOT STOPPED BY ADMIN."))
    
    # Refresh the menu with updated status
    c.data = f'admin_ctrl_user_{user_id}'
    admin_ctrl_user_bots(c)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_force_start_'))
def admin_force_start(c):
    if c.from_user.id not in admin_ids: return
    parts = c.data.split('_', 3)
    user_id = int(parts[3])
    safe_fn = parts[4]
    file_name = safe_fn.replace('|||', '_')
    
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('DELETE FROM admin_stopped WHERE user_id=? AND file_name=?', (user_id, file_name))
    conn.commit()
    conn.close()
    
    folder = get_folder(user_id)
    path = os.path.join(folder, file_name)
    
    if os.path.exists(path):
        class FakeMsg:
            def __init__(self, m): self.chat = m.chat
        threading.Thread(target=run_script, args=(path, user_id, folder, file_name, FakeMsg(c.message))).start()
        bot.answer_callback_query(c.id, small_caps("✅ BOT STARTED BY ADMIN."))
    else:
        bot.answer_callback_query(c.id, small_caps("❌ FILE NOT FOUND."), show_alert=True)
    
    # Refresh the menu with updated status
    c.data = f'admin_ctrl_user_{user_id}'
    admin_ctrl_user_bots(c)

# ===== ADMIN LIVE NOTIFICATIONS =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_live_notif')
def admin_live_notif(c):
    if c.from_user.id not in admin_ids: return
    msg = bot.send_message(c.message.chat.id, small_caps("SEND THE MESSAGE YOU WANT TO BROADCAST TO ALL USERS:"))
    bot.register_next_step_handler(msg, process_broadcast)

def process_broadcast(m):
    if m.from_user.id not in admin_ids: return
    broadcast_msg = m.text
    if not broadcast_msg:
        bot.reply_to(m, small_caps("❌ INVALID MESSAGE."))
        return
    count = 0
    for uid in list(active_users):
        try:
            bot.send_message(uid, f"📢 {small_caps('LIVE NOTIFICATION:')}\n\n{broadcast_msg}")
            count += 1
            time.sleep(0.05)
        except: pass
    bot.reply_to(m, small_caps(f"✅ BROADCAST SENT TO {count} USERS."))

# ===== ADMIN ACTIVE USERS =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_view_active')
def admin_view_active(c):
    if c.from_user.id not in admin_ids: return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT user_id, plan_name, expiry_time FROM user_plans')
    active_plans = c_db.fetchall()
    conn.close()
    if not active_plans:
        bot.answer_callback_query(c.id, small_caps("NO ACTIVE USERS FOUND."), show_alert=True)
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for user_id, plan_name, expiry in active_plans:
        uname = get_username(user_id)
        exp_str = datetime.fromtimestamp(expiry).strftime('%d-%m-%Y')
        kb.add(types.InlineKeyboardButton(small_caps(f"👤 {user_id} ({uname}) | {plan_name}"), callback_data=f'admin_user_detail_{user_id}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back'))
    try: bot.edit_message_text(f"✅ {small_caps('ACTIVE USERS LIST')}\n\n{small_caps('CLICK ON A USER TO VIEW DETAILS:')}", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_user_detail_'))
def admin_user_detail(c):
    if c.from_user.id not in admin_ids: return
    target_user = int(c.data.split('_')[3])
    uname = get_username(target_user)
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT plan_name, expiry_time FROM user_plans WHERE user_id=?', (target_user,))
    plan_row = c_db.fetchone()
    c_db.execute('SELECT file_name, file_type FROM user_files WHERE user_id=?', (target_user,))
    files = c_db.fetchall()
    conn.close()
    if not plan_row:
        bot.answer_callback_query(c.id, small_caps("USER DATA NOT FOUND."), show_alert=True)
        return
    plan_name, expiry = plan_row
    exp_str = datetime.fromtimestamp(expiry).strftime('%d-%m-%Y %H:%M')
    txt = (
        f"👤 {small_caps('USER DETAILS')}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 {small_caps('CHAT ID:')} `{target_user}`\n"
        f"👤 {small_caps('USERNAME:')} @{uname}\n"
        f"💎 {small_caps('ACTIVE PLAN:')} {plan_name}\n"
        f"⏳ {small_caps('EXPIRES:')} {exp_str}\n\n"
        f"📂 {small_caps('FILES:')}\n"
    )
    if files:
        for fn, ft in files: txt += f"  • {fn} ({ft})\n"
    else: txt += f"  • {small_caps('NO FILES UPLOADED.')}\n"
    txt += f"\n⚠️ {small_caps('REMOVING PLAN WILL STOP ALL RUNNING BOTS.')}"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(small_caps("❌ REMOVE PLAN & STOP BOTS"), callback_data=f'admin_remove_{target_user}'),
        types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_view_active')
    )
    try: bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

# ===== ADMIN REMOVED USERS =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_view_removed')
def admin_view_removed(c):
    if c.from_user.id not in admin_ids: return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT user_id, plan_name FROM removed_plans')
    removed = c_db.fetchall()
    conn.close()
    if not removed:
        bot.answer_callback_query(c.id, small_caps("NO REMOVED USERS FOUND."), show_alert=True)
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for user_id, plan_name in removed:
        uname = get_username(user_id)
        kb.add(types.InlineKeyboardButton(small_caps(f"👤 {user_id} ({uname}) | {plan_name}"), callback_data=f'admin_restore_{user_id}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back'))
    try: bot.edit_message_text(f"🛑 {small_caps('REMOVED USERS LIST')}\n\n{small_caps('CLICK TO RESTORE PLAN:')}", c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_restore_'))
def admin_restore_plan(c):
    if c.from_user.id not in admin_ids: return
    target_user = int(c.data.split('_')[2])
    try:
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT plan_name, expiry_time FROM removed_plans WHERE user_id=?', (target_user,))
        row = c_db.fetchone()
        if not row:
            bot.answer_callback_query(c.id, small_caps("NO REMOVED PLAN FOUND."), show_alert=True)
            return
        plan_name, expiry_time = row
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(types.InlineKeyboardButton(small_caps("✅ RESTORE PLAN"), callback_data=f'admin_do_restore_{target_user}'))
        kb.add(types.InlineKeyboardButton(small_caps("🗑️ PERMANENT DELETE"), callback_data=f'admin_perm_del_{target_user}'))
        kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_view_removed'))
        txt = f"👤 {small_caps('USER')}: {target_user}\n💎 {small_caps('PLAN')}: {plan_name}\n\n{small_caps('CHOOSE AN ACTION:')}"
        bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except Exception as e:
        bot.answer_callback_query(c.id, small_caps(f"❌ ERROR: {e}"))

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_do_restore_'))
def admin_do_restore(c):
    if c.from_user.id not in admin_ids: return
    target_user = int(c.data.split('_')[3])
    try:
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT plan_name, expiry_time FROM removed_plans WHERE user_id=?', (target_user,))
        row = c_db.fetchone()
        if not row: return
        plan_name, expiry_time = row
        c_db.execute('INSERT OR REPLACE INTO user_plans VALUES (?, ?, ?)', (target_user, plan_name, expiry_time))
        c_db.execute('DELETE FROM removed_plans WHERE user_id=?', (target_user,))
        conn.commit()
        conn.close()
        bot.answer_callback_query(c.id, small_caps(f"✅ PLAN RESTORED FOR {target_user}!"))
        try:
            exp_str = datetime.fromtimestamp(expiry_time).strftime('%d-%m-%Y %H:%M')
            bot.send_message(target_user, small_caps(f"🎉 YOUR PLAN IS RESTORED!\n\nPLAN: {plan_name}\nEXPIRES: {exp_str}"), parse_mode='Markdown')
        except: pass
        c.data = 'admin_view_removed'
        admin_view_removed(c)
    except Exception as e:
        bot.answer_callback_query(c.id, small_caps(f"❌ ERROR: {e}"))

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_perm_del_'))
def admin_perm_del(c):
    if c.from_user.id not in admin_ids: return
    target_user = int(c.data.split('_')[3])
    try:
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('DELETE FROM removed_plans WHERE user_id=?', (target_user,))
        c_db.execute('DELETE FROM user_plans WHERE user_id=?', (target_user,))
        c_db.execute('DELETE FROM transactions WHERE user_id=?', (target_user,))
        c_db.execute('DELETE FROM user_files WHERE user_id=?', (target_user,))
        c_db.execute('DELETE FROM admin_stopped WHERE user_id=?', (target_user,))
        c_db.execute('DELETE FROM active_users WHERE user_id=?', (target_user,))
        conn.commit()
        conn.close()
        folder = get_folder(target_user)
        if os.path.exists(folder): shutil.rmtree(folder)
        bot.answer_callback_query(c.id, small_caps(f"✅ USER {target_user} PERMANENTLY DELETED."))
        c.data = 'admin_view_removed'
        admin_view_removed(c)
    except Exception as e:
        bot.answer_callback_query(c.id, small_caps(f"❌ ERROR: {e}"))

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_remove_'))
def admin_remove_plan(c):
    if c.from_user.id not in admin_ids: return
    target_user = int(c.data.split('_')[2])
    try:
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT plan_name, expiry_time FROM user_plans WHERE user_id=?', (target_user,))
        plan_row = c_db.fetchone()
        if plan_row:
            plan_name, expiry_time = plan_row
            c_db.execute('INSERT OR REPLACE INTO removed_plans VALUES (?, ?, ?)', (target_user, plan_name, expiry_time))
            c_db.execute('DELETE FROM user_plans WHERE user_id=?', (target_user,))
        conn.commit()
        conn.close()
        for key, info in list(bot_scripts.items()):
            if info.get('uid') == target_user:
                kill_proc(info)
                if key in bot_scripts: del bot_scripts[key]
        bot.answer_callback_query(c.id, small_caps("✅ PLAN REMOVED & BOTS STOPPED."))
        try: bot.send_message(target_user, small_caps("⚠️ YOUR SUBSCRIPTION HAS BEEN REMOVED BY ADMIN.\nALL BOTS STOPPED."))
        except: pass
        c.data = 'admin_view_active'
        admin_view_active(c)
    except Exception as e:
        bot.answer_callback_query(c.id, small_caps(f"❌ ERROR: {e}"))

# ===== ADMIN MANUAL CONTROL =====
@bot.callback_query_handler(func=lambda c: c.data == 'admin_control')
def admin_control(c):
    if c.from_user.id not in admin_ids: return
    txt = f"⚙️ {small_caps('ADMIN CONTROL')}\n\n{small_caps('MANUALLY ADD OR REMOVE PLANS:')}"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(small_caps("➕ MANUALLY ADD/ACTIVATE PLAN"), callback_data='admin_manual_add'),
        types.InlineKeyboardButton(small_caps("➖ MANUALLY REMOVE PLAN"), callback_data='admin_manual_remove'),
        types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back')
    )
    try: bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data == 'admin_manual_add')
def admin_manual_add(c):
    if c.from_user.id not in admin_ids: return
    msg = bot.send_message(c.message.chat.id, small_caps("SEND USER CHAT ID TO ACTIVATE PLAN:"))
    bot.register_next_step_handler(msg, process_manual_add_id)

def process_manual_add_id(m):
    if m.from_user.id not in admin_ids: return
    try: target_user = int(m.text.strip())
    except:
        bot.reply_to(m, small_caps("❌ INVALID ID. SEND NUMBERS ONLY."))
        return
    plans = get_plans()
    kb = types.InlineKeyboardMarkup(row_width=1)
    for p in plans:
        kb.add(types.InlineKeyboardButton(small_caps(f"{p[1]} - ₹{int(p[2])}"), callback_data=f'admin_manual_plan_{target_user}_{p[0]}'))
    bot.reply_to(m, small_caps(f"SELECT PLAN FOR USER {target_user}:"), reply_markup=kb, parse_mode='Markdown')

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_manual_plan_'))
def admin_manual_plan_selected(c):
    if c.from_user.id not in admin_ids: return
    parts = c.data.split('_')
    target_user = int(parts[3])
    plan_id = parts[4]
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT name, days FROM plan_settings WHERE plan_id=?', (plan_id,))
    row = c_db.fetchone()
    if row:
        plan_name, days = row
        expiry_time = time.time() + (days * 24 * 60 * 60)
        c_db.execute('INSERT OR REPLACE INTO user_plans VALUES (?, ?, ?)', (target_user, plan_name, expiry_time))
        conn.commit()
        bot.answer_callback_query(c.id, small_caps(f"✅ {plan_name} ACTIVATED FOR {target_user}!"))
        try:
            exp_str = datetime.fromtimestamp(expiry_time).strftime('%d-%m-%Y %H:%M')
            bot.send_message(target_user, small_caps(f"🎉 ADMIN ACTIVATED YOUR PLAN!\n\nPLAN: {plan_name}\nEXPIRES: {exp_str}"), parse_mode='Markdown')
        except: pass
    conn.close()
    c.data = 'admin_view_active'
    admin_view_active(c)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_manual_remove')
def admin_manual_remove(c):
    if c.from_user.id not in admin_ids: return
    msg = bot.send_message(c.message.chat.id, small_caps("SEND USER CHAT ID TO REMOVE PLAN:"))
    bot.register_next_step_handler(msg, process_manual_remove_id)

def process_manual_remove_id(m):
    if m.from_user.id not in admin_ids: return
    try: target_user = int(m.text.strip())
    except:
        bot.reply_to(m, small_caps("❌ INVALID ID. SEND NUMBERS ONLY."))
        return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT plan_name, expiry_time FROM user_plans WHERE user_id=?', (target_user,))
    plan_row = c_db.fetchone()
    conn.close()
    if not plan_row:
        bot.reply_to(m, small_caps(f"❌ NO ACTIVE PLAN FOUND FOR {target_user}."), parse_mode='Markdown')
        return
    try:
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        plan_name, expiry_time = plan_row
        c_db.execute('INSERT OR REPLACE INTO removed_plans VALUES (?, ?, ?)', (target_user, plan_name, expiry_time))
        c_db.execute('DELETE FROM user_plans WHERE user_id=?', (target_user,))
        conn.commit()
        conn.close()
        for key, info in list(bot_scripts.items()):
            if info.get('uid') == target_user:
                kill_proc(info)
                if key in bot_scripts: del bot_scripts[key]
        bot.reply_to(m, small_caps(f"✅ PLAN MANUALLY REMOVED FOR {target_user} & BOTS STOPPED."), parse_mode='Markdown')
        try: bot.send_message(target_user, small_caps("⚠️ YOUR SUBSCRIPTION HAS BEEN REMOVED BY ADMIN.\nALL BOTS STOPPED."))
        except: pass
    except Exception as e:
        bot.reply_to(m, small_caps(f"❌ ERROR: {e}"))

@bot.callback_query_handler(func=lambda c: c.data == 'admin_edit_sub')
def admin_edit_sub(c):
    if c.from_user.id not in admin_ids: return
    plans = get_plans()
    kb = types.InlineKeyboardMarkup(row_width=1)
    for p in plans:
        kb.add(types.InlineKeyboardButton(small_caps(f"✏️ EDIT {p[1]} (₹{int(p[2])})"), callback_data=f'admin_edit_plan_{p[0]}'))
    kb.add(types.InlineKeyboardButton(small_caps("🔙 BACK"), callback_data='admin_back'))
    txt = f"💰 {small_caps('SUBSCRIPTION EDIT')}\n\n{small_caps('SELECT A PLAN TO EDIT:')}"
    try: bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_edit_plan_'))
def admin_edit_plan(c):
    if c.from_user.id not in admin_ids: return
    plan_id = c.data.split('_')[3]
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('SELECT name, price, days FROM plan_settings WHERE plan_id=?', (plan_id,))
    row = c_db.fetchone()
    conn.close()
    if not row:
        bot.answer_callback_query(c.id, small_caps("PLAN NOT FOUND."))
        return
    name, price, days = row
    msg = bot.send_message(c.message.chat.id, small_caps(f"SEND NEW PRICE FOR {name} (INR):"))
    bot.register_next_step_handler(msg, process_edit_plan_price, plan_id)

def process_edit_plan_price(m, plan_id):
    if m.from_user.id not in admin_ids: return
    try: price = float(m.text.strip())
    except:
        bot.reply_to(m, small_caps("❌ INVALID PRICE. SEND NUMBERS ONLY."))
        return
    conn = sqlite3.connect(DB_PATH)
    c_db = conn.cursor()
    c_db.execute('UPDATE plan_settings SET price=? WHERE plan_id=?', (price, plan_id))
    conn.commit()
    conn.close()
    bot.reply_to(m, small_caps(f"✅ PRICE UPDATED TO ₹{int(price)}"))
    class FakeC:
        def __init__(self, m):
            self.from_user = m.from_user
            self.message = m
            self.id = "fake_id"
        def __getattr__(self, name): return lambda *args, **kwargs: None
    admin_edit_sub(FakeC(m))

@bot.callback_query_handler(func=lambda c: c.data == 'admin_back')
def admin_back(c):
    txt = (
        f"👑 {small_caps('ADMIN CONTROL PANEL')} 👑\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{small_caps('MANAGE USERS AND SETTINGS:')}"
    )
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(small_caps("✅ ACTIVE USERS"), callback_data='admin_view_active'),
        types.InlineKeyboardButton(small_caps("🛑 REMOVED USERS"), callback_data='admin_view_removed'),
        types.InlineKeyboardButton(small_caps("⚙️ ADMIN CONTROL (MANUAL)"), callback_data='admin_control'),
        types.InlineKeyboardButton(small_caps("🎁 ADMIN PLAINS (CUSTOM DAYS)"), callback_data='admin_custom_plans'),
        types.InlineKeyboardButton(small_caps("💰 SUBSCRIPTION EDIT"), callback_data='admin_edit_sub'),
        types.InlineKeyboardButton(small_caps("📢 LIVE NOTIFICATIONS"), callback_data='admin_live_notif'),
        types.InlineKeyboardButton(small_caps("📁 DATABASE"), callback_data='admin_database'),
        types.InlineKeyboardButton(small_caps("⚙️ BOT CONTROL"), callback_data='admin_bot_control')
    )
    try: bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
    except: pass

@bot.message_handler(func=lambda m: m.text in ["💰 Sᴜʙꜱᴄʀɪᴘᴛɪᴏɴ", "💰 SUBSCRIPTION"])
def subscription_cmd(m):
    uid = m.from_user.id
    current_plan, _ = get_active_plan(uid)
    plans = get_plans()
    sub_text = f"💎 {small_caps('SUBSCRIPTION PLANS')} 💎\n\n{small_caps('SELECT A PLAN:')}"
    kb = types.InlineKeyboardMarkup(row_width=1)
    for p in plans:
        plan_id, name, price, days = p
        if current_plan and name in current_plan:
            kb.add(types.InlineKeyboardButton(small_caps(f"✅ {name} [ACTIVE]"), callback_data='none'))
        else:
            kb.add(types.InlineKeyboardButton(small_caps(f"{name} - {int(price)} INR"), callback_data=f'buy_{plan_id}'))
    bot.reply_to(m, sub_text, reply_markup=kb, parse_mode='Markdown')

@bot.message_handler(func=lambda m: m.text in ["🌟 Aᴄᴛɪᴠᴇ Pʟᴀɴꜱ", "🌟 ACTIVE PLAINS"])
def active_plans_cmd(m):
    uid = m.from_user.id
    plan_name, expiry = get_active_plan(uid)
    if not plan_name:
        bot.reply_to(m, small_caps("NO ACTIVE PLAINS"))
        return
    exp_date = datetime.fromtimestamp(expiry).strftime('%d-%m-%Y %H:%M:%S')
    txt = (
        f"🌟 {small_caps('YOUR ACTIVE PLAN')} 🌟\n\n"
        f"📦 {small_caps('PLAN:')} {plan_name}\n"
        f"⏳ {small_caps('EXPIRES:')} {exp_date}"
    )
    bot.reply_to(m, txt, parse_mode='Markdown')

@bot.message_handler(func=lambda m: m.text in ["🚚 Hɪꜱᴛᴏʀʏ", "🚚 TRANSPORTATION HISTORY"])
def transportation_history_cmd(m):
    uid = m.from_user.id
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT order_id, plan_name, amount, status, utr, timestamp FROM transactions WHERE user_id=? AND status="success" ORDER BY timestamp DESC', (uid,))
    rows = c.fetchall()
    conn.close()
    if not rows:
        bot.reply_to(m, small_caps("NO TRANSACTION HISTORY FOUND."))
        return
    txt = f"🚚 {small_caps('TRANSACTION HISTORY')}\n"
    txt += "━━━━━━━━━━━━━━━━━━━━\n"
    for r in rows:
        order_id, plan_name, amount, status, utr, ts = r
        date_str = datetime.fromtimestamp(ts).strftime('%d-%m-%Y %H:%M')
        txt += f"✅ {plan_name} - ₹{amount}\n"
        txt += f"   {small_caps('ORDER:')} `{order_id}`\n"
        txt += f"   {small_caps('DATE:')} {date_str}\n"
        txt += f"   {small_caps('STATUS:')} {status.upper()}\n\n"
    bot.reply_to(m, txt, parse_mode='Markdown')

@bot.message_handler(func=lambda m: m.text in ["📢 Uᴘᴅᴀᴛᴇꜱ", "📢 Updates"])
def updates(m):
    kb = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(small_caps("📢 CHANNEL"), url=UPDATE_CHANNEL))
    bot.reply_to(m, small_caps("JOIN UPDATES:"), reply_markup=kb)

@bot.message_handler(func=lambda m: m.text in ["📞 Oᴡɴᴇʀ", "📞 Owner"])
def owner(m):
    kb = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(small_caps("📞 CONTACT"), url=f"https://t.me/{YOUR_USERNAME.replace('@','')}"))
    bot.reply_to(m, small_caps("CONTACT OWNER:"), reply_markup=kb)

# ===== DOCUMENT HANDLER =====
@bot.message_handler(content_types=['document'])
def handle_doc(m):
    uid = m.from_user.id
    username = m.from_user.username if m.from_user.username else "No Username"
    add_active_user(uid, username)

    if uid not in admin_ids:
        plan, _ = get_active_plan(uid)
        if not plan:
            plans = get_plans()
            sub_text = small_caps("❌ ACCESS DENIED!\n\nNO ACTIVE SUBSCRIPTION.\n\nSELECT A PLAN BELOW:")
            kb = types.InlineKeyboardMarkup(row_width=1)
            for p in plans:
                kb.add(types.InlineKeyboardButton(small_caps(f"{p[1]} - {int(p[2])} INR"), callback_data=f'buy_{p[0]}'))
            bot.reply_to(m, sub_text, reply_markup=kb, parse_mode='Markdown')
            return

    flist = user_files.get(uid, [])
    if len(flist) >= MAX_BOTS_PER_USER:
        bot.reply_to(m, small_caps(f"❌ LIMIT REACHED ({len(flist)}/{MAX_BOTS_PER_USER}).\nDELETE A BOT FIRST."))
        return

    doc = m.document
    if not doc.file_name: return
    ext = os.path.splitext(doc.file_name)[1].lower()
    if ext not in ['.py','.js','.zip']:
        bot.reply_to(m, small_caps("ONLY .PY, .JS, .ZIP ALLOWED."))
        return
    if doc.file_size > 20*1024*1024:
        bot.reply_to(m, small_caps("MAX 20MB ALLOWED."))
        return

    folder = get_folder(uid)
    fname = doc.file_name
    path = os.path.join(folder, fname)
    msg = bot.reply_to(m, small_caps(f"DOWNLOADING {fname}..."))

    try:
        file_info = bot.get_file(doc.file_id)
        content = bot.download_file(file_info.file_path)
        with open(path, 'wb') as f: f.write(content)

        if ext == '.zip':
            bot.edit_message_text(small_caps("EXTRACTING ALL FILES..."), m.chat.id, msg.message_id)
            extract_root = os.path.join(folder, f"zip_{int(time.time())}")
            os.makedirs(extract_root, exist_ok=True)
            with zipfile.ZipFile(path, 'r') as z:
                z.extractall(extract_root)
            os.remove(path)

            entries = os.listdir(extract_root)
            source_root = extract_root
            if len(entries) == 1 and os.path.isdir(os.path.join(extract_root, entries[0])):
                source_root = os.path.join(extract_root, entries[0])

            for item in os.listdir(source_root):
                src = os.path.join(source_root, item)
                dst = os.path.join(folder, item)
                if os.path.isdir(src):
                    if os.path.exists(dst): shutil.rmtree(dst)
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)

            shutil.rmtree(extract_root, ignore_errors=True)

            main_fname = None
            for root, dirs, files in os.walk(folder):
                for f in files:
                    if f.endswith('.py'):
                        main_fname = f
                        break
                if main_fname: break
            if not main_fname:
                for root, dirs, files in os.walk(folder):
                    for f in files:
                        if f.endswith('.js'):
                            main_fname = f
                            break
                    if main_fname: break

            if not main_fname:
                bot.edit_message_text(small_caps("NO .PY OR .JS FOUND IN ZIP."), m.chat.id, msg.message_id)
                return

            main_path = os.path.join(folder, main_fname)
            save_user_file(uid, main_fname, os.path.splitext(main_fname)[1][1:])
            bot.edit_message_text(small_caps(f"✅ EXTRACTED & UPLOADED {main_fname}.\nSTARTING..."), m.chat.id, msg.message_id)

            if main_fname.endswith('.py'):
                threading.Thread(target=run_script, args=(main_path, uid, folder, main_fname, m)).start()
            else:
                bot.reply_to(m, small_caps("JS FILE UPLOADED. USE START BUTTON TO RUN."))

        else:
            save_user_file(uid, fname, ext[1:])
            bot.edit_message_text(small_caps(f"✅ UPLOADED {fname}.\nSTARTING..."), m.chat.id, msg.message_id)

            if ext == '.py':
                threading.Thread(target=run_script, args=(path, uid, folder, fname, m)).start()
            else:
                bot.reply_to(m, small_caps("JS FILE UPLOADED. USE START BUTTON TO RUN."))

    except Exception as e:
        bot.edit_message_text(small_caps(f"❌ ERROR: {str(e)[:200]}"), m.chat.id, msg.message_id)

# ===== PAYMENT & CALLBACKS =====
def poll_payment_status(order_id, chat_id, msg_id, user_id, plan_name, days, price):
    start_time = time.time()
    end_time = start_time + 600  # 10 Minutes
    
    while True:
        current_time = time.time()
        remaining = int(end_time - current_time)
        
        if remaining <= 0:
            try:
                bot.delete_message(chat_id=chat_id, message_id=msg_id)
                bot.send_message(chat_id, small_caps("⏳ PAYMENT SESSION EXPIRED.\nQR CODE DELETED.\nPLEASE GENERATE A NEW QR."), parse_mode='Markdown')
            except Exception: pass
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('UPDATE transactions SET status="expired" WHERE order_id=?', (order_id,))
            conn.commit()
            conn.close()
            break
            
        mins, secs = divmod(remaining, 60)
        timer_text = f"{mins:02d}:{secs:02d}"
        
        try:
            bot.edit_message_reply_markup(chat_id=chat_id, message_id=msg_id, 
                reply_markup=types.InlineKeyboardMarkup(row_width=1).add(
                    types.InlineKeyboardButton(small_caps(f"⏳ TIME REMAINING: {timer_text}"), callback_data='none'),
                    types.InlineKeyboardButton(small_caps("🌐 WEB CHECKOUT"), url=fg.get_checkout_url(order_id) if hasattr(fg, 'get_checkout_url') else "#"),
                    types.InlineKeyboardButton(small_caps("🔄 VERIFY PAYMENT"), callback_data=f"verify_{order_id}_{price}")
                )
            )
        except Exception: pass
            
        time.sleep(1)
        
        try:
            status = fg.get_status(order_id)
            if status.is_paid:
                new_expiry = activate_plan(user_id, plan_name, days)
                conn = sqlite3.connect(DB_PATH)
                c = conn.cursor()
                c.execute('UPDATE transactions SET status="success", utr=?, amount=? WHERE order_id=?', (status.utr, price, order_id))
                conn.commit()
                conn.close()
                
                try: bot.delete_message(chat_id=chat_id, message_id=msg_id)
                except: pass
                
                exp_date = datetime.fromtimestamp(new_expiry).strftime('%d-%m-%Y %H:%M')
                success_text = small_caps(
                    f"🎉 PAYMENT SUCCESSFUL!\n\n"
                    f"PLAN: {plan_name}\n"
                    f"AMOUNT: ₹{price}\n"
                    f"UTR: {status.utr}\n\n"
                    f"NEW EXPIRY: {exp_date}\n"
                    f"FEATURES UNLOCKED."
                )
                try: bot.send_message(chat_id, success_text, parse_mode='Markdown')
                except: bot.send_message(chat_id, success_text)
                break
                
            elif status.is_expired:
                try: bot.delete_message(chat_id=chat_id, message_id=msg_id)
                except: pass
                bot.send_message(chat_id, small_caps("⏳ PAYMENT SESSION EXPIRED.\nGENERATE NEW QR."), parse_mode='Markdown')
                conn = sqlite3.connect(DB_PATH)
                c = conn.cursor()
                c.execute('UPDATE transactions SET status="expired" WHERE order_id=?', (order_id,))
                conn.commit()
                conn.close()
                break
        except Exception as e:
            print(f"Polling error: {e}")

def send_qr_and_poll(chat_id, user_id, plan_name, price_str, days):
    price = float(price_str)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT order_id, timestamp FROM transactions WHERE user_id=? AND status="pending"', (user_id,))
    pending = c.fetchone()
    conn.close()
    if pending:
        order_id, ts = pending
        if time.time() - ts < 600:
            bot.send_message(chat_id, small_caps(f"❌ YOU ALREADY HAVE A PENDING ORDER.\n\nPLEASE COMPLETE PAYMENT OR WAIT FOR IT TO EXPIRE (10 MINS)."))
            return
        else:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute('DELETE FROM transactions WHERE order_id=?', (order_id,))
            conn.commit()
            conn.close()
    msg = bot.send_message(chat_id, small_caps("⚡ GENERATING SECURE UPI QR..."))
    try:
        order = fg.create_order(amount=price, customer_name=f"User_{user_id}")
    except Exception as e:
        bot.edit_message_text(small_caps(f"❌ GATEWAY ERROR: {e}"), chat_id, msg.message_id)
        return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('INSERT OR REPLACE INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?)', 
              (order.order_id, user_id, plan_name, price, 'pending', '', time.time()))
    conn.commit()
    conn.close()
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton(small_caps("⏳ TIME REMAINING: 10:00"), callback_data='none'))
    kb.add(types.InlineKeyboardButton(small_caps("🌐 WEB CHECKOUT"), url=order.checkout_url))
    kb.add(types.InlineKeyboardButton(small_caps("🔄 VERIFY PAYMENT"), callback_data=f"verify_{order.order_id}_{price}"))
    caption = (
        f"✅ **ORDER CREATED:** `{order.order_id}`\n\n"
        f"💵 **AMOUNT:** ₹{price}\n"
        f"📦 **PLAN:** {plan_name}\n\n"
        f"📲 *SCAN QR OR TAP WEB CHECKOUT.*\n"
        f"⚠️ *AUTO VERIFY AFTER PAYMENT.*"
    )
    bot.delete_message(chat_id=chat_id, message_id=msg.message_id)
    try:
        sent_photo = bot.send_photo(chat_id=chat_id, photo=order.qr_url, caption=caption, parse_mode='Markdown', reply_markup=kb)
    except Exception as e:
        bot.send_message(chat_id, small_caps(f"QR LOAD FAILED. USE WEB CHECKOUT.\nERROR: {e}"))
        return
    threading.Thread(target=poll_payment_status, args=(order.order_id, chat_id, sent_photo.message_id, user_id, plan_name, days, price), daemon=True).start()

@bot.callback_query_handler(func=lambda c: True)
def callback(c):
    uid = c.from_user.id
    data = c.data

    if data == 'back_main':
        try: bot.delete_message(c.message.chat.id, c.message.message_id)
        except: pass
        bot.send_message(c.message.chat.id, small_caps("MAIN MENU:"), reply_markup=main_kb(uid))
        return

    if data == 'none':
        bot.answer_callback_query(c.id, small_caps("THIS PLAN IS ALREADY ACTIVE OR ACTION PENDING!"), show_alert=True)
        return

    if data.startswith('buy_'):
        plan_id = data.split('_')[1]
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT name, price, days FROM plan_settings WHERE plan_id=?', (plan_id,))
        row = c_db.fetchone()
        conn.close()
        if not row: return
        plan_name, price, days = row
        confirm_text = small_caps(f"💳 CONFIRM PAYMENT\n\nPLAN: {plan_name}\nPRICE: ₹{int(price)}\n\nBUY THIS PLAN?")
        kb = types.InlineKeyboardMarkup()
        kb.row(
            types.InlineKeyboardButton(small_caps("✅ YES"), callback_data=f"confirm_{plan_id}_{price}_{days}"),
            types.InlineKeyboardButton(small_caps("❌ NO"), callback_data="back_main")
        )
        bot.edit_message_text(confirm_text, c.message.chat.id, c.message.message_id, reply_markup=kb, parse_mode='Markdown')
        return

    if data.startswith('confirm_'):
        parts = data.split('_')
        plan_id = parts[1]
        price = parts[2]
        days = int(parts[3])
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT name FROM plan_settings WHERE plan_id=?', (plan_id,))
        row = c_db.fetchone()
        conn.close()
        plan_name = row[0] if row else "UNKNOWN"
        try: bot.delete_message(c.message.chat.id, c.message.message_id)
        except: pass
        send_qr_and_poll(c.message.chat.id, uid, plan_name, price, days)
        return

    if data.startswith('verify_'):
        parts = data.split('_')
        order_id = parts[1]
        price = float(parts[2])
        try:
            status = fg.get_status(order_id)
            if status.is_paid:
                bot.answer_callback_query(c.id, small_caps("✅ PAYMENT VERIFIED! PLAN ACTIVATED SOON."))
            elif status.is_expired:
                bot.answer_callback_query(c.id, small_caps("⏳ SESSION EXPIRED. GENERATE NEW QR."), show_alert=True)
            else:
                bot.answer_callback_query(c.id, small_caps("⚠️ PAYMENT NOT COMPLETE. PLEASE WAIT AND AGAIN VERIFY."), show_alert=True)
        except Exception:
            bot.answer_callback_query(c.id, small_caps("❌ ERROR CHECKING STATUS."))
        return

    if data.startswith('file_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids:
            bot.answer_callback_query(c.id, small_caps("⛔ NOT YOURS."))
            return
        running = is_running(suid, fn)
        kb = file_buttons(suid, fn, running)
        try:
            bot.edit_message_text(small_caps(f"CONTROLS FOR {fn}"), c.message.chat.id, c.message.message_id, reply_markup=kb)
        except: pass
        return

    if data.startswith('start_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids: return
        if uid not in admin_ids:
            plan, _ = get_active_plan(uid)
            if not plan:
                bot.answer_callback_query(c.id, small_caps("❌ SUBSCRIPTION REQUIRED TO START BOTS!"), show_alert=True)
                return
        folder = get_folder(suid)
        path = os.path.join(folder, fn)
        if not os.path.exists(path):
            bot.answer_callback_query(c.id, small_caps("FILE MISSING."))
            return
        if is_running(suid, fn):
            bot.answer_callback_query(c.id, small_caps("ALREADY RUNNING."))
            return
        conn = sqlite3.connect(DB_PATH)
        c_db = conn.cursor()
        c_db.execute('SELECT 1 FROM admin_stopped WHERE user_id=? AND file_name=?', (suid, fn))
        if c_db.fetchone():
            bot.answer_callback_query(c.id, small_caps("❌ THIS BOT WAS STOPPED BY ADMIN. YOU CANNOT START IT."), show_alert=True)
            conn.close()
            return
        conn.close()
        try: bot.delete_message(c.message.chat.id, c.message.message_id)
        except: pass
        bot.send_message(c.message.chat.id, small_caps(f"⏳ STARTING {fn}..."))
        threading.Thread(target=run_script, args=(path, suid, folder, fn, c.message)).start()

    elif data.startswith('stop_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids: return
        key = f"{suid}_{fn}"
        info = bot_scripts.get(key)
        if info:
            try: bot.delete_message(c.message.chat.id, c.message.message_id)
            except: pass
            kill_proc(info)
            if key in bot_scripts: del bot_scripts[key]
            time.sleep(1.5)
            bot.send_message(c.message.chat.id, small_caps(f"🛑 {fn} HAS BEEN STOPPED."))
        else:
            bot.answer_callback_query(c.id, small_caps("NOT RUNNING."))

    elif data.startswith('restart_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids: return
        if uid not in admin_ids:
            plan, _ = get_active_plan(uid)
            if not plan:
                bot.answer_callback_query(c.id, small_caps("❌ SUBSCRIPTION REQUIRED TO RESTART BOTS!"), show_alert=True)
                return
        key = f"{suid}_{fn}"
        info = bot_scripts.get(key)
        try: bot.delete_message(c.message.chat.id, c.message.message_id)
        except: pass
        if info:
            kill_proc(info)
            if key in bot_scripts: del bot_scripts[key]
            time.sleep(1.5)
        folder = get_folder(suid)
        path = os.path.join(folder, fn)
        if os.path.exists(path):
            bot.send_message(c.message.chat.id, small_caps(f"🔄 RESTARTING {fn}..."))
            threading.Thread(target=run_script, args=(path, suid, folder, fn, c.message)).start()

    elif data.startswith('del_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids: return
        key = f"{suid}_{fn}"
        if key in bot_scripts:
            kill_proc(bot_scripts[key])
            del bot_scripts[key]
            time.sleep(1.5)
        try:
            suid_str = str(suid)
            folder_path = get_folder(suid)
            for proc in psutil.process_iter(['pid', 'cmdline', 'cwd']):
                try:
                    cmdline = ' '.join(proc.cmdline() or [])
                    cwd = proc.cwd() if hasattr(proc, 'cwd') else ''
                    if fn in cmdline and (suid_str in cwd or suid_str in cmdline or folder_path in cmdline):
                        os.kill(proc.pid, signal.SIGKILL)
                except: pass
        except: pass
        time.sleep(0.5)
        folder = get_folder(suid)
        path = os.path.join(folder, fn)
        log = os.path.join(folder, f"{os.path.splitext(fn)[0]}.log")
        if os.path.exists(path): 
            try: os.remove(path)
            except: pass
        if os.path.exists(log): 
            try: os.remove(log)
            except: pass
        remove_user_file(suid, fn)
        bot.answer_callback_query(c.id, small_caps("🗑️ DELETED & STOPPED."))
        bot.edit_message_text(small_caps(f"🗑️ DELETED & STOPPED: {fn}"), c.message.chat.id, c.message.message_id)

    elif data.startswith('logs_'):
        _, suid, fn = data.split('_', 2)
        suid = int(suid)
        if uid != suid and uid not in admin_ids: return
        log = os.path.join(get_folder(suid), f"{os.path.splitext(fn)[0]}.log")
        if not os.path.exists(log):
            bot.answer_callback_query(c.id, small_caps("NO LOGS."))
            return
        with open(log, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()[-4000:]
        try:
            bot.send_message(c.message.chat.id, small_caps(f"📜 LOGS FOR {fn}:") + f"\n```\n{content}\n```", parse_mode='Markdown')
        except:
            bot.send_message(c.message.chat.id, small_caps(f"📜 LOGS FOR {fn}:") + f"\n{content}")
        bot.answer_callback_query(c.id)

def cleanup():
    print("Cleaning up processes...")
    for key, info in list(bot_scripts.items()):
        try: kill_proc(info)
        except: pass
    bot_scripts.clear()
atexit.register(cleanup)

keep_alive()
print("Bot started.")
while True:
    try:
        bot.infinity_polling(timeout=60)
    except:
        time.sleep(5)