import io
import re
import uuid
import zipfile

import streamlit as st

import dify_client as dc

st.set_page_config(page_title="AI E-commerce Creative Studio",
                   page_icon="🎨", layout="wide")

ss = st.session_state
ss.setdefault("phase", "input")   # input -> form（可能多轮） -> result
ss.setdefault("user", "streamlit-" + uuid.uuid4().hex[:8])
ss.setdefault("workflow_run_id", None)
ss.setdefault("task_id", None)
ss.setdefault("form_token", None)
ss.setdefault("form_def", None)
ss.setdefault("image_urls", [])
ss.setdefault("error", None)
ss.setdefault("params", None)
ss.setdefault("params_error", None)


def reset():
    ss.workflow_run_id = None
    ss.task_id = None
    ss.form_token = None
    ss.form_def = None
    ss.image_urls = []
    ss.error = None
    ss.phase = "input"


def load_params(force=False):
    """从 Dify /v1/parameters 拉取起始表单定义，缓存到 session。"""
    if ss.params is not None and not force:
        return
    try:
        ss.params = dc.get_parameters()
        ss.params_error = None
    except Exception as e:
        ss.params = {}
        ss.params_error = str(e)


def handle_run_result(result):
    """根据 start/resume 的返回推进阶段：paused -> 取表单；succeeded -> 出图。"""
    ss.workflow_run_id = result.get("workflow_run_id") or ss.workflow_run_id
    ss.task_id = result.get("task_id") or ss.task_id
    status = result.get("status")
    if status == "paused" and result.get("form_token"):
        ss.form_token = result["form_token"]
        ss.form_def = dc.get_form(ss.form_token)
        ss.phase = "form"
    elif status == "succeeded":
        ss.image_urls = extract_images(result.get("outputs") or {})
        ss.phase = "result"
    else:
        ss.error = "工作流异常结束，状态: %s" % status


def extract_images(outputs):
    """从 outputs 里递归找出所有图片引用（URL / base64），不依赖写死的 key 名。"""
    found = []

    def walk(x):
        if isinstance(x, str):
            s = x.strip()
            if (s.startswith(("http://", "https://", "data:image/", "mock://"))
                    and s not in found):
                found.append(s)
        elif isinstance(x, (list, tuple)):
            for item in x:
                walk(item)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)

    walk(outputs)
    return found


