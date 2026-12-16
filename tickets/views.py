# -*- coding: utf-8 -*-
"""工单蓝图的路由与视图。"""

import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect,
                   render_template, request, session, url_for)

from .constants import (CATEGORIES, PRIORITIES, PRIORITY_CLASS, STATUSES,
                        STATUS_CLASS)
from .store import Store, utcnow

bp = Blueprint(
    "tickets",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/assets",
)


# ---------------------------------------------------------------- 基础设施
def store():
    """按 app 缓存 Store 实例，首次访问时建表。"""
    app = current_app._get_current_object()
    inst = app.extensions.get("tickets_store")
    if inst is None:
        inst = Store(app.config["TICKETS_DB"])
        inst.init_schema()
        app.extensions["tickets_store"] = inst
    return inst


def _tz():
    name = current_app.config.get("TICKETS_TZ", "Asia/Shanghai")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=8))


def to_local(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_tz())


def human(seconds):
    seconds = abs(seconds)
    if seconds < 3600:
        return "%d 分钟" % max(1, int(round(seconds / 60.0)))
    if seconds < 48 * 3600:
        return "%s 小时" % ("%.1f" % (seconds / 3600.0)).rstrip("0").rstrip(".")
    return "%d 天" % int(round(seconds / 86400.0))


def due_state(ticket):
    """返回 SLA 文案：剩余 / 逾期 / 按时完成。"""
    if ticket.get("resolved_at"):
        end = to_local(ticket["resolved_at"])
        due = to_local(ticket["due_at"])
        ok = bool(end and due and end <= due)
        return {"text": "按时完成" if ok else "超时完成", "late": not ok}
    due = to_local(ticket["due_at"])
    if not due:
        return {"text": "—", "late": False}
    delta = (due - datetime.now(timezone.utc)).total_seconds()
    if delta < 0:
        return {"text": "逾期 " + human(delta), "late": True}
    return {"text": "剩余 " + human(delta), "late": False}


# ---------------------------------------------------------------- 身份与权限
def _is_admin(name, user_obj=None):
    admins = [str(x).strip().lower() for x in (current_app.config.get("TICKETS_ADMINS") or ())]
    if name and name.strip().lower() in admins:
        return True
    if user_obj is not None:
        for attr in ("is_admin", "is_superuser", "is_staff"):
            try:
                if bool(getattr(user_obj, attr, False)):
                    return True
            except Exception:
                pass
    return False


def actor():
    """依次尝试 flask-login、session 里的用户名，识别当前操作者。"""
    try:
        from flask_login import current_user  # 论坛装了 flask-login 时自动生效
        if getattr(current_user, "is_authenticated", False):
            name = (getattr(current_user, "username", None)
                    or getattr(current_user, "name", None)
                    or getattr(current_user, "display_name", None))
            if not name and hasattr(current_user, "get_id"):
                name = current_user.get_id()
            name = str(name or "member")
            return {"name": name, "authenticated": True, "admin": _is_admin(name, current_user)}
    except Exception:
        pass

    for key in ("username", "user", "name", "nickname", "display_name"):
        value = session.get(key)
        if isinstance(value, str) and value.strip():
            name = value.strip()
            return {"name": name, "authenticated": True, "admin": _is_admin(name)}
        if isinstance(value, dict):
            name = value.get("name") or value.get("username")
            if name:
                name = str(name)
                admin = bool(value.get("is_admin")) or _is_admin(name)
                return {"name": name, "authenticated": True, "admin": admin}
    return {"name": "", "authenticated": False, "admin": False}


def require_actor():
    """需要登录时返回 (actor, redirect_response)。"""
    a = actor()
    if not a["authenticated"] and current_app.config.get("TICKETS_REQUIRE_LOGIN", True):
        login_url = current_app.config.get("TICKETS_LOGIN_URL", "/login")
        sep = "&" if "?" in login_url else "?"
        target = login_url + sep + "next=" + quote(request.full_path.rstrip("?"))
        return a, redirect(target)
    if not a["authenticated"]:
        a["name"] = (request.form.get("author") or "").strip()[:40] or "匿名访客"
        a["anonymous"] = True
    return a, None


