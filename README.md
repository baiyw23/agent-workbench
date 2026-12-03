# 云端 Agent 助手工作台

在浏览器里开一个云端工作台，把任务交给 [OpenCode](https://opencode.ai) 这种 Agent CLI。助手可以写代码、改文件、阅读上传的材料并整理成报告。每个任务是一个会话，会话有自己的工作区。页面关掉之后，会话、对话和文件都还在，打开后可以继续。

当前实现选择 OpenCode。

## 工作台怎么组织

- **会话**：左侧可以同时保留多项工作。一项开发、一项材料整理，互不影响。同一会话里接着说话，就是在原工作区上继续改。
- **执行**：`opencode` 模式在会话目录里启动 OpenCode。`model` 模式把压缩后的历史和现有文件交给同一个模型接口，再把回答里的文件写回工作区。页面上的「进展」会随着这一轮更新。同一会话一次只跑一个任务。
- **文件**：输入框左侧的「+」上传材料，右侧只列出这些上传文件。助手写出的代码和报告出现在对话下方的「成果」里，可以单独下载。路径不能越出该会话目录。
- **恢复**：SQLite 保存会话和消息，工作区目录保存文件。服务重启时，中断的运行会标成失败，已经完成的工作还在。

使用前需要登录。服务启动时会准备测试账号 `tester` / `tester123`。每个账号只看自己的会话；升级前已经存在的会话会归到这个测试账号下，登录后仍可打开。模型凭据只从环境变量读取，配置文件里写的是 `{env:AGENT_API_KEY}`，不会把密钥写进仓库或镜像。

## 配置

```bash
cp .env.example .env
```

在 `.env` 里填下面的值：

| 变量 | 作用 |
| --- | --- |
| `AGENT_API_KEY` | 临时密钥 |
| `AGENT_BASE_URL` | 调用地址，通常以 `/v1` 结尾 |
| `AGENT_MODEL` | 页面上给出的模型名 |
| `AGENT_WIRE` | `chat`（默认，Chat Completions）或 `responses` |
| `AGENT_MODE` | `opencode` 启动镜像里的 OpenCode CLI；`model` 直接调用同一模型接口；`script` 不调用模型 |
| `AGENT_TIMEOUT_SEC` | 单次运行时限，默认 600 秒 |
| `AGENT_APPROVE_FLAG` | 非交互自动放行的参数，默认 `--auto` |
| `WORKBENCH_TEST_USER` | 内置测试账号用户名，默认 `tester` |
| `WORKBENCH_TEST_PASSWORD` | 内置测试账号密码，默认 `tester123`。账号已存在时不会改密码 |

密钥不要提交。`.gitignore` 已经忽略 `.env`。

## 用 Docker 启动

需要本机有 Docker。

```bash
docker compose up --build
```

浏览器打开 <http://localhost:8080>。

镜像里会安装 Python 和 `opencode`。工作区数据在名为 `workbench-data` 的卷里，容器重建后会话还在。

没有凭据时容器也能打开，但真正交给助手的任务会失败，并在对话里说明缺 `AGENT_API_KEY` 或 `AGENT_BASE_URL`。

## 本地运行和演示

本地演示不调用模型，用 `scripts/fake_agent.py` 走同一套接口，方便在拿到凭据之前验证工作台。

```bash
pip install -r requirements.txt
set AGENT_MODE=script
python -m uvicorn server.app:app --host 127.0.0.1 --port 8080
```

PowerShell 里把 `set` 换成 `$env:AGENT_MODE="script"`。

另一条命令可以自动跑完题目里的两段场景，并写下结果：

```bash
python scripts/demo.py
```

它会：

1. 新建代码会话，让助手写 `wordcount.py`，再用一段文本跑出来。
2. 在同一会话里提出修改意见，再次运行，确认大小写已经合并。
3. 另开一个会话，上传 `demo/materials` 里的会议记录和需求摘录，生成 `纪要报告.md`。
4. 把输出留在 `demo/evidence/`。

测试：

```bash
python -m pytest
```

## 页面上怎么用

1. 用测试账号登录，或自行注册。退出后再次登录，仍能看到自己的会话。
2. 新建会话。
3. 如果要整理材料，先点输入框左侧的「+」上传文件。右侧只列出这些上传材料。
4. 输入任务后点输入框右侧的发送按钮，或点下方的示例。开发示例做完后，用「继续修改工具」在同一会话里接着改。材料示例请换一个会话，并先上传文件。
5. 执行时对话里会显示进展。完成后，成果文件可以在对话下方下载。
6. 关掉页面再打开，登录后左侧仍是原来的会话。

## 运行结果

下面几张图来自 `docker compose up --build` 之后、用浏览器打开 <http://localhost:8080> 的一次运行。地址栏保持为该地址。图放在 `demo/evidence/`。

Docker 构建完成，服务监听 8080。

![Docker 启动](demo/evidence/01-docker.png)

代码会话执行中，对话里能看到进展。

![代码任务进展](demo/evidence/02-coding-progress.png)

同一会话里先写出 `wordcount.py`，再按意见改到忽略标点、合并大小写。成果链接打开后能看到修改后的文件。

![代码任务的后续修改](demo/evidence/03-coding-revision.png)

左侧同时留着代码会话和材料会话。材料会话里已上传 `会议记录.txt`、`需求摘录.md`，成果为 `纪要报告.md`，正文保留「接口下周冻结」。

![材料整理](demo/evidence/04-materials.png)

重新打开页面并登录后，两个会话和原来的对话还在。

![关闭页面后恢复](demo/evidence/05-reopen.png)

同一次真实运行的结构化记录在 `demo/evidence/live-scenario.json`。

## 已知限制

- 有注册和登录，按账号分开会话。没有配额，也没有找回密码。
- 一次会话不能并行执行两个任务。
- Agent 被允许读写当前工作区并在其中执行命令，不允许改工作区外面的文件。它仍可能访问模型接口允许的网络。
- 工作区是否真能改对，取决于考试接口是否支持工具调用，以及 `AGENT_WIRE` 是否选对。选错协议时，CLI 会启动失败，原因会出现在对话里。
- 不同版本的 OpenCode 对权限参数和配置字段的名字不完全一致。遇到未知参数时，修改 `AGENT_APPROVE_FLAG`，不要把密钥写进命令历史以外的仓库文件。
- 考试网关有时会中断 OpenCode 的长连接，任务会停在进展里。这时把 `AGENT_MODE` 改成 `model` 再启动。`demo/evidence/live-scenario.json` 是这条路径跑通的记录：同一会话里先写词频工具再按意见修改，另一个会话根据上传材料写成纪要，并保留了原文「接口下周冻结」。
- `script` 模式只用于自动化测试，不调用模型。
- 单个上传文件不超过 20MB。服务重启会中断正在执行的任务。