def form_title(form_def):
    for line in (form_def.get("form_content") or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip() or "人工确认"
    return "人工确认"


def _field_default(field, resolved):
    d = field.get("default")
    name = field.get("output_variable_name") or field.get("variable", "")
    if isinstance(d, dict):
        if d.get("type") == "constant":
            return d.get("value")
        if d.get("type") == "variable":
            return resolved.get(name)
        return None
    return d


def render_field(field, resolved, key_prefix):
    """人工介入表单控件：按 Dify 表单定义渲染，不写死字段名。"""
    name = field.get("output_variable_name", "")
    ftype = field.get("type", "text")
    dv = _field_default(field, resolved)
    key = key_prefix + name
    if ftype == "paragraph":
        return name, st.text_area(name, value=dv or "", key=key)
    if ftype == "select":
        opts = ((field.get("option_source") or {}).get("value")) or []
        idx = opts.index(dv) if dv in opts else 0
        return name, st.selectbox(name, opts, index=idx, key=key)
    if ftype in ("file", "file-list"):
        return name, st.file_uploader(
            name, key=key, accept_multiple_files=(ftype == "file-list"))
    if ftype == "number":
        return name, st.number_input(name, value=dv or 0, key=key)
    return name, st.text_input(name, value=dv or "", key=key)


# ---------------------------------------------------------------------------
# 起始表单：字段全部来自 /v1/parameters，代码里不写死任何业务字段
# ---------------------------------------------------------------------------

IMAGE_EXTS = ["png", "jpg", "jpeg", "webp", "gif", "bmp"]


def parse_start_fields(params):
    """把 Dify 的 user_input_form 解析成统一结构。
    每项形如 {"text-input": {...}} / {"file": {...}} / {"select": {...}}。"""
    fields = []
    for item in params.get("user_input_form") or []:
        if not isinstance(item, dict):
            continue
        for ftype, spec in item.items():
            if not isinstance(spec, dict):
                continue
            fields.append({
                "type": ftype,
                "name": spec.get("variable", ""),
                "label": spec.get("label") or spec.get("variable", ""),
                "required": bool(spec.get("required", False)),
                "default": spec.get("default"),
                "placeholder": spec.get("placeholder", ""),
                "options": spec.get("options") or [],
                "allowed_file_types": spec.get("allowed_file_types") or [],
            })
    return fields


def render_start_field(f, key):
    """按字段类型渲染一个起始输入控件，返回 (变量名, 值)。"""
    typ = f["type"]
    label = f["label"] + (" *" if f["required"] else "")
    dv = f["default"] if isinstance(f["default"], (str, int, float)) else None
    if typ in ("file", "file-list"):
        exts = (IMAGE_EXTS if ("image" in f["allowed_file_types"]
                               or not f["allowed_file_types"]) else None)
        val = st.sidebar.file_uploader(
            label, type=exts,
            accept_multiple_files=(typ == "file-list"), key=key)
    elif typ == "select":
        opts = [str(o) for o in f["options"]]
        if not opts:
            st.sidebar.caption("「%s」无选项" % f["label"])
            val = None
        else:
            idx = opts.index(str(dv)) if dv is not None and str(dv) in opts else 0
            val = st.sidebar.selectbox(label, opts, index=idx, key=key)
    elif typ == "paragraph":
        val = st.sidebar.text_area(label, value=dv or "",
                                   placeholder=f["placeholder"], key=key)
    elif typ == "number":
        val = st.sidebar.number_input(label, value=dv or 0, key=key)
    else:  # text-input / text / 其他按文本处理
        val = st.sidebar.text_input(label, value=dv or "",
                                    placeholder=f["placeholder"], key=key)
    return f["name"], val


def build_start_inputs(fields, values):
    """把控件值转成 Dify inputs；文件先上传换成 upload_file_id。"""
    inputs = {}
    for f in fields:
        name = f["name"]
        val = values.get(name)
        if f["type"] in ("file", "file-list") and val:
            files = val if isinstance(val, list) else [val]
            mapped = [{
                "transfer_method": "local_file",
                "upload_file_id": dc.upload_file(x.getvalue(), x.name, ss.user),
                "type": "image",
            } for x in files]
            inputs[name] = mapped[0] if f["type"] == "file" else mapped
        else:
            inputs[name] = val
    return inputs


# ---------------------------------------------------------------------------
# 侧边栏
# ---------------------------------------------------------------------------

load_params()
fields = parse_start_fields(ss.params or {})

st.sidebar.header("输入参数")
if ss.params_error:
    st.sidebar.error("无法从 Dify 拉取表单配置：%s" % ss.params_error)
    st.sidebar.caption("请检查 DIFY_BASE_URL / DIFY_API_KEY，以及应用是否已发布。")
    if st.sidebar.button("🔄 重试拉取配置"):
        load_params(force=True)
        st.rerun()

values = {}
for i, f in enumerate(fields):
    name, val = render_start_field(f, "start_%s_%s" % (i, f["name"]))
    values[name] = val

if st.sidebar.button("🚀 开始渲染 (Render)",
                     disabled=(ss.phase != "input" or bool(ss.params_error))):
    missing = [f["label"] for f in fields
               if f["required"] and not values.get(f["name"])]
    if missing:
        st.sidebar.error("请填写必填项：" + "、".join(missing))
    else:
        with st.spinner("正在启动工作流..."):
            try:
                inputs = build_start_inputs(fields, values)
                handle_run_result(dc.start_workflow(inputs, ss.user))
            except Exception as e:
                ss.error = str(e)
        st.rerun()

if st.sidebar.button("🔄 重置"):
    reset()
    st.rerun()

st.sidebar.info("MOCK 演示模式：字段与数据来自本地假配置"
                if dc.MOCK else "真实模式：字段配置来自 Dify /v1/parameters")

# ---------------------------------------------------------------------------
# 主区域
# ---------------------------------------------------------------------------

st.title("AI E-commerce Creative Studio 🎨")

if ss.error:
    st.error(ss.error)
    if st.button("清除错误"):
        ss.error = None
        st.rerun()

if ss.phase == "input":
    st.write("欢迎！这是我们的生成式 AI 电商海报生成系统。")
    st.info("在左侧填写参数，点击「开始渲染」。表单字段由 Dify 工作流动态提供，"
            "流程：方案确认 → 出片选择 → 渲染出图。")
    if dc.MOCK:
        st.caption("当前为 MOCK 模式：字段来自本地假配置，未连接真实工作流。")

elif ss.phase == "form":
    form_def = ss.form_def or {}
    st.header("📋 " + form_title(form_def))
    body = re.sub(r"\{\{#\$output\.[^#]+#\}\}", "",
                  form_def.get("form_content") or "")
    st.markdown(body)

    resolved = form_def.get("resolved_default_values") or {}
    form_values = {}
    for f in form_def.get("inputs", []):
        name, val = render_field(f, resolved,
                                 "form_%s_" % (ss.form_token or "x"))
        form_values[name] = val

    actions = form_def.get("user_actions") or []
    cols = st.columns(len(actions) or 1)
    for col, act in zip(cols, actions):
        label = act.get("title") or act.get("id", "提交")
        btype = "primary" if act.get("button_style") == "primary" else "secondary"
        if col.button(label, key="act_" + str(act.get("id", "")), type=btype):
            with st.spinner("已提交，等待工作流继续执行..."):
                try:
                    submit_inputs = {}
                    for f in form_def.get("inputs", []):
                        name = f.get("output_variable_name", "")
                        val = form_values.get(name)
                        if f.get("type") in ("file", "file-list") and val:
                            files = val if isinstance(val, list) else [val]
                            mapped = [{
                                "transfer_method": "local_file",
                                "upload_file_id": dc.upload_file(
                                    x.getvalue(), x.name, ss.user),
                            } for x in files]
                            submit_inputs[name] = (mapped[0] if f.get("type") == "file"
                                                   else mapped)
                        else:
                            submit_inputs[name] = val
                    dc.submit_form(ss.form_token, submit_inputs,
                                   act.get("id"), ss.user)
                    result = dc.resume_events(ss.workflow_run_id, ss.user,
                                              last_action=act.get("id"))
                    handle_run_result(result)
                except Exception as e:
                    ss.error = str(e)
            st.rerun()

elif ss.phase == "result":
    st.header("🎉 渲染结果")
    st.success("渲染任务成功！以下为生成的电商海报：")
    imgs = []
    for i, url in enumerate(ss.image_urls):
        try:
            data = dc.fetch_image_bytes(url, label=url)
        except Exception as e:
            st.error("图片加载失败: %s (%s)" % (url, e))
            continue
        imgs.append((url, data))
        st.image(data, caption="渲染结果 %d" % (i + 1),
                 use_container_width=True)
    if imgs:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, (url, data) in enumerate(imgs):
                name = url.rsplit("/", 1)[-1] or ("render_%d.png" % i)
                if not name.endswith(".png"):
                    name += ".png"
                zf.writestr(name, data)
        st.download_button("📦 打包下载全部图片 (ZIP)", buf.getvalue(),
                           file_name="renders.zip", mime="application/zip")
    if st.button("🔄 开始新一轮"):
        reset()
        st.rerun()

with st.expander("运行信息（调试）"):
    st.json({
        "MOCK": dc.MOCK,
        "phase": ss.phase,
        "user": ss.user,
        "workflow_run_id": ss.workflow_run_id,
        "task_id": ss.task_id,
        "form_token": ss.form_token,
        "start_fields": [f["name"] for f in fields],
    })
