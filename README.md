# Xuexitong Evaluation Scripts

A personal project with two versions for automating repetitive course and teacher evaluation forms in Xuexitong (Chaoxing):

- `learn_eval_web.py` (v2, recommended): Playwright + Microsoft Edge; works with the web version. No ADB, no phone, no screenshot recognition.
- `learn_eval.py` (v1): Python + ADB; works with the Android app.

This is my first real project built with DeepSeek Harness. AI helped write the code; I supplied the requirements, tested on real forms, and fixed the issues found.

## v2 网页版（推荐）

### 能做什么

- 自动打开“我评价的”里的课程或教师评价表任务
- 填写三个打分框（课程评价表和教师评价表都支持）
- 教师评价表的第四个问题“意见”是宽输入框，选填，脚本不会填写它
- 提交前读取页面“总分（权重后）”，低于 `MIN_TOTAL` 不提交
- `DRY_RUN = True` 时每份填写后点击“暂时保存”，不提交，并继续下一份
- `DRY_RUN = False` 时会同时处理“未评”和“暂存”记录，并把它们提交
- 全部处理完会输出 `mission accomplished`（暂存模式）或 `submitted N samples`（提交模式）
- 提交前检查页面是否触发了“禁止使用脚本进行评价”的检测
- 一次只处理一种评价表，默认最多处理 3 份，确认后再把数量改大

### 需要的工具

- Windows
- 已安装 Microsoft Edge
- Python 3
- Playwright Python 包
- 首次运行或登录失效时需要用学习通 App 扫码；登录后会自动保存状态，下次启动自动加载

浏览器使用 Microsoft Edge 的 `msedge` 通道，不需要另外下载 Chromium，也不需要 Android platform-tools。

### 安装

在项目使用的 Python 环境里执行：

```powershell
pip install -r requirements.txt
```

### 使用

1. 打开 `learn_eval_web.py`，先看顶部配置：

   ```python
   SCORE = 100
   DRY_RUN = True
   MAX_FORMS = 3
   TASK_NAME = "学生评课程评价表（2026版）"
   EXPECTED_FIELDS = 3
   MIN_TOTAL = 85
   ```

2. 运行：

   ```powershell
   python learn_eval_web.py
   ```

3. 脚本会启动一个独立的 Edge 窗口。如果已有保存的登录状态会自动尝试登录；没有或已失效时，请在窗口里扫码登录。登录成功后它会自动继续。
4. 默认 `DRY_RUN = True`：脚本会填写并点击“暂时保存”，**不会提交**，然后返回列表继续下一份，直到达到 `MAX_FORMS` 或没有未评记录。
5. 确认填写位置和总分都没问题后，再把 `DRY_RUN` 改成 `False`。这时会真正点击“提交”，之前已经暂存的行也会一起提交；建议先用较小的 `MAX_FORMS` 试一份。
6. 如果只想先确认能定位任务、不填写任何表单，可以把 `MAX_FORMS` 设为 `0`；脚本只会打开任务列表和详情页，然后退出。
7. 如果要处理教师评价表，把 `TASK_NAME` 改为：

   ```python
   TASK_NAME = "学生评教师评价表（2026版）"
   ```

网页里的“评价状态”有三种：未评、暂存、已评。`DRY_RUN = True` 只处理“未评”，已经“暂存”的行不会重复保存；`DRY_RUN = False` 会把“未评”和“暂存”都填写后提交。`暂时保存` 只是草稿，提交数量不会因此增加。

结束时，如果所有页面都已经暂存或提交，会打印 `mission accomplished`；如果是提交模式，会打印 `submitted N samples`。如果达到了 `MAX_FORMS` 但还有记录没处理，会提示还剩几份，不会误报完成。

### 登录状态怎么保存

登录成功后，脚本会把 Cookie 和 localStorage 保存到用户目录下的 `.xuexitong-eval/login_state.json`（Windows 通常是 `C:\Users\<用户名>\.xuexitong-eval\login_state.json`），下次启动自动加载。第一次使用（还没有保存的登录状态）或登录失效时需要扫码，之后通常不用再扫；如果学校页面要求重新登录，会出现登录页，扫码一次即可覆盖旧状态。文件在仓库外，因此整个 `repo` 文件夹可以直接上传 GitHub，不会带上登录态；`.gitignore` 也额外忽略了误复制进仓库的 `login_state.json`。

