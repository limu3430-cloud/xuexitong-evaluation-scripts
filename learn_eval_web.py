#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
学习通网页版自动评教（Playwright + Microsoft Edge）。

用法：
    1. 首次运行用浏览器扫码登录学习通；登录状态会保存，下次自动加载；
    2. 先保持 DRY_RUN = True，填写后点“暂时保存”（不提交），可以继续下一份；
    3. 确认无误后再改成 DRY_RUN = False：填写并提交。

说明：
    - 只填写 3 个 input.blueInp.dafen 打分框；
    - 教师评价表的宽意见框是选填，不会填写；
    - 提交前检查页面加权总分是否达到 MIN_TOTAL；
    - 页面如果触发“禁止使用脚本进行评价”的检测，脚本会停止且不会提交。
"""

import re
import time
from pathlib import Path

from playwright.sync_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

# ============================ 配置 ============================

SCORE = 100            # 每个打分框填的分数
DRY_RUN = True         # True = 填写后暂时保存并继续（不提交）；False = 填写并提交
MAX_FORMS = 1          # 这一次最多处理几份（确认无误后可改大）
TASK_NAME = "学生评教师评价表（2026版）"
# 教师评价表可以改成：
# TASK_NAME = "学生评教师评价表（2026版）"
EXPECTED_FIELDS = 3    # 每张评价表有 3 个打分框
MIN_TOTAL = 85         # 页面“总分（权重后）”至少达到这个数才提交

# 登录态属于本机用户，不放进仓库，避免误上传 Cookie。
LOGIN_STATE_DIR = Path.home() / ".xuexitong-eval"
LOGIN_STATE_FILE = LOGIN_STATE_DIR / "login_state.json"
START_URL = "https://i.chaoxing.com/base"

LOGIN_TIMEOUT_MS = 5 * 60 * 1000
FIELD_WAIT_MS = 1200   # 每个打分框填完后停顿一下，避免触发页面风控

# ============================ 工具函数 ============================


def wait_for_frame(page, url_part, timeout_ms=30000):
    """等待页面中出现 URL 包含 url_part 的 iframe。"""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        for frame in page.frames:
            if url_part in frame.url:
                return frame
        page.wait_for_timeout(250)
    raise RuntimeError(
        f"等待页面 {url_part!r} 超时（{timeout_ms // 1000} 秒）。"
        "页面可能没加载完，或者界面结构已经变化。"
    )


def ensure_logged_in(page):
    """打开学习通；如果未登录，提示用户在浏览器里扫码登录。"""
    page.goto(START_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)

    if "passport2.chaoxing.com" in page.url:
        print("请在弹出的 Edge 窗口里用学习通扫码登录。", flush=True)
        print("登录成功后脚本会自动继续……", flush=True)
        page.wait_for_url(
            re.compile(r"https?://i\.chaoxing\.com/base"),
            timeout=LOGIN_TIMEOUT_MS,
        )

    page.get_by_role("menuitem", name="教学评价").wait_for(
        state="visible", timeout=60000
    )


def save_login_state(context):
    """保存 Cookie 和 localStorage；下次启动时通过 storage_state 加载。"""
    LOGIN_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=str(LOGIN_STATE_FILE))
    print(
        f"登录状态已保存：{LOGIN_STATE_FILE}（下次启动自动使用）",
        flush=True,
    )


def open_task(page, task_name):
    """进入教学评价的任务列表，再打开指定评价表的详情页。"""
    page.get_by_role("menuitem", name="教学评价").click()
    list_frame = wait_for_frame(page, "evaluateList/whatIEvaluated")

    all_rows = list_frame.locator("tr.el-table__row").filter(visible=True)
    all_rows.first.wait_for(state="visible", timeout=20000)
    task_rows = []
    for row_index in range(all_rows.count()):
        text = all_rows.nth(row_index).inner_text().strip()
        if "评价表" in text and "查看详情" not in text:
            task_rows.append(text)

    index = next((i for i, text in enumerate(task_rows) if task_name in text), None)
    if index is None:
        raise RuntimeError(
            f"在任务列表里找不到 {task_name!r}。\n当前任务：{task_rows}"
        )

    buttons = list_frame.get_by_text("查看详情", exact=True).filter(visible=True)
    if buttons.count() != len(task_rows):
        raise RuntimeError(
            "任务行和“查看详情”按钮数量不一致，页面结构可能变了，已停止。"
        )

    buttons.nth(index).click()
    detail = wait_for_frame(page, "whatIEvaluatedDetails")
    detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=30000)

    if task_name not in detail.locator("body").inner_text(timeout=10000):
        raise RuntimeError("打开的详情页不是指定的评价表，已停止。")

    return detail


def get_page_numbers(detail):
    loc = detail.locator(".el-pager li.number").filter(visible=True)
    return [
        int(loc.nth(i).inner_text().strip())
        for i in range(loc.count())
    ]


def goto_page(page, detail, number):
    """翻到指定页。"""
    active = detail.locator(".el-pager li.active").filter(visible=True)
    if active.count() and active.first.inner_text().strip() == str(number):
        return

    # 少量记录时页面可能没有分页栏，此时只有第 1 页。
    if detail.locator(".el-pager li.number").filter(visible=True).count() == 0:
        return

    target = (
        detail.locator(".el-pager li.number")
        .filter(visible=True)
        .filter(has_text=re.compile(rf"^\s*{number}\s*$"))
    )
    if target.count() == 0:
        raise RuntimeError(f"找不到第 {number} 页的翻页按钮。")

    target.first.click()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        active = detail.locator(".el-pager li.active").filter(visible=True)
        if active.count() and active.first.inner_text().strip() == str(number):
            page.wait_for_timeout(350)
            return
        page.wait_for_timeout(200)
    raise RuntimeError(f"翻到第 {number} 页超时。")


def row_identity(row):
    """
    取一行前部的稳定字段作为标识。
    详情表最后 4 列是评价时间、评分、评价状态、操作，这些会变化，排除。
    """
    cells = row.locator("td")
    stable_count = max(0, cells.count() - 4)
    return tuple(
        cells.nth(i).inner_text().strip()
        for i in range(stable_count)
    )


def row_status(row):
    """取“评价状态”列；详情表最后两列是评价状态、操作。"""
    cells = row.locator("td")
    return cells.nth(cells.count() - 2).inner_text().strip()


def find_pending_row(page, detail, skip_keys=None, allowed_statuses=None):
    """
    在所有分页里找一条状态符合要求、且不在 skip_keys 里的记录。
    返回 (row, key)；找不到返回 (None, None)。
    """
    if skip_keys is None:
        skip_keys = set()
    if allowed_statuses is None:
        allowed_statuses = {"未评"}

    detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=20000)
    page_numbers = get_page_numbers(detail) or [1]

    for number in page_numbers:
        goto_page(page, detail, number)
        detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=20000)
        rows = detail.locator("tr.el-table__row").filter(visible=True)
        for i in range(rows.count()):
            row = rows.nth(i)
            if row_status(row) not in allowed_statuses:
                continue
            key = row_identity(row)
            if key not in skip_keys:
                return row, key

    return None, None


def count_row_statuses(page, detail):
    """扫描所有分页，统计每个评价状态（未评/暂存/已评）的行数。"""
    counts = {}
    detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=20000)
    page_numbers = get_page_numbers(detail) or [1]

    for number in page_numbers:
        goto_page(page, detail, number)
        detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=20000)
        rows = detail.locator("tr.el-table__row").filter(visible=True)
        for i in range(rows.count()):
            status = row_status(rows.nth(i))
            counts[status] = counts.get(status, 0) + 1

    return counts


def open_form(page, row):
    """点击一行里的“评价”，等待表单页面。"""
    teacher = row.locator("td").first.inner_text().strip()
    row.locator("a.d_button_text").filter(has_text="评价").first.click()

    form = wait_for_frame(page, "questionnaireInfo")
    form.locator("input.blueInp.dafen").first.wait_for(
        state="visible", timeout=30000
    )
    return form, teacher


def fill_scores(page, form, score):
    """
    用真实键盘事件填写 3 个打分框。
    不使用 .fill()，避免页面把程序化赋值识别成脚本。
    """
    fields = form.locator("input.blueInp.dafen").filter(visible=True)
    count = fields.count()
    if count != EXPECTED_FIELDS:
        raise RuntimeError(
            f"当前表单有 {count} 个打分框，预期是 {EXPECTED_FIELDS} 个；"
            "页面可能改版了，已停止且没有提交。"
        )

    for i in range(count):
        field = fields.nth(i)
        field.click()
        page.wait_for_timeout(150)
        field.press("Control+A")
        field.press("Backspace")
        field.press_sequentially(str(score), delay=80)
        field.press("Tab")
        page.wait_for_timeout(FIELD_WAIT_MS)

    # 核对每个框填入的数字
    values = []
    weights = []
    for i in range(count):
        raw = fields.nth(i).input_value().strip()
        try:
            value = float(raw)
        except ValueError as exc:
            raise RuntimeError(
                f"第 {i + 1} 个打分框里不是有效数字：{raw!r}，已停止。"
            ) from exc
        if abs(value - float(score)) > 1e-6:
            raise RuntimeError(
                f"第 {i + 1} 个打分框实际为 {raw!r}，不是 {score}，已停止。"
            )
        values.append(value)

        weight = fields.nth(i).get_attribute("weight")
        try:
            weights.append(float(weight))
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"第 {i + 1} 个打分框没有读到权重：{weight!r}，已停止。"
            ) from exc

    expected_total = sum(
        value * weight / 100.0 for value, weight in zip(values, weights)
    )

    # 等待页面把加权总分算出来
    total = None
    total_raw = ""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        total_raw = form.locator("#fudongScore").inner_text().strip()
        match = re.search(r"-?\d+(?:\.\d+)?", total_raw)
        if match:
            total = float(match.group())
            if abs(total - expected_total) <= 0.05:
                break
        page.wait_for_timeout(200)

    if total is None:
        raise RuntimeError(
            f"页面没有显示有效总分（读到 {total_raw!r}），已停止。"
        )
    if abs(total - expected_total) > 0.05:
        raise RuntimeError(
            f"页面总分 {total} 和按权重计算的 {expected_total:.2f} 不一致，已停止。"
        )

    if form.evaluate("() => window._consoleCheatDetected === true"):
        raise RuntimeError(
            "页面触发了“禁止使用脚本进行评价”的检测，已停止，未提交。"
        )

    if total < MIN_TOTAL - 0.01:
        raise RuntimeError(
            f"加权总分 {total} 低于 MIN_TOTAL={MIN_TOTAL}，已停止，未提交。"
        )

    return total, values


def back_to_detail(page, form):
    """不提交，点“返回”回到详情列表（DRY_RUN 用）。"""
    form.locator("a.back").filter(visible=True).first.click()
    detail = wait_for_frame(page, "whatIEvaluatedDetails")
    detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=30000)
    return detail


def save_draft_form(page, form):
    """点击“暂时保存”，等待保存成功；不会点“提交”。"""
    if form.evaluate("() => window._consoleCheatDetected === true"):
        raise RuntimeError("页面已经触发反脚本检测，已停止，未保存。")

    with page.expect_response(
        lambda response: (
            "/saveQuestionnaire" in response.url
            and "saveType1=1" in response.url
            and response.request.method == "POST"
        ),
        timeout=30000,
    ) as response_info:
        form.locator("a.temp-save-btn").filter(visible=True).first.click()

    response = response_info.value
    try:
        data = response.json()
    except Exception as exc:
        raise RuntimeError(
            f"暂时保存响应不是 JSON（HTTP {response.status}），已停止。"
        ) from exc

    if str(data.get("status")) != "1":
        raise RuntimeError(f"服务器返回暂时保存失败：{data}")

    page.wait_for_timeout(500)


def submit_form(page, form):
    """
    点“提交”，在页面自己的确认框中点“确定”，
    等待 saveQuestionnaire 返回 status=1，再回到详情页。
    """
    if form.evaluate("() => window._consoleCheatDetected === true"):
        raise RuntimeError("页面已经触发反脚本检测，已停止，未提交。")

    form.locator("a.save").filter(visible=True).first.click()

    dialog = (
        form.locator(".layui-layer-dialog")
        .filter(visible=True)
        .filter(has_text="是否依然提交")
    )
    try:
        dialog.wait_for(state="visible", timeout=15000)
    except PlaywrightTimeoutError as exc:
        layers = form.locator(".layui-layer").filter(visible=True)
        texts = [
            layers.nth(i).inner_text().strip()[:300]
            for i in range(layers.count())
        ]
        raise RuntimeError(f"没有出现预期的提交确认框。当前弹窗：{texts}") from exc

    content = dialog.inner_text()
    if "是否依然提交" not in content and "提交后不能更改" not in content:
        raise RuntimeError(f"提交确认框内容不符合预期：{content[:300]}")

    with page.expect_response(
        lambda response: (
            "/saveQuestionnaire" in response.url
            and "saveType1=2" in response.url
            and response.request.method == "POST"
        ),
        timeout=30000,
    ) as response_info:
        dialog.locator(".layui-layer-btn0").click()

    response = response_info.value
    try:
        data = response.json()
    except Exception as exc:
        raise RuntimeError(
            f"提交响应不是 JSON（HTTP {response.status}），已停止。"
        ) from exc

    if str(data.get("status")) != "1":
        raise RuntimeError(f"服务器返回提交失败：{data}")

    detail = wait_for_frame(page, "whatIEvaluatedDetails")
    detail.locator("tr.el-table__row").first.wait_for(state="visible", timeout=30000)
    return detail


# ============================ 主流程 ============================


def main():
    if not 0 <= float(SCORE) <= 100:
        raise SystemExit("SCORE 必须在 0-100 之间。")

    print("=" * 55, flush=True)
    print(f"目标评价表：{TASK_NAME}", flush=True)
    print(
        f"每框分数：{SCORE}；最低加权总分：{MIN_TOTAL}；"
        f"最多处理：{MAX_FORMS} 份",
        flush=True,
    )
    print(
        "模式：" + (
            "DRY_RUN=True：只处理“未评”，填写后点击‘暂时保存’并继续"
            if DRY_RUN else
            "DRY_RUN=False：处理“未评”和“暂存”，填写并提交"
        ),
        flush=True,
    )
    print(f"登录状态文件：{LOGIN_STATE_FILE}", flush=True)
    print("=" * 55, flush=True)

    context = None
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(
                    channel="msedge",
                    headless=False,
                    args=[
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                )
                context_options = {}
                if LOGIN_STATE_FILE.exists():
                    context_options["storage_state"] = str(LOGIN_STATE_FILE)
                context = browser.new_context(**context_options)
            except PlaywrightError as exc:
                raise RuntimeError(
                    "启动 Microsoft Edge 或读取登录状态失败。"
                    "请确认已安装 Edge，并且在当前 Python 环境里装好了 "
                    "requirements.txt；如果登录状态文件损坏，可以删除 "
                    "登录状态文件（路径见上方）后重新运行。"
                ) from exc

            page = context.new_page()

            if LOGIN_STATE_FILE.exists():
                print("已找到保存的登录状态，尝试自动登录……", flush=True)
            else:
                print("还没有保存的登录状态，第一次运行需要扫码登录。", flush=True)

            # 页面若弹原生 alert/confirm，默认取消；不让脚本自动确认原生弹窗
            def handle_dialog(dialog):
                print("浏览器原生弹窗：", dialog.message, flush=True)
                dialog.dismiss()

            page.on("dialog", handle_dialog)

            ensure_logged_in(page)
            save_login_state(context)
            detail = open_task(page, TASK_NAME)

            target_statuses = {"未评"} if DRY_RUN else {"未评", "暂存"}
            processed = 0
            processed_keys = set()
            while processed < MAX_FORMS:
                row, row_key = find_pending_row(
                    page, detail, processed_keys, target_statuses
                )
                if row is None:
                    break

                form, teacher = open_form(page, row)
                total, values = fill_scores(page, form, SCORE)

                print(
                    f"运行：{teacher}",
                    f"填写框={values}，页面加权总分={total:.2f}",
                    flush=True,
                )

                if DRY_RUN:
                    save_draft_form(page, form)
                    detail = back_to_detail(page, form)
                    processed_keys.add(row_key)
                    processed += 1
                    print(
                        f"运行：已暂时保存 {teacher}"
                        f"（{processed}/{MAX_FORMS}），没有提交。",
                        flush=True,
                    )
                else:
                    detail = submit_form(page, form)
                    processed_keys.add(row_key)
                    processed += 1
                    print(
                        f"运行：已提交 {teacher}（{processed}/{MAX_FORMS}）。",
                        flush=True,
                    )

            counts = count_row_statuses(page, detail)
            print(f"状态统计：{counts}", flush=True)

            if DRY_RUN:
                unfinished_dry = sum(
                    number
                    for status, number in counts.items()
                    if status not in {"暂存", "已评"}
                )
                if unfinished_dry == 0:
                    print("mission accomplished", flush=True)
                    print(
                        f"所有页面都已暂存或提交；本次新暂存 {processed} 份。",
                        flush=True,
                    )
                else:
                    print(
                        f"还有 {unfinished_dry} 份未完成（不是暂存/已评）；"
                        f"可能达到了 MAX_FORMS={MAX_FORMS}。",
                        flush=True,
                    )
            else:
                print(f"submitted {processed} samples", flush=True)
                unfinished_submit = sum(
                    number
                    for status, number in counts.items()
                    if status != "已评"
                )
                if unfinished_submit:
                    print(
                        f"还有 {unfinished_submit} 份未提交；"
                        f"本次最多处理 {MAX_FORMS} 份。",
                        flush=True,
                    )
                else:
                    print("所有页面都已提交。", flush=True)
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
