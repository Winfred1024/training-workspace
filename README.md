# Training Workspace · AI 实战训练营 · 本机联测版

用于课程管理、作业提交和结构化会话分析的本机演示项目。默认使用虚构账号和模拟材料，服务只绑定回环地址。

## 直接试用

首次使用请先按下方「运行与复验」初始化。日常启动可双击同目录的 `启动联测.command`，然后打开 http://127.0.0.1:8977/ 。需先启动本机 Docker / Colima。账号和密码仅保存在 `.local/联测账号.txt`。这些预激活的虚构账号共用本机演示口令，正式环境必须另建空库并独立发码。

1. 用 lab001 登录。运行下方的 ops/sample.py 后，三门课各有一份「模拟提交练习」样例。下载回执内附件，查看会话导出教程，打开课程资料和回看测试页。lab201 只有前两门课。
2. 用 teacher 登录，进入「课程管理」，选定课程，课后才勾选发布。联测可用本机模拟发布。回看链接由主办方提供，当前只显示测试页。三课从初始化当天起连续三天开课，各于开课后第五天北京时间 23:59 截止。可在首次初始化前通过 LAB_START_DATE 指定开课日期（YYYY-MM-DD）。
3. 用 lab002 试交。上传成功是草稿材料，正式提交后才有 LAB- 回执。TRY- 练习回执不计正式统计。提交前务必删除密钥与敏感信息。仅模拟入口可在课程未发布时使用。
4. 讲师在「作业管理」核验最新版本和分配助教。标记待补交时填入给学员的原因。经书面确认后通过调整期限给指定学员顺延，回看无延期效果。主办方管理员 manager 只看进度和名单。未分配任务的 assistant 无权读取作业。
5. 管理员 admin 在「数据中心」生成快照，完成后下载。向获准的 Coding Agent 提供经复核的副本，在「评价管理」导入结果 JSON 后核对再发布。只发布 advice 原文，请确保不含分数、等级或内部信息。学员端不会接收 score、conclusion、evidence。不含内置模型、自动评分或计费模块。
6. 新账号走管理员下载模板 → 上传 XLSX → 私下分发一次性激活码 → 学员设密。72 小时有效，重置会注销原登录。模板前三列以文本存储可保留前导零，选课列填「是」或「否」。批次失败不部分写入。

## 运行与复验

- 默认本机模式运行 FastAPI 与 Worker，PostgreSQL 16 通过 Docker Compose 使用独立卷 labtraining_labdata 和 127.0.0.1:55487。使用 uv、Python 3.12、Node 22+、npm 和 Docker Compose。首次安装可运行下方命令。不要将 .env 或 .local 目录外发。
- 可选容器模式使用相同的库和附件。已建库后运行 `docker compose -f compose.yaml -f compose.local.yaml up -d --build`，浏览器访问 http://127.0.0.1:8978/ 。容器构建下载依赖慢时，可在主机安装依赖并构建前端，再执行 `./ops/pack-local.sh` 和 `docker compose -f compose.yaml -f compose.local.yaml up -d --no-build --wait`。停止应用容器可用同一命令前缀加 `stop gateway worker api`。数据库卷保留。不要在两个地址间同时登录不同身份，浏览器对同一主机不同端口共用 Cookie。
- 开发时按需运行 `./ops/test.sh` 和 `./web/test.sh`。两者建立并回收独立数据库，后者使用 Chrome。导出助手完整测试使用 `python3.14 -m unittest discover -s tests -p test_parser.py`。
- 备份、恢复、压测详见 [运维](docs/运维.md)。正式课前还需在部署环境复测。联测机只保留手工演练备份，未更改 Mac 的系统计划任务。

```sh
python3 ops/bootstrap.py
docker compose up -d --wait db
uv venv --python 3.12
uv pip install -r requirements-dev.txt
.venv/bin/alembic upgrade head
.venv/bin/python -m server.seed
(cd web && npm ci && npm run build)
.venv/bin/python ops/sample.py
.venv/bin/python ops/reader.py install
./启动联测.command
```

## 工程说明

- [会话导出和解析范围](docs/会话导出.md) · [授权只读 SQL](docs/只读访问.md) · [数据字典](docs/数据字典.md) · [Coding Agent 使用说明](AGENTS.md)
- API 概览见 [API.md](API.md)，实际接口以本机 /api/openapi.json 为准。正式数据与模拟数据在同一个项目内按用户、课及 mock 隔离。企业经 projects.organization_id 关联。实例固定一个项目，不在网页切换企业。
- 支持 JSON Schema 文本、链接、单选、多行文本及附件配置，管理员通过 /api/courses/{k}/forms 按 base_version 新增版本。首版无拖拽编辑器，历史版保留。避免在学员已填写草稿后改变字段名称。材料按 private objects 目录存放，独立工程 ZIP 仅索引，绝不执行。
- 单个文件 50 MiB，每次提交最多 100 件、合计 100 MiB。分片 5 MiB。相同账号、课程、用途、文件名和哈希匹配时可续传。未绑定正式或模拟版本的文件按各自空间限额 300 MiB 和 300 件，未完成分片闲置 24 小时后清理。已上传但未提交原件不自动删除。
- 任务队列使用 PostgreSQL 行锁，文件解析、索引、截图缩略图与后台快照由 Worker 执行。快照有效期 24 小时。名单导入、CSV 和 Excel 导出同步执行。备份是独立命令。关闭平台前需通知、交接并按约定处理数据和备份。
