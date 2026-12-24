# -*- coding: utf-8 -*-
"""
学习版：电脑通过 ADB 控制安卓手机，按配置填写课程/教师评价表。

这个文件不依赖其他文件，可以单独在 PyCharm 里打开、运行、打断点。

运行前：
1. 手机用 USB 连电脑，已打开“USB 调试”；
2. 手机解锁，停在“待评价”列表页面；
3. 在 PyCharm 里右键本文件 -> Run 'learn_eval'。
"""

from __future__ import annotations

import ctypes
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET


# =====================================================================
# 先改这里（只有这三个地方需要你决定）
# =====================================================================
SCORE = 100          # 每个打分框填的分数
DRY_RUN = True       # True = 只填不提交；检查没问题后改成 False
MAX_FORMS = 5        # 一次最多处理几份；全部处理可以改成 50
EXPECTED_FIELDS = 3  # 每张课程/教师评价表有 3 个打分框
MIN_TOTAL = 85       # 页面“总分(权重后)”至少达到这个数才提交

# 需要先安装 Android platform-tools，并让 adb 在 PATH 中
ADB = shutil.which("adb")
if not ADB:
    raise SystemExit("找不到 adb。请先安装 Android platform-tools，并把 adb 加入 PATH。")


# =====================================================================
# 0. 防止两个脚本同时操作同一台手机
# =====================================================================
_mutex_handle = None
MUTEX_NAME = "phone-eval-learn-eval-lock"


def acquire_lock():
    """用 Windows 互斥量防止同时开两个脚本。"""
    global _mutex_handle
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p,
        ]
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            print("无法创建运行锁，继续运行（请确保只开了一个脚本）。")
            return True
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            print("已经有一个 learn_eval.py 在运行，请等它结束，不要重复点运行。")
            return False
        _mutex_handle = handle
        return True
    except Exception as exc:
        print("无法检查是否有另一个脚本在运行：", exc)
        return True


def release_lock():
    global _mutex_handle
    if _mutex_handle:
        try:
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None


# =====================================================================
# 1. 往手机发一条 adb 命令
# =====================================================================
def adb(*args, timeout=30):
    """例如 adb("shell", "input", "tap", "800", "600")。"""
    result = subprocess.run(
        [ADB, *args],
        capture_output=True,
        timeout=timeout,
    )
    out = result.stdout.decode("utf-8", errors="replace").strip()
    err = result.stderr.decode("utf-8", errors="replace").strip()
    if result.returncode != 0:
        raise RuntimeError(f"adb 执行失败：{args}\n{out}\n{err}")
    return out


# =====================================================================
# 2. 确认手机已经连接
# =====================================================================
def check_phone():
    out = adb("devices")
    online = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            online.append(parts[0])

    if "unauthorized" in out:
        raise SystemExit("手机还没点“允许 USB 调试”，请看手机屏幕点允许。")
    if not online:
        raise SystemExit("没检测到手机：检查 USB 线、USB 调试和“允许调试”。")
    print("手机已连接：", online[0])


# =====================================================================
# 3. 读屏幕：把当前界面的控件变成 Python 列表
# =====================================================================
def parse_nodes(xml_text):
    """XML -> 一个列表，每个元素是一个控件。"""
    root = ET.fromstring(xml_text)
    nodes = []
    for element in root.iter("node"):
        match = re.match(
            r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]",
            element.get("bounds", ""),
        )
        if not match:
            continue
        nodes.append({
            "text": element.get("text", ""),
            "desc": element.get("content-desc", ""),
            "class": element.get("class", ""),
            # bounds 是 (左, 上, 右, 下)
            "bounds": tuple(int(value) for value in match.groups()),
        })
    return nodes


def read_ui():
    """让手机导出当前界面 XML，再解析成节点列表。"""
    for _ in range(4):
        try:
            adb("shell", "rm", "-f", "/sdcard/ui.xml")
            adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
            xml_text = adb("shell", "cat", "/sdcard/ui.xml")

            start = xml_text.find("<?xml")
            end = xml_text.rfind("</hierarchy>")
            if start != -1 and end != -1:
                xml_text = xml_text[start:end + len("</hierarchy>")]
            return parse_nodes(xml_text)
        except Exception:
            time.sleep(1)
    raise RuntimeError("读不到手机界面：手机可能锁屏了，或者界面还没加载好。")


