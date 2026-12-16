# -*- coding: utf-8 -*-
"""本地试跑用的最小示例：模拟一个已登录的论坛 + 工单中心。

    pip install flask
    python example_app.py          # 打开 http://127.0.0.1:5000/tickets

正式的论坛不需要这个文件，只要在自己的 app.py 里 init_app 两行即可。
"""

import os

from flask import Flask, redirect, request, session, url_for

from tickets import init_app as init_tickets
from tickets.constants import CATEGORIES, PRIORITIES
from tickets.store import Store

DB = os.environ.get("DEMO_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo.db"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "demo-secret-change-me")
# 打开这段 config 就能直接看"管理员能改状态、普通用户只能看"的差异
init_tickets(
    app,
    db_path=DB,
    TICKETS_SITE_NAME="人工智能研究所 · 示例论坛",
    TICKETS_ADMINS=("admin",),
    TICKETS_HOME_URL="/",
)


@app.route("/")
def forum_home():
    name = session.get("username")
    return (
        "<!doctype html><meta charset='utf-8'>"
        "<div style='font-family:system-ui;max-width:640px;margin:80px auto;padding:0 20px'>"
        "<h1 style='font-size:20px'>示例论坛首页</h1>"
        "<p style='color:#6b7280'>这里是论坛本体。工单系统是它的一个子路径。</p>"
        "<p>当前身份：<b>%s</b></p>"
        "<p><a href='/login?name=zyf'>以 zyf 登录</a> · "
        "<a href='/login?name=admin'>以 admin 登录（管理员）</a> · "
        "<a href='/logout'>退出</a></p>"
        "<p><a href='%s' style='display:inline-block;margin-top:12px;padding:10px 18px;"
        "background:#2f6bed;color:#fff;border-radius:9px;text-decoration:none'>进入工单中心 →</a></p>"
        "</div>" % (name or "未登录", url_for("tickets.index"))
    )


@app.route("/login")
def login():
    session["username"] = (request.args.get("name") or "zyf").strip()[:20]
    return redirect(request.args.get("next") or url_for("tickets.index"))


@app.route("/logout")
def logout():
    session.pop("username", None)
    return redirect(url_for("tickets.index"))


def seed():
    store = Store(DB)
    store.init_schema()
    rows, total = store.query(per_page=1)
    if total:
        return

    demo = [
        ("隧道地址每天变，入口页要手动改 latest.json", "服务器/部署", "P1", "zyf",
         "pinggy 每次重启域名都变，入口页读到的还是昨天的地址，早上同学进不来。\n"
         "希望有个脚本自动写 latest.json 并推送到 Pages 仓库。", "隧道,自动化"),
        ("判题机 C++17 编译超时（大于 10s 判 TLE）", "代码/构建", "P0", "lin",
         "同样的代码在本地 1.2s 就跑完了，提交到判题机直接 TLE。\n"
         "怀疑 sandbox 的 CPU 限制或编译参数问题。", "判题,性能"),
        ("论坛头像上传后不显示，返回 413", "服务器/部署", "P2", "chen",
         "上传 2MB 以内的 png 也报 413，Nginx 的 client_max_body_size 好像是默认 1m。", "nginx"),
        ("希望工单能按分类导出成 Excel", "数据/标注", "P3", "zhou",
         "每周例会要统计各分类的处理量，现在只能手动数。", "导出"),
        ("账号密码重置邮件进垃圾箱", "账号权限", "P2", "wang",
         "QQ 邮箱能收到，163 的直接进垃圾箱，SPF 记录好像没配。", "邮件,域名"),
        ("移动端工单列表横向溢出", "其他", "P3", "zyf",
         "iPhone 12 上表格右边被切掉，需要左右滑动才能看到状态列。", "前端,移动端"),
    ]
    ids = []
    for title, cat, pri, who, body, tags in demo:
        ids.append(store.create(title=title, body=body, category=cat, priority=pri,
                                reporter=who, tags=tags))

    store.set_assignee(ids[0], "zyf", "admin")
    store.set_status(ids[0], "doing", "admin")
    store.add_comment(ids[0], "zyf", "先写了个 push_latest.py，用 GitHub API 每 5 分钟检查隧道地址，变了就提交。")

    store.set_assignee(ids[1], "lin", "admin")
    store.set_status(ids[1], "doing", "admin")
    store.add_comment(ids[1], "lin", "已定位到 g++ 的 -O2 加上 sandbox 的 rlimit 太紧，正在调参。")

    store.set_status(ids[4], "done", "admin")
    store.add_comment(ids[4], "admin", "补了 SPF 和 DKIM，163 侧已能正常投递，观察三天。")

    store.set_status(ids[3], "closed", "admin")
    store.add_comment(ids[3], "admin", "导出 JSON 已支持（/tickets/export.json），Excel 需求先不做。")


if __name__ == "__main__":
    seed()
    # use_reloader=False：避免热重载把示例数据插两遍
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)),
            debug=True, use_reloader=False)