def can_manage(ticket, a):
    if not a["authenticated"]:
        return False
    return a["admin"] or ticket.get("reporter") == a["name"]


# ---------------------------------------------------------------- CSRF
def csrf_token():
    token = session.get("_tickets_csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        session["_tickets_csrf"] = token
    return token


def check_csrf():
    sent = request.form.get("csrf") or ""
    real = session.get("_tickets_csrf") or ""
    if not sent or not real or not hmac.compare_digest(sent, real):
        abort(400, description="表单已过期，请退回上一页刷新后重试。")


# ---------------------------------------------------------------- 模板辅助
@bp.app_template_filter("tk_time")
def tk_time(value):
    dt = to_local(value)
    return dt.strftime("%m-%d %H:%M") if dt else ""


@bp.app_template_filter("tk_full")
def tk_full(value):
    dt = to_local(value)
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


@bp.app_template_filter("tk_rel")
def tk_rel(value):
    dt = to_local(value)
    if not dt:
        return ""
    seconds = (datetime.now(timezone.utc) - dt).total_seconds()
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return "%d 分钟前" % int(seconds // 60)
    if seconds < 86400:
        return "%d 小时前" % int(seconds // 3600)
    if seconds < 7 * 86400:
        return "%d 天前" % int(seconds // 86400)
    return dt.strftime("%m-%d")


@bp.app_template_filter("tk_code")
def tk_code(ticket_id):
    return "TK-%04d" % int(ticket_id)


@bp.context_processor
def inject_globals():
    return {
        "actor": actor(),
        "csrf_token": csrf_token,
        "PRIORITIES": PRIORITIES,
        "STATUSES": STATUSES,
        "CATEGORIES": CATEGORIES,
        "STATUS_CLASS": STATUS_CLASS,
        "PRIORITY_CLASS": PRIORITY_CLASS,
        "site_name": current_app.config.get("TICKETS_SITE_NAME", ""),
        "home_url": current_app.config.get("TICKETS_HOME_URL", "/"),
        "due_state": due_state,
        "priority_label": lambda p: PRIORITIES.get(p, (p, 0))[0],
        "status_label": lambda s: STATUSES.get(s, s),
    }


# ---------------------------------------------------------------- 页面
@bp.route("/")
def index():
    st = store()
    status = request.args.get("status", "all")
    priority = request.args.get("priority", "")
    category = request.args.get("category", "")
    q = (request.args.get("q") or "").strip()[:80]
    sort = request.args.get("sort", "updated")
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    per_page = int(current_app.config.get("TICKETS_PER_PAGE", 20))

    rows, total = st.query(status=status, priority=priority, category=category,
                           q=q, sort=sort, page=page, per_page=per_page)
    pages = max(1, (total + per_page - 1) // per_page)

    def page_url(target):
        args = request.args.to_dict()
        args["page"] = target
        return url_for(".index", **args)

    return render_template(
        "tickets/list.html", nav="list", rows=rows, total=total, page=page, pages=pages,
        stats=st.stats(), status=status, priority=priority, category=category,
        q=q, sort=sort, page_url=page_url,
    )


@bp.route("/new", methods=["GET", "POST"])
def new():
    a, resp = require_actor()
    if resp:
        return resp

    if request.method == "POST":
        check_csrf()
        title = (request.form.get("title") or "").strip()
        body = (request.form.get("body") or "").strip()
        category = request.form.get("category")
        priority = request.form.get("priority")
        category = category if category in CATEGORIES else "其他"
        priority = priority if priority in PRIORITIES else "P2"
        assignee = (request.form.get("assignee") or "").strip()[:40]
        raw_tags = re.split(r"[,，\s]+", request.form.get("tags") or "")
        tags = ",".join([t.strip() for t in raw_tags if t.strip()][:5])

        errors = []
        if len(title) < 4:
            errors.append("标题至少 4 个字，写清是什么问题。")
        if len(title) > 120:
            errors.append("标题请控制在 120 字以内。")
        if len(body) < 10:
            errors.append("描述至少 10 个字，写清现象、时间和影响范围。")
        if errors:
            for message in errors:
                flash(message, "err")
            return render_template("tickets/form.html", nav="new", form=request.form), 400

        ticket_id = store().create(title=title, body=body, category=category, priority=priority,
                                   reporter=a["name"], assignee=assignee, tags=tags)
        flash("工单 %s 已创建" % tk_code(ticket_id), "ok")
        return redirect(url_for(".detail", ticket_id=ticket_id))

    return render_template("tickets/form.html", nav="new", form={})


@bp.route("/<int:ticket_id>")
def detail(ticket_id):
    ticket = store().get(ticket_id)
    if not ticket:
        abort(404)
    a = actor()
    return render_template(
        "tickets/detail.html", nav="list", ticket=ticket,
        manage=can_manage(ticket, a), assignees=store().assignees(),
    )


@bp.route("/<int:ticket_id>/comment", methods=["POST"])
def comment(ticket_id):
    a, resp = require_actor()
    if resp:
        return resp
    check_csrf()
    ticket = store().get(ticket_id)
    if not ticket:
        abort(404)
    text = (request.form.get("text") or "").strip()
    if not text:
        flash("处理记录不能为空。", "err")
    elif store().add_comment(ticket_id, a["name"], text):
        flash("已添加处理记录。", "ok")
    return redirect(url_for(".detail", ticket_id=ticket_id))


@bp.route("/<int:ticket_id>/status", methods=["POST"])
def change_status(ticket_id):
    a, resp = require_actor()
    if resp:
        return resp
    check_csrf()
    ticket = store().get(ticket_id)
    if not ticket:
        abort(404)
    if not can_manage(ticket, a):
        abort(403)
    status = request.form.get("status")
    if status in STATUSES and store().set_status(ticket_id, status, a["name"]):
        flash("状态已更新为「%s」。" % STATUSES[status], "ok")
    return redirect(url_for(".detail", ticket_id=ticket_id))


@bp.route("/<int:ticket_id>/priority", methods=["POST"])
def change_priority(ticket_id):
    a, resp = require_actor()
    if resp:
        return resp
    check_csrf()
    ticket = store().get(ticket_id)
    if not ticket:
        abort(404)
    if not can_manage(ticket, a):
        abort(403)
    priority = request.form.get("priority")
    if priority in PRIORITIES and store().set_priority(ticket_id, priority, a["name"]):
        flash("优先级已调整为 %s。" % priority, "ok")
    return redirect(url_for(".detail", ticket_id=ticket_id))


@bp.route("/<int:ticket_id>/assignee", methods=["POST"])
def change_assignee(ticket_id):
    a, resp = require_actor()
    if resp:
        return resp
    check_csrf()
    ticket = store().get(ticket_id)
    if not ticket:
        abort(404)
    if not can_manage(ticket, a):
        abort(403)
    if store().set_assignee(ticket_id, request.form.get("assignee"), a["name"]):
        flash("负责人已更新。", "ok")
    return redirect(url_for(".detail", ticket_id=ticket_id))


@bp.route("/<int:ticket_id>/delete", methods=["POST"])
def delete(ticket_id):
    a, resp = require_actor()
    if resp:
        return resp
    check_csrf()
    if not a["admin"]:
        abort(403)
    if store().delete(ticket_id):
        flash("工单 %s 已删除。" % tk_code(ticket_id), "ok")
    return redirect(url_for(".index"))


@bp.route("/healthz")
def healthz():
    st = store()
    st.ping()
    return jsonify({"ok": True, "total": st.stats()["total"], "db": current_app.config["TICKETS_DB"]})


@bp.route("/export.json")
def export():
    a, resp = require_actor()
    if resp:
        return resp
    if not a["admin"]:
        abort(403)
    payload = store().export()
    resp = jsonify(payload)
    resp.headers["Content-Disposition"] = "attachment; filename=tickets-export.json"
    return resp
