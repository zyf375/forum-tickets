# -*- coding: utf-8 -*-
"""工单蓝图：给现有 Flask 论坛加上一个工单中心。

用法（论坛的 app.py 里加两行）：

    from tickets import init_app as init_tickets
    init_tickets(app, db_path="/path/to/forum.db")

路由默认挂在 /tickets 下，无需改 Nginx 或隧道配置。
"""

import os
import secrets

__version__ = "1.0.0"


def _flag(name, default):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _admins():
    raw = os.environ.get("TICKETS_ADMINS", "")
    # 中文逗号也当作分隔符；用转义写法避免文件编码问题
    parts = raw.replace("\uff0c", ",").split(",")
    return tuple(x.strip() for x in parts if x.strip())


def init_app(app, url_prefix="/tickets", db_path=None, **overrides):
    """注册工单蓝图，返回蓝图对象。"""
    from .views import bp

    instance_dir = getattr(app, "instance_path", None) or app.root_path
    default_db = db_path or os.environ.get("TICKETS_DB") or os.path.join(instance_dir, "tickets.db")

    defaults = {
        "TICKETS_DB": default_db,
        "TICKETS_REQUIRE_LOGIN": _flag("TICKETS_REQUIRE_LOGIN", True),
        "TICKETS_ADMINS": _admins(),
        "TICKETS_HOME_URL": os.environ.get("TICKETS_HOME_URL", "/"),
        "TICKETS_LOGIN_URL": os.environ.get("TICKETS_LOGIN_URL", "/login"),
        "TICKETS_SITE_NAME": os.environ.get("TICKETS_SITE_NAME", ""),
        "TICKETS_TZ": os.environ.get("TICKETS_TZ", "Asia/Shanghai"),
        "TICKETS_PER_PAGE": int(os.environ.get("TICKETS_PER_PAGE", "20") or 20),
        "TICKETS_SECRET_KEY": os.environ.get("TICKETS_SECRET_KEY") or os.environ.get("SECRET_KEY") or "",
    }
    for key, value in defaults.items():
        app.config.setdefault(key, value)
    for key, value in overrides.items():
        app.config[key] = value

    if not app.secret_key:
        if app.config.get("TICKETS_SECRET_KEY"):
            app.secret_key = app.config["TICKETS_SECRET_KEY"]
        else:
            app.secret_key = secrets.token_hex(32)
            app.logger.warning(
                "tickets: 未配置 SECRET_KEY，已生成临时密钥；重启后 CSRF token 会失效。"
                "正式环境请在论坛配置里设置 SECRET_KEY。"
            )

    if bp.name not in app.blueprints:
        app.register_blueprint(bp, url_prefix=(url_prefix or "").rstrip("/") or None)

    # 提前建表，让路径写错在启动时就暴露，而不是等第一个访客。
    try:
        from .store import Store
        Store(app.config["TICKETS_DB"]).init_schema()
    except Exception as exc:  # 建表失败不阻断论坛启动
        app.logger.error("tickets: 初始化数据表失表（%s）：%s", app.config["TICKETS_DB"], exc)

    return bp