# =====================================================================
# 4. 查控件的小工具
# =====================================================================
def center(node):
    left, top, right, bottom = node["bounds"]
    return (left + right) // 2, (top + bottom) // 2


def find_text(nodes, text):
    """找到文字或描述等于 text 的所有控件。"""
    return [
        node for node in nodes
        if node["text"].strip() == text or node["desc"].strip() == text
    ]


def is_visible(node, height):
    """控件至少有 20 像素高，并且完整地在屏幕里。"""
    left, top, right, bottom = node["bounds"]
    return (
        right - left > 20
        and bottom - top > 20
        and top >= 0
        and bottom <= height
    )


# =====================================================================
# 5. 四个动作：点、滑、输入、按键
# =====================================================================
def tap(x, y):
    adb("shell", "input", "tap", str(x), str(y))


def swipe(x1, y1, x2, y2, duration=400):
    adb(
        "shell", "input", "swipe",
        str(x1), str(y1), str(x2), str(y2), str(duration),
    )


def type_text(text):
    adb("shell", "input", "text", text)


def press_key(code):
    adb("shell", "input", "keyevent", str(code))


# =====================================================================
# 6. 确认手机在哪些页面
# =====================================================================
def screen_size():
    out = adb("shell", "wm", "size")
    width, height = re.findall(r"(\d+)x(\d+)", out)[-1]
    return int(width), int(height)


def wait_for_list(timeout=20):
    for _ in range(timeout):
        nodes = read_ui()
        texts = {node["text"].strip() for node in nodes}
        if "待评价" in texts and "已评价" in texts and "评价表" not in texts:
            return nodes
        time.sleep(1)
    raise RuntimeError("没有回到“待评价”列表，请先把手机点到“待评价”页面。")


