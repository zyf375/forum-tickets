# forum-tickets · 论坛工单中心（Flask 蓝图）

给已有的 Flask 论坛加一个**真正带后端**的工单系统：服务端渲染、SQLite 落库、按优先级自动算 SLA、留言时间线、权限控制。数据可以和论坛共用同一个 `.db` 文件，不用另开服务、不用改隧道。

## 为什么是蓝图，不是独立站

- 论坛本来就跑在一台没公网 IP 的机器上、靠隧道出网，再起一个进程等于再维护一条隧道和一套账号体系；
- 工单必须知道"谁提的、谁能处理"，共用论坛的登录态最省事；
- 一份 SQLite 就够，备份还是原来那一个文件。

## 快速接入（两行）

把 `tickets/` 目录拷进论坛项目根目录（和 `app.py` 同级），然后在 `app.py` 里：

```python
from tickets import init_app as init_tickets

init_tickets(app, db_path="/srv/forum/forum.db")   # 就这一行
```

打开 `https://你的域名/tickets/` 就能用。Nginx、cloudflared、pinggy 都不用改，因为路由只是论坛的一个子路径。

不传 `db_path` 时默认用 `app.instance_path/tickets.db`，也可以走环境变量 `TICKETS_DB`。

> 建议直接把论坛的数据库路径传进去——工单表（`ticket`、`ticket_log`）和论坛自己的表在同一个文件里，互不干扰，备份一次全都带走。蓝图启动时会对该库执行 `PRAGMA journal_mode=WAL`。

## 登录态怎么接

`actor()` 会按顺序尝试，命中即用：

1. **flask-login**：如果论坛装了 flask-login，自动读 `current_user`，用户名依次取 `username` / `name` / `display_name` / `get_id()`；
2. **session**：读 `username` / `user` / `name` / `nickname` / `display_name`，值是字符串或 `{"name": ..., "is_admin": ...}` 字典都认；
3. 都没有就是未登录，跳转到 `TICKETS_LOGIN_URL`（默认 `/login?next=...`）。

如果你的论坛用的是别的写法（比如 JWT、自建 `g.user`），只要在论坛侧把用户名塞进 `session["username"]`，或者改 `tickets/views.py` 里的 `actor()` 一个函数即可，别的地方不用动。

## 配置

```python
init_tickets(
    app,
    url_prefix="/tickets",              # 挂载路径
    db_path="/srv/forum/forum.db",      # SQLite 文件，可与论坛共用
    TICKETS_REQUIRE_LOGIN=True,         # False = 允许匿名提交（会记录填写的名字）
    TICKETS_ADMINS=("zyf", "admin"),    # 管理员用户名，可改状态/优先级/负责人/删除/导出
    TICKETS_SITE_NAME="人工智能研究所",  # 显示在页头
    TICKETS_HOME_URL="/",               # 页头"返回论坛"
    TICKETS_LOGIN_URL="/login",         # 未登录跳这里
    TICKETS_TZ="Asia/Shanghai",         # 展示用时间区（库里一律存 UTC）
    TICKETS_PER_PAGE=20,
)
```

同名环境变量也认：`TICKETS_DB`、`TICKETS_ADMINS`、`TICKETS_REQUIRE_LOGIN`、`TICKETS_SITE_NAME`、`TICKETS_HOME_URL`、`TICKETS_LOGIN_URL`、`TICKETS_TZ`、`TICKETS_PER_PAGE`。论坛没配 `SECRET_KEY` 时蓝图会临时生成一个（重启后表单会提示过期，正式环境请配好）。

## 路由

