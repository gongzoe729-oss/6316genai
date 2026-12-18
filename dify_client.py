"""Dify 工作流 API 封装（含 MOCK 模式）。

- MOCK = "true"（默认）：不发任何网络请求，返回假数据，拿到 API Key 前即可跑通前端全流程。
- 拿到 API Key 后，只需在 secrets 里把 MOCK 设为 "false"，业务代码不用改。
- 配置读取优先级：st.secrets > 环境变量 > 默认值。
  本地开发：复制 .streamlit/secrets.toml.example 为 .streamlit/secrets.toml 并填真实值。
  Streamlit Cloud：App settings -> Secrets 里填同样的键。

接口依据（Dify 官方文档，2026-11 / 2026-12 核实）：
  GET    /v1/parameters                             拉取应用输入表单定义（前端不写死字段）
  POST   /v1/workflows/run                          启动工作流（response_mode=streaming）
  GET    /v1/workflow/{workflow_run_id}/events      重新连接 SSE 事件流
  GET    /v1/form/human_input/{form_token}          获取人工介入表单定义
  POST   /v1/form/human_input/{form_token}          提交人工介入表单
  POST   /v1/files/upload                           上传本地文件
  POST   /v1/workflows/tasks/{task_id}/stop         停止运行
"""

import hashlib
import io
import json
import mimetypes
import os

import requests


def _conf(key, default=""):
    env_val = os.environ.get(key, default)
    try:
        import streamlit as st
        try:
            return st.secrets.get(key, env_val)
        except Exception:
            return env_val
    except Exception:
        return env_val


DIFY_BASE_URL = str(_conf("DIFY_BASE_URL", "https://api.dify.ai/v1")).rstrip("/")
API_KEY = str(_conf("DIFY_API_KEY", ""))
MOCK = str(_conf("MOCK", "true")).strip().lower() in ("1", "true", "yes")

# (连接超时, 读取超时)。SSE 流约每 10 秒有 ping 帧保活，长渲染期间不会触发读取超时。
DEFAULT_TIMEOUT = (10, 300)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _headers(json_body=True):
    h = {"Authorization": "Bearer " + API_KEY}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def _iter_sse(resp):
    """把 requests 的流式响应解析成事件 dict 序列（以 data JSON 里的 "event" 字段为准）。"""
    data_lines = []
    for raw in resp.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        line = raw.rstrip("\r")
        if line == "":
            if data_lines:
                payload = "\n".join(data_lines).strip()
                if payload:
                    try:
                        yield json.loads(payload)
                    except ValueError:
                        pass
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        # "event:" 行（含 ping 帧）忽略
    if data_lines:
        payload = "\n".join(data_lines).strip()
        if payload:
            try:
                yield json.loads(payload)
            except ValueError:
                pass


def _form_token_of(ev):
    d = ev.get("data") or {}
    return ev.get("form_token") or d.get("form_token")


def _empty_result(workflow_run_id=None, task_id=None):
    return {"workflow_run_id": workflow_run_id, "task_id": task_id,
            "status": "running", "form_token": None, "outputs": None}


# ---------------------------------------------------------------------------
# 真实 API
# ---------------------------------------------------------------------------

def get_parameters():
    """拉取应用的输入表单定义（GET /v1/parameters）。

    返回 user_input_form（字段列表）+ file_upload（图片/文件限制）+ system_parameters。
    前端据此动态渲染起始表单，字段名/必填/选项/上传限制都不写死。
    失败时抛出 RuntimeError，由上层决定降级策略。
    """
    if MOCK:
        return _mock_parameters()
    with requests.get(
        DIFY_BASE_URL + "/parameters",
        headers=_headers(json_body=False),
        timeout=30,
    ) as resp:
        if resp.status_code >= 400:
            raise RuntimeError(
                "拉取表单配置失败: HTTP %s %s" % (resp.status_code, resp.text[:500]))
        return resp.json()


