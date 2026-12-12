"""
MONT SMP Telegram Bot
Python 3.10+
Install: pip install "python-telegram-bot>=21,<23"
Set BOT_TOKEN and ADMIN_ID privately in Termux. Never share your token.
"""
import json
import logging
import os
import hashlib
import secrets
from urllib.parse import urlencode
from pathlib import Path

from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo, KeyboardButton, ReplyKeyboardMarkup)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    ContextTypes, MessageHandler, filters,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID_TEXT = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_TEXT) if ADMIN_ID_TEXT.isdigit() else None
APPLICATIONS_FILE = Path("mont_applications.json")
USERS_FILE = Path("mont_users.json")
MENUS_FILE = Path("mont_menus.json")
WEBAPP_URL = "https://adnanalkabee5-max.github.io/mont-smp-application/"
GROUP_URL = "https://t.me/MONT_MC"

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
log = logging.getLogger("mont-smp")
sessions = {}
admin_replies = {}


def load_json(path):
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (json.JSONDecodeError, OSError):
        log.exception("Could not read %s", path)
        return {}


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def user_has_applied(user_id):
    applications = load_json(APPLICATIONS_FILE)
    for item in applications.values():
        if not isinstance(item, dict):
            continue
        if item.get("user_id") == user_id:
            status = item.get("status")
            # A pending record counts only if Telegram confirmed it was sent to admin.
            if status in ("accepted", "rejected") or (status == "pending" and item.get("admin_message_id")):
                return True
    return False


def valid_mc_name(value):
    import re
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]{3,16}", value) is not None


def make_password_record(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
    return {"password_salt": salt.hex(), "password_hash": digest.hex()}


def account_names(entry):
    accounts = entry.get("minecraft_accounts", [])
    if isinstance(accounts, list) and accounts:
        return [a.get("name") for a in accounts if isinstance(a, dict) and a.get("name")]
    legacy = entry.get("minecraft_names", [])
    return legacy if isinstance(legacy, list) else []


def account_webapp_url(user_id):
    users = load_json(USERS_FILE)
    entry = users.get(str(user_id), {})
    names = account_names(entry)
    params = urlencode({"mode": "account", "name": names[0] if names else ""})
    return f"{WEBAPP_URL}?{params}"


def main_keyboard(user_id):
    # Before submitting: show only the application button.
    if not user_has_applied(user_id):
        # sendData works for Mini Apps opened from a reply-keyboard Web App button.
        return ReplyKeyboardMarkup(
            [[KeyboardButton("📝 تقديم على السيرفر", web_app=WebAppInfo(url=WEBAPP_URL))]],
            resize_keyboard=True,
            one_time_keyboard=False,
        )

    # After a successfully delivered application: show the other services.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📨 الشكاوي", callback_data="support:complaint"),
         InlineKeyboardButton("💡 اقتراح", callback_data="support:suggestion")],
        [InlineKeyboardButton("❓ استفسار", callback_data="support:inquiry"),
         InlineKeyboardButton("👤 تعديل حساب", web_app=WebAppInfo(url=account_webapp_url(user_id)))],
        [InlineKeyboardButton("👥 انضمام المجموعة", url=GROUP_URL)],
    ])


def account_keyboard(user_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 تعديل حسابي", web_app=WebAppInfo(url=account_webapp_url(user_id)))],
        [InlineKeyboardButton("👥 انضمام مجموعة السيرفر", url=GROUP_URL)],
    ])