### 页面结构与实现说明

2026 年 12 月 24 日检查到的页面结构：

- 任务列表：iframe 地址包含 `evaluateList/whatIEvaluated`
- 评价详情：iframe 地址包含 `whatIEvaluatedDetails`
- 评价表单：iframe 地址包含 `questionnaireInfo`

表单里的关键元素：

- 三个打分框：`input.blueInp.dafen`，权重分别是 30、40、30
- 页面加权总分：`#fudongScore`
- 暂时保存：`a.temp-save-btn`
- 提交：`a.save`
- 提交确认框：`.layui-layer-dialog`，点 `.layui-layer-btn0`
- 提交接口：`/pj/newesReception/saveQuestionnaire`
- 教师表的宽意见框是 `input.blueInp` 中的非 `.dafen` 字段，脚本不会填写

脚本使用真实的点击和键盘事件输入分数，不使用 `.fill()` 直接改 `value`，并且每填完一个框会暂停 1.2 秒。

### 注意

学习通网页里有“控制台批量作答检测”。本脚本不修改它的检测变量，但如果页面弹出“禁止使用脚本进行评价”，脚本会停止并且不会提交。网页版是否可用取决于学校页面和平台规则；请自行确认使用方式是否合规，并填写真实评价。

## v1 ADB 手机版

### 能做什么

- 通过 ADB 操作已经登录学习通的安卓手机
- 支持课程/教师评价表，填写三个打分框
- 教师表的宽意见框选填，不填写
- 提交前读取“总分（权重后）”，低于 `MIN_TOTAL` 不提交
- 读不到表单、漏填或填不完整时，返回列表重新打开重试
- 同一时间只允许一个脚本实例运行

### 环境要求

- Windows
- Python 3
- Android platform-tools，`adb` 在 PATH 中
- 安卓手机已打开 USB 调试并授权电脑
- 手机已登录学习通、已解锁，停在目标任务的“待评价”列表

### 使用

1. 确认电脑能识别手机：

   ```powershell
   adb devices
   ```

2. 在手机上进入“我评价的”，打开目标评价表的“待评价”列表。
3. 运行：

   ```powershell
   python learn_eval.py
   ```

4. 建议先保持 `DRY_RUN = True`，检查后再改成 `False`。

### 顶部配置

```python
SCORE = 100          # 每个打分框填的分数
DRY_RUN = True       # True = 只填不提交；确认后改成 False
MAX_FORMS = 5        # 一次最多处理几份
EXPECTED_FIELDS = 3  # 每张评价表有 3 个打分框
MIN_TOTAL = 85       # 页面加权总分至少达到这个数才提交
```

`SCORE` 是每个打分框填入的分数；当前版本只能统一填同一个值。如果三个框都填同一个 `SCORE`，页面加权总分通常也会等于它，所以一般要让 `SCORE >= MIN_TOTAL`。脚本会自动在 PATH 里查找 `adb`。

## 隐私

仓库不包含账号、密码、Cookie、登录状态文件、截图、手机界面 XML、日志和个人备份。

- 网页版的登录状态保存在仓库外的用户目录 `.xuexitong-eval/login_state.json`；它包含 Cookie/localStorage，不会随仓库上传。
- 网页版截图只用于排查问题时使用，也不会提交。
- 老师姓名、课程信息等来自运行时的页面，不写入代码。

## 已知限制

- 页面结构针对 2026 版课程/教师评价表；学习通或学校页面更新后，可能需要更新选择器。
- 只支持当前“3 个数字打分框 + 可选意见框”的表单；如果有其他必答题，脚本会停止，不会强行提交。
- 学习通网页有时加载慢或输入框无法使用；脚本会在等待或核对失败时停止。
- 评教是个人表达，请填写自己的真实评价，遵守学校规定；不要用本项目替别人提交。
- 本项目仅供学习和个人使用，与学习通/超星官方无关。