| 方法 | 路径 | 说明 | 权限 |
| --- | --- | --- | --- |
| GET | `/tickets/` | 列表 + KPI + 筛选（状态/优先级/分类/关键词/排序）+ 分页 | 公开 |
| GET/POST | `/tickets/new` | 新建工单 | 登录 |
| GET | `/tickets/<id>` | 详情、时间线、处理侧栏 | 公开 |
| POST | `/tickets/<id>/comment` | 追加处理记录 | 登录 |
| POST | `/tickets/<id>/status` | 改状态 | 提交人本人 / 管理员 |
| POST | `/tickets/<id>/priority` | 改优先级（重算 SLA） | 提交人本人 / 管理员 |
| POST | `/tickets/<id>/assignee` | 派单 | 提交人本人 / 管理员 |
| POST | `/tickets/<id>/delete` | 删除 | 管理员 |
| GET | `/tickets/export.json` | 全量导出 JSON | 管理员 |
| GET | `/tickets/healthz` | 健康检查（隧道挂了能一眼看出来） | 公开 |

所有写操作带轻量 CSRF token（存在 session 里，`hmac.compare_digest` 比对），失败返回 400。

## 规则

- **优先级 → SLA**：P0 紧急 2h / P1 高 8h / P2 中 24h / P3 低 72h。截止时间在创建时按 `created_at + SLA` 算，改优先级会重算并记一条流水。
- **状态**：`open` 待处理 → `doing` 处理中 → `done` 已解决 → `closed` 已关闭。进入 `done`/`closed` 时写 `resolved_at`，列表里的 SLA 会显示"按时完成/超时完成"，没关闭的显示"剩余 x 小时"或红色"逾期 x 小时"。
- **工单号**：`TK-0007`，由自增 id 生成，不单独存字段。
- **分类**：账号权限 / 服务器/部署 / 网络/隧道 / 代码/构建 / 数据/标注 / 其他（在 `tickets/constants.py` 里改）。

## 数据表

```sql
ticket(id, title, body, category, priority, status, reporter, assignee,
       tags, created_at, updated_at, due_at, resolved_at)
ticket_log(id, ticket_id, kind, author, text, created_at)   -- kind: event | comment
```

时间统一按 UTC 存 ISO8601（`2026-12-16T13:54:00+00:00`），展示时按 `TICKETS_TZ` 转换。

## 本地试跑

```bash
pip install -r requirements.txt
python example_app.py        # http://127.0.0.1:5000/tickets
```

`example_app.py` 是个假论坛：`/login?name=zyf` 登录、`/login?name=admin` 登录成管理员（只有它能改别人的工单），首次启动会灌 6 条示例工单。删掉 `demo.db` 就重新开始。

## 目录

```
tickets/
├── __init__.py        # init_app：配置默认值 + 注册蓝图 + 建表
├── constants.py       # 优先级 / 状态 / 分类 + 样式类名
├── store.py           # SQLite 数据层（WAL、建表、查询、统计、导出）
├── views.py           # 路由、身份识别、CSRF、模板过滤器
├── templates/tickets/ # base / list / detail / form
└── static/tickets.css # 单文件样式，无 CDN，离线可用
example_app.py         # 假论坛，仅用于本地演示
```

## 部署提示

- 用 gunicorn / uWSGI 跑论坛时不用改任何配置，蓝图随 app 走；
- 首次启动会自动建表，路径写错会在启动日志里报 `tickets: 初始化数据表失败`，不会把论坛拖挂；
- SQLite 已经开 WAL，论坛和工单并发读写不会互相锁死，但**仍建议整个论坛只用一份 DB 文件**，不要多个进程指向不同副本；
- 备份就是 `cp forum.db`（WAL 模式下建议用 `sqlite3 forum.db ".backup backup.db"`）。

## 界面

- 列表页：顶部 6 个 KPI（全部 / 待处理 / 处理中 / 已解决关闭 / 已逾期 / 平均时长）+ 筛选条 + 表格，逾期 SLA 显示红色；
- 详情页：左侧标题、正文、时间线（事件与回复区分颜色）、底部回复框；右侧「处理」面板（状态 / 优先级 / 负责人）与「详情」元信息；
- 移动端：表格自动变成卡片流，不再横向滚动；
- 整体不依赖 CDN，断网也能正常渲染。
