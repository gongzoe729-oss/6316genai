# AI E-commerce Creative Studio — Streamlit 前端

通过 Dify Service API 驱动工作流的前端。字段配置、人工确认表单、输出结果全部从 Dify 接口动态读取，代码里不写死业务字段名。

## 文件

- `app.py` — 页面与状态机
- `dify_client.py` — API 封装（含 MOCK 模式）
- `requirements.txt` — 依赖
- `.streamlit/secrets.toml.example` — 配置模板

## 配置

复制 `.streamlit/secrets.toml.example` 为 `.streamlit/secrets.toml`：

```toml
DIFY_BASE_URL = "https://api.dify.ai/v1"
DIFY_API_KEY = "app-你的密钥"
MOCK = "false"
```

- `DIFY_API_KEY` 在 Dify 应用内「访问 API / API Access」创建，形如 `app-xxx`。
- WebApp 分享链接（`https://udify.app/workflow/...`）不能替代 API Key。
- 密钥只放 secrets，不进代码、不进 Git（`.gitignore` 已排除）。

## 动态化说明（不写死的部分）

| 内容 | 来源 |
|---|---|
| 起始表单字段（名称/类型/必填/选项/图片限制） | `GET /v1/parameters` |
| PRD 确认 / 出片选择表单 | `GET /form/human_input/{token}` |
| 输出图片引用（URL 或 base64） | 递归扫描 `workflow_finished` 的 `outputs` |
| 人工节点的按钮与字段 | 表单定义的 `user_actions` / `inputs` |

工作流改字段后，前端无需改代码，只需刷新页面（或点侧边栏「重试拉取配置」）。

## 运行

```bash
pip install -r requirements.txt
streamlit run app.py
```

## 部署到 Streamlit Community Cloud

1. 本目录初始化 Git 仓库，push 到 GitHub。
2. 打开 https://share.streamlit.io → New app → 选该仓库与 `app.py` → Deploy。
3. App settings → Secrets 粘贴上面三段配置（不要提交 secrets.toml 到仓库）。
4. 拿到公网链接后，用真实产品图端到端跑一次：上传 → 确认方案 → 选出片角度 → 出图。

## MOCK 模式

`MOCK = "true"` 时用本地假配置驱动全流程（起始表单、多轮 PRD、机位、占位图），不需要 Key，用于离线演示与调试。默认已设为 `"false"` 的示例在 secrets 模板里。