def start_workflow(inputs, user):
    """启动工作流（streaming）。返回 dict：
    workflow_run_id / task_id / status / form_token（暂停时）/ outputs（结束时）。
    读到第一个 human_input_required 或 workflow_finished 即返回。
    """
    if MOCK:
        return _mock_start(inputs, user)
    result = _empty_result()
    with requests.post(
        DIFY_BASE_URL + "/workflows/run",
        headers=_headers(),
        json={"inputs": inputs, "response_mode": "streaming", "user": user},
        stream=True, timeout=DEFAULT_TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        for ev in _iter_sse(resp):
            name = ev.get("event")
            if name == "workflow_started":
                result["workflow_run_id"] = ev.get("workflow_run_id")
                result["task_id"] = ev.get("task_id")
            elif name == "human_input_required":
                result["status"] = "paused"
                result["form_token"] = _form_token_of(ev)
                break
            elif name == "workflow_finished":
                d = ev.get("data") or {}
                result["status"] = d.get("status", "succeeded")
                result["outputs"] = d.get("outputs") or {}
                break
    return result


def resume_events(workflow_run_id, user, last_action=None):
    """重新连接事件流，读到下一次暂停或运行为止。返回结构同 start_workflow。
    last_action 仅供 MOCK 推演状态，真实模式忽略。
    """
    if MOCK:
        return _mock_resume(workflow_run_id, user, last_action)
    result = _empty_result(workflow_run_id)
    params = {"user": user, "include_state_snapshot": "true",
              "continue_on_pause": "false"}
    with requests.get(
        DIFY_BASE_URL + "/workflow/" + workflow_run_id + "/events",
        headers=_headers(json_body=False),
        params=params, stream=True, timeout=DEFAULT_TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        for ev in _iter_sse(resp):
            name = ev.get("event")
            if name == "human_input_required":
                result["status"] = "paused"
                result["form_token"] = _form_token_of(ev)
                break
            elif name == "workflow_finished":
                d = ev.get("data") or {}
                result["status"] = d.get("status", "succeeded")
                result["outputs"] = d.get("outputs") or {}
                break
    return result


def get_form(form_token):
    """获取人工介入表单定义：form_content / inputs / user_actions / expiration_time。"""
    if MOCK:
        return _mock_get_form(form_token)
    with requests.get(
        DIFY_BASE_URL + "/form/human_input/" + form_token,
        headers=_headers(json_body=False),
        timeout=30,
    ) as resp:
        resp.raise_for_status()
        return resp.json()


def submit_form(form_token, inputs, action, user):
    """提交人工介入表单。成功返回 True；被拒绝时抛出带服务端信息的异常。"""
    if MOCK:
        _mock_submit(form_token, action, inputs)
        return True
    with requests.post(
        DIFY_BASE_URL + "/form/human_input/" + form_token,
        headers=_headers(),
        json={"inputs": inputs, "action": action, "user": user},
        timeout=60,
    ) as resp:
        if resp.status_code >= 400:
            raise RuntimeError(
                "表单提交被拒绝: HTTP %s %s" % (resp.status_code, resp.text[:500]))
        return True


def upload_file(file_bytes, filename, user, mime_type=None):
    """上传本地文件，返回文件 id（提交时作为 upload_file_id 引用）。

    注意：Dify /v1/files/upload 要求 multipart 的 file 部分带 MIME type，
    否则返回 415 unsupported_file_type。这里显式推断并传入。
    """
    if MOCK:
        return "mock-file-" + hashlib.md5(file_bytes).hexdigest()[:8]
    mime = mime_type or mimetypes.guess_type(filename or "")[0] or "application/octet-stream"
    with requests.post(
        DIFY_BASE_URL + "/files/upload",
        headers={"Authorization": "Bearer " + API_KEY},
        files={"file": (filename or "upload", file_bytes, mime)},
        data={"user": user},
        timeout=60,
    ) as resp:
        if resp.status_code >= 400:
            raise RuntimeError(
                "图片上传失败: HTTP %s %s" % (resp.status_code, resp.text[:300]))
        return resp.json()["id"]


def stop_run(task_id, user):
    """停止一次（暂停中或运行中的）工作流运行。"""
    if MOCK or not task_id:
        return True
    with requests.post(
        DIFY_BASE_URL + "/workflows/tasks/" + task_id + "/stop",
        headers=_headers(),
        json={"user": user},
        timeout=30,
    ) as resp:
        resp.raise_for_status()
        return True


# ---------------------------------------------------------------------------
# 图片中转（规避 https 页面加载 http 图片被浏览器拦截的问题）
# ---------------------------------------------------------------------------

def fetch_image_bytes(url, label=""):
    """把图片引用在服务端转成 bytes 再交给 st.image 显示。
    兼容三种输出：mock:// 占位图、data:image/...;base64、http(s) URL。
    服务端中转可规避 https 页面加载 http 图片被浏览器拦截的问题。"""
    if url.startswith("mock://"):
        return _placeholder_image(label or url)
    if url.startswith("data:image/"):
        import base64
        return base64.b64decode(url.split(",", 1)[1])
    with requests.get(url, timeout=30) as resp:
        resp.raise_for_status()
        return resp.content


def _placeholder_image(text):
    from PIL import Image, ImageDraw
    ascii_text = "".join(c if ord(c) < 128 else " " for c in text).strip() or "MOCK"
    hue = int(hashlib.md5(text.encode("utf-8")).hexdigest()[:2], 16)
    bg = (40 + hue % 50, 40 + (hue * 3) % 50, 60 + (hue * 7) % 70)
    img = Image.new("RGB", (960, 540), bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 940, 520], outline=(255, 255, 255), width=2)
    draw.text((60, 240), "MOCK RENDER\n" + ascii_text[:60], fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# MOCK 模式：模拟「上传 -> PRD 确认（可多轮）-> 机位选择 -> 出图」全流程
# ---------------------------------------------------------------------------

_MOCK_STATE = {}

_MOCK_ANGLES = ["hero_front", "angle_45", "top_down", "closeup"]


def _mock_parameters():
    """模拟 /v1/parameters 的返回，结构与真实接口一致。"""
    return {
        "user_input_form": [
            {"text-input": {"label": "Product ID", "variable": "product_id",
                            "required": True, "default": "product_001",
                            "placeholder": "e.g. product_001"}},
            {"paragraph": {"label": "需求描述 (user_need)", "variable": "user_need",
                           "required": True, "default": "",
                           "placeholder": "e.g. a luxury perfume bottle"}},
            {"file": {"label": "产品素材图 (my_picture)", "variable": "my_picture",
                      "required": True, "allowed_file_types": ["image"],
                      "number_limits": 1}},
            {"file": {"label": "参考风格图 (reference_picture)",
                      "variable": "reference_picture", "required": False,
                      "allowed_file_types": ["image"], "number_limits": 1}},
            {"select": {"label": "复用模式 (reuse_mode)", "variable": "reuse_mode",
                        "required": True, "options": ["new", "reuse"],
                        "default": "new"}},
        ],
        "file_upload": {"image": {"number_limits": 3,
                                  "transfer_methods": ["local_file", "remote_url"]}},
        "system_parameters": {"image_file_size_limit": 10},
    }


def _mock_prd_form(product_id, round_no):
    content = (
        "## PRD 方案（第 %d 轮）\n\n"
        "- 产品：%s\n"
        "- 场景：米白大理石台面 + 柔和自然光\n"
        "- 构图：主体居中偏左，浅景深\n"
        "- 配色：暖白 / 香槟金\n"
        "- 推荐机位：hero_front、angle_45、top_down、closeup\n\n"
        "确认方案进入渲染，或填写修改意见后继续调整。\n\n"
        "{{#$output.feedback#}}"
    ) % (round_no, product_id)
    return {
        "form_content": content,
        "inputs": [{"type": "paragraph", "output_variable_name": "feedback",
                    "default": {"type": "constant", "value": ""}}],
        "resolved_default_values": {},
        "user_actions": [
            {"id": "approve", "title": "确认方案", "button_style": "primary"},
            {"id": "revise", "title": "继续修改", "button_style": "default"},
        ],
        "expiration_time": None,
    }


def _mock_angle_form():
    return {
        "form_content": ("## 选择出片角度\n\n"
                         "从推荐机位中选择一个，点击「开始渲染」。\n\n"
                         "{{#$output.selected_angle#}}"),
        "inputs": [{"type": "select", "output_variable_name": "selected_angle",
                    "option_source": {"value": list(_MOCK_ANGLES)},
                    "default": {"type": "constant", "value": "hero_front"}}],
        "resolved_default_values": {},
        "user_actions": [{"id": "render", "title": "开始渲染",
                          "button_style": "primary"}],
        "expiration_time": None,
    }


def _mock_start(inputs, user):
    product_id = str(inputs.get("product_id", "product_001"))
    run_id = "mock-run-" + hashlib.md5(
        (product_id + str(inputs.get("user_need", ""))).encode("utf-8")
    ).hexdigest()[:8]
    _MOCK_STATE[run_id] = {
        "stage": "prd", "prd_round": 1,
        "product_id": product_id, "last_angle": "hero_front",
    }
    return {"workflow_run_id": run_id, "task_id": "mock-task-" + run_id,
            "status": "paused", "form_token": "mock-ft-prd-" + run_id,
            "outputs": None}


def _mock_get_form(form_token):
    if form_token.startswith("mock-ft-prd-"):
        run_id = form_token[len("mock-ft-prd-"):]
        stt = _MOCK_STATE.get(run_id, {})
        return _mock_prd_form(stt.get("product_id", "product_001"),
                              stt.get("prd_round", 1))
    if form_token.startswith("mock-ft-angle-"):
        return _mock_angle_form()
    raise KeyError("未知的 mock form_token: " + form_token)


def _mock_submit(form_token, action, inputs):
    for prefix in ("mock-ft-prd-", "mock-ft-angle-"):
        if form_token.startswith(prefix):
            run_id = form_token[len(prefix):]
            stt = _MOCK_STATE.setdefault(run_id, {})
            stt["last_action"] = action
            if isinstance(inputs, dict) and inputs.get("selected_angle"):
                stt["last_angle"] = inputs["selected_angle"]
            return


def _mock_resume(workflow_run_id, user, last_action=None):
    stt = _MOCK_STATE.get(workflow_run_id)
    base = _empty_result(workflow_run_id, "mock-task-" + workflow_run_id)
    if not stt:
        base["status"] = "failed"
        return base
    action = last_action or stt.get("last_action")
    if stt["stage"] == "prd":
        if action == "revise":
            stt["prd_round"] += 1
            base["status"] = "paused"
            base["form_token"] = "mock-ft-prd-" + workflow_run_id
            return base
        # approve -> 进入机位选择
        stt["stage"] = "angle"
        base["status"] = "paused"
        base["form_token"] = "mock-ft-angle-" + workflow_run_id
        return base
    # stage == angle：render 已提交 -> 出图
    pid = stt.get("product_id", "product_001")
    angle = stt.get("last_angle", "hero_front")
    base["status"] = "succeeded"
    base["outputs"] = {"text": [
        "mock://render/%s_%s_main.png" % (pid, angle),
        "mock://render/%s_%s_alt.png" % (pid, angle),
    ]}
    return base