def decision_keyboard(app_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ قبول", callback_data=f"decision:accept:{app_id}"),
        InlineKeyboardButton("❌ رفض", callback_data=f"decision:reject:{app_id}"),
    ]])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    sessions.pop(user_id, None)

    # Remove the keyboard from the last menu created by this version of the bot.
    menus = load_json(MENUS_FILE)
    old_message_id = menus.get(str(user_id))
    if old_message_id:
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=user_id, message_id=int(old_message_id), reply_markup=None
            )
        except Exception:
            log.info("Previous menu keyboard could not be cleared for user %s", user_id)

    sent = await update.message.reply_text(
        "💜 أهلاً بيك في بوت MONT SMP!\n\nاختار الخدمة اللي تحتاجها من الأزرار أدناه.",
        reply_markup=main_keyboard(user_id),
    )
    menus[str(user_id)] = sent.message_id
    save_json(MENUS_FILE, menus)


async def web_app_data_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message, user = update.effective_message, update.effective_user
    if not message or not user or not message.web_app_data:
        return
    try:
        payload = json.loads(message.web_app_data.data)
    except (json.JSONDecodeError, TypeError):
        await message.reply_text("تعذر قراءة الطلب. افتح التقديم وحاول مرة ثانية.")
        return
    if not isinstance(payload, dict):
        await message.reply_text("صيغة الطلب غير صحيحة. حاول مرة ثانية.")
        return
    payload_type = payload.get("type")
    if payload_type == "mont_account_update":
        await handle_account_update(message, user, payload)
        return
    if payload_type == "mont_account_forgot":
        if ADMIN_ID is not None:
            await context.bot.send_message(
                ADMIN_ID,
                "🔑 طلب استعادة كلمة سر MONT SMP\n"
                f"الاسم: {user.full_name}\nTelegram ID: {user.id}\n"
                "يرجى التواصل مع اللاعب لإعادة تعيين كلمة السر. لا توجد كلمة سر مقروءة مخزنة."
            )
        await message.reply_text("📨 أرسلنا طلبك للإدارة. لا ترسل كلمة السر لأي شخص.")
        return
    if payload_type != "mont_application":
        await message.reply_text("صيغة الطلب غير صحيحة. حاول مرة ثانية.")
        return
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        await message.reply_text("إجابات الطلب غير مكتملة. حاول مرة ثانية.")
        return
    credentials = payload.get("credentials", {})
    mc_name = credentials.get("name") if isinstance(credentials, dict) else None
    password = credentials.get("password") if isinstance(credentials, dict) else None
    if not valid_mc_name(mc_name):
        await message.reply_text("اسم Minecraft لازم يكون إنكليزي، من 3 إلى 16 خانة، ويسمح بالأرقام وشرطة underscore فقط.")
        return
    if not isinstance(password, str) or not __import__("re").fullmatch(r"[A-Za-z0-9]{6}", password):
        await message.reply_text("كلمة السر لازم تكون 6 خانات بالضبط، حروف إنكليزية أو أرقام فقط.")
        return
    answers["اسم ماينكرافت"] = mc_name

    if user_has_applied(user.id):
        await message.reply_text(
            "طلبك مستلم من قبل، وما تحتاج تعيد التقديم.",
            reply_markup=main_keyboard(user.id),
        )
        return

    applications = load_json(APPLICATIONS_FILE)
    ids = [int(k) for k in applications if str(k).isdigit()]
    app_id = str(max(ids or [0]) + 1)
    applications[app_id] = {
        "user_id": user.id, "telegram_name": user.full_name,
        "username": user.username or "بدون يوزر",
        "answers": answers, "status": "pending",
    }
    # Save first, then send to the admin. Do not tell the applicant it was
    # received until Telegram confirms delivery to the admin account.
    applications[app_id]["status"] = "sending"
    save_json(APPLICATIONS_FILE, applications)

    lines = [
        "📥 طلب تقديم جديد — MONT SMP", f"رقم الطلب: #{app_id}", "",
        f"👤 تيليجرام: {user.full_name}",
        f"🔗 @{user.username or 'بدون يوزر'}", f"🆔 ID: {user.id}", "",
        "📝 إجابات الموقع:",
    ]
    for key, value in answers.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        lines.append(f"• {key}: {value}")
    try:
        admin_message = await context.bot.send_message(
            ADMIN_ID, "\n".join(lines)[:4000],
            reply_markup=decision_keyboard(app_id),
        )
        applications = load_json(APPLICATIONS_FILE)
        if app_id in applications:
            applications[app_id]["status"] = "pending"
            applications[app_id]["admin_message_id"] = admin_message.message_id
            save_json(APPLICATIONS_FILE, applications)
        users = load_json(USERS_FILE)
        user_entry = users.get(str(user.id), {})
        accounts = user_entry.get("minecraft_accounts", [])
        if not isinstance(accounts, list):
            accounts = []
        if not any(isinstance(a, dict) and a.get("name", "").lower() == mc_name.lower() for a in accounts):
            accounts.append({"name": mc_name, **make_password_record(password)})
        user_entry["minecraft_accounts"] = accounts
        user_entry["minecraft_names"] = [a.get("name") for a in accounts if isinstance(a, dict) and a.get("name")]
        users[str(user.id)] = user_entry
        save_json(USERS_FILE, users)
        # Send a fresh post-submission menu. The application button itself is
        # a reply-keyboard Web App button so Telegram delivers web_app_data.
        confirmation = await message.reply_text(
            "✅ وصل طلبك للإدارة بنجاح!\n⏳ طلبك هسه قيد المراجعة. انتظر رد الإدارة هنا.",
            reply_markup=main_keyboard(user.id),
        )
        menus = load_json(MENUS_FILE)
        menus[str(user.id)] = confirmation.message_id
        save_json(MENUS_FILE, menus)
    except Exception as exc:
        log.exception("Could not send application to admin")
        applications = load_json(APPLICATIONS_FILE)
        if app_id in applications:
            applications[app_id]["status"] = "delivery_failed"
            applications[app_id]["delivery_error"] = str(exc)[:500]
            save_json(APPLICATIONS_FILE, applications)
        await message.reply_text(
            "⚠️ استلم البوت إجاباتك، لكن ما قدر يوصلها للإدارة.\n"
            "تأكد أن الأدمن فاتح البوت وضاغط Start، وبعدها حاول ترسل الطلب مرة ثانية.",
            reply_markup=main_keyboard(user.id),
        )


