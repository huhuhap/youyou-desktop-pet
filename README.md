# 柚柚桌宠

Windows 上的 Agent 进展浮窗，支持 DeepSeek Harness、Claude Code、Codex 和 WorkBuddy。栗棕软绒小熊猫「柚柚」旁的气泡显示 Agent 来源、当前操作、项目和上次更新的时间。有任务计划时也显示计划步数。

## 打开与切换

- 双击桌面的「柚柚桌宠」，或在本目录双击 `Start.cmd`。再次启动会唤回已有窗口。
- 点击气泡左下角的项目名，从列表中固定一个会话。可按 Agent、项目、路径或会话标题搜索。下次启动会恢复上次选择。
- 近五分钟有新记录的进行中任务会自动显示，每个任务一条气泡，纵向排列。任务很多时可在气泡区域滚动。没有活跃或固定会话时显示最近一个会话。
- 鼠标移到柚柚身上，它会睁眼、抖耳朵、摇动抱着的尾巴。移开后会回到眯眼的姿势。拖动柚柚或气泡空白处可以移动桌宠。
- 点单条气泡的「×」只收起该任务的气泡。该会话开始新一轮任务时会重新显示，也可右键选择「恢复已收起的气泡」。左键单击柚柚或按 Esc 可收起整组气泡，单击柚柚可展开。收起期间继续监控。
- 右键点击柚柚可打开菜单，选择「退出桌宠」即可退出。菜单中也可以切换项目、打开设置或隐藏到托盘。单击托盘小熊猫可恢复桌宠和气泡。

## 数据与摘要

桌宠每两秒检查本机会话数据并增量读取事件。打开「桌宠设置 → 管理数据目录…」可分别设置四个客户端的数据根目录。留空使用环境变量或本机默认路径。保存后立刻切换桌宠的读取目录。

DeepSeek Harness 的默认目录取自 `DSH_HOME`，未配置时使用 `%USERPROFILE%\.dsh`。已验证的数据格式为 `sessions/<项目>/<会话>/session.v4.jsonl.zstd`，也支持相同事件格式的未压缩 JSONL。

Claude Code 读取 `%USERPROFILE%\.claude\projects`，Codex 读取 `%USERPROFILE%\.codex\sessions`，WorkBuddy 读取 `%USERPROFILE%\.workbuddy\projects`，并以只读方式查询 WorkBuddy 的本机会话状态。自定义目录分别取自 `CLAUDE_CONFIG_DIR`、`CODEX_HOME` 与 `WORKBUDDY_HOME`。进展以各客户端落盘的事件为准。

进展取自工具调用、计划、审批、模型重试、公开回复和回合结束事件。长时间没有新事件时会标为「暂无新事件」，并显示最后记录。多个步骤的完成数来自 Harness 的任务计划。

默认使用本地摘要。打开「··· → 设置」，启用 API，填写兼容 Chat Completions 的服务地址、模型和密钥，即可用模型润色。基础地址可包含 `/v1`，也可直接填完整的 `/chat/completions` 路径。远程服务使用 HTTPS，本机服务支持 HTTP。密钥按服务地址写入 Windows 凭据管理器。

「使用 API 生成简短进展」适用于所有已接入的 Agent。API 接收可见气泡对应会话的任务要求、公开回复摘录、计划和近期操作摘要，其中可能包含任务文字或文件名。每个会话的连续更新至少间隔 15 秒。等待新摘要时可能短暂显示同一轮的近期摘要，悬停在「AI」标识上可查看。服务不可用时会显示本地进展。

## 在另一台 Windows 电脑运行

安装 Python 3.10 或更高版本，并将 Python 加入 PATH。在本目录执行：

```powershell
python -m pip install -r requirements.txt
.\Start.cmd
```

运行回归检查：

```powershell
python -m unittest -v test_companion
```
