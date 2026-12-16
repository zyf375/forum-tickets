# -*- coding: utf-8 -*-
"""工单常量：优先级、状态、分类。"""

# 优先级 -> (中文名, SLA 小时数)
PRIORITIES = {
    "P0": ("紧急", 2),
    "P1": ("高", 8),
    "P2": ("中", 24),
    "P3": ("低", 72),
}

STATUSES = {
    "open": "待处理",
    "doing": "处理中",
    "done": "已解决",
    "closed": "已关闭",
}

CATEGORIES = ("账号权限", "服务器/部署", "网络/隧道", "代码/构建", "数据/标注", "其他")

STATUS_CLASS = {
    "open": "st-open",
    "doing": "st-doing",
    "done": "st-done",
    "closed": "st-closed",
}

PRIORITY_CLASS = {"P0": "p0", "P1": "p1", "P2": "p2", "P3": "p3"}