async def handle_account_update(message, user, payload):
    action = payload.get("action", "update")
    old_name = payload.get("old_name", "")
    name = payload.get("name", "")
    password = payload.get("password", "")
    if not valid_mc_name(name):
        await message.reply_text("اسم Minecraft غير صحيح. استخدم 3-16 خانة إنكليزية أو أرقام أو underscore.")
        return
    if not isinstance(password, str) or not __import__("re").fullmatch(r"[A-Za-z0-9]{6}", password):
        await message.reply_text("كلمة السر لازم تكون 6 خانات بالضبط، حروف إنكليزية أو أرقام فقط.")
        return
    users = load_json(USERS_FILE)
    entry = users.get(str(user.id), {})
    accounts = entry.get("minecraft_accounts", [])
    if not isinstance(accounts, list):
        accounts = []
    duplicate = any(
        isinstance(a, dict)
        and a.get("name", "").lower() == name.lower()
        and (action == "add" or a.get("name", "").lower() != str(old_name).lower())
        for a in accounts
    )
    if duplicate:
        await message.reply_text("هذا الاسم مضاف مسبقاً إلى حسابك.")
        return
    if action == "add":
        accounts.append({"name": name, **make_password_record(password)})
        result = "✅ تمت إضافة حساب Minecraft وحفظ كلمة سره بشكل مشفّر."
    else:
        found = False
        for account in accounts:
            if isinstance(account, dict) and account.get("name", "").lower() == str(old_name).lower():
                account["name"] = name
                account.update(make_password_record(password))
                found = True
                break
        if not found:
            if accounts:
                await message.reply_text("ما لكيت الحساب المطلوب. افتح تعديل الحساب من جديد.")
                return
            accounts.append({"name": name, **make_password_record(password)})
        result = "✅ تم حفظ تعديلات حساب Minecraft."
    entry["minecraft_accounts"] = accounts
    entry["minecraft_names"] = [a.get("name") for a in accounts if isinstance(a, dict) and a.get("name")]
    users[str(user.id)] = entry
    save_json(USERS_FILE, users)
    # Refresh the saved bot menu so its Mini App URL carries the current Minecraft name.
    menus = load_json(MENUS_FILE)
    menu_id = menus.get(str(user.id))
    if menu_id:
        try:
            await message.get_bot().edit_message_reply_markup(
                chat_id=user.id, message_id=int(menu_id), reply_markup=main_keyboard(user.id)
            )
        except Exception:
            log.exception("Could not refresh account menu for user %s", user.id)
    await message.reply_text(result + "\nكلمة السر ما تنرسل للإدارة وما تنحفظ كنص واضح.")


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return
    data = query.data or ""

    if data.startswith("decision:"):
        if query.from_user.id != ADMIN_ID:
            await query.answer("هذا الزر خاص بالإدارة فقط.", show_alert=True)
            return
        parts = data.split(":")
        if len(parts) != 3:
            await query.answer()
            return
        _, decision, app_id = parts
        apps = load_json(APPLICATIONS_FILE)
        item = apps.get(app_id)
        if not item:
            await query.answer("الطلب غير موجود.", show_alert=True)
            return
        if item.get("status") != "pending":
            await query.answer("تم اتخاذ قرار بهذا الطلب مسبقاً.", show_alert=True)
            return
        status = "accepted" if decision == "accept" else "rejected"
        item["status"] = status
        save_json(APPLICATIONS_FILE, apps)
        await query.answer("تم حفظ القرار.")
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("✅ تم قبول الطلب." if status == "accepted" else "❌ تم رفض الطلب.")
        try:
            notice = (
                "🎉 مبروك! تمت الموافقة على طلبك للانضمام إلى MONT SMP."
                if status == "accepted"
                else "شكراً لتقديمك على MONT SMP. للأسف لم تتم الموافقة على طلبك حالياً."
            )
            await context.bot.send_message(item["user_id"], notice)
        except Exception:
            log.exception("Could not notify applicant")
        return

    await query.answer()
    if data.startswith("support:"):
        kind = data.split(":", 1)[1]
        labels = {"complaint": "شكوى", "suggestion": "اقتراح", "inquiry": "استفسار"}
        if kind not in labels:
            return
        sessions[query.from_user.id] = {"mode": "support", "kind": kind}
        await query.message.reply_text(f"✍️ اكتب {labels[kind]}ك برسالة واحدة.\nاكتب /cancel للإلغاء.")
        return

    if data == "account":
        users = load_json(USERS_FILE)
        entry = users.get(str(query.from_user.id), {})
        names = account_names(entry)
        current = names[0] if names else "ما ضفت اسم Minecraft بعد"
        await query.message.reply_text(
            f"👤 حسابك في MONT SMP\n\n🎮 اسم Minecraft: {current}",
            reply_markup=account_keyboard(query.from_user.id),
        )
    elif data == "account:edit":
        sessions[query.from_user.id] = {"mode": "edit_name"}
        await query.message.reply_text(
            "✏️ اكتب اسم Minecraft الجديد. هذا يحدّث الاسم المحفوظ في البوت فقط، "
            "ولا يغيّر اسم Microsoft الرسمي.\nاكتب /cancel للإلغاء."
        )
    elif data == "account:add":
        sessions[query.from_user.id] = {"mode": "add_name"}
        await query.message.reply_text("➕ اكتب اسم حساب Minecraft الإضافي. لا ترسل كلمة مرور.\n/cancel للإلغاء.")
    elif data == "account:forgot":
        if ADMIN_ID is not None:
            await context.bot.send_message(
                ADMIN_ID,
                "🔑 طلب مساعدة حساب\n"
                f"الاسم: {query.from_user.full_name}\nTelegram ID: {query.from_user.id}",
            )
        await query.message.reply_text("📨 أرسلنا طلب مساعدة للإدارة. لا ترسل كلمة مرورك لأي شخص.")
    elif data == "account:close":
        await query.message.reply_text("تم إغلاق قائمة الحساب.", reply_markup=main_keyboard(query.from_user.id))


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message, user = update.effective_message, update.effective_user
    if not message or not user or not message.text:
        return

    # Admin replies directly to the forwarded support message.
    if ADMIN_ID is not None and user.id == ADMIN_ID and message.reply_to_message:
        target = admin_replies.get(message.reply_to_message.message_id)
        if target:
            try:
                await context.bot.send_message(target, "💬 رد الإدارة:\n\n" + message.text[:3500])
                await message.reply_text("✅ تم إرسال الرد.")
            except Exception:
                log.exception("Could not send admin reply")
                await message.reply_text("تعذر إرسال الرد.")
            return

    session = sessions.get(user.id)
    if not session:
        await message.reply_text("اختار خدمة من القائمة أو اكتب /start.")
        return
    answer = message.text.strip()
    if not answer:
        await message.reply_text("اكتب رسالة نصية.")
        return
    if len(answer) > 3000:
        await message.reply_text("اختصر الرسالة إلى 3000 حرف أو أقل.")
        return

    mode = session.get("mode")
    if mode == "support":
        labels = {"complaint": "شكوى", "suggestion": "اقتراح", "inquiry": "استفسار"}
        kind = session.get("kind", "inquiry")
        sessions.pop(user.id, None)
        try:
            sent = await context.bot.send_message(
                ADMIN_ID,
                f"📨 {labels.get(kind, 'رسالة')} — MONT SMP\n\n"
                f"👤 {user.full_name}\n@{user.username or 'بدون يوزر'}\n"
                f"🆔 {user.id}\n\n✉️ {answer}",
            )
            admin_replies[sent.message_id] = user.id
            await message.reply_text(
                "✅ وصلت رسالتك للإدارة. انتظر ردهم هنا.",
                reply_markup=main_keyboard(user.id),
            )
        except Exception:
            log.exception("Could not forward support message")
            await message.reply_text("صار خطأ بإرسال الرسالة. حاول لاحقاً.")
        return

    if mode in ("edit_name", "add_name"):
        if not valid_mc_name(answer):
            await message.reply_text("اسم Minecraft لازم يكون إنكليزي من 3 إلى 16 خانة، بدون عربي أو مسافات.")
            return
        users = load_json(USERS_FILE)
        key = str(user.id)
        entry = users.get(key, {"minecraft_names": []})
        names = entry.get("minecraft_names", [])
        if not isinstance(names, list):
            names = []
        if mode == "edit_name":
            if names:
                names[0] = answer
            else:
                names.insert(0, answer)
            result = "✅ تم تحديث اسم Minecraft المحفوظ."
        else:
            if answer not in names:
                names.append(answer)
            result = "✅ تمت إضافة الحساب."
        entry["minecraft_names"] = names
        users[key] = entry
        save_json(USERS_FILE, users)
        sessions.pop(user.id, None)
        await message.reply_text(result, reply_markup=main_keyboard(user.id))


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user:
        sessions.pop(update.effective_user.id, None)
    if update.message:
        await update.message.reply_text("تم الإلغاء. اكتب /start لعرض القائمة.", reply_markup=main_keyboard(update.effective_user.id))


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is missing. Set it privately in Termux.")
    if ADMIN_ID is None:
        raise SystemExit("ADMIN_ID is missing or invalid.")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, web_app_data_handler))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    log.info("MONT SMP bot is running.")
    app.run_polling()


if __name__ == "__main__":
    main()