def wait_for_form(timeout=5):
    """等页面标题变成“评价表”，并且能读到输入框。

    不能只等“评价表标题”那行字：实测有时输入框已经可读了，
    那行说明文字却没被无障碍功能读出来，会误判成页面没打开。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        nodes = read_ui()
        text_set = {node["text"].strip() for node in nodes}
        on_list = "待评价" in text_set and "已评价" in text_set
        has_input = any("EditText" in node["class"] for node in nodes)
        if "评价表" in text_set and has_input and not on_list:
            return nodes
        time.sleep(0.5)
    raise RuntimeError(f"等了 {timeout} 秒仍没读到评价表的输入框。")


# =====================================================================
# 7. 填一份评价表
# =====================================================================
def is_score_box(node, width):
    """只把窄输入框当成打分框。

    教师评价表里还有一个很宽的“意见”输入框，它不是打分框；
    所以按屏幕宽度区分，宽的输入框不填。
    """
    if "EditText" not in node["class"]:
        return False
    left, top, right, bottom = node["bounds"]
    return right - left < width * 0.5


def find_submit(nodes):
    for node in nodes:
        if node["text"].strip() == "提交" or node["desc"].strip() == "提交":
            return node
    return None


def read_total(nodes):
    """读取页面上“总分(权重后)”后面的数字，读不到就返回 None。"""
    label = next((node for node in nodes if node["text"].strip() == "总分"), None)
    if label is None:
        return None

    label_y = (label["bounds"][1] + label["bounds"][3]) // 2
    candidates = []
    for node in nodes:
        if "EditText" in node["class"]:
            continue
        text = node["text"].strip()
        if not re.fullmatch(r"\d+(?:\.\d+)?", text):
            continue
        center_y = (node["bounds"][1] + node["bounds"][3]) // 2
        if abs(center_y - label_y) < 500:
            candidates.append((abs(center_y - label_y), float(text)))

    if not candidates:
        return None
    return min(candidates)[1]


def fill_form(score, width, height):
    """填满 3 个打分框；只有数量、每个分数、页面总分都对才返回“提交”控件。"""
    score_text = str(score)

    for _ in range(15):
        nodes = read_ui()

        # 填当前屏幕上能看见的空输入框
        for node in nodes:
            if not is_score_box(node, width):
                continue
            if not is_visible(node, height):
                continue
            if node["text"].strip() == score_text:
                continue

            tap(*center(node))
            time.sleep(0.3)

            # 空框不需要发一串“移到末尾 + 删除”的按键，能省不少时间；
            # 只有框里原来有别的分数（比如之前填过 90）时才清理。
            if node["text"].strip():
                press_key(123)       # 光标移到末尾
                for _ in range(6):
                    press_key(67)    # 删除原来的内容

            type_text(score_text)
            time.sleep(0.3)
            press_key(4)             # 收起键盘
            time.sleep(0.5)

        nodes = read_ui()
        values = [
            node["text"].strip()
            for node in nodes
            if is_score_box(node, width)
        ]
        submit = find_submit(nodes)
        total = read_total(nodes)

        if submit is not None and is_visible(submit, height):
            all_filled = (
                len(values) == EXPECTED_FIELDS
                and all(value == score_text for value in values)
            )
            if all_filled and total is not None and total >= MIN_TOTAL - 0.01:
                return submit
            raise RuntimeError(
                f"打分框读到 {len(values)} 个，页面总分是 {total}，"
                f"最低要求是 {MIN_TOTAL}，或者没有填满 {EXPECTED_FIELDS} 个框，不提交。"
            )

        # 还没填完或没看到提交按钮：向上滑动一屏
        swipe(width // 2, int(height * 0.70), width // 2, int(height * 0.30))
        time.sleep(0.7)

    raise RuntimeError("滑了 15 次还是没有填完，或找不到提交按钮。")


# =====================================================================
# 8. 提交并点掉弹窗
# =====================================================================
def wait_for_text(text, timeout=10):
    for _ in range(int(timeout * 2)):
        nodes = read_ui()
        for node in nodes:
            if text in node["text"] or text in node["desc"]:
                return node
        time.sleep(0.5)
    return None


def click_text(text):
    nodes = read_ui()
    for node in nodes:
        if node["text"].strip() == text:
            tap(*center(node))
            return
    raise RuntimeError(f"找不到按钮：{text}")


def submit_form(submit):
    tap(*center(submit))
    time.sleep(1.2)

    # 第一次弹窗：“评价表提交后不能更改，是否依然提交？”
    if wait_for_text("是否依然提交", timeout=5) is not None:
        click_text("确定")
        time.sleep(1.2)

    # 第二次弹窗：“提交成功” + “OK”
    if wait_for_text("提交成功", timeout=12) is not None:
        click_text("OK")
        time.sleep(1.0)

    return wait_for_list()


# =====================================================================
# 9. 主流程：列表 -> 打开 -> 填分 -> 提交 -> 下一份
# =====================================================================
def main():
    print("1) 检查手机连接……")
    check_phone()
    width, height = screen_size()
    print("2) 屏幕：", width, "x", height)
    nodes = wait_for_list()
    print("3) 手机停在待评价列表，开始处理。")

    done = 0
    form_retries = 0
    while done < MAX_FORMS:
        buttons = [
            node for node in find_text(nodes, "评价")
            if is_visible(node, height)
        ]

        # 刚提交完一份时，手机虽然已经回到列表，但卡片可能还没加载出来。
        # 这时等几秒再读一次，避免误以为“没有更多评价”而提前结束。
        if not buttons:
            for _ in range(5):
                time.sleep(1)
                nodes = read_ui()
                buttons = [
                    node for node in find_text(nodes, "评价")
                    if is_visible(node, height)
                ]
                if buttons:
                    break

        if not buttons:
            print("没有更多“评价”按钮，结束。")
            break

        button = min(buttons, key=lambda node: node["bounds"][1])
        print(f"\n--- 第 {done + 1} 份 ---")
        tap(*center(button))

        try:
            wait_for_form()
            submit = fill_form(SCORE, width, height)
        except RuntimeError:
            # 学习通的网页内容有时会读不到（画面上有，但自动化读不到）。
            # 实测：返回列表再重新打开，几次里总有一次能读到。
            form_retries += 1
            if form_retries >= 8:
                raise RuntimeError("连续 8 次都没能读到并填完这张表，停止。")
            print(f"这张表第 {form_retries} 次读取/填写失败，返回列表再打开一次……")
            nodes = read_ui()
            texts = {node["text"].strip() for node in nodes}
            on_list = "待评价" in texts and "已评价" in texts
            if not on_list:
                press_key(4)
            nodes = wait_for_list()
            continue

        form_retries = 0

        print("所有打分框已经填成", SCORE, "分。")

        if DRY_RUN:
            print("DRY_RUN=True：没有提交。请在手机上检查，然后点左上角返回。")
            return

        nodes = submit_form(submit)
        done += 1
        print("提交成功。")

    print("本次共提交", done, "份。")


if __name__ == "__main__":
    if not acquire_lock():
        raise SystemExit(1)
    try:
        main()
    finally:
        release_lock()
