# auto-sign

基于 Python 的微信 PC 端自动签到脚本，支持按时间范围随机签到、常驻调度、单次执行，以及 Windows 下的后台启动/停止脚本。

## 1. 运行环境

- Windows 10/11
- Python 3.9 ~ 3.12（建议 3.10 或 3.11）
- 已安装并可正常登录的微信 PC 客户端

## 2. 安装 Python

1. 打开 [Python 官网下载页](https://www.python.org/downloads/windows/)。
2. 下载并安装 Python 3.x（建议 3.10/3.11）。
3. 安装时勾选 **Add Python to PATH**。
4. 安装后在 PowerShell 执行：

```powershell
python --version
pip --version
```

若能看到版本号，说明 Python 安装成功。

## 3. 下载项目

```powershell
git clone https://github.com/saioEddy/auto-sign.git
cd auto-sign
```

## 4. 安装依赖包

建议使用虚拟环境：

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

当前项目依赖（见 `requirements.txt`）：

- opencv-python-headless
- numpy
- Pillow
- PyAutoGUI
- PyYAML
- pyperclip

## 5. 配置文件

先复制示例配置，再填写你自己的账号信息：

```powershell
copy config.example.yaml config.yaml
```

然后编辑 `config.yaml`，至少修改以下内容：

- `credentials.accounts`：企业ID、账号、密码
- `wechat_launch.exe_candidates`：本机微信可执行文件路径
- `attendance_schedule`：上下班随机时间范围

> `config.yaml` 含敏感信息，不要提交到 Git 仓库。

## 6. 如何运行脚本

### 6.1 前台直接运行（调试用）

```powershell
python main.py --config config.yaml
```

### 6.2 只执行一次签到

```powershell
python main.py --config config.yaml --once
```

### 6.3 后台服务方式（Windows）

项目内置了 PowerShell 脚本：

```powershell
# 启动
powershell -ExecutionPolicy Bypass -File .\scripts\ps1\start.ps1

# 查看状态
powershell -ExecutionPolicy Bypass -File .\scripts\ps1\status.ps1

# 停止
powershell -ExecutionPolicy Bypass -File .\scripts\ps1\stop.ps1

# 重启
powershell -ExecutionPolicy Bypass -File .\scripts\ps1\restart.ps1
```

## 7. 日志说明

- 业务日志默认在 `logs/app.log`
- 后台启动输出在 `logs/stdout.log` 和 `logs/stdout.log.err`
- `logs/` 已在 `.gitignore` 中，不会被提交

## 8. 常见问题

1. **找不到微信窗口或模板匹配失败**
   - 检查 `assets/` 图片是否完整；
   - 降低 `match_threshold`（如 0.78 -> 0.75）；
   - 调整屏幕缩放比例并保持分辨率稳定。

2. **后台脚本启动失败**
   - 确认 `python` / `pythonw` 在 PATH 中；
   - 先用前台模式 `python main.py --once` 排查配置错误；
   - 查看 `logs/app.log` 和 `logs/stdout.log.err`。
